import copy
import functools
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from django.apps import apps
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.db.models.fields.files import FieldFile
from django.db.models.signals import post_save
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from phonenumber_field.phonenumber import PhoneNumber

from crudkit import audit
from crudkit.authorization import about_viewable_records, all_rows, get_authorized_queryset, viewable_type_ids
from crudkit.field_access import ai_excluded_fields, read_only_fields
from crudkit.fields import DEFAULT_CURRENCY, CurrencyField, IconField, ModelField
from crudkit.lookups import COMPARATORS, LookupRefused, apply_filter, require_filter, resolve_value
from crudkit.utils import generic_foreign_keys, get_model_types, get_system_user


def get_ck_id(type_id, pk):
    return f"{type_id}{pk}"


@functools.lru_cache(maxsize=None)
def get_accepted_type_ids(model):
    """The TYPE_IDs that address a row of `model`: its own, plus those of its
    multi-table-inheritance children, which share the parent's pk column."""
    return frozenset(type_id for type_id, mdl in get_model_types().items() if issubclass(mdl, model))


def get_generic_foreign_keys():
    """(model, field) for every GenericForeignKey of an installed model."""
    return [
        (model, field)
        for model in apps.get_models()
        if not model._meta.proxy
        for field in generic_foreign_keys(model)
    ]


def load_generic_relations(rows: list, names) -> None:
    """Read what the generic foreign keys `names` of `rows` point at: one query
    per type, rather than one per row. `prefetch_related` can't: it doesn't match
    CK-ID primary keys to the stored numbers."""
    for field in generic_foreign_keys(type(rows[0])) if rows else []:
        if field.name not in names:
            continue
        content_type_id = field.model._meta.get_field(field.ct_field).attname
        numbers: dict[int, set] = {}
        for row in rows:
            if getattr(row, content_type_id) is not None and getattr(row, field.fk_field) is not None:
                numbers.setdefault(getattr(row, content_type_id), set()).add(getattr(row, field.fk_field))
        for pk, wanted in numbers.items():
            model = ContentType.objects.get_for_id(pk).model_class()
            if model is None:
                continue
            found = {record.pk: record for record in model._base_manager.filter(pk__in=wanted)}
            for row in rows:
                if getattr(row, content_type_id) == pk:
                    number = getattr(row, field.fk_field)
                    field.set_cached_value(row, found.get(model._meta.pk.to_python(number)))


def parse_ck_id(ck_id: str) -> tuple[str, int]:
    if not isinstance(ck_id, str) or not ck_id_regex.fullmatch(ck_id):
        raise ValueError(f"Invalid CrudKit ID: {ck_id!r}")
    return ck_id[0:3], int(ck_id[3:])


ck_id_regex = re.compile("^[A-Z]{3}[0-9]+$")


class CrudKitIDField(models.BigAutoField):
    # def get_internal_type(self):
    #     return "CKIDField"

    def from_db_value(self, value, expression, connection):
        if value is None:
            return value
        # Handle case where model doesn't have TYPE_ID defined (e.g., in migrations)
        if not hasattr(self.model, "TYPE_ID") or self.model.TYPE_ID is None:
            return value
        return get_ck_id(self.model.TYPE_ID, value)

    def to_python(self, value):
        if isinstance(value, str) and ck_id_regex.match(value):  # TODO: Consider regex
            return value

        if value is None:
            return value

        return get_ck_id(self.model.TYPE_ID, super().to_python(value))

    def get_prep_value(self, value):
        if hasattr(value, "pk"):
            # Model instance, e.g. from a FK default callable returning an
            # object; its pk is either a CK-ID string or a raw int.
            value = value.pk
        if type(value) is int:
            return value
        if value == "":
            return None
        if type(value) is str and value is not None:
            if value.isdigit():
                pk = int(value)
            else:
                type_id, pk = parse_ck_id(value)
                self._validate_type_id(type_id)
        else:
            pk = value
        return super().get_prep_value(pk)

    def get_db_prep_value(self, value, connection, prepared=False):
        if hasattr(value, "pk"):
            value = value.pk
        if type(value) is int:
            return super().get_prep_value(value)
        if value == "":
            return super().get_db_prep_value(None, connection, prepared)
        if value is not None:
            if isinstance(value, str) and value.isdigit():
                pk = int(value)
            else:
                type_id, pk = parse_ck_id(value)
                self._validate_type_id(type_id)
            return super().get_db_prep_value(pk, connection, prepared)
        return super().get_db_prep_value(value, connection, prepared)

    def _validate_type_id(self, type_id):
        expected = getattr(self.model, "TYPE_ID", None)
        if expected is None or type_id == expected:
            return
        if type_id not in get_accepted_type_ids(self.model):
            raise ValueError(f"Expected a {expected} ID, got {type_id}")


class CrudKitPositiveIntegerField(models.PositiveIntegerField):
    def from_db_value(self, value, expression, connection):
        if value is None:
            return value
        # Handle case where model doesn't have TYPE_ID defined (e.g., in migrations)
        if not hasattr(self.model, "TYPE_ID") or self.model.TYPE_ID is None:
            return value

        # Return raw integer value - formatting happens in serializer
        return value

    def to_python(self, value):
        if isinstance(value, str) and ck_id_regex.match(value):  # TODO: Consider regex
            return value

        if value is None:
            return value

        return get_ck_id(self.model.TYPE_ID, super().to_python(value))

    def get_prep_value(self, value):
        if hasattr(value, "pk"):
            # Model instance, e.g. from a FK default callable returning an
            # object; its pk is either a CK-ID string or a raw int.
            value = value.pk
        if type(value) is int:
            return value
        if value == "":
            return None
        elif value is not None and ck_id_regex.match(value):
            type_id, pk = parse_ck_id(value)
        else:
            pk = value
        return super().get_prep_value(pk)

    def get_db_prep_value(self, value, connection, prepared=False):
        if hasattr(value, "pk"):
            value = value.pk
        if type(value) is int:
            return super().get_prep_value(value)
        if value == "":
            return super().get_db_prep_value(None, connection, prepared)
        elif value is not None and ck_id_regex.match(value):
            type_id, pk = parse_ck_id(value)
            return super().get_db_prep_value(pk, connection, prepared)
        else:
            return super().get_db_prep_value(value, connection, prepared)


class WYSIWYGEditorField(models.TextField):
    pass  # Just for the frontend to know that this field should be rendered with a WYSIWYG editor


class EmailWYSIWYGEditorField(WYSIWYGEditorField):
    pass  # Specialized WYSIWYG editor for email composition with max-height


class BaseCrudKitManager(models.Manager):
    def update_or_create_external(self, system_name, system_id, defaults=None, create_defaults=None, **kwargs):
        """
        Look up an object with the system_name and system_id updating one with defaults.
        if it doesn't exist, lookup by kwargs otherwise create a new one.
        Return a tuple (object, created), where created is a boolean
        specifying whether an object was created.
        """
        created = False
        system = get_system_user()
        try:
            ext = ExternalObject.objects.get(
                system_name=system_name,
                system_id=system_id,
                related_content_type=ContentType.objects.get_for_model(self.model),
            )
            # Update defaults
            if defaults:
                obj = ext.related_object
                before = copy.copy(obj)
                self.model.objects.filter(pk=obj.pk).update(**defaults)
                # .update() doesnt trigger signals, so we will do it manually
                obj.refresh_from_db()
                post_save.send(type(obj), instance=obj, created=True)
                ChangeLog.objects.create_from_objects(
                    before, obj, user=system, label=f"Updated from {system_name}", skip_unchanged=True
                )
        except ExternalObject.DoesNotExist:
            # A new record is created by the system unless the caller says otherwise.
            create_values = {"created_by": system, "updated_by": system, **(create_defaults or defaults or {})}
            if kwargs:
                before = self.filter(**kwargs).first()
                obj, created = self.update_or_create(defaults=defaults, create_defaults=create_values, **kwargs)
            else:
                before = None
                obj = self.create(**create_values)
                created = True
            ChangeLog.objects.create_from_objects(
                None if created else before, obj, user=system, label=f"Imported from {system_name}", skip_unchanged=True
            )

            create_kwargs = {"created_by": system, "updated_by": system}
            ext = ExternalObject.objects.create(
                system_name=system_name,
                system_id=system_id,
                related_object=obj,
                **create_kwargs,
            )
        return ext.related_object, created

    def get_external(self, system_name, system_id, **kwargs):
        try:
            return self.get(
                pk=ExternalObject.objects.get(
                    system_name=system_name,
                    system_id=system_id,
                    related_content_type=ContentType.objects.get_for_model(self.model),
                ).related_object.pk,
                **kwargs,
            )
        except ExternalObject.DoesNotExist as e:
            raise self.model.DoesNotExist from e


class BaseCrudKitModel(models.Model):
    id = CrudKitIDField(editable=False, primary_key=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        editable=False,
        related_name="%(class)s_created_by_set",
    )
    created_at = models.DateTimeField(auto_now_add=True, editable=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        editable=False,
        related_name="%(class)s_updated_by_set",
    )
    updated_at = models.DateTimeField(auto_now=True, editable=False)

    deleted = models.BooleanField(default=False, editable=False)
    merged_into = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        editable=False,
        related_name="%(class)s_merged_set",
    )

    feeditem_set = GenericRelation(
        "crudkit.FeedItem",
        content_type_field="parent_content_type",
        object_id_field="parent_object_id",
        related_query_name="%(class)s_set",
    )
    externalobject_set = GenericRelation(
        "crudkit.ExternalObject",
        content_type_field="related_content_type",
        object_id_field="related_object_id",
        related_query_name="%(class)s_set",
    )

    TYPE_ID = None  # TODO: should we have models without?

    objects = BaseCrudKitManager()

    def __str__(self):
        return self.id or "[Unsaved instance]"

    def get_user_id(self):
        # DEPRECATED, use `crm_id`
        return self.pk

    @property
    def _actions(self):
        return {
            name: getattr(self, name)
            for name, func in self.__class__.__dict__.items()
            if getattr(func, "_crm_action", False)
        }

    def soft_delete(self, merged_into=None):
        if merged_into:
            self.merged_into = merged_into
        self.deleted = True
        self.save(
            update_fields=["deleted", "updated_by", "updated_at"]
            if not merged_into
            else ["deleted", "merged_into", "updated_by", "updated_at"]
        )

    @property
    def crm_id(self):
        return self.get_user_id()

    def __init__(self, *args, **kwargs):
        if self.TYPE_ID is None:
            raise Exception("Please define TYPE_ID on the BaseCrudKitModel")
        super().__init__(*args, **kwargs)

    @classmethod
    def get_ai_fields(cls) -> list:
        return [f for f in cls._meta.get_fields() if getattr(f, "ai_field", False)]

    def get_ai_context(self) -> str:
        return self.default_ai_context()

    def default_ai_context(self, exclude=()) -> str:
        """The record's fields as `verbose name: value` lines, less `exclude` and
        the fields never given to an AI (`CrudKitSettings.mcp_exclude_fields`)."""
        parts = []
        skip = {"deleted", "merged_into", "id", "created_by", "updated_by", *exclude, *ai_excluded_fields(type(self))}
        for field in self._meta.get_fields():
            if not field.concrete or field.name in skip:
                continue
            if getattr(field, "ai_field", False):
                continue
            if isinstance(field, (models.ImageField, models.FileField)):
                continue
            value = getattr(self, field.name, None)
            if value is None:
                continue
            # The id lets the assistant follow the link (get_object).
            if hasattr(value, "TYPE_ID"):
                value = f"{value} ({value.pk})"
            parts.append(f"{field.verbose_name}: {value}")
        return "\n".join(parts)

    def get_fields(self):
        return [
            {"field": field, "value": getattr(self, field.name) if self.pk else None}
            for field in self._meta.fields
            if field.name
            not in [
                "deleted",
                "merged_into",
            ]
        ]

    def get_object_images(self):
        return []

    @classmethod
    def from_query_params(cls, params, kwargs=None):
        """A new record with the `allowed_prefills` in `params` filled in, less the
        fields its creator (`created_by`) may not set and the records they may not view."""
        instance = cls(**(kwargs if kwargs else {}))
        user = instance.created_by if instance.created_by_id else None
        read_only = read_only_fields(user, cls)
        for field in instance._meta.fields:
            if (
                field.name in params
                and field.name in cls.CrudKitSettings.allowed_prefills
                and field.name not in read_only
            ):
                if field.__class__ is models.ForeignKey:
                    related = field.related_model.objects.all()
                    if user is not None and getattr(field.related_model, "TYPE_ID", None):
                        related = get_authorized_queryset(user, related, "view")
                    if (record := related.filter(pk=params[field.name]).first()) is not None:
                        setattr(instance, field.name, record)
                else:
                    setattr(instance, field.name, params[field.name])
        return instance

    def get_merge_relations(self):
        """The reverse foreign keys and one-to-ones that point at this object, bar merge
        bookkeeping and multi-table-inheritance parent links."""
        return [
            relation
            for relation in self._meta.get_fields(include_hidden=True)
            if (relation.one_to_many or relation.one_to_one)
            and relation.auto_created
            and not relation.concrete
            and not relation.parent_link
            and relation.field.name != "merged_into"
        ]

    def delete_and_merge_with(self, other_object):
        """
        Moves every row pointing at this object, by foreign key or generic foreign key, to
        `other_object` and soft-deletes this one. It does not move field content: the merge
        view lets the user pick that. The change log stays, as the history of this object.

        Override it for side effects (e.g. a rollup on `other_object`) or to deal with a
        relation that can't simply be repointed before calling super(). Rows that are left
        pointing here (a one-to-one, many-to-many rows) fail the merge with a ValidationError.
        """
        now = timezone.now()

        def repoint(model, lookup, changes):
            if issubclass(model, BaseCrudKitModel):
                changes["updated_at"] = now
            model._base_manager.filter(**lookup).update(**changes)

        for relation in self.get_merge_relations():
            # Many-to-many through rows may collide with the kept object's own; the guard reports them.
            if relation.one_to_many and not relation.related_model._meta.auto_created:
                name = relation.field.name
                repoint(relation.related_model, {name: self}, {name: other_object})
        content_type = ContentType.objects.get_for_model(self.__class__)
        for model, field in get_generic_foreign_keys():
            if model is not ChangeLog:
                repoint(
                    model,
                    {field.ct_field: content_type, field.fk_field: self.pk},
                    {field.fk_field: other_object.pk},
                )

        # Update objects merged into the current object to point to the new object, to empty any relations
        self.__class__.objects.filter(merged_into=self).update(merged_into=other_object)

        left_behind = [
            f"{relation.related_model._meta.label}.{relation.field.name}"
            for relation in self.get_merge_relations()
            if relation.related_model._base_manager.filter(**{relation.field.name: self}).exists()
        ]
        if left_behind:
            raise ValidationError(f"Cannot merge {self}: still referenced by {', '.join(left_behind)}")
        before = copy.copy(self)
        self.soft_delete(merged_into=other_object)
        ChangeLog.objects.create_from_objects(
            before, self, action=ChangeLog.Action.MERGE, label=f"Merged into {other_object}"
        )

    class CrudKitSettings:
        allowed_prefills = []
        search_fields = []
        # Offer "Create new…" in related-object pickers targeting this model.
        inline_create = True
        ai_trigger_children = []
        # Playbook prompt for the per-object AI assistant. Empty → generic
        # fallback prompt is used. Subclasses override to teach the assistant
        # how to think about this model (e.g. MEDDIC checks for Opportunity).
        assistant_prompt = ""
        # Extra pydantic-ai tool callables to register on the assistant for
        # this model. Lets the CRM (or any consumer) plug in model-specific
        # capabilities without touching the framework app.
        assistant_tools = []
        # Leave this model out of the MCP server's generated tools.
        mcp_exclude = False
        # Fields never given to MCP clients, the in-app assistant or agents,
        # whatever the person may see (superusers too), e.g. ["cpr_number"].
        # See crudkit.field_access.for_ai.
        mcp_exclude_fields = []
        # Fields MCP clients and agents may only propose changes to; a person
        # confirms them. See crudkit.authorization.requires_approval.
        approval_fields = []
        # Let any signed-in user view and change the rows they created, without
        # the Django model permission.
        owner_access = False
        # Fields a spreadsheet import may match existing rows on, besides the
        # type's own IDs and its unique fields (e.g. ["email"]).
        import_match_fields = []
        # Values worth celebrating in the UI with a confetti burst when a write
        # moves a record into one of them, e.g. {"status": ["won", "closed"]}.
        # Values are as stored: choice values, or related record IDs.
        celebrate = {}
        # A FeedEntry makes this model a kind of entry people add to records'
        # feeds (a call, a meeting, an email). See FeedEntry.
        feed_entry = None
        # Fields only some people may change (Restrict.edit) or even see
        # (Restrict.view), each guarded by a Django permission, e.g.
        # {"special_terms": Restrict.edit}. See crudkit.field_access.
        restricted_fields = {}
        # The record's activity (notes, feed entries and work logs) only some people may
        # add to (Restrict.edit) or even read (Restrict.view), guarded by
        # `<app>.change_<model>_feed` and `<app>.view_<model>_feed`. See
        # crudkit.field_access.
        restricted_feed = None
        # Fields whose visibility, requiredness or allowed values follow other
        # fields: {field: DependentField(...)}. See crudkit.dependencies.
        dependent_fields = {}

        # Row rules: the rows `user` may `action` ("view", "add", "change",
        # "delete"), as DRF's and the admin's `get_queryset`. Default: all of them.
        get_authorized_queryset = staticmethod(all_rows)

        @staticmethod
        def has_action_permission(user, instance, action_name):
            return True

    class Meta:
        abstract = True
        ordering = ["id"]


class PrettyJSONEncoder(DjangoJSONEncoder):
    def __init__(self, *args, indent, sort_keys, **kwargs):
        super().__init__(*args, indent=2, sort_keys=True, **kwargs)

    def default(self, obj):
        if isinstance(obj, PhoneNumber):
            return obj.as_e164
        return super().default(obj)


class Layout(BaseCrudKitModel):
    TYPE_ID = "LAY"

    model = ModelField()
    fields = models.JSONField(
        null=True,
        blank=True,
        help_text=("Format: [field1, field2, ...] OR left/right: [ [field1, field2, ...], [field3, field4, ...] ]"),
        encoder=PrettyJSONEncoder,
    )
    inlines = models.JSONField(
        null=True,
        blank=True,
        help_text=("Format: [ [Model, [field1, field2, field...] ]"),
        encoder=PrettyJSONEncoder,
    )

    def __str__(self):
        return f"{self.get_user_id()}: {self.model}"

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        allowed_prefills = ["model", "fields"]

    # Names that the frontend's `generateFieldPairs` always filters out when
    # rendering the default detail view without a saved Layout. Keeping the
    # default initial value in sync with that means a brand-new layout starts
    # out matching what users already see on the detail page.
    DEFAULT_HIDDEN_FIELDS = ("deleted", "merged_into")

    @classmethod
    def from_query_params(cls, params, kwargs=None):
        instance = super().from_query_params(params, kwargs)
        if "model" in params:
            field_names = [
                f.name
                for f in get_model_types()[params["model"]]._meta.fields
                if f.name not in cls.DEFAULT_HIDDEN_FIELDS
            ]
            # Pair fields into rows of 2 — same shape as the frontend's default
            # detail layout (left column / right column) when no Layout exists.
            instance.fields = [field_names[i : i + 2] for i in range(0, len(field_names), 2)]
        return instance


class View(BaseCrudKitModel):
    TYPE_ID = "VIW"

    # Comparators understood by `filter()`.
    FILTER_COMPARATORS = tuple(COMPARATORS)

    class ViewLayoutChoices(models.TextChoices):
        LIST = "list"
        KANBAN = "kanban"
        GALLERY = "gallery"
        SWIMLANE = "swimlane"
        CONVERSATION = "conversation"
        QUADRANT = "quadrant"

    model = ModelField()
    layout = models.CharField(
        max_length=128,
        choices=ViewLayoutChoices.choices,
        default=ViewLayoutChoices.LIST,
    )
    name = models.CharField(max_length=128)
    icon = IconField(
        blank=True,
        null=True,
        help_text=_("Shown in the sidebar; without one the layout's icon is shown"),
    )
    default = models.BooleanField(blank=True, default=False)
    public = models.BooleanField(blank=True, default=True)
    show_in_menu = models.BooleanField(blank=True, default=True)
    show_badge_in_menu = models.BooleanField(
        blank=True,
        default=False,
        help_text=_("This will make every page in the CRM load slower, please use with caution"),
    )
    fields = models.JSONField(help_text=("Format: [field1, field2, field...]"), encoder=PrettyJSONEncoder)
    filters = models.JSONField(
        null=True,
        blank=True,
        help_text=("Format: [[field, comparator, value], [field, comparator, value], ...]"),
        encoder=PrettyJSONEncoder,
    )
    badge_filters = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Extra filters applied on top of filters when counting the menu badge, e.g. only unread. "
            "Format: same as filters"
        ),
        encoder=PrettyJSONEncoder,
    )

    order_by = models.CharField(
        max_length=128,
        blank=True,
        null=True,
        help_text="Format: field or -field - you can optionally add multiple with a comma between and not space",
    )
    group_by = models.CharField(max_length=128, blank=True, null=True)
    pivot_by = models.CharField(max_length=128, blank=True, null=True)

    class AggregationTypes(models.TextChoices):
        SUM = "sum"
        COUNT = "len"

    aggregate_by = models.CharField(max_length=128, blank=True, null=True)
    aggregate_type = models.CharField(max_length=3, choices=AggregationTypes.choices, blank=True, null=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.get_user_id()}: {self.model}"

    def clean(self):
        """
        Validate that the model exists and all referenced fields exist on the model.
        """
        model_types = get_model_types()

        # Validate model exists
        if self.model not in model_types:
            raise ValidationError({"model": _(f"Model '{self.model}' does not exist.")})

        model_class = model_types[self.model]
        model_field_names = [field.name for field in model_class._meta.fields]

        # Validate fields exist
        if self.fields:
            for field_name in self.fields:
                if field_name not in model_field_names:
                    raise ValidationError(
                        {"fields": _(f"Field '{field_name}' does not exist on model '{self.model}'.")}
                    )

        self._validate_filters("filters", self.filters, model_class)
        self._validate_filters("badge_filters", self.badge_filters, model_class)

        # Validate order_by fields exist
        if self.order_by:
            for field_name in self.order_by.split(","):
                # Strip the minus sign for descending order
                clean_field_name = field_name.strip("-").strip()
                if clean_field_name not in model_field_names:
                    raise ValidationError(
                        {"order_by": _(f"Field '{clean_field_name}' does not exist on model '{self.model}'.")}
                    )

        # Validate group_by field exists
        if self.group_by and self.group_by not in model_field_names:
            raise ValidationError({"group_by": _(f"Field '{self.group_by}' does not exist on model '{self.model}'.")})

        # Validate pivot_by field exists
        if self.pivot_by and self.pivot_by not in model_field_names:
            raise ValidationError({"pivot_by": _(f"Field '{self.pivot_by}' does not exist on model '{self.model}'.")})

        # Validate aggregate_by field exists
        if self.aggregate_by and self.aggregate_by not in model_field_names:
            raise ValidationError(
                {"aggregate_by": _(f"Field '{self.aggregate_by}' does not exist on model '{self.model}'.")}
            )

        # Validate aggregate_type is set if aggregate_by is set
        if self.aggregate_by and not self.aggregate_type:
            raise ValidationError({"aggregate_type": _("Aggregate type must be set when aggregate_by is specified.")})

        # Validate aggregate_type is not set if aggregate_by is not set
        if self.aggregate_type and not self.aggregate_by:
            raise ValidationError(
                {"aggregate_type": _("Aggregate type should not be set when aggregate_by is not specified.")}
            )

        # Validate quadrant view has at least 2 fields for X and Y axes
        if self.layout == self.ViewLayoutChoices.QUADRANT:
            if not self.fields or len(self.fields) < 2:
                raise ValidationError(
                    {"fields": _("Quadrant views require at least 2 fields (first=X-axis, second=Y-axis).")}
                )

    def _validate_filters(self, key, filters, model_class):
        """Each filter must be well formed, and ask only about what the person saving it may see."""
        editor = self.updated_by if self.updated_by_id else None
        model_field_names = [field.name for field in model_class._meta.fields]
        for field_spec in filters or []:
            if not isinstance(field_spec, list) or len(field_spec) != 3 or not isinstance(field_spec[0], str):
                raise ValidationError({key: _("Filter format is invalid. Should be [field, comparator, value]")})

            field_name, comparator, _value = field_spec
            if "__" not in field_name and field_name not in model_field_names:
                raise ValidationError({key: _(f"Field '{field_name}' does not exist on model '{self.model}'.")})
            if comparator not in self.FILTER_COMPARATORS:
                raise ValidationError({key: _(f"Unknown comparator '{comparator}'.")})
            try:
                require_filter(editor, model_class, field_name, comparator)
            except LookupRefused as exc:
                raise ValidationError({key: str(exc)}) from exc

    def filter(self, qs, request=None):
        """`qs` narrowed by the view's filters, as the request's user may see it.
        Raises LookupRefused (a ValueError) for a filter on something neither they
        nor the view's author may see (see `crudkit.lookups`)."""
        return self._apply_filters(qs, self.filters, request)

    def badge_filter(self, qs, request=None):
        """The view's filters plus `badge_filters`: what the menu badge counts."""
        return self._apply_filters(self.filter(qs, request), self.badge_filters, request)

    def _apply_filters(self, qs, filters, request=None):
        if not filters:
            return qs
        user = request.user if request is not None else None
        # Only the author can change the filters, so they vouch for them; whoever
        # edited the view last may just have renamed it.
        author = self.created_by if user is not None and self.created_by_id else None
        for field, comparator, value in filters:
            qs = apply_filter(qs, field, comparator, resolve_value(request, value), user=user, author=author)
        return qs

    def get_model(self):
        return get_model_types()[self.model]

    def get_count(self, request=None):
        return self.badge_filter(self.get_model().objects.all(), request=request).count()

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        allowed_prefills = ["model", "fields"]

        @staticmethod
        def get_authorized_queryset(user, queryset, action):
            if action == "view":
                # Shared or own views, on types the person may view.
                shared = queryset.filter(models.Q(public=True) | models.Q(created_by=user))
                return shared.filter(model__in=viewable_type_ids(user))
            return queryset.filter(created_by=user)

    @classmethod
    def from_query_params(cls, params, kwargs=None):
        instance = super().from_query_params(params, kwargs)
        if "model" in params and not instance.fields:
            instance.fields = [f.name for f in get_model_types()[params["model"]]._meta.fields]
        return instance


class Workspace(BaseCrudKitModel):
    TYPE_ID = "WSP"

    name = models.CharField(max_length=128)
    icon = IconField(
        blank=True,
        null=True,
        help_text=_("Shown in the rail; without one the rail shows the workspace's initials"),
    )
    public = models.BooleanField(blank=True, default=True)
    views = models.JSONField(
        blank=True,
        default=list,
        encoder=PrettyJSONEncoder,
        help_text='Format: ["VIW1", "VIW2", ...] — tab order follows the list order',
    )

    class Meta:
        ordering = ["name"]

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        search_fields = ["name"]

        @staticmethod
        def get_authorized_queryset(user, queryset, action):
            if action != "view":
                return queryset.filter(created_by=user)
            shared = queryset.filter(models.Q(public=True) | models.Q(created_by=user))
            # Leave out others' workspaces that only hold views the person may
            # not see; their own stay, so they can fix them.
            views = View.CrudKitSettings.get_authorized_queryset(user, View.objects.all(), "view")
            visible = set(views.values_list("pk", flat=True))
            unseen = [
                workspace.pk
                for workspace in shared.exclude(created_by=user)
                if workspace.views and not visible.intersection(workspace.views)
            ]
            return shared.exclude(pk__in=unseen)

    def __str__(self):
        return self.name

    def clean(self):
        if not isinstance(self.views, list):
            raise ValidationError({"views": _('Format: ["VIW1", "VIW2", ...]')})
        for ck_id in self.views:
            if not isinstance(ck_id, str) or not ck_id_regex.match(ck_id) or ck_id[:3] != View.TYPE_ID:
                raise ValidationError({"views": _(f"'{ck_id}' is not a View id.")})
            if not View.objects.filter(pk=ck_id).exists():
                raise ValidationError({"views": _(f"View '{ck_id}' does not exist.")})


@dataclass(frozen=True)
class FeedEntry:
    """Makes a model a kind of entry people add to other records' feeds, such as a
    call, a meeting or an email. Set it as `CrudKitSettings.feed_entry`.

    - `fields`: the composer's form (the editable ones) and what the feed shows, in order.
    - `icon`: an icon name the web app knows (`frontend/components/ui/iconMap.js`).
    - `verb`: how the feed tells it, e.g. "logged a call". Default "added a <verbose name>".
    - `action`: a `@crm_action` the composer runs on the new record right after creating it.
    - `on`: the TYPE_IDs whose feeds offer it. Default: every type.
    - `compose`: False for entries that only arrive from elsewhere, e.g. an integration.
      The feed shows them; the composer doesn't offer them.
    - `reply`: the feed offers Reply, which opens the composer with `reply_to` set to the entry.
    - `attachments`: the TYPE_ID of a model that holds an entry's files: a foreign key to
      this model and a FileField, plus `filename` and `content_type` when it has them.
    """

    fields: Sequence[str]
    icon: str = "activity"
    verb: str = ""
    action: str = ""
    on: Sequence[str] = ()
    compose: bool = True
    reply: bool = False
    attachments: str = ""


def get_feed_entry(model) -> FeedEntry | None:
    return getattr(getattr(model, "CrudKitSettings", None), "feed_entry", None)


def attachment_fields(model, entry: FeedEntry) -> tuple[str, str] | None:
    """(the foreign key to `model`, the file field) of the model `entry.attachments`
    names, or None when it lacks either."""
    attachment_model = get_model_types().get(entry.attachments)
    if attachment_model is None:
        return None
    fields = attachment_model._meta.fields
    link = next((f.name for f in fields if f.many_to_one and issubclass(model, f.related_model)), None)
    file = next((f.name for f in fields if isinstance(f, models.FileField)), None)
    return (link, file) if link and file else None


class FeedItem(BaseCrudKitModel):
    TYPE_ID = "FEI"

    parent_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        editable=False,
        related_query_name="parent_content_type",
    )
    parent_object_id = CrudKitPositiveIntegerField(editable=False)
    parent_object = GenericForeignKey("parent_content_type", "parent_object_id")

    related_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        editable=False,
        related_name="related_content_type",
        null=True,
    )
    related_object_id = CrudKitPositiveIntegerField(editable=False, null=True)
    related_object = GenericForeignKey("related_content_type", "related_object_id")

    body = WYSIWYGEditorField(null=True, blank=True)

    pinned = models.BooleanField(default=False, blank=True)

    def get_content(self):
        """The entry's text and HTML: those of its related record when that has a
        `get_content()`, else the body."""
        if hasattr(self.related_object, "get_content"):
            return self.related_object.get_content()
        return {"text": self.body, "html": self.body}

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        allowed_prefills = ["parent_content_type", "parent_object"]

        @staticmethod
        def get_authorized_queryset(user, queryset, action):
            # Visible to those who may view the record whose feed it is (and its
            # activity, when that is restricted).
            return about_viewable_records(user, queryset, "parent_content_type", "parent_object_id", action)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["parent_content_type", "parent_object_id"]),
            models.Index(fields=["related_content_type", "related_object_id"]),
        ]


def about_related_records(user, queryset, action):
    """Row rule of entries about a `related_object` (change log entries, external
    IDs): visible to those who may view that record."""
    return about_viewable_records(user, queryset, "related_content_type", "related_object_id")


class ExternalObject(BaseCrudKitModel):
    TYPE_ID = "EXT"

    system_name = models.CharField(max_length=128)
    system_id = models.CharField(max_length=128)
    related_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, editable=False, null=True)
    related_object_id = CrudKitPositiveIntegerField(editable=False, null=True)
    related_object = GenericForeignKey("related_content_type", "related_object_id")

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        search_fields = ["system_id"]
        get_authorized_queryset = staticmethod(about_related_records)

    class Meta:
        unique_together = ["system_name", "system_id", "related_content_type"]


CHANGELOG_SKIP_FIELDS = ("id", "created_at", "updated_at", "created_by", "updated_by")


def field_value(obj, field):
    """The JSON-safe value of `field` on `obj` as ChangeLog stores it: the raw
    attname value (FKs as ids), files as their URL, many-to-many fields as the
    sorted list of related ids."""
    if field.many_to_many:
        return m2m_value(obj, field)
    value = obj.__dict__.get(field.get_attname())
    if isinstance(field, models.FileField):
        if isinstance(value, FieldFile):
            return value.url if value else None
        return value or None
    return json.loads(json.dumps(value, cls=PrettyJSONEncoder))


def m2m_value(obj, field) -> list:
    """The ids `obj` is linked to through many-to-many `field`, sorted, as ChangeLog stores them."""
    ids = getattr(obj, field.name).values_list("pk", flat=True)
    return sorted(json.loads(json.dumps(list(ids), cls=PrettyJSONEncoder)), key=str)


def celebrates(instance, field_changes) -> bool:
    """Whether `field_changes` moved `instance` into a value its
    CrudKitSettings.celebrate asks to celebrate."""
    rules = getattr(instance.CrudKitSettings, "celebrate", {})
    return any(
        field in field_changes and str(field_changes[field][1]) in {str(v) for v in values}
        for field, values in rules.items()
    )


def same_value(field, a, b) -> bool:
    """Whether two logged values of `field` are equal once parsed, so 12.5 and
    "12.50", or 3 and "BOK3", count as the same."""
    if a == b:
        return True
    if field.many_to_many:
        return sorted(map(str, a or [])) == sorted(map(str, b or []))
    if isinstance(field, models.FileField):
        return False
    try:
        return field.to_python(a) == field.to_python(b)
    except (ValidationError, ValueError, TypeError):
        return False


def logged_fields(obj):
    # primary_key also skips the parent link of multi-table inheritance children.
    return [field for field in obj._meta.fields if not field.primary_key and field.name not in CHANGELOG_SKIP_FIELDS]


class ChangeLogManager(models.Manager):
    def create_from_objects(self, old, new, user=None, action=None, label="", skip_unchanged=False):
        """Log the change from `old` to `new` (either may be None for a create or
        delete) under the active `crudkit.audit` context. With `skip_unchanged`,
        an update that changed no field logs nothing and returns None."""
        if type(new) is ChangeLog:
            raise Exception("Cannot change a ChangeLog object")
        field_changes = {}
        if new is not None:
            for field in logged_fields(new):
                change = [field_value(old, field) if old is not None else None, field_value(new, field)]
                if not same_value(field, *change):
                    field_changes[field.name] = change
        else:
            # A delete keeps a snapshot of what was deleted.
            for field in logged_fields(old):
                value = field_value(old, field)
                if value is not None:
                    field_changes[field.name] = [value, None]

        if skip_unchanged and old is not None and new is not None and not field_changes:
            return None
        if action is None:
            if old is None:
                action = ChangeLog.Action.CREATE
            elif new is None:
                action = ChangeLog.Action.DELETE
            elif getattr(old, "deleted", False) and not getattr(new, "deleted", False):
                action = ChangeLog.Action.RESTORE
            else:
                action = ChangeLog.Action.UPDATE

        user = user or audit.current().user or (new.updated_by if new is not None else old.updated_by)
        return self._log(new if new is not None else old, field_changes, action, user, label)

    def create_for_m2m(self, instance, field, old: list, new: list):
        """Log a change to many-to-many `field` of `instance` (lists of related ids)."""
        context = audit.current()
        action = ChangeLog.Action.REVERT if context.revert_of else ChangeLog.Action.UPDATE
        user = context.user or instance.updated_by
        return self._log(instance, {field.name: [old, new]}, action, user, "")

    def _log(self, instance, field_changes, action, user, label):
        context = audit.current()
        type_id, pk = parse_ck_id(instance.pk)
        entry = self.model.objects.create(
            related_object_id=pk,
            related_content_type=ContentType.objects.get_for_model(instance),
            field_changes=field_changes,
            action=action,
            source=context.source,
            client=context.client[:255],
            change_set=context.change_set,
            revert_of=context.revert_of,
            label=label[:255],
            created_by=user,
            updated_by=user,
        )
        context.logged = True
        if not context.revert_of and celebrates(instance, field_changes):
            context.celebrations.append(entry.pk)
        return entry


class ChangeLog(BaseCrudKitModel):
    TYPE_ID = "CHG"

    class Action(models.TextChoices):
        CREATE = "create", _("Create")
        UPDATE = "update", _("Update")
        DELETE = "delete", _("Delete")
        RESTORE = "restore", _("Restore")
        ACTION = "action", _("Action")
        MERGE = "merge", _("Merge")
        REVERT = "revert", _("Revert")

    related_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, editable=False, null=True)
    related_object_id = CrudKitPositiveIntegerField(editable=False, null=True)
    related_object = GenericForeignKey("related_content_type", "related_object_id")

    field_changes = models.JSONField(
        null=True,
        blank=True,
        help_text=('Format: {"field": ["old_value", "new_value"], "field2": ["old_value", "new_value"], ...}'),
        encoder=PrettyJSONEncoder,
    )
    action = models.CharField(max_length=16, choices=Action.choices, blank=True, editable=False)
    source = models.CharField(max_length=16, blank=True, editable=False)
    client = models.CharField(max_length=255, blank=True, editable=False)
    change_set = models.UUIDField(null=True, blank=True, db_index=True, editable=False)
    label = models.CharField(max_length=255, blank=True, editable=False)
    revert_of = models.UUIDField(null=True, blank=True, db_index=True, editable=False)

    # Old and new values of every field, also those the person may not see.
    UNQUERYABLE_FIELDS = ("field_changes",)

    objects = ChangeLogManager()

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        get_authorized_queryset = staticmethod(about_related_records)

    class Meta:
        indexes = [
            models.Index(fields=["updated_at"]),
            models.Index(fields=["related_content_type", "related_object_id"]),
        ]


class ExchangeRateManager(BaseCrudKitManager):
    def get_rate_for_date(self, currency, date=None):
        """
        Get the exchange rate for a specific currency and date.
        """
        if currency == DEFAULT_CURRENCY:
            return 1

        if not date:
            date = timezone.now().date()

        try:
            rate_obj = (
                self.filter(currency=currency, from_date__lte=date)
                .filter(models.Q(to_date__gte=date) | models.Q(to_date__isnull=True))
                .get()
            )
            return rate_obj.rate
        except self.model.DoesNotExist:
            return None
        except self.model.MultipleObjectsReturned:
            # This shouldn't happen due to validation, but just in case
            rate_obj = (
                self.filter(currency=currency, from_date__lte=date)
                .filter(models.Q(to_date__gte=date) | models.Q(to_date__isnull=True))
                .order_by("-from_date")
                .first()
            )
            return rate_obj.rate if rate_obj else None


class WorkLog(BaseCrudKitModel):
    """
    Model for tracking time spent on any object in the system.
    Uses created_at as the start time, and end_at when tracking is stopped.
    """

    TYPE_ID = "WLG"

    # Generic relation to track time on any object
    related_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, editable=False)
    related_object_id = CrudKitPositiveIntegerField(editable=False)
    related_object = GenericForeignKey("related_content_type", "related_object_id")

    # When time tracking ended (null means active)
    end_at = models.DateTimeField(
        null=True, blank=True, help_text=_("When time tracking ended. Null means it's still active.")
    )

    # Optional notes about the time spent
    notes = models.TextField(null=True, blank=True, help_text=_("Notes about the time spent"))

    class Meta:
        verbose_name = _("Work Log")
        verbose_name_plural = _("Work Logs")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["created_by", "end_at"]),
            models.Index(fields=["related_content_type", "related_object_id"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["created_by"],
                condition=models.Q(end_at__isnull=True),
                name="crudkit_one_active_worklog_per_user",
            )
        ]

    def __str__(self):
        return f"Work log on {self.related_object} from {self.created_at}"

    def clean(self):
        if self.end_at is not None or not self.created_by_id:
            return
        running = (
            WorkLog.objects.filter(created_by_id=self.created_by_id, end_at__isnull=True).exclude(pk=self.pk).first()
        )
        if running:
            raise ValidationError(
                _("You are already tracking time on %(object)s. Stop that timer first."),
                params={"object": running.related_object},
            )

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        allowed_prefills = ["related_content_type", "related_object_id"]
        search_fields = []

        @staticmethod
        def get_authorized_queryset(user, queryset, action):
            # Part of the record's activity, as notes are.
            return about_viewable_records(user, queryset, "related_content_type", "related_object_id", action)


class ExchangeRate(BaseCrudKitModel):
    """
    Model for storing currency exchange rates.

    Each record represents an exchange rate from the default currency (base_currency)
    to a target currency for a specific time period.
    """

    TYPE_ID = "EXR"

    objects = ExchangeRateManager()

    # The target currency this rate applies to
    # Settings values must not appear in field kwargs: they would be baked
    # into migrations and drift per-project.
    currency = CurrencyField(help_text=_("The target currency, relative to the configured base currency."))

    # The time period this rate is valid for
    from_date = models.DateField(default=timezone.now)
    to_date = models.DateField(null=True, blank=True, help_text=_("Leave blank for rates that apply indefinitely"))

    # The exchange rate (1 base_currency = X target_currency)
    rate = models.DecimalField(
        max_digits=16,
        decimal_places=8,
        help_text=_("Exchange rate from the base currency to the target currency (1 base = X target)"),
    )

    class Meta:
        verbose_name = _("Exchange Rate")
        verbose_name_plural = _("Exchange Rates")
        ordering = ["-from_date", "currency"]
        # Index for faster lookups
        indexes = [
            models.Index(fields=["currency", "from_date", "to_date"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(to_date__isnull=True) | models.Q(to_date__gte=models.F("from_date")),
                name="crudkit_exchange_rate_dates_ordered",
            )
        ]

    def __str__(self):
        to_date_str = f" - {self.to_date}" if self.to_date else " - ongoing"
        return f"1 {DEFAULT_CURRENCY} = {self.rate} {self.currency} ({self.from_date}{to_date_str})"

    def clean(self):
        """
        Validate that there are no overlaps for a currency in terms of from_date and to_date.
        """
        # Check for start date after end date
        if self.to_date and self.from_date > self.to_date:
            raise ValidationError({"to_date": _("End date must be after start date")})

        # Check for overlapping date ranges for the same currency
        overlapping_query = models.Q(from_date__lte=self.to_date) if self.to_date else models.Q()
        overlapping_query &= models.Q(to_date__isnull=True) | models.Q(to_date__gte=self.from_date)

        overlapping_filter = ExchangeRate.objects.filter(currency=self.currency).filter(overlapping_query)

        # If this is an existing instance being updated, exclude self from check
        if self.pk:
            overlapping_filter = overlapping_filter.exclude(pk=self.pk)

        if overlapping_filter.exists():
            raise ValidationError(
                _("This exchange rate overlaps with an existing rate for the same currency: %(existing)s"),
                params={"existing": str(overlapping_filter.first())},
            )

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        allowed_prefills = ["currency", "from_date", "to_date", "rate"]
        search_fields = ["currency"]


class Snippet(BaseCrudKitModel):
    TYPE_ID = "SNP"

    name = models.CharField(max_length=128)
    body = WYSIWYGEditorField(help_text="The snippet content to insert")
    model_types = models.JSONField(
        default=list,
        blank=True,
        help_text='List of model TYPE_IDs this snippet is available for, e.g. ["CAS", "OPP"]. Empty means available everywhere.',
    )

    def __str__(self):
        return self.name

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        search_fields = ["name"]


class AIContext(BaseCrudKitModel):
    """A document every LLM feature reads: global, or scoped to some model types."""

    TYPE_ID = "AIC"

    name = models.CharField(max_length=128)
    body = models.TextField(blank=True, help_text="Markdown. Shown to the assistant and AI fields as written.")
    model_types = models.JSONField(
        default=list,
        blank=True,
        help_text='List of model TYPE_IDs this context applies to, e.g. ["CAS", "OPP"]. Empty means everywhere.',
    )
    active = models.BooleanField(default=True)
    order = models.IntegerField(default=0, help_text="Lower comes first.")

    class Meta:
        ordering = ["order", "name"]
        verbose_name = "AI context"
        verbose_name_plural = "AI context"

    def __str__(self):
        return self.name

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        search_fields = ["name", "body"]
        # The sidebar may propose edits ("remember that…"); MCP clients and
        # agents can only propose them, since every LLM feature reads the text.
        ai_exposed = True
        approval_fields = ["name", "body", "model_types", "active", "order"]

    def clean(self):
        if not isinstance(self.model_types, list) or not all(isinstance(t, str) for t in self.model_types):
            raise ValidationError({"model_types": 'Format: ["CUS", "OPP"]'})
        unknown = sorted(set(self.model_types) - set(get_model_types()))
        if unknown:
            raise ValidationError({"model_types": f"Unknown record types: {unknown}"})


class Job(BaseCrudKitModel):
    """A long-running action's progress, shown to the person who started it.
    Written through crudkit.jobs; nobody edits one by hand."""

    TYPE_ID = "JOB"

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    label = models.CharField(max_length=255, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING, editable=False)
    done = models.PositiveIntegerField(default=0, editable=False)
    total = models.PositiveIntegerField(null=True, blank=True, editable=False, help_text="Empty while unknown.")
    message = models.CharField(max_length=255, blank=True, default="", editable=False)
    error = models.TextField(blank=True, default="", editable=False)
    target_content_type = models.ForeignKey(
        ContentType, on_delete=models.CASCADE, null=True, blank=True, related_name="+", editable=False
    )
    target_object_id = CrudKitPositiveIntegerField(null=True, blank=True, editable=False)
    target = GenericForeignKey("target_content_type", "target_object_id")
    # Handed off to a background task, which finishes it, rather than the action.
    detached = models.BooleanField(default=False, editable=False)
    started_at = models.DateTimeField(default=timezone.now, editable=False)
    finished_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["created_by", "status"])]

    def __str__(self):
        return self.label

    def as_event(self) -> dict:
        target = self.target
        return {
            "id": self.pk,
            "label": self.label,
            "status": self.status,
            "done": self.done,
            "total": self.total,
            "message": self.message,
            "error": self.error,
            # The same `target` the REST API lists, plus its label for the tray.
            "target": target.pk if target else None,
            "target_label": str(target) if target else "",
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        owner_access = True
        inline_create = False
        mcp_exclude = True

        @staticmethod
        def get_authorized_queryset(user, queryset, action):
            return queryset.filter(created_by=user)

