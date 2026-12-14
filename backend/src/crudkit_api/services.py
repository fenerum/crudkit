"""
Object operations shared by the REST API, the assistant and the MCP server.
They route through the same serializers and permission checks as the REST
API so validation, FK coercion and ChangeLog behave identically everywhere.
"""

import contextlib
import copy
import logging
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist, PermissionDenied, ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models import Count, Q
from django.http import HttpResponseRedirect
from rest_framework.exceptions import ValidationError as DRFValidationError

from crudkit import dependencies, jobs
from crudkit.audit import audit
from crudkit.audit import current as current_audit
from crudkit.authorization import (
    get_authorized_queryset,
    has_model_permission,
    has_object_permission,
    people_with_access,
    require_action_permission,
    require_object_permission,
    requires_approval,
)
from crudkit.field_access import (
    declared,
    feed_access,
    feed_restriction,
    field_level,
    hidden_fields,
    may_read_feed,
    require_editable_fields,
    visible_changes,
)
from crudkit.models import (
    ChangeLog,
    FeedItem,
    Job,
    ck_id_regex,
    field_value,
    get_accepted_type_ids,
    load_generic_relations,
    parse_ck_id,
    same_value,
)
from crudkit.utils import get_model_types
from crudkit_api.serializers import get_serializer

logger = logging.getLogger(__name__)


class RequestShim:
    """Minimal request-like object for @crm_action methods and the DRF
    serializer's request-aware `_fields` filtering."""

    def __init__(self, user):
        self.user = user
        self.data: dict = {}

    class _EmptyGet:
        def get(self, *args, **kwargs):
            return None

        def __contains__(self, key):
            return False

    GET = _EmptyGet()


# ---------------------------------------------------------------------------
# Reads


def get_search_fields(model, user=None) -> list[str]:
    """The model's `search_fields`, less those through a field `user` may not see."""
    names = list(getattr(getattr(model, "CrudKitSettings", None), "search_fields", None) or [])
    hidden = hidden_fields(user, model)
    return [name for name in names if name.split("__")[0] not in hidden]


def search_filter(model, query: str, include_subtypes: bool = True, user=None) -> Q:
    """Case-insensitive match of `query` against the model's CRM ID (exact) and its
    `CrudKitSettings.search_fields` (substring). Matches nothing if neither applies.
    Without `include_subtypes`, an ID of a multi-table child type doesn't match the parent.
    With `user`, fields they may not see are not searched, so a search can't probe them."""
    query = query.strip()
    q = Q(pk__in=[])
    ck_id = query.upper()
    type_ids = get_accepted_type_ids(model) if include_subtypes else {model.TYPE_ID}
    if ck_id_regex.fullmatch(ck_id) and ck_id[:3] in type_ids:
        q |= Q(pk=parse_ck_id(ck_id)[1])
    for field in get_search_fields(model, user):
        q |= Q(**{f"{field}__icontains": query})
    return q


def search_objects(user, query: str, models_to_search=None, limit_per_model: int = 5) -> list[dict[str, Any]]:
    """`search_filter` across models, restricted to what `user` may view."""
    if models_to_search is None:
        models_to_search = get_model_types().values()
    results = []
    for mdl in models_to_search:
        if not has_model_permission(user, mdl, "view"):
            continue
        serializer_cls = get_serializer(mdl, depth=0, fields=["id", "label", "object_images"])
        qs = get_authorized_queryset(user, mdl.objects.all(), "view").filter(
            search_filter(mdl, query, include_subtypes=False, user=user)
        )
        if "deleted" in [field.name for field in mdl._meta.fields]:
            qs = qs.filter(deleted=False)
        results += [serializer_cls(obj).data for obj in qs[0:limit_per_model]]
    return results


def get_feed(instance, limit: int = 20, user=None) -> list[dict[str, Any]]:
    """Recent FeedItems (notes, related-object events) on `instance`, leaving out
    those about a record that was deleted since. With `user`, only those
    FeedItem's row rule lets them read (see `restricted_feed`); reading a
    record's feed takes no permission on feed items of its own."""
    ct = ContentType.objects.get_for_model(instance.__class__)
    qs = FeedItem.objects.filter(parent_content_type=ct, parent_object_id=instance.pk, deleted=False)
    if user is not None:
        qs = FeedItem.CrudKitSettings.get_authorized_queryset(user, qs, "view")
    entries = list(qs.select_related("created_by", "related_content_type").order_by("-created_at")[:limit])
    load_generic_relations(entries, ["related_object"])
    return [
        {
            "at": fei.created_at.isoformat(),
            "by": str(fei.created_by) if fei.created_by_id else None,
            "body": fei.body or "",
            "related_model": fei.related_content_type.model if fei.related_content_type_id else None,
            "related_id": str(fei.related_object_id) if fei.related_object_id else None,
        }
        for fei in entries
        if not getattr(fei.related_object, "deleted", False)
    ]


def add_to_feed(parent, record) -> None:
    """Put `record`, a feed entry, on `parent`'s feed, unless it is there already
    (a project may link its entries itself). Not logged: the entry's own change
    log covers it, and the feed hides entries whose record is deleted."""
    FeedItem.objects.get_or_create(
        parent_content_type=ContentType.objects.get_for_model(parent.__class__),
        parent_object_id=parent.pk,
        related_content_type=ContentType.objects.get_for_model(record.__class__),
        related_object_id=record.pk,
        defaults={"created_by": record.created_by, "updated_by": record.created_by},
    )


def get_changelog(instance, limit: int = 20, user=None) -> list[dict[str, Any]]:
    """Recent ChangeLog entries for `instance`: {at, by, action, source, client,
    label, change_set, field_changes: {field: [old, new]}}. With `user`, the
    fields they may not see are left out."""
    hidden = hidden_fields(user, instance.__class__)
    ct = ContentType.objects.get_for_model(instance.__class__)
    qs = (
        ChangeLog.objects.filter(related_content_type=ct, related_object_id=instance.pk)
        .select_related("updated_by")
        .order_by("-updated_at")[:limit]
    )
    return [
        {
            "at": cl.updated_at.isoformat(),
            "by": str(cl.updated_by) if cl.updated_by_id else None,
            "action": cl.action,
            "source": cl.source,
            "client": cl.client,
            "label": cl.label,
            "change_set": str(cl.change_set) if cl.change_set else None,
            "field_changes": visible_changes(cl.field_changes, hidden),
        }
        for cl in qs
    ]


def get_access(instance, user) -> dict[str, Any]:
    """The Permissions tab of `instance`: who may see it and what each may do
    with it, its restricted fields and its activity. Only the restricted fields
    `user` may see themselves are listed."""
    model = instance.__class__
    hidden = hidden_fields(user, model)
    fields = {name: level for name, level in declared(model).items() if name not in hidden}
    restricted_feed = feed_restriction(model) is not None and may_read_feed(user, model)
    people = []
    for row in people_with_access(instance):
        person = row["user"]
        people.append(
            {
                "id": person.pk,
                "label": person.get_full_name() or person.get_username(),
                "view": row["view"],
                "change": row["change"],
                "delete": row["delete"],
                "superuser": row["superuser"],
                "groups": row["groups"],
                "direct": row["direct"],
                "owner": row["owner"],
                "fields": {name: field_level(person, model, name, level) for name, level in fields.items()},
                "activity": feed_access(person, model) if restricted_feed else None,
            }
        )
    return {
        "people": people,
        "restricted_fields": list(fields),
        "restricted_activity": restricted_feed,
    }


def get_history(instance, limit: int = 200, user=None) -> list[dict[str, Any]]:
    """ChangeLog entries for `instance`, newest first, grouped into the change
    sets that produced them, each flagged with whether it can be reverted.
    With `user`, the fields they may not see are left out."""
    hidden = hidden_fields(user, instance.__class__)
    ct = ContentType.objects.get_for_model(instance.__class__)
    entries = list(
        ChangeLog.objects.filter(related_content_type=ct, related_object_id=instance.pk)
        .select_related("updated_by")
        .order_by("-created_at", "-id")[:limit]
    )
    change_sets = {entry.change_set for entry in entries if entry.change_set}
    totals = {
        row["change_set"]: row
        for row in ChangeLog.objects.filter(change_set__in=change_sets)
        .values("change_set")
        .annotate(
            total=Count("id"),
            unrevertible=Count("id", filter=~Q(action__in=REVERTIBLE_ACTIONS)),
        )
    }
    reverted = set(ChangeLog.objects.filter(revert_of__in=change_sets).values_list("revert_of", flat=True))

    groups: dict[Any, dict[str, Any]] = {}
    for entry in entries:
        key = entry.change_set or entry.id
        group = groups.get(key)
        if group is None:
            user = entry.updated_by
            stats = totals.get(entry.change_set, {})
            group = groups[key] = {
                "change_set": str(entry.change_set) if entry.change_set else None,
                "at": entry.created_at.isoformat(),
                "by": {"id": user.pk, "label": user.get_full_name() or user.get_username()} if user else None,
                "source": entry.source,
                "client": entry.client,
                "label": entry.label,
                "actions": [],
                "entries": [],
                "total_entries": stats.get("total", 1),
                "reverted": entry.change_set in reverted,
                "revertible": bool(stats) and not stats["unrevertible"] and entry.change_set not in reverted,
            }
        if entry.action not in group["actions"]:
            group["actions"].append(entry.action)
        group["label"] = group["label"] or entry.label
        group["entries"].append(
            {"id": entry.id, "action": entry.action, "field_changes": visible_changes(entry.field_changes, hidden)}
        )
    for group in groups.values():
        group["other_records"] = group.pop("total_entries") - len(group["entries"])
    return list(groups.values())


# ---------------------------------------------------------------------------
# Writes


def check_action(instance, action_name: str, user) -> None:
    """Raise unless `action_name` is one of the instance's @crm_actions and `user` may run it."""
    if not action_name or action_name not in instance._actions:
        available = list(instance._actions.keys())
        logger.warning(
            "Action %r not available on %s; available=%s",
            action_name,
            instance.__class__.__name__,
            available,
        )
        raise ValueError(f"Action {action_name!r} not available on {instance}")
    require_action_permission(user, instance, action_name)


def perform_action(instance, action_name: str, user, request=None):
    """Invoke a @crm_action method bound to the instance, log what it changed,
    and return whatever the action returned."""
    return perform_tracked_action(instance, action_name, user, request)[0]


def perform_tracked_action(instance, action_name: str, user, request=None) -> tuple[Any, Job | None]:
    """perform_action, plus the task the action reported progress into (see
    crudkit.jobs), or None if it reported none."""
    check_action(instance, action_name, user)
    if request is None:
        request = RequestShim(user)
    logger.info("Running action %s on %s.%s", action_name, instance.__class__.__name__, instance.pk)
    action = instance._actions[action_name]
    label = getattr(action, "verbose_name", None) or action_name
    before = _refetch(instance)
    with jobs.track(label, user, target=instance) as tracker:
        response = action(request)
        if getattr(response, "status_code", 200) >= 400:
            tracker.finish(RuntimeError(_response_errors(response)))
    # An action may delete its own record; log that as a delete.
    after = instance.__class__._base_manager.filter(pk=instance.pk).first()
    entry = ChangeLog.objects.create_from_objects(
        before,
        after,
        user=user,
        action=ChangeLog.Action.ACTION if after is not None else ChangeLog.Action.DELETE,
        label=label,
    )
    if isinstance(data := getattr(response, "data", None), dict) and data.get("celebrate"):
        current_audit().celebrations.append(entry.pk)
    return response, tracker.job


def _response_errors(response) -> str:
    data = getattr(response, "data", None)
    if isinstance(data, dict):
        errors = data.get("errors") or [data.get("error")]
        return "; ".join(str(e) for e in errors if e)
    return f"The action answered {response.status_code}."


def run_action(instance, action_name: str, user, request=None) -> dict[str, Any]:
    """Like perform_action, with the result normalised to a JSON-safe outcome."""
    response, job = perform_tracked_action(instance, action_name, user, request)
    outcome = _serialize_action_response(response)
    if job is not None:
        outcome["job"] = job.pk
    return outcome


def _serialize_action_response(response) -> dict[str, Any]:
    """Normalise whatever a @crm_action returned into a JSON-safe outcome dict."""
    if isinstance(response, HttpResponseRedirect):
        return {"kind": "redirect", "url": response.url}
    if isinstance(response, models.Model):
        return {"kind": "object", "id": str(getattr(response, "id", response.pk))}
    if hasattr(response, "data"):
        try:
            return {"kind": "response", "data": response.data}
        except Exception:
            return {"kind": "response", "status": getattr(response, "status_code", None)}
    return {"kind": "value", "value": str(response) if response is not None else None}


def _unwrap_fk_dict_values(model, fields: dict[str, Any]) -> dict[str, Any]:
    """Agents often echo the `describe_object` shape for FK fields,
    e.g. `{"stage": {"id": "OST1", "display": "Discovery"}}`. The DRF
    serializer's inline FK field expects a bare PK, not a dict — so we
    unwrap any value of that shape on a ForeignKey to just its `id` before
    handing it on. Other values are left untouched."""
    model_fields = {f.name: f for f in model._meta.fields}
    out: dict[str, Any] = {}
    for name, value in fields.items():
        field = model_fields.get(name)
        if field is not None and getattr(field, "many_to_one", False) and isinstance(value, dict) and "id" in value:
            unwrapped = value["id"]
            logger.info("Unwrapped FK dict for %s.%s: %s -> %r", model.__name__, name, value, unwrapped)
            out[name] = unwrapped
        else:
            out[name] = value
    return out


def _validated_serializer(model, instance, fields: dict[str, Any], user, request, partial: bool):
    """Build and validate the REST API serializer for `fields`. DRF silently
    drops fields not declared on the serializer; an agent mustn't get away
    with "I set X" when X never existed, so unknown fields are rejected."""
    fields = _unwrap_fk_dict_values(model, fields)
    serializer = get_serializer(model)(
        instance,
        data=fields,
        partial=partial,
        context={"request": request or RequestShim(user)},
    )
    # A field the person may not see is refused by the serializer's own validation.
    unknown = [k for k in fields if k not in serializer.fields and k not in serializer.hidden_names]
    if unknown:
        logger.warning("Rejected unknown field(s) %s on %s", unknown, model.__name__)
        raise ValueError(f"Field(s) not on {model.__name__}: {unknown}")
    try:
        serializer.is_valid(raise_exception=True)
    except DRFValidationError as exc:
        logger.warning("Validation failed on %s fields=%s errors=%s", model.__name__, list(fields), exc.detail)
        raise ValueError(f"Validation failed: {exc.detail}") from exc
    return serializer


def patch_fields(
    instance, fields: dict[str, Any], user, request=None, label: str = "", skip_unchanged: bool = False
) -> dict[str, Any]:
    """Apply a partial update through the same DRF serializer the REST API
    uses. The serializer turns FK PKs (ints or numeric strings) into model
    instances, runs `clean()`, and surfaces validation errors as ValueError.
    With `skip_unchanged`, values equal to the stored ones save and log
    nothing, and `applied` comes back empty."""
    if not isinstance(fields, dict) or not fields:
        raise ValueError("No fields to patch")
    serializer = _validated_serializer(instance.__class__, instance, fields, user, request, partial=True)

    # Mirror GenericViewSet.perform_update — snapshot the pre-save state for
    # ChangeLog, save, log the diff.
    old_instance = _refetch(instance)
    if skip_unchanged and not _changes(old_instance, serializer.validated_data):
        return {"kind": "patch", "applied": []}
    with transaction.atomic():
        serializer.save()
        ChangeLog.objects.create_from_objects(old_instance, serializer.instance, user=user, label=label)

    logger.info("Patched %s.%s fields=%s", instance.__class__.__name__, instance.pk, list(fields))
    return {"kind": "patch", "applied": list(fields.keys())}


def _changes(instance, validated_data) -> bool:
    """Whether writing `validated_data` would change any stored value of `instance`."""
    candidate = copy.copy(instance)
    for name, value in validated_data.items():
        setattr(candidate, name, value)
    return any(
        not same_value(field, field_value(instance, field), field_value(candidate, field))
        for field in instance._meta.fields
        if field.name in validated_data
    )


def create_object(model, fields: dict[str, Any], user, request=None, label: str = ""):
    """Mirror GenericViewSet.create + perform_create."""
    serializer = _validated_serializer(model, None, fields, user, request, partial=False)
    serializer.initial_instance = model.from_query_params({}, {"created_by": user, "updated_by": user})
    with transaction.atomic():
        instance = serializer.save()
        ChangeLog.objects.create_from_objects(None, instance, user=user, label=label)
    logger.info("Created %s.%s", model.__name__, instance.pk)
    return instance


def check_create(model, fields: dict[str, Any], user) -> None:
    """Validate a create as create_object would, model `clean()` included,
    without saving. Raises ValueError."""
    serializer = _validated_serializer(model, None, fields, user, None, partial=False)
    instance = model.from_query_params({}, {"created_by": user, "updated_by": user})
    for field, value in serializer.validated_data.items():
        setattr(instance, field, value)
    try:
        serializer._validate_model(instance)
    except DRFValidationError as exc:
        raise ValueError(f"Validation failed: {exc.detail}") from exc


def create_note(instance, body: str, user) -> dict[str, Any]:
    """Create a FeedItem note on the target object."""
    body = (body or "").strip()
    if not body:
        raise ValueError("Note body is empty")
    with transaction.atomic():
        fei = FeedItem.objects.create(
            parent_content_type=ContentType.objects.get_for_model(instance.__class__),
            parent_object_id=instance.pk,
            body=body,
            created_by=user,
            updated_by=user,
        )
        # Logged (as stored, ids normalised) so the change set that added the note can be undone.
        ChangeLog.objects.create_from_objects(None, _refetch(fei), user=user)
    logger.info("Created FeedItem %s on %s.%s", fei.pk, instance.__class__.__name__, instance.pk)
    return {"kind": "note", "feeditem_id": fei.id}


def delete_record(instance, user) -> None:
    """Soft-delete a record and log who deleted it."""
    with transaction.atomic():
        ChangeLog.objects.create_from_objects(instance, None, user=user)
        instance.updated_by = user
        instance.soft_delete()


# ---------------------------------------------------------------------------
# Bulk changes

BULK_LIMIT = 500
BULK_ERRORS = (ValueError, ValidationError, DRFValidationError, PermissionDenied, IntegrityError, models.ProtectedError)


def bulk_apply(model, ids, user, permission: str, change, label: str | None = None) -> dict[str, Any]:
    """Run `change(instance)` on each record of `ids` (CK-IDs of `model`) the
    person may `permission`, each in its own savepoint. A record that is
    refused or fails is skipped with the reason; the others are kept. With a
    `label`, the run reports its progress as one task."""
    if not isinstance(ids, list) or not ids:
        raise ValueError("Choose at least one record")
    if len(ids) > BULK_LIMIT:
        raise ValueError(f"At most {BULK_LIMIT} records can be changed at once")
    if not all(isinstance(pk, str) and ck_id_regex.fullmatch(pk) and pk[:3] == model.TYPE_ID for pk in ids):
        raise ValueError(f"Only {model._meta.verbose_name_plural} can be changed here")
    if not has_model_permission(user, model, permission):
        raise PermissionDenied

    ids = list(dict.fromkeys(ids))
    live = model._default_manager.filter(deleted=False, pk__in=ids)
    allowed = {obj.pk: obj for obj in get_authorized_queryset(user, live, permission)}
    visible = {obj.pk: obj for obj in get_authorized_queryset(user, live, "view")}
    done, skipped = 0, []
    with jobs.track(label, user) if label else contextlib.nullcontext() as tracker:
        for position, pk in enumerate(ids, 1):
            instance = allowed.get(pk)
            if instance is None:
                seen = visible.get(pk)
                reason = f"You may not {permission} it" if seen else "Not found"
                skipped.append({"id": pk, "label": str(seen or pk), "reason": reason})
            else:
                try:
                    with transaction.atomic():
                        change(instance)
                    done += 1
                except BULK_ERRORS as e:
                    skipped.append({"id": pk, "label": str(instance), "reason": error_text(e)})
            jobs.progress(position, total=len(ids))
    result = {"done": done, "skipped": skipped}
    if tracker is not None and tracker.job is not None:
        result["job"] = tracker.job.pk
    return result


def error_text(error) -> str:
    if isinstance(error, PermissionDenied):
        return "You may not do that"
    if isinstance(error, ValidationError):
        return "; ".join(error.messages)
    if isinstance(error, DRFValidationError):
        return "; ".join(_detail_messages(error.detail))
    return str(error)


def _detail_messages(detail) -> list[str]:
    """The messages of a DRF error detail, however it is nested."""
    if isinstance(detail, dict):
        return [message for value in detail.values() for message in _detail_messages(value)]
    if isinstance(detail, list):
        return [message for value in detail for message in _detail_messages(value)]
    return [str(detail)]


def bulk_patch(model, ids, fields, user) -> dict[str, Any]:
    """Set the same `fields` on every record of `ids`. Values that are wrong
    for any record (unknown fields, links to missing records) are refused
    before anything changes."""
    if not isinstance(fields, dict) or not fields:
        raise ValueError("No fields to change")
    _validated_serializer(model, None, fields, user, None, partial=True)
    return bulk_apply(model, ids, user, "change", lambda instance: patch_fields(instance, fields, user))


def bulk_delete(model, ids, user) -> dict[str, Any]:
    return bulk_apply(model, ids, user, "delete", lambda instance: delete_record(instance, user))


def bulk_action(model, ids, action_name: str, user, request=None) -> dict[str, Any]:
    """Run one @crm_action on every record of `ids`, as one task."""
    action = model()._actions.get(action_name) if isinstance(action_name, str) else None
    if action is None:
        raise ValueError(f"Action {action_name!r} not available on {model._meta.verbose_name_plural}")

    def run(instance):
        response, _ = perform_tracked_action(instance, action_name, user, request)
        if getattr(response, "status_code", 200) >= 400:
            raise ValueError(_response_errors(response))

    label = getattr(action, "verbose_name", None) or action_name
    return bulk_apply(model, ids, user, "change", run, label=label)


def _refetch(instance):
    return instance.__class__._base_manager.get(pk=instance.pk)


# ---------------------------------------------------------------------------
# Undo

REVERTIBLE_ACTIONS = [
    ChangeLog.Action.CREATE,
    ChangeLog.Action.UPDATE,
    ChangeLog.Action.DELETE,
    ChangeLog.Action.RESTORE,
    ChangeLog.Action.ACTION,
    ChangeLog.Action.REVERT,
]


# Undoing these writes the logged old values back.
FIELD_WRITING_ACTIONS = (ChangeLog.Action.UPDATE, ChangeLog.Action.ACTION, ChangeLog.Action.REVERT)


def check_revertible(change_set, user=None) -> list[ChangeLog]:
    """The change set's entries, newest first. Raises ValueError if it cannot
    be reverted. With `user`, raises PermissionDenied if undoing it writes a
    field they may not change, so a proposal to undo it is refused up front."""
    entries = list(
        ChangeLog.objects.filter(change_set=change_set)
        .select_related("related_content_type")
        .order_by("-created_at", "-id")
    )
    if not entries:
        raise ValueError(f"Unknown change set {change_set}")
    if any(entry.action == ChangeLog.Action.MERGE for entry in entries):
        raise ValueError("Merges cannot be reverted")
    if any(entry.action not in REVERTIBLE_ACTIONS for entry in entries):
        raise ValueError("This change was recorded before undo was available and cannot be reverted")
    if ChangeLog.objects.filter(revert_of=change_set).exists():
        raise ValueError("This change has already been reverted")
    if user is not None:
        for entry in entries:
            if entry.action in FIELD_WRITING_ACTIONS:
                require_editable_fields(user, entry.related_content_type.model_class(), entry.field_changes or {})
    return entries


def revert_change_set(change_set, user, force: bool = False) -> dict[str, Any]:
    """Undo every entry of a change set, newest first, in one transaction.

    Returns {"change_set", "reverted"} for the new change set, or
    {"conflicts": [...]} (and changes nothing) when a record has changed since,
    unless `force`."""
    entries = check_revertible(change_set)
    conflicts = []
    reverted = 0
    with audit("revert", user=user, revert_of=change_set) as context, transaction.atomic():
        # Locks the change set's entries, so two reverts of it can't both pass
        # the "already reverted" check (a no-op on SQLite).
        list(ChangeLog.objects.select_for_update().filter(change_set=change_set).values_list("pk", flat=True))
        if ChangeLog.objects.filter(revert_of=change_set).exists():
            raise ValueError("This change has already been reverted")
        for entry in entries:
            model = entry.related_content_type.model_class()
            instance = model._base_manager.filter(pk=entry.related_object_id).first()
            if instance is None:
                conflicts.append(_conflict(entry, model, reason="The record no longer exists"))
                continue
            _require_revert_permission(user, entry, instance)
            conflicts += _entry_conflicts(entry, instance)
            _revert_entry(entry, instance, user)
            reverted += 1
        if conflicts and not force:
            transaction.set_rollback(True)
            return {"conflicts": conflicts}
    logger.info("Reverted change set %s as %s", change_set, context.change_set)
    return {"change_set": str(context.change_set), "reverted": reverted}


def restore_object(instance, user):
    """Bring back a soft-deleted record."""
    require_object_permission(user, instance, "change")
    if not getattr(instance, "deleted", False):
        raise ValueError(f"{instance} is not deleted")
    if instance.merged_into_id:
        raise ValueError(f"{instance} was merged into {instance.merged_into_id} and cannot be restored")
    with transaction.atomic():
        _undelete(instance, user, ChangeLog.Action.RESTORE)
    return instance


def _undelete(instance, user, action):
    before = copy.copy(instance)
    instance.deleted = False
    instance.updated_by = user
    instance.save(update_fields=["deleted", "updated_by", "updated_at"])
    ChangeLog.objects.create_from_objects(before, instance, user=user, action=action)


def _require_revert_permission(user, entry, instance):
    permission = "delete" if entry.action == ChangeLog.Action.CREATE else "change"
    if not has_object_permission(user, instance, permission):
        raise PermissionDenied(f"You may not {permission} {instance}")
    if entry.action in FIELD_WRITING_ACTIONS:
        # Undo writes the old values back, so it needs the right to change each field.
        require_editable_fields(user, instance.__class__, entry.field_changes or {})
    if entry.action == ChangeLog.Action.ACTION:
        # Undoing an action needs the same permission as running it. Entries
        # name the action by its label; an action that no longer exists can't
        # be checked, so it can't be undone.
        name = action_for_label(instance.__class__, entry.label)
        if name is None:
            raise PermissionDenied(f"The action {entry.label!r} no longer exists on {instance}; it can't be undone")
        require_action_permission(user, instance, name)


def action_for_label(model, label: str) -> str | None:
    """The @crm_action a ChangeLog entry's label names, if it still exists."""
    for name, func in model.__dict__.items():
        if getattr(func, "_crm_action", False) and (getattr(func, "verbose_name", None) or name) == label:
            return name
    return None


def revert_requires_approval(change_set) -> bool:
    """Whether undoing `change_set` touches what MCP clients and agents may only
    propose: an approval field, or the effects of an approval-required action
    (or of an action that no longer exists, which can't be checked)."""
    for entry in ChangeLog.objects.filter(change_set=change_set).select_related("related_content_type"):
        model = entry.related_content_type.model_class() if entry.related_content_type_id else None
        if model is None:
            continue
        if requires_approval(model, fields=list(entry.field_changes or {})):
            return True
        if entry.action == ChangeLog.Action.ACTION:
            name = action_for_label(model, entry.label)
            if name is None or requires_approval(model, action=name):
                return True
    return False


def _entry_fields(entry, model):
    for name, (old, new) in (entry.field_changes or {}).items():
        try:
            yield model._meta.get_field(name), old, new
        except FieldDoesNotExist:
            continue


def _entry_conflicts(entry, instance) -> list[dict[str, Any]]:
    model = instance.__class__
    if entry.action == ChangeLog.Action.DELETE:
        if instance.deleted:
            return []
        return [_conflict(entry, model, instance, "deleted", True, False)]
    return [
        _conflict(entry, model, instance, field.name, new, current)
        for field, _old, new in _entry_fields(entry, model)
        if not isinstance(field, models.FileField)
        and not same_value(field, current := field_value(instance, field), new)
    ]


def _conflict(entry, model, instance=None, field=None, expected=None, current=None, reason="") -> dict[str, Any]:
    return {
        "object": f"{model.TYPE_ID}{entry.related_object_id}" if model else None,
        "label": str(instance) if instance is not None else None,
        "field": field,
        "expected": expected,
        "current": current,
        "reason": reason,
    }


def _revert_entry(entry, instance, user):
    if entry.action == ChangeLog.Action.DELETE:
        _undelete(instance, user, ChangeLog.Action.REVERT)
        return
    before = copy.copy(instance)
    if entry.action == ChangeLog.Action.CREATE:
        instance.updated_by = user
        instance.soft_delete()
    else:
        update_fields = ["updated_by", "updated_at"]
        m2m = {}
        for field, old, _new in _entry_fields(entry, instance.__class__):
            if isinstance(field, models.FileField):
                continue
            if field.many_to_many:
                m2m[field] = old or []
                continue
            setattr(instance, field.attname, None if old is None else field.to_python(old))
            update_fields.append(field.attname)
        instance.updated_by = user
        try:
            # The same model validation a PATCH gets (e.g. who an agent may run as).
            update_fields += [name for name in dependencies.apply(instance) if name not in update_fields]
            instance.clean()
            with transaction.atomic():
                instance.save(update_fields=update_fields)
                # Logged by the m2m_changed handler, as part of this revert.
                for field, ids in m2m.items():
                    getattr(instance, field.name).set([field.related_model._meta.pk.to_python(i) for i in ids])
        except (ValidationError, IntegrityError) as exc:
            raise ValueError(f"Could not revert {instance}: {exc}") from exc
        if m2m and len(update_fields) == 2:
            return
    ChangeLog.objects.create_from_objects(before, instance, user=user, action=ChangeLog.Action.REVERT)
