"""Entries about other records: change log entries, notes (feed items), external
ids and work logs, read through their own lists.

Phrases this area adds:

- `Given "Acme" and "Globex" each have a change, a note, an external id and a work log`
- `Given a change was logged about no record`
- `Given "Acme" was removed from the database` (deleted for good, not to the recycle bin)
- `When Alice opens the change log entry about "Globex"`
- `Then the list is about "Acme" and "Globex"` / `Then the list is about nothing`
- `Then the list includes the change about no record` / `... leaves out the change about no record`
- `Then no entry in the list mentions the email` / `Then the entry does not mention the email`
"""

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from pytest_bdd import given, then, when

from crudkit.models import ChangeLog, ExternalObject, FeedItem, WorkLog, parse_ck_id
from crudkit.utils import get_model_types, get_system_user
from tests.bdd.world import phrase

# The record each kind of entry is about.
ABOUT = {
    ChangeLog: ("related_content_type_id", "related_object_id"),
    FeedItem: ("parent_content_type_id", "parent_object_id"),
    ExternalObject: ("related_content_type_id", "related_object_id"),
    WorkLog: ("related_content_type_id", "related_object_id"),
}


def _about(world, label) -> dict:
    record = world.record(label)
    return {"related_content_type": ContentType.objects.get_for_model(record), "related_object_id": world.number(label)}


@given(phrase("{labels:Labels} each have a change, a note, an external id and a work log"))
def entries_about(world, labels):
    by = get_system_user()
    audit = {"created_by": by, "updated_by": by}
    for label in labels:
        about = _about(world, label)
        ChangeLog.objects.create(**about, label=f"Changed {label}", **audit)
        FeedItem.objects.create(parent_object=world.record(label), body=f"About {label}", **audit)
        ExternalObject.objects.create(system_name="billing", system_id=label, **about, **audit)
        WorkLog.objects.create(**about, end_at=timezone.now(), **audit)


@given("a change was logged about no record")
def a_change_about_nothing(world):
    by = get_system_user()
    world.orphan_change = ChangeLog.objects.create(label="About nothing", created_by=by, updated_by=by)


@given(phrase('"{label:Q}" was removed from the database'))
def removed_for_good(world, label):
    record = world.record(label)
    type(record)._base_manager.filter(pk=record.pk).delete()


@when(phrase('{name:Actor} opens the change log entry about "{label:Q}"'))
def opens_entry_about(world, name, label):
    entry = ChangeLog.objects.filter(**_about(world, label)).latest("pk")
    world.remember(name, world.api(name).get(f"/api/v1/CHG/{parse_ck_id(entry.pk)[1]}/"))


def _listed_entries(world) -> list:
    """The entries in the latest list, with its count checked against them."""
    response = world.response
    assert response.status_code == 200, (response.status_code, response.content)
    rows = response.data["results"]
    assert response.data["count"] == len(rows), response.data["count"]
    model = get_model_types()[response.wsgi_request.path.split("/")[3]]
    return list(model._base_manager.filter(pk__in=[row["id"] for row in rows]))


def _label_of(world, entry):
    ct_field, id_field = ABOUT[type(entry)]
    content_type_id, object_id = getattr(entry, ct_field), getattr(entry, id_field)
    for label, record in world.records.items():
        if ContentType.objects.get_for_model(record).pk == content_type_id and world.number(label) == object_id:
            return label
    return None


@then(phrase("the list is about {labels:Labels}"))
def the_list_is_about(world, labels):
    about = sorted(_label_of(world, entry) or "no record" for entry in _listed_entries(world))
    assert about == sorted(labels), about


@then("the list is about nothing")
def the_list_is_about_nothing(world):
    entries = _listed_entries(world)
    assert entries == [], entries


@then("the list includes the change about no record")
def includes_orphan(world):
    assert world.orphan_change in _listed_entries(world)


@then("the list leaves out the change about no record")
def leaves_out_orphan(world):
    assert world.orphan_change not in _listed_entries(world)


@then(phrase("no entry in the list mentions the {field:Words}"))
def no_entry_mentions(world, field):
    rows = world.response.data["results"]
    assert rows, "The list is empty"
    assert all(field.replace(" ", "_") not in (row["field_changes"] or {}) for row in rows), rows


@then(phrase("the entry does not mention the {field:Words}"))
def entry_does_not_mention(world, field):
    assert world.response.status_code == 200, world.response.content
    assert field.replace(" ", "_") not in (world.response.data["field_changes"] or {}), world.response.data
