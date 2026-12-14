"""Restricted fields: fields only some people may change, or even see.

Built on Django's own permissions, so roles are ordinary Groups. A model
declares its restricted fields:

    from crudkit.field_access import Restrict

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        restricted_fields = {"special_terms": Restrict.edit, "margin": Restrict.view}

- `Restrict.edit`: everyone who may see the record sees the field; changing it
  needs `<app>.change_<model>_<field>`.
- `Restrict.view`: seeing it also needs `<app>.view_<model>_<field>` (or the
  change permission), and it is hidden from everyone else.

The permissions are created on `migrate` (see `create_field_permissions`) and
handed out to groups or people like any other. Checks go through
`user.has_perm`, so superusers always have every field, and inactive users and
custom auth backends behave as everywhere else in Django. Code running without
a person (no user) is never limited.

Every reader and writer of records (the REST API, the metadata endpoint, MCP,
the assistant, imports, bulk edits and undo) asks this module, so a field is
hidden or read-only the same way everywhere.

A record's activity (its notes, feed entries and work logs) can be restricted the same
way, as one more field: `restricted_feed = Restrict.view` (or `Restrict.edit`)
guards it with `<app>.view_<model>_feed` and `<app>.change_<model>_feed`.
Entries about a record follow it through
`authorization.about_viewable_records(..., feed_action=...)`.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum

from django.core.exceptions import PermissionDenied


class Restrict(StrEnum):
    """What a restricted field takes a permission for."""

    edit = "edit"  # Others see it read-only.
    view = "view"  # Others don't see it.


# What a person may do with a field, as `field_access` reports it.
VIEW = "view"
EDIT = "edit"
# The Django permission actions.
CHANGE = "change"
# The name a record's activity (notes, feed entries and work logs) is guarded under, as a field.
FEED = "feed"


def declared(model) -> dict[str, str]:
    """`{field: Restrict}`: the model's `CrudKitSettings.restricted_fields`."""
    return dict(getattr(getattr(model, "CrudKitSettings", None), "restricted_fields", None) or {})


def feed_restriction(model) -> str | None:
    """The model's `CrudKitSettings.restricted_feed`: a Restrict, or None."""
    return getattr(getattr(model, "CrudKitSettings", None), "restricted_feed", None)


def codename(model, field: str, action: str) -> str:
    return f"{action}_{model._meta.model_name}_{field}"


def permission_name(model, field: str, action: str) -> str:
    """The full permission, as `user.has_perm` takes it: `crm.change_opportunity_special_terms`."""
    return f"{model._meta.app_label}.{codename(model, field, action)}"


_for_ai: ContextVar[bool] = ContextVar("crudkit_for_ai", default=False)


@contextmanager
def for_ai():
    """Mark the code inside as working for an AI: an MCP client, the in-app
    assistant or an agent. There, the model's `CrudKitSettings.mcp_exclude_fields`
    are hidden from everyone, superusers and code without a person included, as
    `translation.override` sets a language. Also a decorator."""
    token = _for_ai.set(True)
    try:
        yield
    finally:
        _for_ai.reset(token)


def ai_excluded_fields(model) -> set[str]:
    """Fields of `model` never given to an AI: `CrudKitSettings.mcp_exclude_fields`."""
    return set(getattr(getattr(model, "CrudKitSettings", None), "mcp_exclude_fields", None) or ())


def field_access(user, model) -> dict[str, str | None]:
    """`{field: "view" | "edit" | None}` for the restricted fields of `model`;
    None means hidden. Fields left out are open. Inside `for_ai()`, the fields
    excluded from AI are hidden too."""
    access: dict[str, str | None] = {}
    if user is not None:
        for field, level in declared(model).items():
            access[field] = _access(user, model, field, level)
    if _for_ai.get():
        access.update(dict.fromkeys(ai_excluded_fields(model)))
    return access


def _access(user, model, name: str, level: str) -> str | None:
    if user.has_perm(permission_name(model, name, CHANGE)):
        return EDIT
    if level == Restrict.edit or user.has_perm(permission_name(model, name, VIEW)):
        return VIEW
    return None


def field_level(user, model, name: str, level: str) -> str | None:
    """What `user` may do with the restricted field `name` of `model`, declared
    as `level`: "edit", "view" or None (hidden)."""
    return _access(user, model, name, level)


def feed_access(user, model) -> str | None:
    """What `user` may do with the activity (notes, feed entries and work
    logs) of `model`'s records: "edit" (read and add), "view" (read) or None."""
    level = feed_restriction(model)
    if user is None or level is None:
        return EDIT
    return _access(user, model, FEED, level)


def may_read_feed(user, model) -> bool:
    return feed_access(user, model) is not None


def may_add_to_feed(user, model) -> bool:
    return feed_access(user, model) == EDIT


def require_feed_add(user, record) -> None:
    """Raise PermissionDenied unless `user` may add to `record`'s activity."""
    if not may_add_to_feed(user, record.__class__):
        raise PermissionDenied(f"You may not add to the activity of {record._meta.verbose_name_plural}")


def hidden_fields(user, model) -> set[str]:
    """Fields of `model` that `user` may not see."""
    return {name for name, level in field_access(user, model).items() if level is None}


def visible_changes(field_changes, hidden) -> dict:
    """A ChangeLog entry's `field_changes` less the fields in `hidden`."""
    return {name: change for name, change in (field_changes or {}).items() if name not in hidden}


def read_only_fields(user, model) -> set[str]:
    """Fields of `model` that `user` may not change: the hidden ones too."""
    return {name for name, level in field_access(user, model).items() if level != EDIT}


def require_editable_fields(user, model, names) -> None:
    """Raise PermissionDenied naming the fields of `names` that `user` may not change."""
    blocked = sorted(set(names) & read_only_fields(user, model))
    if blocked:
        raise PermissionDenied(f"You may not change {', '.join(blocked)}")


def permissions_for(model) -> list[tuple[str, str]]:
    """`(codename, name)` of the permissions the model's restricted fields and
    restricted activity need."""
    out = []
    for field, level in declared(model).items():
        try:
            label = str(model._meta.get_field(field).verbose_name)
        except Exception:
            label = field
        out.append((codename(model, field, CHANGE), f"Can change {label} of {model._meta.verbose_name}"))
        if level == Restrict.view:
            out.append((codename(model, field, VIEW), f"Can view {label} of {model._meta.verbose_name}"))
    if level := feed_restriction(model):
        out.append((codename(model, FEED, CHANGE), f"Can add to the activity of {model._meta.verbose_name}"))
        if level == Restrict.view:
            out.append((codename(model, FEED, VIEW), f"Can view the activity of {model._meta.verbose_name}"))
    return out


def create_field_permissions(**kwargs) -> None:
    """Create the Permission rows every model's restricted fields need, as
    Django creates model permissions after `migrate`."""
    from django.contrib.auth.models import Permission
    from django.contrib.contenttypes.models import ContentType

    from crudkit.utils import get_model_types

    for model in get_model_types().values():
        wanted = permissions_for(model)
        if not wanted:
            continue
        content_type = ContentType.objects.get_for_model(model, for_concrete_model=False)
        for code, name in wanted:
            Permission.objects.get_or_create(content_type=content_type, codename=code, defaults={"name": name[:255]})
