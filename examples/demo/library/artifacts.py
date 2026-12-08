from decimal import Decimal

from django.core.exceptions import PermissionDenied
from pydantic import Field

from crudkit.artifacts import Artifact, ArtifactInputs, ArtifactOperation
from crudkit.authorization import has_model_permission
from crudkit_api import records, services
from library.models import Quote


class QuoteInputs(ArtifactInputs):
    book: str
    quantity: int = Field(ge=1, le=10_000)
    name: str = Field(min_length=1, max_length=255)


def prices(user, inputs):
    return records.list_records(user, "BOK", fields=["title", "price"], limit=100)


def estimate(user, inputs):
    book = records.get_record(user, inputs.book, fields=["title", "price"])
    price = Decimal(str(book["price"]))
    return {"unit_price": price, "total": price * inputs.quantity, "currency": "EUR"}


def save_quote(user, inputs):
    if not has_model_permission(user, Quote, "add"):
        raise PermissionDenied
    estimate(user, inputs)
    fields = records.checked_fields(Quote, user, inputs.model_dump())
    quote = services.create_object(Quote, fields, user, label="Save book quote")
    return {"id": str(quote.pk), "name": quote.name, "total": quote.total, "currency": "EUR"}


pricing_calculator = Artifact(
    slug="pricing-calculator",
    title="Pricing calculator",
    template_name="library/pricing_calculator.html",
    can_access=lambda user: user.has_perm("library.view_book"),
    operations={
        "prices": ArtifactOperation("Available book prices", prices),
        "estimate": ArtifactOperation("Calculate estimate", estimate, QuoteInputs),
        "save-quote": ArtifactOperation("Save book quote", save_quote, QuoteInputs, write=True),
    },
    create_types=("QTE",),
    record_types=("BOK",),
)
