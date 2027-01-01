import copy
import json
import re

from django.contrib.auth.models import User
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db import IntegrityError, connection, models, reset_queries, transaction
from django.db.models import ProtectedError
from django.http import HttpResponseRedirect
from django.utils.safestring import mark_safe
from django.utils.text import capfirst
from rest_framework import viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import SAFE_METHODS, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from crudkit import dependencies
from crudkit.audit import audit
from crudkit.authorization import (
    get_authorized_queryset,
    get_permission_action,
    has_action_permission,
    has_model_permission,
    has_object_permission,
)
from crudkit.field_access import require_editable_fields, require_feed_add
from crudkit.models import BaseCrudKitModel, ChangeLog, ExternalObject, ck_id_regex, get_feed_entry, parse_ck_id
from crudkit.utils import get_model_types
from crudkit_api import imports
from crudkit_api.metadata import build_model_metadata
from crudkit_api.permissions import CrudKitModelPermissions
from crudkit_api.serializers import GenericSerializer, get_serializer, record_from_ck_id
from crudkit_api.services import (
    _changes,
    add_to_feed,
    bulk_action,
    bulk_delete,
    bulk_patch,
    delete_record,
    get_history,
    perform_tracked_action,
    restore_object,
    revert_change_set,
    search_filter,
    search_objects,
)

# The Client-Id the bundled SPA sends; its JWT requests count as "ui". Any
# client can send it: `source` is attribution for the History tab, never an
# authorization input. Only "agent" changes behaviour (agents don't trigger
# agents), and no request can claim it.
SPA_CLIENT_ID = "CrudKitAPIClient"
CHANGE_SET_HEADER = "X-CrudKit-Change-Set"
CELEBRATE_HEADER = "X-CrudKit-Celebrate"
ORDERABLE_FIELDS = (models.IntegerField, models.FloatField, models.DecimalField)
# Query params a create form may carry naming another record: the one a new
# record is started from (whose feed a feed entry goes on), and the entry it
# replies to. Models read them in `from_query_params`.
LINK_PARAMS = ("from_object", "reply_to")
# `<TYPE>/external/<system>/<id>/`: a record addressed by the ID another system
# knows it by. Either part may hold anything but a slash.
EXTERNAL_PATH = r"external/(?P<system_name>[^/]+)/(?P<system_id>[^/]+)"
EXTERNAL_ID_MAX_LENGTH = 128  # ExternalObject.system_name and system_id


class AuditedViewMixin:
    """Attribute ChangeLog entries written by this view to the caller (see
    crudkit.audit), and tell the client which change set its write made and
    whether it deserves a celebration."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        client_id = request.headers.get("Client-Id", "")
        if isinstance(request.successful_authenticator, SessionAuthentication) or client_id == SPA_CLIENT_ID:
            source, client = "ui", ""
        else:
            source, client = "api", client_id
        self._audit = audit(source, client=client, user=request.user)
        self._audit.__enter__()

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        scope = getattr(self, "_audit", None)
        if scope and request.method not in SAFE_METHODS and response.status_code < 400:
            if scope.context.logged:
                response[CHANGE_SET_HEADER] = str(scope.context.change_set)
            # Only entries that were kept: a preview or a refused import rolls its writes back.
            if ChangeLog.objects.filter(pk__in=scope.context.celebrations).exists():
                response[CELEBRATE_HEADER] = "1"
        return response

    def dispatch(self, request, *args, **kwargs):
        # DRF skips finalize_response when it re-raises an unhandled exception,
        # so the context is left here, where it always runs.
        try:
            return super().dispatch(request, *args, **kwargs)
        finally:
            if scope := getattr(self, "_audit", None):
                del self._audit
                scope.__exit__(None, None, None)


class GenericViewSet(AuditedViewMixin, viewsets.ModelViewSet):
    permission_classes = [CrudKitModelPermissions]

    def get_queryset(self):
        queryset = super().get_queryset()
        action = get_permission_action(self.request.method, getattr(self, "action", None))
        return get_authorized_queryset(self.request.user, queryset, action)

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if (
            hasattr(self.queryset.model, "deleted")
            and not self.request.GET.get("deleted", False)
            and self.action not in ("history", "restore")
        ):
            queryset = queryset.filter(deleted=False)
        search = self.request.GET.get("_q", False)
        if search:
            queryset = queryset.filter(search_filter(self.queryset.model, search, user=self.request.user))
        return queryset

    @transaction.atomic
    def perform_create(self, serializer: GenericSerializer):
        serializer.initial_instance = self.initial_instance
        instance = serializer.save()
        ChangeLog.objects.create_from_objects(None, instance)
        if self.feed_parent is not None:
            add_to_feed(self.feed_parent, instance)

    @transaction.atomic
    def perform_update(self, serializer: GenericSerializer):
        old_object = self.get_object()
        serializer.save()
        ChangeLog.objects.create_from_objects(old_object, serializer.instance)

    def perform_destroy(self, instance: BaseCrudKitModel):
        delete_record(instance, self.request.user)

    def _feed_parent(self, request):
        """Check the records the `from_object` and `reply_to` query params name (the
        record a new one is started from, and the entry it replies to): the person
        must be able to see them before `from_query_params` reads them. Returns the
        record whose feed a new feed entry goes on, if any."""
        context = {"request": request}
        linked = {name: record_from_ck_id(request.GET[name], context) for name in LINK_PARAMS if name in request.GET}
        model = self.queryset.model
        entry = get_feed_entry(model)
        parent = linked.get("from_object")
        if entry is None or parent is None:
            return None
        if entry.on and parent.TYPE_ID not in entry.on:
            raise DRFValidationError(
                f"{capfirst(model._meta.verbose_name_plural)} can't be added to the activity of "
                f"{parent._meta.verbose_name_plural}"
            )
        require_feed_add(request.user, parent)
        return parent

    def create(self, request, *args, **kwargs):
        self.feed_parent = self._feed_parent(request)
        self.initial_instance = self.queryset.model.from_query_params(
            self.request.GET,
            {
                "created_by": request.user,
                "updated_by": request.user,
            },
        )
        return super().create(request, *args, **kwargs)

    def get_serializer_class(self, fields="__all__"):
        return get_serializer(self.queryset.model, fields=fields)

    def get_fields(self, request):
        return request.GET.get("_fields").split(",") if request.GET.get("_fields") else []

    def _serialize_rows(self, rows):
        return self.get_serializer_class()(context={"request": self.request}).represent(rows)

    def list(self, request, *args, **kwargs):
        # Reset query stats
        reset_queries()
        # Run your query here
        queryset = self.filter_queryset(self.get_queryset())

        fields = self.get_fields(request)

        # Get all fields that are prefetchable or joinable, except reverse relations
        prefetchable_fields = [
            f.name
            for f in queryset.model._meta.get_fields()
            if f.is_relation
            and not hasattr(f, "related_name")
            and type(f) is not GenericForeignKey
            # A GenericRelation also installs a reverse descriptor of the same
            # name on its target, so on FeedItem and ExternalObject the base
            # class' feeditem_set/externalobject_set are shadowed and
            # prefetching them by name walks the relation backwards. Nothing in
            # GenericSerializer renders a generic relation anyway.
            and not isinstance(f, GenericRelation)
            and (not fields or f.name in fields)
        ]

        queryset = queryset.prefetch_related(
            *(
                (
                    "created_by__user_permissions",
                    "created_by__groups",
                    "updated_by__user_permissions",
                    "updated_by__groups",
                )
                if queryset.model is not User
                else []
            ),
            *prefetchable_fields,
        )

        # Always use pagination when it's enabled in settings
        page = self.paginate_queryset(queryset)
        if page is not None:
            data = self._serialize_rows(page)
            response = self.get_paginated_response(data)
            response.headers["X-Query-Count"] = str(len(connection.queries))
            return response

        # Fallback for when pagination is disabled
        data = self._serialize_rows(queryset)

        return Response(data, headers={"X-Query-Count": len(connection.queries)})

    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @action(["POST"], detail=True, url_path="merge")
    def merge(self, request, pk=None):
        post_data = request.data
        try:
            with transaction.atomic():
                to_stay_obj = get_object_or_404(self.filter_queryset(self.get_queryset()), pk=post_data.pop("id", pk))
                self.check_object_permissions(request, to_stay_obj)
                try:
                    other_objects = list(
                        self.get_queryset().filter(id__in=post_data.pop("merge")).exclude(id=to_stay_obj.id)
                    )
                except ValueError as e:  # an ID of another record type
                    raise ValidationError(f"Cannot merge: {e}") from e

                if not all([x.TYPE_ID == to_stay_obj.TYPE_ID for x in other_objects]):
                    raise ValidationError(
                        "Cannot merge objects of different types %s"
                        % ([x.TYPE_ID for x in other_objects] + [to_stay_obj.TYPE_ID])
                    )
                if not other_objects:
                    raise ValidationError("No objects to merge")

                merge_fields = post_data
                objects_by_id = {obj.id: obj for obj in [to_stay_obj, *other_objects]}

                before = copy.copy(to_stay_obj)
                editable = {f.name for f in to_stay_obj._meta.concrete_fields if f.editable and not f.primary_key}
                if unknown := sorted(set(merge_fields) - editable):
                    raise ValidationError(f"Cannot merge {', '.join(unknown)}")
                require_editable_fields(request.user, type(to_stay_obj), merge_fields)
                for field, value in merge_fields.items():
                    source = objects_by_id.get(value) if isinstance(value, str) else None
                    if source is None:
                        raise ValidationError(f"Cannot take {field} from {value!r}, which is not being merged")
                    setattr(to_stay_obj, field, getattr(source, field))
                to_stay_obj.updated_by = request.user
                # The same model validation a PATCH gets (e.g. who an agent may run as).
                dependencies.apply(to_stay_obj, request.user)
                to_stay_obj.clean()
                to_stay_obj.save()
                ChangeLog.objects.create_from_objects(
                    before,
                    to_stay_obj,
                    user=request.user,
                    action=ChangeLog.Action.MERGE,
                    label=f"Merged {len(other_objects)} record(s) into {to_stay_obj}",
                )

                for to_be_deleted_object in other_objects:
                    to_be_deleted_object.delete_and_merge_with(to_stay_obj)

                messages = ([mark_safe(f"{to_stay_obj} merged. <a href='{to_stay_obj.id}'>View</a>")],)
                return Response({"messages": messages, "redirect": to_stay_obj.id})
        except (ValidationError, ProtectedError) as e:
            return Response({"errors": [str(e)]}, status=400)

    @action(["POST"], detail=False)
    def reorder(self, request):
        """Set the numeric `field` of each record in `ids` (CK-IDs) to its position,
        e.g. after a card is dragged within a kanban column sorted by that field."""
        field_name, ids = request.data.get("field"), request.data.get("ids")
        model = self.queryset.model
        try:
            field = model._meta.get_field(field_name)
        except (FieldDoesNotExist, TypeError):
            field = None
        if (
            not isinstance(field, ORDERABLE_FIELDS)
            or not field.concrete
            or not field.editable
            or field.primary_key
            or not isinstance(ids, list)
            or not all(isinstance(pk, str) and ck_id_regex.fullmatch(pk) and pk[:3] == model.TYPE_ID for pk in ids)
        ):
            return Response({"errors": [f"Cannot reorder by {field_name!r}"]}, status=400)
        require_editable_fields(request.user, model, [field_name])

        with transaction.atomic():
            objects = {obj.pk: obj for obj in self.filter_queryset(self.get_queryset()).filter(pk__in=ids)}
            for position, pk in enumerate(ids):
                obj = objects.get(pk)
                if obj is None or getattr(obj, field.name) == position:
                    continue
                before = copy.copy(obj)
                setattr(obj, field.name, position)
                obj.updated_by = request.user
                obj.save()
                ChangeLog.objects.create_from_objects(before, obj)
        return Response(status=204)

    @action(["POST"], detail=False, url_path="import", parser_classes=[MultiPartParser])
    def import_records(self, request):
        """Create or update records from an uploaded spreadsheet (see
        crudkit_api.imports). With `dry_run`, report what would happen and save nothing."""
        dry_run = request.data.get("dry_run", "") in ("1", "true")
        try:
            mapping = json.loads(request.data["mapping"]) if request.data.get("mapping") else None
            report = imports.run_import(
                self.queryset.model,
                request.user,
                request.FILES.get("file"),
                mapping=mapping,
                match_on=request.data.get("match_on") or None,
                mode=request.data.get("mode") or "create",
                dry_run=dry_run,
            )
        except ValueError as exc:
            return Response({"errors": [str(exc)]}, status=400)
        return Response(report, status=200 if dry_run or report["saved"] else 400)

    @action(["GET", "PUT", "PATCH"], detail=False, url_path=EXTERNAL_PATH, url_name="external")
    def external(self, request, system_name: str, system_id: str):
        """The record another system knows by `system_id` (see ExternalObject).

        GET reads it. PUT and PATCH upsert it: when the ID is linked to a record
        the person may see, it is updated (200; PUT needs every required field,
        PATCH only the ones it changes). Otherwise a record is created from the
        body (201, every required field) and linked to the ID. A link to a
        deleted record is moved to the new one, as after an undo. The same
        serializer as create and update applies field access, dependent fields
        and the model's `clean()`."""
        model = self.get_queryset().model
        if max(len(system_name), len(system_id)) > EXTERNAL_ID_MAX_LENGTH:
            raise DRFValidationError(f"System names and IDs are at most {EXTERNAL_ID_MAX_LENGTH} characters")
        link = ExternalObject.objects.filter(
            system_name=system_name,
            system_id=system_id,
            related_content_type=ContentType.objects.get_for_model(model),
        ).first()
        linked = model._base_manager.filter(pk=link.related_object_id).first() if link else None
        if linked is not None and getattr(linked, "deleted", False):
            linked = None
        # A record the person may not see is not found, as for any other address.
        if linked is not None and not self.get_queryset().filter(pk=linked.pk).exists():
            raise NotFound
        if request.method == "GET":
            if linked is None:
                raise NotFound
            return Response(self.get_serializer(linked).data)
        if linked is not None:
            return self._update_external(request, linked)
        return self._create_external(request, link, system_name, system_id)

    def _update_external(self, request, instance):
        user = request.user
        if not (
            has_model_permission(user, type(instance), "change") and has_object_permission(user, instance, "change")
        ):
            raise PermissionDenied
        serializer = self.get_serializer(instance, data=request.data, partial=request.method == "PATCH")
        serializer.is_valid(raise_exception=True)
        # Sending what is stored already writes and logs nothing: a sync may repeat itself.
        if _changes(instance, serializer.validated_data):
            with transaction.atomic():
                before = type(instance)._base_manager.get(pk=instance.pk)
                serializer.save()
                ChangeLog.objects.create_from_objects(before, serializer.instance)
        return Response(serializer.data)

    def _create_external(self, request, link, system_name, system_id):
        user = request.user
        model = self.get_queryset().model
        if not has_model_permission(user, model, "add"):
            raise PermissionDenied
        self.feed_parent = self._feed_parent(request)
        self.initial_instance = model.from_query_params(request.GET, {"created_by": user, "updated_by": user})
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                self.perform_create(serializer)
                if link is not None:
                    link.related_object = serializer.instance
                    link.updated_by = user
                    link.save()
                else:
                    ExternalObject.objects.create(
                        system_name=system_name,
                        system_id=system_id,
                        related_object=serializer.instance,
                        created_by=user,
                        updated_by=user,
                    )
        except IntegrityError:
            # Another request linked the same ID first.
            return Response({"errors": ["This external ID was just linked to another record. Try again."]}, status=409)
        location = self.reverse_action("detail", args=[parse_ck_id(serializer.instance.pk)[1]])
        return Response(serializer.data, status=201, headers={"Location": location})

    @action(["POST"], detail=False)
    def bulk(self, request):
        """Change many records at once: `{ids, operation, fields | action}`,
        where `operation` is "update", "delete" or "action". Records that are
        refused or fail are skipped with the reason; the rest share one change set."""
        model, data, user = self.queryset.model, request.data, request.user
        operations = {
            "update": lambda: bulk_patch(model, data.get("ids"), data.get("fields"), user),
            "delete": lambda: bulk_delete(model, data.get("ids"), user),
            "action": lambda: bulk_action(model, data.get("ids"), data.get("action"), user, request=request),
        }
        operation = operations.get(data.get("operation"))
        if operation is None:
            return Response({"errors": [f"Unknown operation {data.get('operation')!r}"]}, status=400)
        try:
            return Response(operation())
        except ValueError as e:
            return Response({"errors": [str(e)]}, status=400)

    @action(["POST"], detail=True, url_path="action")
    def call_action(self, request, pk=None):
        instance = self.get_object()
        action_name = request.data.get("action")

        if action_name not in instance._actions:
            return Response({"error": f"Action {action_name} not found"}, status=400)
        if not has_action_permission(request.user, instance, action_name):
            raise PermissionDenied
        response, job = perform_tracked_action(instance, action_name, request.user, request=self.request)
        if isinstance(response, HttpResponseRedirect):
            response = Response({"redirect": response.url})
        elif isinstance(response, models.Model):
            response = Response({"redirect": response.id})
        elif response is None:
            response = Response({})
        if job is not None and isinstance(getattr(response, "data", None), dict):
            response.data["job"] = job.pk
        return response

    @action(detail=True)
    def history(self, request, pk=None):
        # The change log keeps old values and who changed what, so it needs its
        # own permission on top of seeing the record.
        if not has_model_permission(request.user, ChangeLog, "view"):
            raise PermissionDenied("You may not view change history.")
        return Response(get_history(self.get_object(), user=request.user))

    @action(["POST"], detail=True)
    def restore(self, request, pk=None):
        instance = self.get_object()
        try:
            restore_object(instance, request.user)
        except ValueError as e:
            return Response({"error": str(e)}, status=400)
        return Response(self.get_serializer(instance).data)

    @action(detail=False, url_path="initial")
    def initial_data(self, request):
        self._feed_parent(request)
        instance = self.queryset.model.from_query_params(
            self.request.GET,
            {
                "created_by": request.user,
                "updated_by": request.user,
            },
        )

        return Response(
            {
                "fields": {
                    field: value
                    for field, value in self.get_serializer(instance).data.items()
                    if field in getattr(self.queryset.model.CrudKitSettings, "allowed_prefills", [])
                }
            }
        )

    @action(detail=False)
    def metadata(self, request):
        return Response(build_model_metadata(self.queryset.model, request.user))


class ChangeSetRevertView(AuditedViewMixin, APIView):
    """POST {force} to undo a change set; 409 with the conflicts if records
    have changed since, unless forced."""

    permission_classes = [IsAuthenticated]

    def post(self, request, change_set):
        if not ChangeLog.objects.filter(change_set=change_set).exists():
            raise NotFound("Unknown change set")
        try:
            result = revert_change_set(change_set, request.user, force=bool(request.data.get("force")))
        except ValueError as e:
            return Response({"error": str(e)}, status=400)
        return Response(result, status=409 if "conflicts" in result else 200)


CRM_TYPE_REGEX = re.compile(r"[A-Z]{3}")


class SearchViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    def list(self, request):
        query = request.GET.get("q")
        if not query:
            return Response({"results": []})

        possible_searches = list(get_model_types().values())
        if len(query) > 3 and CRM_TYPE_REGEX.match(query) and ":" in query:
            search_type, query = query.split(":", 1)
            possible_searches = [mdl for mdl in possible_searches if mdl.TYPE_ID == search_type]

        # One more than the palette shows per type, so it knows when to offer "Show all".
        results = search_objects(request.user, query, possible_searches, 21 if len(possible_searches) == 1 else 6)
        return Response({"results": results})


class WidgetsViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]  # TODO add permissions

    def list(self, request):
        """
        Return a list of widgets for the dashboard based on the user's permissions.
        The widgets are imported dynamically from settings.CRUDKIT_DASHBOARD_WIDGETS.

        The setting should be a string pointing to a function that takes a user as parameter
        and returns a list of widget instances.
        """
        from django.conf import settings
        from django.utils.module_loading import import_string

        # Check if the dashboard widgets setting is configured
        if not hasattr(settings, "CRUDKIT_DASHBOARD_WIDGETS"):
            return Response([])

        # Import the widgets function dynamically
        try:
            widgets_function = import_string(settings.CRUDKIT_DASHBOARD_WIDGETS)
            # Get the widgets for the current user
            widgets = widgets_function(request.user)
            # Serialize the widgets
            serialized_widgets = [widget.json() for widget in widgets]
            return Response(serialized_widgets)
        except (ImportError, AttributeError) as e:
            # Log the error but return an empty list to avoid breaking the frontend
            import logging

            logger = logging.getLogger(__name__)
            logger.error(f"Error loading dashboard widgets: {str(e)}")
            return Response([])
