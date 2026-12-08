from pydantic import Field

from crudkit.artifacts import Artifact, ArtifactInputs, ArtifactOperation
from crudkit.authorization import require_object_permission
from crudkit_api import records, services


class RecordInputs(ArtifactInputs):
    id: str


class RenameInputs(RecordInputs):
    name: str = Field(min_length=1, max_length=255)


def customers(user, inputs):
    return records.list_records(user, "CUS")


def get_customer(user, inputs):
    return records.get_record(user, inputs.id)


def rename(user, inputs):
    model, instance = records.get_instance(user, inputs.id, "view")
    require_object_permission(user, instance, "change")
    fields = records.checked_fields(model, user, {"name": inputs.name})
    return services.patch_fields(instance, fields, user)


def broken(user, inputs):
    rename(user, inputs)
    raise RuntimeError("private integration credential")


customer_tool = Artifact(
    slug="customer-tool",
    title="Customer tool",
    template_name="testapp/customer_tool.html",
    can_access=lambda user: user.has_perm("testapp.view_customer"),
    operations={
        "customers": ArtifactOperation("List customers", customers),
        "get": ArtifactOperation("Show customer", get_customer, RecordInputs),
        "rename": ArtifactOperation("Rename customer", rename, RenameInputs, write=True),
        "broken": ArtifactOperation("Broken rename", broken, RenameInputs, write=True),
    },
    create_types=("CUS",),
    record_types=("CUS",),
)

other_tool = Artifact(
    slug="other-tool",
    title="Other tool",
    template_name="testapp/customer_tool.html",
    can_access=customer_tool.can_access,
    operations=customer_tool.operations,
)
