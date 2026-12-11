"""Generated record types: as many with row rules as a large project has, and
some that are about other records, as change log entries and notes are."""

from string import ascii_uppercase

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models

from crudkit.authorization import about_viewable_records, get_authorized_queryset
from crudkit.models import BaseCrudKitModel, CrudKitPositiveIntegerField
from crudkit.widgets import Widget


def own_rows(user, queryset, action):
    return queryset if user.has_perm("performance.see_everything") else queryset.filter(created_by=user)


def about_records(user, queryset, action):
    return about_viewable_records(user, queryset, "content_type", "object_id")


def _make(name, type_id, rule, **attrs):
    settings = type(
        "CrudKitSettings",
        (BaseCrudKitModel.CrudKitSettings,),
        {"get_authorized_queryset": staticmethod(rule), "search_fields": ["name"]},
    )
    attrs = {"name": models.CharField(max_length=64), "__str__": lambda self: self.name, **attrs}
    return type(
        name,
        (BaseCrudKitModel,),
        {"__module__": __name__, "TYPE_ID": type_id, "CrudKitSettings": settings, **attrs},
    )


def _ruled(number, parent):
    meta = {"permissions": [("see_everything", "Can see everything")]} if number == 0 else {}
    return _make(
        f"Ruled{number}",
        f"R{ascii_uppercase[number // 26]}{ascii_uppercase[number % 26]}",
        own_rows,
        Meta=type("Meta", (BaseCrudKitModel.Meta,), meta),
        # A record of another type with row rules on each row.
        **({"parent": models.ForeignKey(parent, on_delete=models.CASCADE, related_name="+")} if parent else {}),
    )


def _about(number):
    return _make(
        f"About{number}",
        f"AB{ascii_uppercase[number]}",
        about_records,
        content_type=models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name="+"),
        object_id=CrudKitPositiveIntegerField(),
        target=GenericForeignKey("content_type", "object_id"),
        Meta=type("Meta", (BaseCrudKitModel.Meta,), {"indexes": [models.Index(fields=["content_type", "object_id"])]}),
    )


RULED: list = []
for _number in range(31):
    RULED.append(_ruled(_number, RULED[0] if RULED else None))
# Six with CrudKit's own four. Not more: if their cost multiplies again, the checks
# have to finish to say so.
ABOUT: list = [_about(number) for number in range(2)]


class CountWidget(Widget):
    def __init__(self, user, model):
        super().__init__()
        self.user, self.model = user, model

    def data(self):
        return {"value": get_authorized_queryset(self.user, self.model.objects.all(), "view").count()}


def widgets(user):
    return [CountWidget(user, model) for model in (RULED[0], ABOUT[0])]
