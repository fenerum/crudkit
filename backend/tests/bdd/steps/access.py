"""Who has access to a record: the Permissions tab next to History.

Phrases this area adds:

- `Given the group "Sales" can view and change customers` (Django model permissions for a group)
- `When Bob looks at who has access to "Acme"`
- `Then the people with access are:` a `| person | may | because |` table; `may` as `view, change and
  delete`, `because` as `a superuser`, `their own permission`, `the group "Sales"` or `creating it`
  (several joined with `and`)
- `Then Carol is not among the people with access`
- `Then Bob may only view "Acme" according to the people with access`
- `Then Carol may view and change "Carolco" because they created it, according to the people with access`
- `Then for the email the people with access read:` a `| person | access |` table, access `can change`,
  `can see` or `hidden`; `the activity` for the record's activity
- `Then the people with access leave out the email`
"""

from django.contrib.auth.models import Group
from pytest_bdd import given, parsers, then, when

from tests.bdd.world import phrase, split_list
from tests.support import grant_group

ACCESS = {"edit": "can change", "view": "can see", None: "hidden"}


@given(phrase('the group "{group:Q}" can {actions:Perms} {model:Model}'))
def group_can(group, actions, model):
    grant_group(Group.objects.get_or_create(name=group)[0], model, *actions)


@when(phrase('{name:Actor} looks at who has access to "{label:Q}"'))
def looks_at_access(world, name, label):
    world.remember(name, world.api(name).get(f"{world.url(label)}permissions/"))


def _people(world) -> dict:
    assert world.response.status_code == 200, (world.response.status_code, world.response.content)
    return {row["label"]: row for row in world.response.data["people"]}


def _may(row) -> list[str]:
    return [action for action in ("view", "change", "delete") if row[action]]


def _because(row) -> list[str]:
    reasons = ["a superuser"] if row["superuser"] else []
    reasons += [f'the group "{group}"' for group in row["groups"]]
    if row["direct"]:
        reasons.append("their own permission")
    if row["owner"]:
        reasons.append("creating it")
    return reasons


@then("the people with access are:")
def the_people_are(world, datatable):
    header, *rows = datatable
    expected = {row[0].strip(): (split_list(row[1]), [part.strip() for part in row[2].split(" and ")]) for row in rows}
    people = _people(world)
    actual = {name.capitalize(): (_may(row), _because(row)) for name, row in people.items()}
    assert actual == expected, actual


@then(phrase("{name:Actor} is not among the people with access"))
def not_among(world, name):
    assert name.lower() not in _people(world), list(_people(world))


@then(phrase('{name:Actor} may only view "{label:Q}" according to the people with access'))
def may_only_view(world, name, label):
    assert _may(_people(world)[name.lower()]) == ["view"]


@then(
    parsers.re(
        r'(?P<name>[A-Z][a-z]+) may view and change "(?P<label>[^"]+)" because '
        r"(?:she|he|they) created it, according to the people with access"
    )
)
def may_as_creator(world, name, label):
    row = _people(world)[name.lower()]
    assert _may(row) == ["view", "change"] and _because(row) == ["creating it"], row


def _field_name(words: str) -> str | None:
    return None if words == "activity" else words.replace(" ", "_")


@then(phrase("for the {field:Words} the people with access read:"))
def field_access_reads(world, field, datatable):
    header, *rows = datatable
    expected = {row[0].strip(): row[1].strip() for row in rows}
    name = _field_name(field)
    actual = {
        person.capitalize(): ACCESS[row["activity"] if name is None else row["fields"][name]]
        for person, row in _people(world).items()
    }
    assert actual == expected, actual


@then(phrase("the people with access leave out the {field:Words}"))
def leave_out_field(world, field):
    name = _field_name(field)
    assert name not in world.response.data["restricted_fields"], world.response.data
    assert all(name not in row["fields"] for row in _people(world).values())
