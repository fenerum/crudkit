from decimal import Decimal

from playwright.sync_api import expect
from pytest_bdd import given, then, when

from bdd.world import phrase


def calculator(world):
    return world.page.frame_locator('iframe[title="Pricing calculator"]')


@given(phrase("{name:Actor} opens the pricing calculator"))
@when(phrase("{name:Actor} opens the pricing calculator"))
def open_calculator(world):
    world.page.goto("/tools/pricing-calculator")
    expect(calculator(world).get_by_role("status", name="Calculator status")).to_have_text(
        "Prices loaded from the book catalogue."
    )


@when(phrase("{name:Actor} sets the calculator quantity to {quantity:d}"))
def quantity(world, quantity):
    calculator(world).get_by_label("Quantity").fill(str(quantity))


@then(phrase("the estimate is the current book price times {quantity:d}"))
def total(world, quantity):
    unit = calculator(world).locator("#unit").inner_text().replace("€", "").replace(",", "")
    expected = f"€{Decimal(unit) * quantity:,.2f}"
    expect(calculator(world).locator("#total")).to_have_text(expected)


@when(phrase('{name:Actor} prepares a quote called "{label:Q}"'))
def prepare(world, label):
    calculator(world).get_by_label("Quote name").fill(world.name_for(label))
    calculator(world).get_by_role("button", name="Prepare quote").click()
    expect(world.page.locator('input[name="name"]')).to_have_value(world.text(label))


@when(phrase('{name:Actor} asks the calculator to save "{label:Q}"'))
def save(world, label):
    calculator(world).get_by_label("Quote name").fill(world.name_for(label))
    calculator(world).get_by_role("button", name="Save quote").click()
    expect(world.page.get_by_role("dialog", name="Save book quote")).to_be_visible()


@when(phrase("{name:Actor} cancels the calculator change"))
def cancel(world):
    world.page.get_by_role("dialog", name="Save book quote").get_by_role("button", name="Cancel").click()
    expect(calculator(world).get_by_role("status", name="Calculator status")).to_have_text("Operation cancelled.")


@when(phrase("{name:Actor} confirms the calculator change"))
def confirm(world):
    world.page.get_by_role("dialog", name="Save book quote").get_by_role("button", name="Confirm").click()


@then(phrase('the quote "{label:Q}" has not been saved'))
def not_saved(world, label):
    assert world.api.get("/api/v1/QTE/", _q=world.text(label))["count"] == 0


@then(phrase('the quote "{label:Q}" is gone again'))
def undone(world, label):
    expect(world.page.get_by_role("alert").get_by_text("Undone:")).to_be_visible()
    not_saved(world, label)


@then(phrase('the calculator reports the saved quote "{label:Q}"'))
def saved(world, label):
    expect(calculator(world).get_by_role("status", name="Calculator status")).to_contain_text(
        f"Saved {world.text(label)}"
    )


@when(phrase("{name:Actor} opens an unknown interactive tool"))
def unknown(world):
    world.page.goto("/tools/unknown")


@when(phrase('{name:Actor} opens the "{tool:Q}" tab of "{label:Q}"'))
def tool_tab(world, tool, label):
    world.open(label)
    world.banner.get_by_role("tab", name=tool).click()


@when(phrase('{name:Actor} picks "{text:Q}" from the menu'))
def picks_from_menu(world, text):
    world.page.get_by_role("menuitem", name=text).click()


@then(phrase('the calculator starts from the book "{label:Q}"'))
def starts_from(world, label):
    expect(calculator(world).get_by_label("Book", exact=True)).to_have_value(world.id(label))


@then(phrase('the calculator does not start from the book "{label:Q}"'))
def starts_from_none(world, label):
    expect(calculator(world).get_by_label("Book", exact=True)).not_to_have_value(world.id(label))
