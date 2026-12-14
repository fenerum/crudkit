"""A record's page and forms: creating, editing, deleting, related records,
actions, history, notes and live updates.

- `When she starts a new book` (the New button of the list on screen),
  `Given Alice is filling in a new reading`, `When Alice edits "X"`,
  `When Alice deletes "X"`, `When Alice is about to delete "X"`
- `When she opens "Kindred" from the list`, `Then she is on the page of a new reading`,
  `Then she sees the link "X"`, `Then its status is "Finished"`, `Then the page is about "X"`
- `Given Alice may not change or delete books`, `Given Alice may not see the published date of books`,
  `Given Alice may not look at or change layouts`,
  `Then she is offered|is not offered to edit it`, `Then she is not offered to delete any of them`,
  `Then the books have no column for the published date`
- `When Alice opens the books tab of "X"`, `Then the page has a books tab`, `When she adds a new one from the tab`
- `When she creates the book "X" on the spot`, `Then only the form for the book is still open`
- `When Alice runs "Mark finished" on "X" and confirms|but declines "<question>"`,
  `When Alice opens the actions menu of "X"|of the readings list`,
  `Then the menu offers|does not offer "X"`, `Then "X" in the menu says "<hint>"`
- `Given Alice renamed "X" to "Y"`, `When she reverts her latest change in the history of "X"`,
  `Then the history shows the revert`, `When she undoes it from the notification`,
  `When she restores "X" from its page`, `Then "X" is not marked as deleted`
- `When Alice posts the note "N" on "X"`, `Then the feed shows "N"`
- `Then the composer offers "Note", "Call" and "Email"`, `When Alice logs a call "C" on "X"`,
  `Then the feed shows the call "C"`
- `When Alice writes the email "S" to "a@b.c" on "X"`, `When she attaches the file "f.txt"`, `When she sends it`,
  `When she sends it from the top of the composer`,
  `Then the feed shows the email "S" sent with the file "f.txt"`
- `Given Alice emailed "S" to "a@b.c" on "X"`, `When she replies to the email "S" on "X"`,
  `Then the email form is to "a@b.c" with the subject "Re: S"`
- `Then the form asks for the finished on`, `Then the form does not ask for the finished on`,
  `Then the form leaves out the id`
- `Given Alice has "X" open`, `Given Alice is editing "X"`,
  `Then she is told the record changed elsewhere`, `When she loads the other change`
"""

import re

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect
from pytest_bdd import given, then, when

from bdd.steps.common import field_input, fills_in, form_scope, saves_it, searchable_select
from bdd.world import goto_with_change_stream, phrase

# Creating, editing and deleting


@when(phrase("{name:Actor} starts a new {model:Model}"))
def starts_a_new_record(world):
    world.banner.get_by_role("link", name=re.compile(r"^New")).click()


@given(phrase("{name:Actor} is filling in a new {model:Model}"))
def filling_in_a_new_record(world, model):
    world.page.goto(f"/{model}/create")


@when(phrase('{name:Actor} edits "{label:Q}"'))
def edits(world, label):
    world.open(label)
    edit_button(world).click()


@when(phrase('{name:Actor} is about to delete "{label:Q}"'))
def about_to_delete(world, label):
    world.open(label, "delete")


@when(phrase('{name:Actor} deletes "{label:Q}"'))
def deletes(world, label):
    about_to_delete(world, label)
    world.page.get_by_role("button", name="Delete").click()
    expect(world.page).not_to_have_url(re.compile(r"/delete$"))


# What someone may do and see


def change_metadata(world, model, change):
    """The demo's only person may do everything, so what someone with fewer
    permissions is told about a record type is made up on its way to the app."""

    def answer(route):
        try:
            response = route.fetch()
            metadata = response.json()
            change(metadata)
            route.fulfill(response=response, json=metadata)
        except PlaywrightError:
            pass  # The scenario ended while the page was still asking.

    world.page.route(f"**/api/v1/{model}/metadata/**", answer)


@given(phrase("{name:Actor} may not change or delete {model:Model}"))
def may_not_change_or_delete(world, model):
    change_metadata(world, model, lambda metadata: metadata.update(can_change=False, can_delete=False))


@given(phrase("{name:Actor} may not look at or change layouts"))
def may_not_use_layouts(world):
    """Layouts are refused to her, and every record type's description says she
    may not edit or create its layout. The layout itself still comes with it."""
    world.page.route("**/api/v1/LAY/**", lambda route: route.fulfill(status=403, json={"detail": "Forbidden"}))
    change_metadata(world, "*", lambda metadata: metadata.update(can_edit_layout=False))


@given(phrase("{name:Actor} may not see the {field:Words} of {model:Model}"))
def may_not_see(world, field, model):
    name = world.api.field(model, field)["name"]
    change_metadata(world, model, lambda metadata: metadata["fields"].pop(name))


def edit_button(world):
    return world.banner.get_by_role("link", name=re.compile(r"^Edit"))


@then(phrase("{name:Actor} is offered to edit it"))
def offered_to_edit(world):
    expect(edit_button(world)).to_be_visible()


@then(phrase("{name:Actor} is not offered to edit it"))
def not_offered_to_edit(world):
    expect(edit_button(world)).to_have_count(0)


@then(phrase("{name:Actor} is not offered to delete any of them"))
def not_offered_to_delete_rows(world):
    expect(world.main.get_by_role("link", name="Delete")).to_have_count(0)


@then(phrase("the {model:Model} have no column for the {field:Words}"))
def no_column_for(world, field):
    heading = re.compile(field.replace(" ", "[ _]"), re.IGNORECASE)
    expect(world.main.locator(".ck-list-head").get_by_text(heading)).to_have_count(0)
    expect(world.main.get_by_text("[undefined]")).to_have_count(0)


# A record's page


@when(phrase('{name:Actor} opens "{label:Q}" from the list'))
def opens_from_the_list(world, label):
    world.main.get_by_role("link", name=world.id(label), exact=True).click()


@then(phrase("{name:Actor} is on the page of a new {model:Model}"))
def on_a_new_record(world, model):
    expect(world.page).to_have_url(re.compile(rf"/{model}\d+$"))


@then(phrase('{name:Actor} sees the link "{text:Q}"'))
def sees_a_link(world, text):
    expect(world.main.get_by_role("link", name=world.text(text))).to_be_visible()


@then(phrase('its {field:Words} is "{value:Q}"'))
def its_value_is(world, field, value):
    label = world.page.locator(".ck-vt-cell-l", has_text=re.compile(rf"^{re.escape(field)}$", re.IGNORECASE))
    cell = world.main.locator(".ck-vt-cell").filter(has=label)
    expect(cell.locator(".ck-vt-cell-v")).to_have_text(world.text(value))


@then(phrase('the page is about "{text:Q}"'))
def page_is_about(world, text):
    expect(world.visible_text(text, world.banner).first).to_be_visible()


# Related records


@when(phrase('{name:Actor} opens the {model:Model} tab of "{label:Q}"'))
def opens_a_related_tab(world, model, label):
    world.open(label)
    plural = world.api.metadata(model)["verbose_name_plural"]
    world.banner.get_by_role("tab", name=re.compile(rf"^{plural}")).click()


@then(phrase("the page has a {model:Model} tab"))
def has_a_related_tab(world, model):
    plural = world.api.metadata(model)["verbose_name_plural"]
    expect(world.banner.get_by_role("tab", name=re.compile(rf"^{plural}"))).to_be_visible()


@when(phrase("{name:Actor} adds a new one from the tab"))
def adds_from_the_tab(world):
    world.main.get_by_role("link", name="New").click()


@when(phrase('{name:Actor} creates the {field:Words} "{label:Q}" on the spot'))
def creates_on_the_spot(world, field, label):
    """Type a name that does not exist yet into a related field and pick "+ Create …", which opens its form."""
    name = world.name_for(label)
    searchable_select(world, field).fill(name)
    world.page.get_by_role("option", name=f'+ Create {field} "{name}"').click()
    expect(field_input(world, world.page.get_by_role("dialog").last, "name")).to_have_value(name)


@then(phrase("only the form for the {model:Model} is still open"))
def only_form_open(world, model):
    dialogs = world.page.get_by_role("dialog")
    expect(dialogs).to_have_count(1)
    label_field = world.api.label_field(model)
    expect(dialogs.locator(f'input[name="{label_field}"]')).to_be_visible()


# Actions


def actions_menu(world):
    world.page.get_by_role("button", name=re.compile(r"^Actions")).click()


@when(phrase('{name:Actor} opens the actions menu of "{label:Q}"'))
def opens_record_actions(world, label):
    world.open(label)
    actions_menu(world)


@when(phrase("{name:Actor} opens the actions menu of the {model:Model} list"))
def opens_list_actions(world, model):
    world.page.goto(f"/{model}")
    actions_menu(world)


def menu_item(world, text):
    return world.page.get_by_role("menuitem", name=re.compile(rf"^{re.escape(text)}"))


@then(phrase('the menu offers "{text:Q}"'))
def menu_offers(world, text):
    expect(menu_item(world, text)).to_be_visible()


@then(phrase('the menu does not offer "{text:Q}"'))
def menu_does_not_offer(world, text):
    expect(menu_item(world, text)).to_be_hidden()


@then(phrase('"{text:Q}" in the menu says "{hint:Q}"'))
def menu_hint(world, text, hint):
    expect(menu_item(world, text)).to_have_attribute("title", hint)


def run_action(world, label, action, question, accept):
    asked = []

    def answer(dialog):
        asked.append(dialog.message)
        if accept:
            dialog.accept()
        else:
            dialog.dismiss()

    opens_record_actions(world, label)
    world.page.once("dialog", answer)
    menu_item(world, action).click()
    assert asked == [question], asked


@when(phrase('{name:Actor} runs "{action:Q}" on "{label:Q}" and confirms "{question:Q}"'))
def runs_and_confirms(world, action, label, question):
    run_action(world, label, action, question, accept=True)


@when(phrase('{name:Actor} runs "{action:Q}" on "{label:Q}" but declines "{question:Q}"'))
def runs_and_declines(world, action, label, question):
    run_action(world, label, action, question, accept=False)


# History


@given(phrase('{name:Actor} renamed "{label:Q}" to "{text:Q}"'))
def renamed(world, label, text):
    """Through the edit form, so the history shows the change as hers."""
    edits(world, label)
    fills_in(world, "name", text)
    saves_it(world)
    world.expect_on_page_of(label)


@when(phrase('{name:Actor} reverts {their:Words} latest change in the history of "{label:Q}"'))
def reverts_latest_change(world, label):
    world.open(label)
    world.page.get_by_role("tab", name="History").click()
    latest = world.page.get_by_test_id("history-batch").first
    expect(latest.get_by_text("You")).to_be_visible()
    latest.get_by_role("button", name="Revert").click()


@then("the history shows the revert")
def history_shows_revert(world):
    expect(world.page.get_by_test_id("history-batch").first.get_by_text("Undo")).to_be_visible()


@when(phrase("{name:Actor} undoes it from the notification"))
def undoes_from_notification(world):
    world.page.get_by_role("alert").get_by_role("button", name="Undo", exact=True).click()


def deleted_banner(world):
    return world.page.get_by_role("status").filter(has_text="This record was deleted.")


@when(phrase('{name:Actor} restores "{label:Q}" from its page'))
def restores(world, label):
    world.open(label)
    deleted_banner(world).get_by_role("button", name="Restore").click()


@then(phrase('"{label:Q}" is not marked as deleted'))
def not_marked_deleted(world, label):
    world.expect_on_page_of(label)
    # Wait for the record before checking the banner is absent.
    expect(world.visible_text(label).first).to_be_visible()
    expect(world.page.get_by_role("status").filter(has_text="was deleted")).to_have_count(0)


# Notes


@when(phrase('{name:Actor} posts the note "{note:Q}" on "{label:Q}"'))
def posts_a_note(world, note, label):
    world.open(label)
    expect(world.main.get_by_role("heading", name="feed items")).to_be_visible()
    world.main.locator('[contenteditable="true"]').first.click()
    world.page.keyboard.type(world.text(note))
    world.main.get_by_role("button", name="Post note").click()


@then(phrase('the feed shows "{note:Q}"'))
def feed_shows(world, note):
    expect(world.main.locator(".ck-note-body").filter(has_text=world.text(note))).to_be_visible()


# Calls and emails in the feed


def composer(world):
    return world.main.locator("#feed-form")


def feed_row(world, text):
    return world.main.locator(".ck-act").filter(has_text=world.text(text))


@then(phrase("the composer offers {tabs:QList}"))
def composer_offers(world, tabs):
    expect(composer(world).get_by_role("tab")).to_have_text(tabs)


@when(phrase('{name:Actor} logs a call "{summary:Q}" on "{label:Q}"'))
def logs_a_call(world, summary, label):
    world.open(label)
    composer(world).get_by_role("tab", name="Call").click()
    field_input(world, composer(world), "summary").fill(world.new_name(summary))
    composer(world).locator(".ck-composer-foot").get_by_role("button", name="Add call").click()


@then(phrase('the feed shows the call "{summary:Q}"'))
def feed_shows_call(world, summary):
    expect(feed_row(world, summary)).to_contain_text("logged a call")


@when(phrase('{name:Actor} writes the email "{subject:Q}" to "{address:Q}" on "{label:Q}"'))
def writes_an_email(world, subject, address, label):
    world.open(label)
    composer(world).get_by_role("tab", name="Email").click()
    field_input(world, composer(world), "to").fill(address)
    field_input(world, composer(world), "subject").fill(world.new_name(subject))


@when(phrase('{name:Actor} attaches the file "{filename:Q}"'))
def attaches_a_file(world, filename):
    file = {"name": filename, "mimeType": "text/plain", "buffer": b"Doors open at 7pm."}
    composer(world).locator('input[type="file"]').set_input_files(files=[file])


@when(phrase("{name:Actor} sends it"))
def sends_it(world):
    composer(world).locator(".ck-composer-foot").get_by_role("button", name="Send").click()


@when(phrase("{name:Actor} sends it from the top of the composer"))
def sends_it_from_the_top(world):
    composer(world).locator(".ck-composer-tabs").get_by_role("button", name="Send").click()


@then(phrase('the feed shows the email "{subject:Q}" sent with the file "{filename:Q}"'))
def feed_shows_sent_email(world, subject, filename):
    row = feed_row(world, subject)
    expect(row).to_contain_text("Sent")
    expect(row).to_contain_text(filename)


@given(phrase('{name:Actor} emailed "{subject:Q}" to "{address:Q}" on "{label:Q}"'))
def emailed(world, subject, address, label):
    data = {"to": address, "subject": world.new_name(subject)}
    world.ids[subject] = world.api.create("EML", data, {"from_object": world.id(label)})["id"]


@when(phrase('{name:Actor} replies to the email "{subject:Q}" on "{label:Q}"'))
def replies_to_an_email(world, subject, label):
    world.open(label)
    feed_row(world, subject).get_by_role("button", name="Reply").click()


@then(phrase('the email form is to "{address:Q}" with the subject "{subject:Q}"'))
def email_form_is(world, address, subject):
    expect(field_input(world, composer(world), "to")).to_have_value(address)
    expect(field_input(world, composer(world), "subject")).to_have_value(world.text(subject))


# Live updates


@given(phrase('{name:Actor} has "{label:Q}" open'))
def has_open(world, label):
    goto_with_change_stream(world.page, f"/{world.id(label)}")
    expect(world.visible_text(label).first).to_be_visible()


@given(phrase('{name:Actor} is editing "{label:Q}"'))
def is_editing(world, label):
    record_id = world.id(label)
    goto_with_change_stream(world.page, f"/{record_id}/edit")
    label_field = world.api.label_field(record_id[:3])
    expect(world.main.locator(f'input[name="{label_field}"]')).to_have_value(world.text(label))


def changed_elsewhere_notice(world):
    return world.page.get_by_role("status").filter(has_text="changed elsewhere")


@then(phrase("{name:Actor} is told the record changed elsewhere"))
def told_changed_elsewhere(world):
    expect(changed_elsewhere_notice(world)).to_be_visible()


@when(phrase("{name:Actor} loads the other change"))
def loads_the_other_change(world):
    notice = changed_elsewhere_notice(world)
    notice.get_by_role("button", name="Reload").click()
    expect(notice).to_be_hidden()


# Fields that depend on other fields


@then(phrase("the form asks for the {field:Words}"))
def form_asks_for(world, field):
    expect(field_input(world, form_scope(world), field)).to_have_count(1)


@then(phrase("the form does not ask for the {field:Words}"))
def form_does_not_ask_for(world, field):
    expect(field_input(world, form_scope(world), field)).to_have_count(0)


@then(phrase("the form leaves out the {field:Words}"))
def form_leaves_out(world, field):
    label = re.compile(rf"^{re.escape(field)}$", re.IGNORECASE)
    expect(form_scope(world).locator(".ck-vt-cell-l").filter(has_text=label)).to_have_count(0)
