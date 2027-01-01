"""Field paths people send (`email`, `customer__name`, `created_at__year__gte`),
checked before they become ORM lookups.

A filter, a sort order and a search all answer questions about the values they
touch, so they may only touch what the person could read anyway. Everything that
turns somebody's text into a lookup goes through this module:

- A path is made of model fields and a fixed set of lookups (`LOOKUPS`,
  `TRANSFORMS`); anything else is refused.
- It may pass through CrudKit types the person may view. Of Django's own models it
  reaches who a user is (`USER_FIELDS`) and a content type, nothing else.
- No field of it may be hidden from the person (`crudkit.field_access`), from
  either end of a relation, nor be one nobody may ask about (passwords, and a
  model's `UNQUERYABLE_FIELDS`).
- Linked records that a row rule hides from the person never match.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.db.models import Q
from django.db.models.constants import LOOKUP_SEP
from django.db.models.fields.reverse_related import ForeignObjectRel

from crudkit.authorization import get_authorized_queryset, has_model_permission, narrows_rows
from crudkit.field_access import for_people, hidden_fields
from crudkit.utils import resolve_variable_value

COMPARATORS = {"=": "", "!=": "", ">": "gt", ">=": "gte", "<": "lt", "<=": "lte"}
RELATION_LOOKUPS = {"exact", "in", "isnull", "gt", "gte", "lt", "lte"}
LOOKUPS = RELATION_LOOKUPS | {
    "iexact",
    "contains",
    "icontains",
    "startswith",
    "istartswith",
    "endswith",
    "iendswith",
    "range",
}
# Parts of a date or time; a lookup may follow.
TRANSFORMS = {
    "date",
    "time",
    "year",
    "iso_year",
    "quarter",
    "month",
    "week",
    "week_day",
    "iso_week_day",
    "day",
    "hour",
    "minute",
    "second",
}
# What a path may ask about the user a record links to.
USER_FIELDS = {"id", "username", "first_name", "last_name", "email", "is_active"}


class LookupRefused(ValueError):
    """A path that is malformed, or that asks about something the person may not see."""


@dataclass(frozen=True)
class Step:
    model: type[models.Model]  # the model `field` was looked up on
    field: "models.Field | ForeignObjectRel"
    prefix: str  # the path up to and including `field`

    @property
    def related(self) -> Any:
        """The model `field` links to."""
        return self.field.related_model


@dataclass(frozen=True)
class Path:
    text: str
    steps: tuple[Step, ...]
    lookups: tuple[str, ...]  # what follows the last field

    @property
    def links(self) -> list[Step]:
        """The steps that read from, or count, the records they link to. Ending on
        a forward link only reads its ID, which its own record shows."""
        last = self.steps[-1]
        return [s for s in self.steps if s.field.is_relation and (s is not last or _to_many(s.field))]


def _to_many(field) -> bool:
    return bool(field.one_to_many or field.many_to_many or isinstance(field, ForeignObjectRel))


def _get_field(model, name):
    if name == "pk":
        return model._meta.pk
    try:
        return model._meta.get_field(name)
    except FieldDoesNotExist:
        return None


def _parse(model, text: str) -> Path:
    """Split `text` as the ORM would: fields as far as they go, then lookups."""
    steps, parts, current = [], text.split(LOOKUP_SEP), model
    while parts and current is not None:
        field = _get_field(current, parts[0])
        if field is None:
            break
        parts.pop(0)
        steps.append(Step(current, field, text.removesuffix(LOOKUP_SEP + LOOKUP_SEP.join(parts)) if parts else text))
        current = field.related_model if field.is_relation else None
    if not steps:
        raise LookupRefused(f"{model._meta.verbose_name} has no field '{parts[0]}'.")
    return Path(text, tuple(steps), tuple(parts))


def _check_form(path: Path) -> None:
    """Refuse lookups that aren't on the list, and relations that lead out of CrudKit."""
    last = path.steps[-1].field
    lookups = list(path.lookups)
    if lookups and lookups[0] in TRANSFORMS and isinstance(last, (models.DateField, models.TimeField)):
        if last.get_transform(lookups.pop(0)) is None:
            raise _unsupported(path)
    allowed = RELATION_LOOKUPS if last.is_relation else LOOKUPS
    if len(lookups) > 1 or not set(lookups) <= allowed or (last.is_relation and last.related_model is None):
        raise _unsupported(path)
    for step, following in zip(path.steps, path.steps[1:], strict=False):
        related = step.related
        if related is get_user_model():
            allowed_fields = USER_FIELDS | {related._meta.pk.name, related.USERNAME_FIELD}
            reachable = following is path.steps[-1] and following.field.name in allowed_fields
        elif related is ContentType:
            reachable = following is path.steps[-1] and not following.field.is_relation
        else:
            reachable = bool(getattr(related, "TYPE_ID", None))
        if not reachable:
            raise LookupRefused(f"You may not filter by {path.text}.")


def _unsupported(path: Path) -> LookupRefused:
    return LookupRefused(f"'{path.text}' does not exist or is not a supported lookup.")


def unqueryable_fields(model) -> set[str]:
    """Fields of `model` nobody may filter, sort or search by, whatever they may see."""
    return {f.name for f in model._meta.get_fields() if f.name.lower().endswith("password")} | set(
        getattr(model, "UNQUERYABLE_FIELDS", ())
    )


def _may_follow(user, step: Step) -> bool:
    """Whether `user` may reach the records `step` links to: they may view the type
    and, when the link is stored on that type, see the field that holds it."""
    related = step.related
    if not getattr(related, "TYPE_ID", None) or related is get_user_model():
        return True
    if isinstance(step.field, ForeignObjectRel) and step.field.field.name in hidden_fields(user, related):
        return False
    return user is None or has_model_permission(user, related, "view")


def _may_read(user, path: Path) -> bool:
    return all(step.field.name not in hidden_fields(user, step.model) for step in path.steps) and all(
        _may_follow(user, step) for step in path.links
    )


def _check_fields(path: Path) -> None:
    for step in path.steps:
        if step.field.name in unqueryable_fields(step.model):
            raise LookupRefused(f"You may not filter by {path.text}.")


def _narrows(user, model) -> bool:
    return user is not None and bool(getattr(model, "TYPE_ID", None)) and narrows_rows(user, model)


def _visible_links(people: Sequence, path: Path) -> Q:
    """The condition that every record `path` passes through is one that somebody
    of `people` may view; empty when no row rule applies to them."""
    condition = Q()
    for step in path.links:
        related = step.related
        if related is get_user_model() or not all(_narrows(user, related) for user in people):
            continue
        visible = Q()
        for user in people:
            rows = get_authorized_queryset(user, related._default_manager.all(), "view")
            visible |= Q(**{f"{step.prefix}__in": rows.order_by().values("pk")})
        condition &= visible
    return condition


def check_filter(model, field: str, comparator: str = "=") -> Path:
    """The path of a saved view's `[field, comparator, value]`. Raises LookupRefused
    unless it is made of fields and lookups anybody may use."""
    if comparator not in COMPARATORS:
        raise LookupRefused(f"Unknown comparator '{comparator}'.")
    suffix = COMPARATORS[comparator]
    path = _parse(model, f"{field}{LOOKUP_SEP}{suffix}" if suffix else field)
    _check_form(path)
    _check_fields(path)
    return path


def require_filter(user, model, field: str, comparator: str = "=") -> Path:
    """`check_filter`, and `user` may see all the path touches."""
    path = check_filter(model, field, comparator)
    if not _may_read(user, path):
        raise LookupRefused(f"You may not filter by {field}.")
    return path


def apply_filter(queryset, field: str, comparator: str, value, user=None, author=None):
    """Narrow `queryset` by one filter. Raises LookupRefused when `user`, the person
    looking, may not ask for it, unless the `author` of the filter may: whoever
    shares a view decides what it lists. Code without a person (no `user`) is only
    held to the form of the path."""
    model = queryset.model
    people = [user]
    path = check_filter(model, field, comparator)
    if not _may_read(user, path):
        # Nobody writes filters through an AI, so what is kept from AIs doesn't count here.
        if author is None or not _author_may_read(author, path):
            raise LookupRefused(f"You may not filter by {field}.")
        people = [author]
    elif author is not None and author != user and any(_narrows(user, s.related) for s in path.links):
        if _author_may_read(author, path):
            people = [user, author]
    visible = _visible_links(people, path)
    if not visible:
        condition = Q(**{path.text: value})
        return queryset.exclude(condition) if comparator == "!=" else queryset.filter(condition)

    # Matched in a subquery of its own, so that the record that matches is a
    # visible one, and "not" leaves the hidden ones out of account too.
    negate = comparator == "!="
    if path.lookups == ("isnull",) and _to_many(path.steps[-1].field):
        # No visible linked record is the same as none.
        negate ^= bool(value)
        condition = visible
    else:
        condition = visible & Q(**{path.text: value})
    matches = Q(pk__in=model._base_manager.filter(condition).values("pk"))
    return queryset.exclude(matches) if negate else queryset.filter(matches)


def _author_may_read(author, path: Path) -> bool:
    with for_people():
        return _may_read(author, path)


def resolve_value(request, value):
    """A filter's value with variables such as ${user} filled in."""
    return resolve_variable_value(request, value) if request is not None and isinstance(value, str) else value


def sortable(user, model, names: Sequence[str]) -> list[str]:
    """`names` (each with an optional leading "-") less those `user` may not sort
    by. What a row rule may hide can't be told per row, so paths through it go too."""
    return [name for name in names if _may_sort(user, model, name.removeprefix("-"))]


def _may_sort(user, model, name: str) -> bool:
    try:
        path = require_filter(user, model, name)
    except LookupRefused:
        return False
    return set(path.lookups) <= TRANSFORMS and not any(_narrows(user, s.related) for s in path.links)


def searchable(user, model, field: str) -> bool:
    """Whether `user` may see what `field`, one of the model's own `search_fields`,
    reads. The project chose the path, so its form is not checked."""
    path = _parse_declared(model, field)
    return path is None or _may_read(user, path)


def search_condition(user, model, field: str, query: str) -> Q:
    """`field`, which is `searchable`, contains `query` in a record `user` may view."""
    path = _parse_declared(model, field)
    return Q(**{f"{field}__icontains": query}) & (_visible_links([user], path) if path else Q())


def _parse_declared(model, field: str) -> Path | None:
    """The path, or None for something that isn't a field, such as a manager's annotation."""
    try:
        return _parse(model, field)
    except LookupRefused:
        return None
