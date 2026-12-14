from contextvars import ContextVar

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, Model, OuterRef, Q, QuerySet

from crudkit.field_access import may_add_to_feed, may_read_feed
from crudkit.utils import generic_foreign_keys, get_model_types


def get_permission_action(method: str, view_action: str | None = None) -> str:
    if view_action in {"create", "initial_data", "import_records"}:
        return "add"
    if view_action in {"update", "partial_update", "merge", "reorder", "call_action", "restore"}:
        return "change"
    if view_action == "destroy":
        return "delete"
    return "view"


OWNER_ACTIONS = {"view", "change"}


def _has_django_permission(user, model: type[Model], action: str) -> bool:
    return user.has_perm(f"{model._meta.app_label}.{action}_{model._meta.model_name}")


def _owner_access(model: type[Model], action: str) -> bool:
    return action in OWNER_ACTIONS and getattr(getattr(model, "CrudKitSettings", None), "owner_access", False)


def has_model_permission(user, model: type[Model], action: str) -> bool:
    if not getattr(user, "is_authenticated", False):
        return False
    return _has_django_permission(user, model, action) or _owner_access(model, action)


def all_rows(user, queryset: QuerySet, action: str) -> QuerySet:
    """The default `CrudKitSettings.get_authorized_queryset`: no row rules."""
    return queryset


def has_row_rules(model: type[Model]) -> bool:
    rules = getattr(getattr(model, "CrudKitSettings", None), "get_authorized_queryset", None)
    return rules is not None and rules is not all_rows


def narrows_rows(user, model: type[Model]) -> bool:
    """Whether `get_authorized_queryset` may leave out some of `model`'s rows for
    `user`: the model has row rules, or `user` only sees the rows they created."""
    if getattr(user, "is_superuser", False):
        return False
    return has_row_rules(model) or (_owner_access(model, "view") and not _has_django_permission(user, model, "view"))


def viewable_type_ids(user) -> list[str]:
    return [type_id for type_id, model in get_model_types().items() if has_model_permission(user, model, "view")]


# The entry models whose rules `about_viewable_records` is resolving: a change
# log entry about a note follows the note's rule, which follows its record's.
_resolving: ContextVar[frozenset] = ContextVar("crudkit_resolving_entries", default=frozenset())


def about_viewable_records(
    user, queryset: QuerySet, ct_field: str, id_field: str, feed_action: str | None = None
) -> QuerySet:
    """`queryset`, rows that are about another record (`ct_field`, `id_field`),
    narrowed to those about a record `user` may view: none for a type they may
    not view, all for a type without row rules, and for a type with row rules
    those whose record is in its authorized queryset. It is one filter, so
    pagination and counts stay right. Rows about no record, or about a record of
    a type with row rules that is gone, are left out (superusers see them, as
    `get_authorized_queryset` doesn't narrow for them).

    Entries can be about other entries (a change to a note on a task). Following
    every type that could lead to every other multiplies with each such type, so
    only what `queryset` really has rows about is followed: one query asks for
    those types, and the rules of an entry type get only the entries pointed at.

    Pass `feed_action` (the row rule's `action`) for rows that are part of a
    record's activity, as notes are: for a type with `restricted_feed`, they
    then also need the person to be allowed to read its activity ("view") or
    add to it (any other action)."""
    resolving = _resolving.get() | {queryset.model}
    allowed_feed = may_read_feed if feed_action == "view" else may_add_to_feed
    token = _resolving.set(resolving)
    entries = queryset.order_by()
    try:
        about = Exists(entries.filter(**{ct_field: OuterRef("pk")}))
        used = set(ContentType.objects.filter(about).values_list("pk", flat=True))
        plain, narrowed = [], Q(pk__in=[])
        for model, content_type in ContentType.objects.get_for_models(*get_model_types().values()).items():
            if content_type.pk not in used or model in resolving or not has_model_permission(user, model, "view"):
                continue
            if feed_action is not None and not allowed_feed(user, model):
                continue
            if not narrows_rows(user, model):
                plain.append(content_type.pk)
                continue
            records = model._default_manager.all()
            if generic_foreign_keys(model):
                records = records.filter(pk__in=entries.filter(**{ct_field: content_type}).values(id_field))
            viewable = get_authorized_queryset(user, records, "view").values("pk")
            narrowed |= Q(**{ct_field: content_type, f"{id_field}__in": viewable})
    finally:
        _resolving.reset(token)
    return queryset.filter(Q(**{f"{ct_field}__in": plain}) | narrowed)


def get_authorized_queryset(user, queryset: QuerySet, action: str = "view") -> QuerySet:
    model = queryset.model
    if not has_model_permission(user, model, action):
        return queryset.none()
    if getattr(user, "is_superuser", False):
        return queryset
    if _owner_access(model, action) and not _has_django_permission(user, model, action):
        queryset = queryset.filter(created_by=user)

    settings = getattr(model, "CrudKitSettings", None)
    authorize = getattr(settings, "get_authorized_queryset", None)
    return authorize(user, queryset, action) if authorize else queryset


def get_authorized_instance(user, type_id: str, pk: int, action: str = "view"):
    model = get_model_types().get(type_id)
    if model is None:
        return None
    queryset = get_authorized_queryset(user, model.objects.all(), action)
    if hasattr(model, "deleted"):
        queryset = queryset.filter(deleted=False)
    return queryset.filter(pk=pk).first()


def has_object_permission(user, instance: Model, action: str = "view") -> bool:
    # Filtered on both sides of the row rule: before, so that it only works out
    # this record's access; after, in case it ignores the queryset it is given.
    record = instance.__class__._default_manager.filter(pk=instance.pk)
    return get_authorized_queryset(user, record, action).filter(pk=instance.pk).exists()


def require_object_permission(user, instance: Model, action: str = "view") -> None:
    if not has_object_permission(user, instance, action):
        raise PermissionDenied


def has_action_permission(user, instance: Model, action_name: str) -> bool:
    if not has_object_permission(user, instance, "change"):
        return False
    settings = getattr(instance.__class__, "CrudKitSettings", None)
    authorize = getattr(settings, "has_action_permission", None)
    return authorize(user, instance, action_name) if authorize else True


def require_action_permission(user, instance: Model, action_name: str) -> None:
    if not has_action_permission(user, instance, action_name):
        raise PermissionDenied


def requires_approval(model: type[Model], action: str | None = None, fields=None) -> bool:
    """Whether MCP clients and agents may only propose running `action` or
    writing `fields` on `model`: the action is a `@crm_action(requires_approval=True)`
    or a field is in `CrudKitSettings.approval_fields`."""
    if action and getattr(getattr(model, action, None), "requires_approval", False):
        return True
    approval_fields = getattr(getattr(model, "CrudKitSettings", None), "approval_fields", [])
    return bool(fields and set(approval_fields) & set(fields))


RECORD_ACTIONS = ("view", "change", "delete")


def _may(user, instance: Model, action: str) -> bool:
    """`has_object_permission`, without its query where nothing narrows the rows."""
    model = instance.__class__
    if not has_model_permission(user, model, action):
        return False
    if getattr(user, "is_superuser", False):
        return True
    owner_only = _owner_access(model, action) and not _has_django_permission(user, model, action)
    if not owner_only and not has_row_rules(model):
        return True
    return has_object_permission(user, instance, action)


def people_with_access(instance) -> list[dict]:
    """Who may get `instance`, and what each may do with it, as the API decides:
    `[{"user", "view", "change", "delete", "superuser", "groups", "direct",
    "owner"}]`, active people only, each allowed at least to view it.

    Built on Django's own permissions: the people asked are the superusers,
    those holding one of the model's view, change or delete permissions
    directly or through a group, and, for a model with `owner_access`, whoever
    created the record. Each is then asked `has_object_permission`, so row
    rules and owner access apply as everywhere else. `groups` names the groups
    that give them one of those permissions, `direct` whether they hold one
    themselves and `owner` whether they have it as the record's creator.
    Permissions a custom authentication backend grants without Django's tables
    are not found.

    ModelBackend's per-person permission cache is filled for everyone in three
    queries, so `user.has_perm` (here, in row rules and in field checks) costs
    no query per person."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group, Permission

    User = get_user_model()
    model = instance.__class__
    opts = instance._meta
    content_type = ContentType.objects.get_for_model(model)
    names = {f"{action}_{opts.model_name}": action for action in RECORD_ACTIONS}
    model_perms = Permission.objects.filter(content_type=content_type, codename__in=names)

    wanted = Q(is_superuser=True) | Q(user_permissions__in=model_perms) | Q(groups__permissions__in=model_perms)
    creator_id = getattr(instance, "created_by_id", None)
    if _owner_access(model, "view") and creator_id is not None:
        wanted |= Q(pk=creator_id)
    people = list(User._default_manager.filter(wanted, is_active=True).distinct().order_by(User.USERNAME_FIELD))

    ids = [person.pk for person in people]
    own: dict = {pk: set() for pk in ids}
    from_groups: dict = {pk: set() for pk in ids}
    member_of: dict = {pk: set() for pk in ids}
    for user_id, app_label, codename in User.user_permissions.through.objects.filter(user_id__in=ids).values_list(
        "user_id", "permission__content_type__app_label", "permission__codename"
    ):
        own[user_id].add(f"{app_label}.{codename}")
    group_perms: dict = {}
    group_names: dict = {}
    for group_id, name, app_label, codename in (
        Group.objects.filter(user__in=ids)
        .distinct()
        .values_list("pk", "name", "permissions__content_type__app_label", "permissions__codename")
    ):
        group_names[group_id] = name
        if codename is not None:
            group_perms.setdefault(group_id, set()).add(f"{app_label}.{codename}")
    for user_id, group_id in User.groups.through.objects.filter(user_id__in=ids).values_list("user_id", "group_id"):
        member_of[user_id].add(group_id)
        from_groups[user_id] |= group_perms.get(group_id, set())

    model_perm_names = {f"{opts.app_label}.{codename}" for codename in names}
    out = []
    for person in people:
        if not person.is_superuser:
            # The caches ModelBackend fills on first use, filled for everyone at once.
            person._user_perm_cache = own[person.pk]
            person._group_perm_cache = from_groups[person.pk]
            person._perm_cache = own[person.pk] | from_groups[person.pk]
        allowed = {action: _may(person, instance, action) for action in RECORD_ACTIONS}
        if not allowed["view"]:
            continue
        granting = sorted(
            group_names[group_id]
            for group_id in member_of[person.pk]
            if group_perms.get(group_id, set()) & model_perm_names
        )
        out.append(
            {
                "user": person,
                **allowed,
                "superuser": person.is_superuser,
                "groups": granting,
                "direct": bool(own[person.pk] & model_perm_names),
                "owner": _owner_access(model, "view") and person.pk == creator_id,
            }
        )
    return out
