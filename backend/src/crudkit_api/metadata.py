"""Builders for the model metadata payload returned by `GenericViewSet.metadata`.

Extracted so the assistant agent can hand the same structure to the LLM as a
tool result, plus instance-level enrichments (current values, FK choices).
"""

from collections import OrderedDict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.apps import apps
from django.conf import settings
from django.db.models import Model

from crudkit.authorization import get_authorized_queryset, has_model_permission
from crudkit.dependencies import get_dependent_fields
from crudkit.field_access import EDIT, field_access, may_add_to_feed, may_read_feed
from crudkit.fields import ModelField
from crudkit.models import ExternalObject, FeedItem, Layout, attachment_fields, get_feed_entry
from crudkit.utils import get_model_types
from crudkit_api import imports
from crudkit_api.records import SKIPPED_FIELDS, fk_display_field

# Fields that are housekeeping/audit — never useful patch targets and not
# worth showing the LLM.
NON_PATCHABLE_FIELDS = frozenset({"id", "created_at", "updated_at", "created_by", "updated_by", "deleted"})

# Soft cap for FK row enumeration in `build_instance_metadata`. Wider FK
# targets (e.g. Person, Company) are summarised rather than dumped.
FK_CHOICES_LIMIT = 50


def _model_field_choices() -> tuple[tuple[str, str], ...]:
    return tuple(sorted((m.TYPE_ID, m._meta.verbose_name.title()) for m in get_model_types().values()))


def _field_metadata(field, model_field_choices) -> dict[str, Any]:
    return {
        "name": field.name,
        "verbose_name": field.verbose_name.title(),
        "type": str(field.__class__.__name__),
        "choices": (
            tuple(field.choices) if field.choices else model_field_choices if isinstance(field, ModelField) else None
        ),
        "null": field.null,
        "blank": field.blank,
        "required": not field.blank,
        "editable": field.editable,
        "unique": field.unique,
        "max_length": field.max_length,
        "default": field.get_default(),
        "help_text": field.help_text,
        "auto_created": field.auto_created,
        "related_model": field.related_model.__name__ if field.related_model else None,
        "related_model_type": (
            field.related_model.TYPE_ID if field.related_model and hasattr(field.related_model, "TYPE_ID") else None
        ),
    }


def _relation_metadata(relation) -> dict[str, Any]:
    return {
        "name": relation.name,
        "verbose_name": relation.related_model._meta.verbose_name,
        "type": str(relation.__class__.__name__),
        "related_model": relation.related_model.__name__,
        "related_model_type": (relation.related_model.TYPE_ID if hasattr(relation.related_model, "TYPE_ID") else None),
        "field_name": relation.field.name,
    }


_CORE_GENERIC_RELATIONS = (
    {
        "name": "feeditem",
        "verbose_name": "Feed Item",
        "type": "",
        "related_model_cls": FeedItem,
        "field_name": "parent_object",
    },
    {
        "name": "externalobject",
        "verbose_name": "External Object",
        "type": "",
        "related_model_cls": ExternalObject,
        "field_name": "related_object",
    },
)


def _generic_relations() -> list[dict[str, Any]]:
    """Core generic relations plus project-supplied ones from
    CRUDKIT_EXTRA_GENERIC_RELATIONS, a list of dicts like
    ``{"model": "crm.Task", "field_name": "related_object", "name": "task"}``."""
    relations = list(_CORE_GENERIC_RELATIONS)
    for extra in getattr(settings, "CRUDKIT_EXTRA_GENERIC_RELATIONS", []):
        model_cls = apps.get_model(extra["model"])
        relations.append(
            {
                "name": extra["name"],
                "verbose_name": extra.get("verbose_name", model_cls._meta.verbose_name.title()),
                "type": extra.get("type", ""),
                "related_model_cls": model_cls,
                "field_name": extra["field_name"],
            }
        )
    return relations


def _feed_entry(model) -> dict[str, Any] | None:
    entry = get_feed_entry(model)
    if entry is None:
        return None
    name = str(model._meta.verbose_name)
    attachments = attachment_fields(model, entry)
    return {
        "icon": entry.icon,
        "verb": entry.verb or f"added {'an' if name[:1].lower() in 'aeiou' else 'a'} {name}",
        "fields": list(entry.fields),
        "action": entry.action or None,
        "compose": entry.compose,
        "reply": entry.reply,
        "attachments": (
            {"type": entry.attachments, "link": attachments[0], "file": attachments[1]} if attachments else None
        ),
    }


def _feed_entries(model, user) -> list[str]:
    """The TYPE_IDs of the kinds of entry `user` may add to the feed of a `model` record."""
    if not may_add_to_feed(user, model):
        return []
    return [
        type_id
        for type_id, kind in get_model_types().items()
        if (entry := get_feed_entry(kind)) is not None
        and entry.compose
        and (not entry.on or model.TYPE_ID in entry.on)
        and has_model_permission(user, kind, "add")
    ]


def build_model_metadata(model, user=None) -> dict[str, Any]:
    """Return the model-level metadata payload served at /api/v1/<type>/metadata/."""
    mfc = _model_field_choices()
    access = field_access(user, model)
    fields = OrderedDict(
        (field.name, _field_metadata(field, mfc)) for field in model._meta.fields if access.get(field.name, EDIT)
    )
    for name, level in access.items():
        if level != EDIT and name in fields:
            # Read-only for this person's roles.
            fields[name]["editable"] = False
            fields[name]["role_restricted"] = True
    rules = get_dependent_fields(model)
    for name, meta in fields.items():
        meta["depends_on"] = rules[name].as_metadata() if name in rules else None
    relations = [_relation_metadata(rel) for rel in model._meta.related_objects if not rel.hidden]
    for gen in _generic_relations():
        rm = gen["related_model_cls"]
        relations.append(
            {
                "name": gen["name"],
                "verbose_name": gen["verbose_name"],
                "type": gen["type"],
                "related_model": rm.__name__,
                "related_model_type": rm.TYPE_ID,
                "field_name": gen["field_name"],
            }
        )
    return {
        "verbose_name": model._meta.verbose_name,
        "verbose_name_plural": model._meta.verbose_name_plural,
        "type": model.TYPE_ID,
        "allowed_prefills": list(
            getattr(model.CrudKitSettings, "allowed_prefills", []),
        ),
        "search_fields": [
            name for name in getattr(model.CrudKitSettings, "search_fields", []) if access.get(name, EDIT)
        ],
        "can_create": has_model_permission(user, model, "add"),
        "can_change": has_model_permission(user, model, "change"),
        "can_delete": has_model_permission(user, model, "delete"),
        "inline_create": getattr(model.CrudKitSettings, "inline_create", True),
        "default_inlines": list(getattr(model.CrudKitSettings, "default_inlines", [])),
        "import_match_fields": imports.match_fields(model, user),
        "feed_entry": _feed_entry(model),
        "feed_entries": _feed_entries(model, user),
        "can_view_feed": has_model_permission(user, FeedItem, "view") and may_read_feed(user, model),
        "can_add_notes": has_model_permission(user, FeedItem, "add") and may_add_to_feed(user, model),
        "fields": fields,
        "relations": relations,
        "actions": [
            {
                "verbose_name": func.verbose_name,
                "action": action,
                "requires_approval": getattr(func, "requires_approval", False),
            }
            for action, func in model()._actions.items()
        ],
    }


def layout_metadata(model, user=None) -> dict[str, Any]:
    """The saved layout that records of `model` are shown with. A layout is part
    of how a record type is presented, so anyone who may view the type gets it
    here, without needing permission to view layouts. Fields the person may not
    see are left out of it, as they are of the description. Whether they may
    edit (or create) the layout is still their permission on layouts."""
    layout = Layout.objects.filter(model=model.TYPE_ID, deleted=False).order_by("pk").first()
    if layout is None:
        return {"layout": None, "can_edit_layout": has_model_permission(user, Layout, "add")}
    access = field_access(user, model)

    def seen(entry):
        # A layout lists field names, or rows of them.
        if isinstance(entry, list):
            return [name for name in entry if access.get(name, EDIT)] or None
        return entry if access.get(entry, EDIT) else None

    fields = layout.fields
    if isinstance(fields, list):
        fields = [kept for kept in map(seen, fields) if kept is not None]
    return {
        "layout": {"id": layout.pk, "fields": fields, "inlines": layout.inlines},
        "can_edit_layout": has_model_permission(user, Layout, "change"),
    }


def _fk_choices(field, user=None) -> dict[str, Any]:
    """List the rows the LLM can refer to for a ForeignKey. Returns
    `{"options": [...], "truncated": bool}` or `{"options": None, "reason": str}`
    when the table is too wide to enumerate."""
    related_model = field.related_model
    display = fk_display_field(related_model)
    qs = related_model._default_manager.all()
    if user is not None:
        qs = get_authorized_queryset(user, qs, "view")
    if "deleted" in {f.name for f in related_model._meta.fields}:
        qs = qs.filter(deleted=False)
    total = qs.count()
    if total > FK_CHOICES_LIMIT:
        return {
            "options": None,
            "reason": (
                f"{related_model.__name__} has {total} rows — too many to list. "
                "Ask the user which one, or pass a primary key."
            ),
        }
    rows = []
    for obj in qs[:FK_CHOICES_LIMIT]:
        rows.append(
            {
                "id": getattr(obj, "pk", None),
                "display": getattr(obj, display) if display else str(obj),
            }
        )
    return {"options": rows, "truncated": False}


_JSON_PRIMITIVES = (str, int, float, bool)


def _coerce_current_value(value: Any) -> Any:
    """Project a raw field value into a JSON-safe shape for the LLM.
    pydantic-ai dumps tool returns through pydantic_core which doesn't know
    about Django-specific types like django_countries.Country, so anything
    exotic gets stringified."""
    if value is None or isinstance(value, _JSON_PRIMITIVES):
        return value
    if isinstance(value, Model):
        display = fk_display_field(type(value))
        return {
            "id": value.pk,
            "display": getattr(value, display) if display else str(value),
        }
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (list, tuple, set)):
        return [_coerce_current_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _coerce_current_value(v) for k, v in value.items()}
    return str(value)


def reverse_relations(model, user=None) -> list:
    """The relations through which CrudKit records point at a row of `model`
    (reverse foreign keys and many-to-manys), limited to types `user` may view."""
    return [
        relation
        for relation in model._meta.related_objects
        if (relation.one_to_many or relation.many_to_many)
        and not relation.hidden
        and relation.field.name not in SKIPPED_FIELDS
        and hasattr(relation.related_model, "TYPE_ID")
        and (user is None or has_model_permission(user, relation.related_model, "view"))
    ]


def related_queryset(instance: Model, relation, user=None):
    """The live records pointing at `instance` through `relation` that `user` may view."""
    queryset = getattr(instance, relation.get_accessor_name()).all()
    if user is not None:
        queryset = get_authorized_queryset(user, queryset, "view")
    if "deleted" in {f.name for f in relation.related_model._meta.fields}:
        queryset = queryset.filter(deleted=False)
    return queryset


def build_instance_metadata(instance: Model, user=None) -> dict[str, Any]:
    """Return a slim, LLM-friendly projection of the writable fields on an
    instance: name, type, current value, valid choices, FK options, plus
    the available @crm_action names and the records pointing at it. Skips
    audit/housekeeping fields."""
    base = build_model_metadata(instance.__class__, user)
    fields_out: dict[str, Any] = {}
    for name, meta in base["fields"].items():
        if name in NON_PATCHABLE_FIELDS or meta.get("auto_created"):
            continue
        if not meta.get("editable", True):
            continue
        field = instance._meta.get_field(name)
        current = _coerce_current_value(getattr(instance, name, None))
        entry: dict[str, Any] = {
            "type": meta["type"],
            "current": current,
        }
        if meta.get("help_text"):
            entry["help_text"] = str(meta["help_text"])
        if meta.get("required"):
            entry["required"] = True
        if meta.get("depends_on"):
            entry["depends_on"] = {k: v for k, v in meta["depends_on"].items() if v}
        choices = meta.get("choices")
        if choices:
            entry["choices"] = [c[0] for c in choices]
        if field.related_model is not None and field.many_to_one:
            entry["fk_choices"] = _fk_choices(field, user=user)
        fields_out[name] = entry
    return {
        "type": base["type"],
        "fields": fields_out,
        "actions": [a["action"] for a in base["actions"]],
        "related": [
            {
                "relation": relation.get_accessor_name(),
                "type": relation.related_model.TYPE_ID,
                "field": relation.field.name,
                "count": related_queryset(instance, relation, user).count(),
            }
            for relation in (reverse_relations(instance.__class__, user) if instance.pk else [])
        ],
    }
