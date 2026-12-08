"""Interactive tools: access, capability calls, confirmations and prepared forms."""

import time
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from pytest_bdd import given, then, when
from rest_framework.test import APIClient

from crudkit.field_access import Restrict
from crudkit.models import ChangeLog
from tests.bdd.world import phrase
from tests.testapp.models import Customer, Topic

ROOT = "/api/v1/artifacts/"


@given("interactive customer tools are configured")
def tools(settings):
    settings.CRUDKIT_ARTIFACTS = ["tests.testapp.artifacts.customer_tool", "tests.testapp.artifacts.other_tool"]


@given("customers are visible only to their creators in tools")
def own_rows(monkeypatch):
    monkeypatch.setattr(
        Customer.CrudKitSettings,
        "get_authorized_queryset",
        staticmethod(lambda user, qs, action: qs.filter(created_by=user)),
    )


@given("customer email is restricted in tools")
def restricted(monkeypatch):
    monkeypatch.setattr(Customer.CrudKitSettings, "restricted_fields", {"email": Restrict.view}, raising=False)


@given(phrase('customers may not be called "{refused:Q}"'))
def refused_name(monkeypatch, refused):
    def clean(customer):
        if customer.name == refused:
            raise ValidationError({"name": f"Customers may not be called {refused}."})

    monkeypatch.setattr(Customer, "clean", clean)


@when(phrase("{name:Actor} lists interactive tools"))
def list_tools(world, name):
    world.remember(name, world.api(name).get(ROOT))


@when("a visitor lists interactive tools")
def visitor(world):
    world.response = APIClient().get(ROOT)


@then("no interactive tools are offered")
def no_tools(world):
    assert world.response.json() == []


@when(phrase("{name:Actor} opens the customer tool"))
def open_tool(world, name):
    world.remember(name, world.api(name).get(f"{ROOT}customer-tool/"))


@then("the interactive customer tool is shown")
def tool_shown(world):
    data = world.response.json()
    assert data["title"] == "Customer tool"
    assert "Calculate" in data["html"]
    assert data["operations"]["rename"]["write"]
    assert data["context"] == {"record": None}
    assert world.response["Cache-Control"] == "no-store"


@then("the customer tool is offered on customer records")
def offered_on(world):
    tools = {tool["slug"]: tool["record_types"] for tool in world.response.json()}
    assert tools == {"customer-tool": ["CUS"], "other-tool": []}


@when(phrase('{name:Actor} opens the customer tool for "{label:Q}"'))
def open_for(world, name, label):
    world.remember(name, world.api(name).get(f"{ROOT}customer-tool/", {"record": world.ck_id(label)}))


@then(phrase('the tool is told it was opened for "{label:Q}"'))
def told_record(world, label):
    assert world.response.json()["context"] == {"record": {"id": world.ck_id(label), "type": "CUS", "label": label}}


def call(world, name, operation, inputs=None, confirmation=None, tool="customer-tool"):
    body = {"inputs": inputs or {}}
    if confirmation:
        body["confirmation"] = confirmation
    world.remember(name, world.api(name).post(f"{ROOT}{tool}/operations/{operation}/", body, format="json"))


@when(phrase("{name:Actor} calls an unregistered tool operation"))
def unknown(world, name):
    call(world, name, "unknown")


@when(phrase("{name:Actor} asks the tool to list customers"))
def list_customers(world, name):
    call(world, name, "customers")


@then(phrase('the tool lists only "{label:Q}"'))
def lists_only(world, label):
    assert [row["id"] for row in world.response.json()["result"]["results"]] == [world.ck_id(label)]


@when(phrase('{name:Actor} asks the tool to show "{label:Q}"'))
def show(world, name, label):
    call(world, name, "get", {"id": world.ck_id(label)})


@then("the tool result contains no customer email")
def no_email(world):
    assert "email" not in world.response.json()["result"]


def prepare(world, name, operation, inputs):
    world.tool_operation = operation
    call(world, name, operation, inputs)
    world.tool_confirmation = world.response.json()


@when(phrase('{name:Actor} asks the tool to rename "{label:Q}" to "{new:Q}"'))
def rename(world, name, label, new):
    prepare(world, name, "rename", {"id": world.ck_id(label), "name": new})


@when(phrase('{name:Actor} asks the tool to rename "{label:Q}" to an empty name'))
def empty(world, name, label):
    rename(world, name, label, "")


@when(phrase("{name:Actor} passes an undeclared input to a tool operation"))
def extra(world, name):
    call(world, name, "customers", {"execute": "arbitrary code"})


@then(phrase('the tool asks for confirmation of "{label:Q}"'))
def confirmation(world, label):
    assert world.response.json()["status"] == "confirmation_required"
    assert world.response.json()["label"] == label


@when(phrase("{name:Actor} confirms the tool operation"))
def confirm(world, name):
    call(world, name, world.tool_operation, world.tool_confirmation["inputs"], world.tool_confirmation["confirmation"])


@when(phrase("{name:Actor} confirms the tool operation with a different name"))
def changed_inputs(world, name):
    world.tool_confirmation["inputs"]["name"] = "Changed after review"
    confirm(world, name)


@when(phrase("{name:Actor} confirms the operation through another tool"))
def other_tool(world, name):
    call(
        world,
        name,
        world.tool_operation,
        world.tool_confirmation["inputs"],
        world.tool_confirmation["confirmation"],
        tool="other-tool",
    )


@when(phrase("{name:Actor} confirms after the tool confirmation expires"))
def expired(world, name):
    with patch("django.core.signing.time.time", return_value=time.time() + 301):
        confirm(world, name)


@when(phrase("{name:Actor} loses permission to {action:Words} customers"))
def loses_permission(world, name, action):
    world.user(name).user_permissions.remove(Permission.objects.get(codename=f"{action}_customer"))


@then(phrase("the tool change is audited as {name:Actor}"))
def audited(world, name):
    entry = ChangeLog.objects.get(change_set=world.response["X-CrudKit-Change-Set"])
    assert entry.created_by_id == world.user(name).pk
    assert entry.source == "ui"
    assert entry.client == "artifact:customer-tool/rename"


@when(phrase('{name:Actor} prepares the broken tool operation for "{label:Q}"'))
def broken(world, name, label):
    prepare(world, name, "broken", {"id": world.ck_id(label), "name": "Should roll back"})


@then("the tool reports a failure without integration details")
def failed(world):
    assert world.response.status_code == 500
    assert world.response.json() == {"detail": "The operation failed. Please try again."}


def form(world, name, type_id, values):
    world.remember(
        name,
        world.api(name).post(
            f"{ROOT}customer-tool/prepare-form/",
            {
                "type": type_id,
                "values": values,
            },
            format="json",
        ),
    )


@when(phrase('{name:Actor} prepares a customer form called "{label:Q}"'))
def customer_form(world, name, label):
    form(world, name, "CUS", {"name": label})


@when(phrase("{name:Actor} asks the tool to prepare an undeclared form"))
def undeclared(world, name):
    form(world, name, "TOP", {"name": "Example"})


@when(phrase("{name:Actor} prepares a customer form with restricted email"))
def restricted_form(world, name):
    form(world, name, "CUS", {"email": "hidden@example.com"})


@when(phrase('{name:Actor} prepares a customer form related to hidden "{label:Q}"'))
def hidden_relation(world, name, label, monkeypatch):
    monkeypatch.setattr(
        Topic.CrudKitSettings, "get_authorized_queryset", staticmethod(lambda user, qs, action: qs.none())
    )
    form(world, name, "CUS", {"topic": world.ck_id(label)})


@then("the tool prepares the customer form")
def prepared(world):
    assert world.response.status_code == 200
    assert world.response.json() == {"type": "CUS", "values": {"name": "New account"}}


@then(phrase('no customer called "{label:Q}" was created by the tool'))
def not_created(world, label):
    assert not Customer.objects.filter(name=label).exists()
