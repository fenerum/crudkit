# CrudKit concepts

CrudKit turns Django models into a full CRUD application: declare a model with
a three-letter `TYPE_ID`, and you get a REST API, metadata-driven forms and
lists, saved views, and the bundled web UI for free.

## TYPE_IDs and CK-IDs

Every CrudKit model subclasses `BaseCrudKitModel` and declares a unique
three-letter `TYPE_ID`:

```python
class Book(BaseCrudKitModel):
    TYPE_ID = "BOK"
```

Primary keys are exposed as **CK-IDs** — the TYPE_ID followed by the numeric
id, e.g. `BOK123`. `CrudKitIDField` (a `BigAutoField`) does the wrapping and
unwrapping transparently: the database stores plain integers, while Python and
the API see the prefixed string. `get_ck_id(type_id, pk)` and
`parse_ck_id(ck_id)` in `crudkit.models` convert between the two, which makes
any object addressable from just its CK-ID — the basis for generic relations,
global search, and URLs like `/BOK123` in the SPA.

`get_model_types()` (`crudkit.utils`) builds the registry `{TYPE_ID: model}`
from all installed apps. `crudkit_api` registers one generic viewset per entry,
so a new model is fully served at `/api/v1/<TYPE_ID>/` without writing any API
code. TYPE_IDs must be unique across the project — the registry is a dict, so
a duplicate would silently shadow the earlier model.

## CrudKitSettings

Per-model behaviour is configured on an inner class:

```python
class Book(BaseCrudKitModel):
    TYPE_ID = "BOK"

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        search_fields = ["title", "author__name"]
        allowed_prefills = ["author"]
```

- `search_fields` — used by list search and the global `/api/v1/search/`. The
  CK-ID is always searchable too (exact, case-insensitive), with or without them.
- `allowed_prefills` — query params accepted by the `/initial/` action to
  prefill create forms (e.g. "new book for author AUT7").
- `inline_create` — set to `False` to hide the "Create new…" option in
  related-object pickers that target this model (default `True`).
- `ai_trigger_children` — related objects whose changes re-trigger AI fields.
- `assistant_prompt` / `assistant_tools` — the playbook and extra tools the AI
  assistant (`crudkit_assistant`) gets while a record or list of this model is
  on screen.
- `mcp_exclude` — set to `True` to leave the model out of the MCP server's
  generated tools (`crudkit_mcp`).
- `mcp_exclude_fields` — fields never given to MCP clients, the in-app
  assistant or agents, whatever the person may see, e.g. `["cpr_number"]` (see
  [Fields no AI may get](#fields-no-ai-may-get)).
- `approval_fields` — fields MCP clients and agents may only propose changes
  to (see [Approvals](#approvals)).
- `default_inlines` — related lists the detail page shows when no `Layout`
  row exists for the type, in the same `[[TYPE_ID, [field, …]], …]` form as
  `Layout.inlines`.
- `owner_access` — set to `True` to let any signed-in user view and change the
  rows they created without the Django model permission (others' rows stay
  hidden unless the user has the permission; delete still needs it).
- `celebrate` — values worth a confetti burst in the SPA, e.g.
  `{"stage": ["won"], "status": ["closed"]}`. When a write moves a record into
  one of them, the response carries `X-CrudKit-Celebrate: 1`. That covers an
  edit, a board drag, a bulk edit, an import, or an action that sets the field.
  Values are as stored: choice values, or related record IDs. Saving a record
  that is already there, and undo, never celebrate. A `@crm_action` can also
  celebrate by answering `Response({"celebrate": True, ...})`. The SPA skips
  the animation for people who prefer reduced motion.
- `feed_entry` — a `FeedEntry` that makes the model a kind of entry people add
  to other records' feeds, like a logged call or a sent email (see
  [Feed entries](#feed-entries)).
- `dependent_fields` — fields that apply, are required or narrow their choices
  depending on other fields (see [Dependent fields](#dependent-fields)).
- `restricted_fields` — fields only some people may change (`Restrict.edit`)
  or even see (`Restrict.view`), each guarded by a Django permission (see
  [Restricted fields](#restricted-fields)).
- `restricted_feed` — the same for the record's activity, its notes and feed
  entries: `Restrict.edit` or `Restrict.view`. Default `None`, open to everyone
  who may see the record (see [Restricted activity](#restricted-activity)).

Project-wide configuration lives in ordinary Django settings with the
`CRUDKIT_` prefix (`CRUDKIT_DEFAULT_CURRENCY`, `CRUDKIT_AI_MODEL`,
`CRUDKIT_FRONTEND_CONFIG`, …) — see the table in `backend/README.md`.

## The metadata endpoint

`GET /api/v1/<TYPE_ID>/metadata/` describes a model so clients can render it
without compile-time knowledge: `verbose_name`, the `fields` map (type,
choices, required, editable, related model and its TYPE_ID, …), reverse and
generic `relations`, `allowed_prefills`, `search_fields`, `actions`,
`feed_entry` (how the type shows in feeds, if it is a kind of feed entry), and
for the requesting user `can_create`, `can_change` and `can_delete` (the
model permissions), `inline_create`, and `feed_entries` (the kinds of entry
they may add to the feed of a record of this type).

Actions are model methods decorated with `@crm_action("Verbose name")`
(`crudkit.decorators`); they show up as buttons in the UI and are invoked via
`POST /api/v1/<TYPE_ID>/<pk>/action/`. Each action in the metadata carries
`requires_approval` (see [Approvals](#approvals)).

### Progress of long-running actions

An action that takes a while reports how far it got with `crudkit.jobs`. The
person who ran it sees a progress bar in a task tray that stays on screen as
they move around, and on the record while it runs:

```python
from crudkit import jobs

@crm_action("Recalculate invoices")
def recalculate(self, request):
    for i, invoice in enumerate(invoices, 1):
        invoice.recalculate()
        jobs.progress(i, total=len(invoices), message=invoice.number)
```

The first `progress()` call creates a task, a `Job` (TYPE_ID `JOB`), labelled
with the action's name and pointing at the record. The task succeeds when the
action returns and fails, with the reason, if it raises or answers with an
error status. An action that never calls `progress()` creates no task. `total`
may be left out while unknown; the bar then sweeps.

To carry on after the click, `hand_off()` the task to a Celery task and finish
it there under `resume()`, which marks it succeeded or failed when the block
exits:

```python
@crm_action("Import contacts")
def import_contacts(self, request):
    import_contacts_task.delay(jobs.hand_off().pk)

@shared_task
def import_contacts_task(job_id):
    with jobs.resume(job_id):
        for i, row in enumerate(rows, 1):
            ...
            jobs.progress(i, total=len(rows))
```

`progress()` looks global but isn't: the current task lives in a ContextVar,
as the [audit context](#history-and-undo) does, so each thread, asyncio task
and Celery task reports into its own. `jobs.current()` returns it. Outside an
action or `resume()`, `progress()` does nothing, so shared helpers can call it.

Progress is pushed over the `ws/changes/` socket to the person who started the
task only, at most four times a second, and saved at most once a second, so
reloads and polling clients catch up. People only ever see their own tasks.
The action's response carries the task's id as `job`. Progress pushed from a
Celery worker needs a channel layer shared between processes (e.g.
`channels_redis`).

### Changing many records at once

`POST /api/v1/<TYPE_ID>/bulk/` changes up to 500 records of one type in one
request: `{"ids": [...], "operation": "update", "fields": {...}}` sets the
same fields on each, `"operation": "delete"` soft-deletes them and
`"operation": "action", "action": "<name>"` runs a `@crm_action` on each. The
values are checked once up front, so a value no record could take is refused
before anything changes. After that each record is changed in its own
savepoint: a record the person may not change (or delete), or that fails its
own validation or the action's checks, is skipped and listed with the reason
under `skipped`, and the rest are kept. The answer is
`{"done": n, "skipped": [{id, label, reason}]}`, plus `job` for actions.
Everything one request changed is one change set, so one undo reverses it. An
action run on many records shows one progress bar, a step per record; the
action's own `progress()` calls are ignored inside it, while `hand_off()`
still gives the action a task of its own. The list's selection bar in the SPA
uses this endpoint for Edit field, Run action and Delete.

### Records by their ID in another system

An integration can address a record by the ID another system gives it,
instead of its CK-ID: `/api/v1/<TYPE_ID>/external/<system>/<id>/`, the same
link `update_or_create_external` keeps (`ExternalObject`).

- `GET` reads the linked record; 404 when the ID is not linked.
- `PUT` and `PATCH` upsert. When the ID is linked to a record, that record is
  updated and the answer is 200. Otherwise a record is created from the body,
  linked to the ID, and the answer is 201 with a `Location` header. `PUT` needs
  every required field either way. `PATCH` needs only the fields it changes on
  an existing record, but every required field to create one.

The body and the answer are those of the record's own create and update, and
the same serializer runs: restricted fields, dependent fields and `clean()`
apply. Updating needs the `change` permission on the type and, through row
rules, on the record; creating needs `add`. A linked record the person may not
see is not found (never duplicated). Sending values equal to the stored ones
writes and logs nothing, so a sync can repeat itself safely. When the linked
record was deleted (an undo of the create, say), a write creates a new record
and moves the link to it. Two requests creating the same ID at once: the
second gets 409 and can retry, which then updates. Neither part of the path
may contain a slash, and each is at most 128 characters.

The SPA is built entirely on this endpoint — every list, detail view, and form
is rendered from metadata at runtime. That is what makes the frontend generic:
it ships in the wheel yet works for any project's models.

## Feed entries

A record's feed holds notes (`FeedItem`) and whatever kinds of entries the
project declares, such as a logged call, a meeting or a sent email. Each kind is
a model of its own, made one by `CrudKitSettings.feed_entry`:

```python
from crudkit.models import FeedEntry

class Email(BaseCrudKitModel):
    TYPE_ID = "EML"
    ...
    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        allowed_prefills = ["author", "to", "subject", "body"]
        feed_entry = FeedEntry(
            fields=["to", "cc", "subject", "status", "body"],
            icon="mail",
            verb="emailed",
            action="send",
            reply=True,
            attachments="EMA",
            on=["AUT"],
        )
```

- `fields` — the composer's form and what the feed shows, in order. The form
  leaves out fields that can't be edited (a status, say); the feed shows them.
  Rich text gets a block of its own: a `WYSIWYGEditorField` shows inline like
  a note, an `EmailWYSIWYGEditorField` in a sandboxed frame, for HTML that
  comes from outside.
- `icon` — a name from the SPA's icon map (`frontend/components/ui/iconMap.js`).
- `verb` — how the feed tells it ("Alice emailed"). Default "added a <verbose name>".
- `action` — a `@crm_action` the composer runs right after creating the record,
  such as sending the email. Its name labels the composer's button.
- `on` — the TYPE_IDs whose feeds offer the kind. Default: every type.
- `compose=False` — for entries that only arrive from elsewhere (an
  integration, a sync): the feed shows them, the composer doesn't offer them.
- `reply` — the feed offers Reply on the kind's entries, which opens its
  composer with `reply_to` set to the entry.
- `attachments` — the TYPE_ID of a model that holds an entry's files: a foreign
  key to the entry and a `FileField`. The composer uploads each file as one,
  filling in `filename` and `content_type` when the model has them (its other
  required fields need defaults), before it runs `action`. The feed lists
  them; one whose `content_id` the entry's HTML references as `cid:` shows
  inline instead.

The composer has a tab for Note and one for each kind the person may add there
(`feed_entries` in the record type's metadata). A kind's form is its create
form: `/initial/?from_object=<CK-ID>` prefills it, along with the kind's
foreign key to the record when that is in `allowed_prefills`, and
`POST /api/v1/<TYPE_ID>/?from_object=<CK-ID>` creates it. `from_object`, and
`reply_to` for a reply, must name records the person can see; the model's
`from_query_params` then gets them, to prefill a reply's subject and quote,
say. Once the record is created, CrudKit puts it on the feed of the
`from_object` record: a `FeedItem` whose `related_object` is the new record,
unless the project's own code already made that one. A kind whose `on` leaves
out that record's type is refused.

A feed row follows its record. Its Edit and Delete act on the record; undoing
the creation or deleting the record takes the row out of the feed, and
restoring it brings it back. Entries that come from elsewhere go on a feed the
same way: `FeedItem.objects.create(parent_object=customer,
related_object=call, ...)`. The system check `crudkit.E003` reports a
`feed_entry` naming fields, an action, record types or attachments that don't
exist.

A type whose `CrudKitSettings.restricted_feed` is set only offers the composer
(notes and every kind of entry) to people who may add to its activity, and
only shows the feed to those who may read it (see
[Restricted activity](#restricted-activity)).

## Dependent fields

Some fields only make sense in certain situations. A model says so with
`CrudKitSettings.dependent_fields`, a `DependentField` per field:

```python
from crudkit.dependencies import DependentField

class Deal(BaseCrudKitModel):
    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        dependent_fields = {
            "lost_reason": DependentField(when={"stage": "lost"}, required=True),
            "special_terms": DependentField(when={"has_special_terms": True}),
            "product": DependentField(
                options_from="category",
                options={"hardware": ["laptop", "phone"], "software": ["saas"]},
            ),
            "contact": DependentField(match={"company": "company"}),
        }
```

- `when` — `{field: value or [values]}`: the field applies only while every
  listed field holds one of its values (as stored: choice values, record IDs,
  `True`/`False`). Otherwise forms and the record page leave it out, and saving
  clears it, so a won deal never keeps a lost reason. The clearing is logged, so
  undo brings the value back.
- `required` — the field must be filled in while it applies ("Lost reason is
  required when stage is Lost.").
- `options_from` + `options` — a choice field's allowed values follow another
  field. A value of `options_from` that `options` doesn't list, or an empty one,
  leaves every choice open. Forms narrow the select and clear a choice that no
  longer fits.
- `match` — `{field on the linked record: field on this record}` for a foreign
  key: the linked record must share that value, e.g. a contact of the deal's
  company. The picker lists only those; nothing is enforced while this record's
  field is empty.

Rules are enforced in `crudkit.dependencies.apply()`, which runs before the
model's `clean()` on every write through the app: forms and the REST API, bulk
edit (a record that breaks a rule is skipped), import, MCP and the assistant,
merge and undo. Plain ORM saves in project code are not checked. The metadata
endpoint gives each field's rule as `depends_on` (`null` for fields without
one), and `describe_types` passes it to the assistant. Rules live in code, so
they need no migration. The system check `crudkit.E004` reports rules that name
unknown fields, depend on themselves, can hide a field that may not be blank,
or use `options` or `match` on the wrong kind of field.

## Saved views

A `View` (TYPE_ID `VIW`) is a stored, shareable query over one model type:
which `fields` to show, `filters` as `[field, comparator, value]` triples
(values may use variables like `${user}`), `order_by`/`group_by`/`pivot_by`,
an optional aggregate, and a `layout` (list, kanban, gallery, swimlane,
conversation, quadrant). Views can be `public`, per-user, marked `default`,
or pinned to the menu with `show_in_menu`. `show_badge_in_menu` adds a count
next to the menu item and in the browser tab title. By default it counts every
row in the view. `badge_filters` (same triple format) narrows the count further,
e.g. a view of open chats whose badge counts only the unread ones.

Requests opt in with the `_view` query param: the API's `BasicFilter` loads
the view and applies its filters and ordering server-side; adding `_badge`
also applies its `badge_filters` (this is how the badge count is fetched). Views are
themselves CrudKit models, so they are managed through the same generic API
(`/api/v1/VIW/`) — the SPA's "save this view" feature is just a POST.

A person sees the shared views and their own, but only of record types they
may view (the `View` row rule for `view`). The others are left out of the
menu, the command palette, `_view=`, MCP `describe_types` and `list_records`,
and the assistant's `[Screen]` block; opening one is "not found". Changing and
deleting stay with the person who saved the view.

## Workspaces

A `Workspace` (TYPE_ID `WSP`) is a named, switchable bundle of saved views —
like a Salesforce app with its own tabs. Its `views` field is an ordered JSON
list of View CK-IDs (`["VIW3", "VIW1"]`); the list order is the tab order, and
the same view may appear in any number of workspaces. Workspaces can be
`public` or private to their creator, and are themselves CrudKit models
managed through the generic API (`/api/v1/WSP/`) and the generic SPA forms.
Someone else's workspace that holds views, none of which the person may see,
is left out of their rail; their own workspaces and empty ones always show, so
they can fix them. A workspace's tabs are the views of it the person may see.

Workspaces only shape the sidebar: each one is an item in the icon rail on the
far left (its `icon`, or its initials when it has none, with its name under
it), after Home. Picking one opens its
first view and makes the sidebar that workspace's menu of views; Home is the
default workspace, whose menu is every shared view. New workspaces are made
from the "+" in Home's sidebar header. Search, the command palette, "All
objects", and direct links are unaffected. The active workspace is client-side
state persisted in localStorage — URLs stay flat. A deployment with no
`Workspace` rows shows only Home, Search and Inbox in the rail. In the sidebar a
view shows its own `icon`, else its layout's. Both `icon` fields are an
`IconField`: a dropdown of the icons the SPA can draw (`crudkit.fields.ICON_NAMES`).

## AI context

`AIContext` (TYPE_ID `AIC`) documents are markdown the users maintain in the
UI: who the ideal customer is, why customers buy, tone of voice, playbooks.
Each has a `name`, a markdown `body`, `model_types` (a list of TYPE_IDs; empty
means global, as for snippets), `active` and an `order`. They are ordinary
CrudKit records, so they get the REST API (`/api/v1/AIC/`), list and detail
pages, history and undo at `/AIC`. Add a saved view to the menu to link it.

`crudkit.llm.ai_context(type_id=None)` renders the active documents that apply
(the global ones plus those listing `type_id`), ordered by `order` then
`name`, each under a `## <name>` heading. Every LLM feature reads it:

- the assistant's instructions carry the global documents and those for the
  type of the open record or list (not the `[Screen]` block, which is stored
  with each user turn and would repeat them on every later turn);
- AI fields get a `## Company context` section with the global documents and
  those for the record's type.

The documents are shown to every assistant user, whatever their permissions on
`AIC`, so keep secrets out of them. Editing them is effectively privileged:
their text reaches every user's assistant, every agent and every AI field.
`model_types` must list known TYPE_IDs, and the rendered context is capped at
`CRUDKIT_AI_CONTEXT_MAX_CHARS` (default 20,000) so it fits a small model's
window. When a user teaches the sidebar something durable about the company,
it proposes an edit to the relevant document (`propose_patch` with the `AIC`
id), which waits for Confirm like any other proposal. Agents aren't asked to,
and all of an `AIC`'s fields are `approval_fields`, so MCP clients and agents
can only propose edits.

## Permissions

CrudKit uses Django's permissions as they are. Every record type has the four
model permissions (`view`, `add`, `change`, `delete`), checked through
`user.has_perm` as Django's `ModelBackend` answers it; `owner_access` lets
people view and change the rows they created without them.

Django's `user.has_perm(perm, obj)` also takes a record, but `ModelBackend`
answers nothing for one, and nothing in Django filters a list by it: DRF and
the admin do that in `get_queryset`. CrudKit's `get_queryset` is
`CrudKitSettings.get_authorized_queryset(user, queryset, action)`, the model's
row rules, which every reader and writer (REST, MCP, the assistant, agents,
change streams) applies through `crudkit.authorization`. Change log entries,
notes, external ids and work logs follow the record they are about (see
[History and undo](#history-and-undo)).

A record that links to another (a foreign key) shows the linked record in full
only to people who may view it, by its model permission and row rules; anyone
else gets just `{"id": "<CK-ID>"}`, and the SPA shows that ID without a link.
People (`User` foreign keys such as `owner` or `created_by`) aren't CrudKit
records and are shown as before.

To have `user.has_perm("<app>.<action>_<model>", obj)` answer from the same
rules (in templates, the admin or a project's own views), add the object
permission backend after `ModelBackend`:

```python
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "crudkit.backends.ObjectPermissionBackend",
]
```

It answers through `crudkit.authorization.has_object_permission`, so the model
permission, owner access and the row rules all count, and superusers and
inactive users behave as elsewhere in Django. It only answers for a CrudKit
record and a permission naming that record's own model; for anything else
(no object, another model's permission, a field permission) it says no and
leaves the answer to `ModelBackend`.

## Restricted fields

Model permissions decide who may see and change a record type. Field
permissions decide who may see and change a single field of it. They are
ordinary Django permissions, so roles such as Legal or CEO are ordinary
Django groups. A model declares its restricted fields:

```python
from crudkit.field_access import Restrict

class Opportunity(BaseCrudKitModel):
    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        restricted_fields = {"special_terms": Restrict.edit, "margin": Restrict.view}
```

- `Restrict.edit`: everyone who may see the record sees the field, read-only.
  Changing it needs `crm.change_opportunity_special_terms`.
- `Restrict.view`: seeing it also needs `crm.view_opportunity_margin` (or the
  change permission). Everyone else doesn't see the field at all.
- Fields not listed are open, as before.

`migrate` creates the permissions (`crudkit.field_access.create_field_permissions`
runs on `post_migrate`, as Django's own model permissions do), so a project
needs no migration for them. Hand them to groups or people in the admin.
Checks go through `user.has_perm`: active superusers always see and change
every field, and custom auth backends are respected. Code running without a
person is never limited. System check `crudkit.E005` reports a declaration
that names an unknown field or level.

Every reader and writer goes through `crudkit.field_access`, so a field is
hidden or read-only the same way everywhere:

- **REST API and the SPA.** Hidden fields are left out of records, nested
  records, `_fields` (a shared view's column is dropped, not an error) and the
  metadata (`fields`, `search_fields`). Read-only fields come back with
  `editable: false` and `role_restricted: true`. Writing a hidden field, or
  changing a read-only one, is refused with "You may not change this field.".
  Sending a read-only value back unchanged, as the edit form does, is fine.
- **Search, filters and sorting.** Hidden fields are not searched. A query
  parameter that filters by one is refused, and sorting by one is ignored. A
  saved view can't be saved with a filter on one, but a shared view's own
  filters apply to everyone as long as its author may see what they ask about,
  since whoever shares a view decides what it lists (see
  [What a filter may ask](#what-a-filter-may-ask)).
- **History and undo.** The History tab and the change log list and detail
  leave hidden fields out of each entry's `field_changes`. Undoing a change needs
  permission to change every field it touched, and an undo blocked by a later change to a hidden field
  says so without the field or its value.
- **Bulk edits, merging, reordering, prefills, imports, MCP and the assistant.** The same rules apply (for
  fields no AI may get whoever the person is, see
  [Fields no AI may get](#fields-no-ai-may-get)). MCP
  `describe_types` lists only the fields the person may write, and
  `get_record` and `list_records` leave hidden fields out. The assistant's
  record descriptions and summaries leave them out too, unless a model writes
  its own `get_ai_context()`, which then decides what it shows. A proposal is
  only confirmed if both the person confirming it and the person who filed it
  may change its fields.
- **Linked records.** Records that link through a hidden field are not listed or counted for the
  assistant. A hidden `name` is not used to name linked records there, nor to find them in an import.
- **Dependent fields.** Rules on a hidden field still apply, but the error doesn't name it or its value.
  Whether a value is accepted still says something about the hidden field, so don't let an open field depend
  on a secret one.
- **Agents.** An agent can't watch a field the person it runs as may not see, and a change to only such fields
  doesn't start it.
- **AI fields.** What the AI writes is read by everyone, so the default text it reads leaves out every
  `Restrict.view` field. A model that writes its own `get_ai_context()` decides for itself.

A record's `__str__` is its label everywhere, and a `@crm_action`, a dashboard widget or an extra MCP
tool returns what the project's code returns. CrudKit does not check those: keep restricted fields out of them.

The SPA drops hidden columns from shared views and layouts. A board or chart
that groups or plots by a hidden field opens as a plain list.

### What a filter may ask

A filter or a sort order answers questions about the values it touches, so
`crudkit.lookups` checks every path that comes from a person (a saved view's
`filters` and `badge_filters`, query parameters and `_order_by`) before it
reaches the ORM:

- It is made of model fields and a fixed set of lookups: `exact`, `iexact`,
  `contains`, `startswith`, `endswith` (and their `i` forms), `in`, `range`,
  `gt`, `gte`, `lt`, `lte`, `isnull`, and the parts of a date (`date`, `year`,
  `month`, ...). `regex` and keys inside a JSON field are refused.
- It may follow links, in either direction, to CrudKit types the person may
  view. Of a user it reaches only `id`, `username`, `first_name`, `last_name`,
  `email` and `is_active`; of a content type its own fields. Other models that are
  not CrudKit types, such as groups, are closed.
- No field on the way may be hidden from the person. Fields whose name ends in
  `password`, and a change log entry's `field_changes`, are closed to everyone.
- A linked record that a row rule hides from the person never matches.

A filter that breaks a rule is refused when the view is saved and, for views
saved earlier, when it is opened ("You may not filter by ..."). A sort order that
does is ignored. `search_fields` are the project's own choice, so they may take any
path, but the person's hidden fields and linked records are left out. Project code that runs
`view.filter(queryset)` without a request is held only to the form of the path.

### Restricted activity

A record's activity (its notes, feed entries such as logged calls, and the time
tracked on it) can be restricted like one more field, while the record stays
visible to everyone who may see it. A company directory, say, lists every
employee, but HR's notes on an employee are for HR:

```python
class Employee(BaseCrudKitModel):
    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        restricted_feed = Restrict.view
```

- `Restrict.edit`: everyone who may see the record reads its activity. Adding
  to it needs `hr.change_employee_feed`.
- `Restrict.view`: reading it also needs `hr.view_employee_feed` (or the change
  permission). Everyone else sees no notes, entries or work logs on it at all.
- `None` (the default): open, as before.

`migrate` creates the permissions with the field permissions, and the same
`user.has_perm` rules apply: superusers read and add everywhere. System check
`crudkit.E007` reports a value other than `Restrict.edit`, `Restrict.view` or
`None`.

The rule sits in the authorized querysets of `FeedItem` and `WorkLog`, so
everything that reads notes and work logs follows from one condition in the
query: the record's feed, the list of feed items and so the Inbox, MCP
`get_record`'s `feed`, the assistant's `get_feed`, change log entries about
notes and realtime hints. Changing or deleting a note or work log on a
restricted activity, and so undoing one or stopping a timer, needs the change
permission too. Adding is refused without it everywhere: a note through
`POST /api/v1/FEI/` (also moving one there, with a bulk edit too), a feed entry
through `?from_object=`, a timer started on the record, MCP `add_note` and the
assistant's `propose_create_note` (checked again when a proposal is confirmed). Merging moves notes between two
records of the same type, so they keep the same restriction. The metadata of
the type tells the person whether they may read its activity
(`can_view_feed`) and add notes to it (`can_add_notes`), and `feed_entries`
is empty when they may not add to it; the SPA hides the feed and the composer
accordingly.

Project models that hang off a record and belong to its activity, such as
tasks on a record, follow it by passing their row rule's `action` on:

```python
@staticmethod
def get_authorized_queryset(user, queryset, action):
    return about_viewable_records(user, queryset, "content_type", "object_id", feed_action=action)
```

## Fields no AI may get

Some data may be seen by the right people in the app but must never reach a
language model: a national ID number HR may look up, say. A model lists such
fields in `CrudKitSettings.mcp_exclude_fields`:

```python
class Employee(BaseCrudKitModel):
    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        restricted_fields = {"cpr_number": Restrict.view}  # HR only, in the app
        mcp_exclude_fields = ["cpr_number"]  # and never to an AI, HR included
```

They are hidden from MCP clients, the in-app assistant and agents for
everyone, superusers included, and stay visible in the app to whoever may see
them. This is the field-level counterpart of `mcp_exclude`, which leaves a whole
model out of MCP (and only MCP); here the model stays available and only the
fields are kept back.

It works through the same `crudkit.field_access` checks as restricted fields,
so every reader and writer treats the fields as hidden:

- **MCP.** `describe_types` doesn't list them (fields, filters, columns,
  totals); `get_record`, `list_records`, `search` and `aggregate_records`
  leave them out, including the change log `field_changes` of `get_record`.
  Filtering, sorting or grouping by them is refused, and so are writes,
  proposals and undoing a change set that touched them.
- **The assistant and agents.** `get_object`, `describe_object`,
  `get_changelog`, `get_feed`, `get_related`, `get_record` and the other record
  tools leave them out; `propose_*` and `fill_form` can't set them. The
  `[Screen]` block drops values typed into them and list filters on them (and,
  for the person, the restricted fields they may not see). A confirmed
  proposal can't write them either.
- **`default_ai_context()`** always leaves them out, so AI fields don't send
  them to the model either. A model that writes its own `get_ai_context()`
  decides what it puts in that text.

The switch is `crudkit.field_access.for_ai()`, a context manager (and
decorator) like Django's `translation.override`: the MCP server, `run_turn`
(chat and agents, including a project's own `assistant_tools`), the
assistant's tools, the `[Screen]` block and proposal execution run inside it.
Project code that hands records to an LLM some other way can use it too.
System check `crudkit.E006` reports a name that isn't a field of the model.

## History and undo

Every write through the REST API, MCP, the assistant or a `@crm_action` (and
every note added through them) is
logged as a `ChangeLog` entry with the old and new value of each changed field,
the user, and where it came from: `source` (`ui`, `api`, `mcp`, `assistant`,
`agent`, `revert`, `system`) and `client` (an API `Client-Id` or MCP OAuth
client name). `source` and `client` are attribution, not authorization: an API
client can present itself as the UI, so nothing grants or denies access based
on them. Many-to-many fields are logged too, as the sorted related ids before
and after (changes made from the reverse side, `topic.ticket_set.add(...)`,
aren't). Entry points wrap their work in `crudkit.audit.audit(source, ...)`;
all entries written inside share one `change_set` UUID, so one request, tool
call or confirmed proposal is one change set — even when it touched several
records.

A change set can be reverted as a whole
(`POST /api/v1/changesets/<uuid>/revert/`, the MCP `undo` tool, the
assistant's `propose_revert`, or Revert in a record's History tab). Reverting
restores the logged old values, soft-deletes created records and restores
deleted ones, all in one transaction and itself logged as a new change set. It
refuses merges and change sets already reverted, checks the user may change
every record, and reports conflicts instead of overwriting values that were
changed again since, unless forced. Undoing an action needs permission to run
it (an action renamed or removed since can't be undone), and only restores the
fields the action changed on its record: side effects such as sent emails or
external calls are not undone. Reverts run the model's `clean()`, as a PATCH
does. Deleted records can also be restored directly
(`POST /api/v1/<TYPE>/<pk>/restore/`).

A record's change history (`GET /api/v1/<TYPE>/<pk>/history/`, the History
tab, MCP `get_record`'s `changelog`, the assistant's `get_changelog`) needs the
`view_changelog` permission as well as seeing the record: it shows old values
and who changed what. Syncs through `update_or_create_external` log only
when something changed.

The lists of change log entries, notes, external ids and work logs
(`GET /api/v1/CHG/`, `FEI`, `EXT` and `WLG`, which the Inbox reads too) follow
the record each entry is about; for a note, the record whose feed it is. The
rule is those models' own `CrudKitSettings.get_authorized_queryset`, built on
`crudkit.authorization.about_viewable_records`:

- a type the person may not view: none of its entries;
- a type without row rules: all of them;
- a type with row rules (or that the person only sees through `owner_access`):
  those whose record is in that type's authorized queryset.

Notes and work logs also follow the record's
[restricted activity](#restricted-activity).

It is one filter in the query, so pagination and counts stay right. A query
before it asks which types the entries are about, and only those types' rules
are applied, so types with no entries cost nothing. An entry
about no record, or about a record that was removed from the database when its
type has row rules (there is no row left to apply them to), is for superusers
only. Entries about a removed record of a type without row rules stay visible
to whoever may view that type, as the record would be. A change log entry about
a note or work log follows that one's record, including its restricted
activity. The list and detail of change log entries also leave the fields the person may not see out of `field_changes`, as the History
tab does.

## Performance checks

A row rule runs on nearly every request, and one that is slow with a project's
own types is easy to miss. One test class checks them:

```python
from django.test import TestCase

from crudkit_api.testing import PerformanceChecks


class PerformanceTests(PerformanceChecks, TestCase):
    pass
```

It makes sample rows of every record type, opens each type's list, record,
metadata, live-update check and MCP reads, as well as search, the dashboard, a
feed and the timer, and prints what they cost. It fails when a view takes too
many queries, has too many `SELECT`s in one query, takes seconds, or takes more
queries with more rows. It looks as two people, one with every permission and one
with only the standard ones, so that row rules apply.

Nothing needs setting up, but a project can override:

- `sample_values`, for fields whose values can't be made up (a check constraint,
  say): `{"crm.Task": {"priority": 1}}`. The table names the types it could make
  no rows of; they are still opened, empty.
- `make_people`, when row rules need more than permissions, e.g. a manager.
- `limits`, by view or kind of view: `{"list TSK": Limit(queries=40, selects=20, seconds=2)}`.
- `views`, to add its own: `{**super().views(), "report": lambda user, index: ...}`.

Sample rows are made with `bulk_create`, so no `save()` or signal runs for them.

## Importing from a spreadsheet

Every list's actions menu offers **Import…** (`/<TYPE>/import`): upload an
Excel workbook (`.xlsx`, first sheet) or a CSV file whose first row names the
columns. Columns go into the field with that name or label. The person can
change that and preview the result before anything is saved. The page
re-runs the same `POST /api/v1/<TYPE>/import/` with `dry_run` on every change.

Each row goes through the same serializer, `clean()` and permission checks as a
REST create or PATCH (`crudkit_api.imports`, on top of
`crudkit_api.services`). Cells are read the way a person would type them:

- Linked records: give the ID (`AUT7`) or, when the type has a name field, the
  name. Only records the person may view are found.
- Choices: give the value or its label.
- Yes/no fields: `yes`/`no`, `true`/`false`, `1`/`0` or `x`.
- Dates: Excel dates or ISO text.

The whole import runs in one transaction. A preview rolls back and so does an
import with any bad row, so nothing is half imported. The person sees every
problem by row and column first. A successful import is one change set
labelled "Imported from <file>", so it can be undone in one go, and agents
react to it as to any other write. The commit is reported as a task with a
progress bar (see [Progress of long-running actions](#progress-of-long-running-actions)).
`CRUDKIT_IMPORT_MAX_ROWS` caps the rows (default 5000).

Existing records can be updated instead of duplicated. An import can match
rows on:

- the record's ID;
- any unique field;
- the fields a model lists for this:

```python
class Lead(BaseCrudKitModel):
    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        import_match_fields = ["email"]
```

Text is matched ignoring case. A key that matches several records is an
error. The import can update matches and create the rest, only update matches,
or skip matches. An update writes only the cells that are filled in, so a blank
cell never clears a value, and a row that changes nothing is not logged.
Importing needs the add permission, and updating also needs the change
permission on each matched record. The metadata endpoint lists a type's
`import_match_fields`.

## Approvals

Some changes should only happen once a person has agreed to them. A model
declares which:

```python
class Invoice(BaseCrudKitModel):
    @crm_action("Send reminder", requires_approval=True)
    def send_reminder(self, request): ...

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        approval_fields = ["amount", "due_date"]
```

`crudkit.authorization.requires_approval(model, action=None, fields=None)`
answers whether running `action`, or writing any of `fields`, needs approval.
The rule binds MCP clients and agents only: people using the UI or the REST
API are the approvers, so they run these actions and edit these fields
directly (the UI marks such actions with a shield). Over MCP with the `write`
scope, such a write is filed as a proposal instead of made; with the
`propose` scope every write is. Undoing a change set is held to the same rule:
if it touches an approval field or the effects of an approval-required action,
`undo` and agents only propose it
(`crudkit_api.services.revert_requires_approval`). `describe_types` reports
`requires_approval` per action and the type's `approval_fields`. The assistant
sidebar already proposes every change. Agents running without a person (source
`agent`) must call `requires_approval()` before writing and propose instead.

A proposal is an `AssistantProposal` (TYPE_ID `ASP`, in `crudkit_assistant`):
its `kind` (`action`, `patch`, `create`, `note`, `revert`), a `payload`, the
`target` record (for a create, the new record once confirmed), `source`
(`assistant`, `mcp`, `agent`) and `client`, and `status` (`pending`,
`confirmed`, `skipped`, `failed`). Users see and decide the proposals they
created, whether or not they have the Django permissions on `ASP`
(`owner_access`); superusers see all. A proposal can't be edited once filed
(its `clean()` refuses), and its target must be a record its creator can see. The Inbox's Proposals tab lists the
pending ones, sidebar and MCP alike, and the Inbox menu item counts them.

Confirm and Skip are the `confirm` and `skip` actions
(`POST /api/v1/ASP/<pk>/action/`), and the sidebar's buttons call the same
code, so a proposal decided in one place is decided everywhere; deciding is
atomic, so two Confirms (two tabs, the Inbox and the sidebar) apply it once
and the second gets 409. Confirming checks that both the confirming user and
the proposal's creator may make the change (add permission for a create,
change permission on the target otherwise), so a proposal never does more
than whoever filed it could. It runs through the same services as the REST
API and is logged as its own change set attributed to the proposal's `source`
and `client`, so it can be undone like any other change. Proposals may only
target types exposed to the assistant: not CrudKit's own proposals, runs,
change log or notes.

## Forms and the assistant

When the user has a create or edit form open (the `/<TYPE>/create` and
`/<CK-ID>/edit` pages, or an inline-create modal over them), the sidebar
reports it in the `[Screen]` block as `Open form`, with the values typed so
far; with nested modals it is the innermost one. Instead of proposing, the
assistant can then fill it in: `fill_form(fields)` sets fields in that form
and `open_create_form(type, fields)` opens a new create form, pre-filled (or
fills the create form of that type already open). Both validate like the
propose tools (field names, choices, foreign keys the user can see, add or
change permission), then send `form_fill` / `form_open` over the socket; the
browser applies the values through react-hook-form and outlines the filled
fields for a moment. Nothing is saved: the user reviews the form and clicks
Save or Create, which is an ordinary REST write. These tools are chat-only;
background agents don't get them. Opening a form over one with unsaved
changes asks the user first.

## Agents

An `Agent` (TYPE_ID `AGT`, in `crudkit_assistant`) is a set of saved
instructions that the assistant carries out in the background. Its `trigger` is
one of:

- `record_created`: a record of `model_type` was created.
- `record_changed`: a record was changed. When `watch_fields` is set, only
  changes to those fields count.
- `schedule`: `hourly`, `daily` or `weekly` after its last scheduled start (an
  interval, not a day or time of day), over the records of its view. Capped
  runs take the records the agent worked on longest ago first.
- `manual`: only when started by hand.

A `view` limits the agent to the records in that saved view, resolved as
`run_as`, the user whose permissions the agent has.

Triggers come from `ChangeLog` entries, so an agent reacts to every logged
write: the REST API, MCP, the assistant, actions and external syncs. Plain ORM
saves in project code are not logged, and so do not trigger agents. A record
with a run already queued isn't queued again, and a failing trigger is logged
without failing the write. Changes made by agents (source `agent`) never
trigger agents, and starting runs ("Run now", "Dry run") and "Revert this run"
are approval-required actions, so agents can't set each other off. Agents only
work on types exposed to the assistant, and get CrudKit's own tools only, not
a model's `assistant_tools`. Scheduled agents need the host's Celery beat to run
`crudkit_assistant.tasks.run_scheduled_agents`; see `backend/README.md`.

Each run is an `AgentRun` (`AGR`) on one record. The assistant reads the
record with its usual tools, together with the AI context for the type and the
agent's instructions, and acts only through proposals:

- **Propose mode** (the default) files the proposals with source `agent` and
  the agent's name as client. They wait in their owner's Inbox.
- **Auto mode** applies right away, as `run_as`, every proposal that doesn't
  need approval (see [Approvals](#approvals)), all in the run's change set.
  "Revert this run" undoes that change set, notes included.
- **Dry run** ("Dry run on latest matching record") saves nothing. The run's
  preview lists what the agent would have proposed.

Two guards cap the work: `max_records_per_run` and `max_runs_per_day`. After 3
failed runs in a row, the agent disables itself and says so on its feed;
re-enabling it resets the count.

Agents and runs belong to whoever created the agent: others don't see them,
and superusers see all of them. `run_as` defaults to the creator, and only
superusers may change it, or change what an agent that runs as someone else
does (its owner may still disable it); edits, merges and reverts are all held
to this. The agent's behaviour fields are `approval_fields`,
so MCP clients and other agents can only propose them. Users can ask the
sidebar for an agent ("every week, flag at-risk customers"): it proposes
creating one.

## Interactive tools

Projects can also ship dedicated interactive tool pages: a pricing calculator,
for example. These are registered in `CRUDKIT_ARTIFACTS` and run in isolated
frames, with named backend operations executed as the current viewer. They can
read data, prepare an unsaved create form, or request a confirmed write. A
tool made for a kind of record is also offered on each such record's page. See
[Interactive tools](interactive-tools.md) for authoring and the security boundary.

## The frontend config contract

The built SPA shell (`index.html`) is served as a Django template by
`crudkit_frontend`. Exactly two placeholders survive the Vite build (enforced
by `frontend/scripts/postbuild.mjs`):

- `{{ csrf_token }}` — rendered into `<meta name="csrf-token">`.
- `{{ crudkit_config_json }}` — the `CRUDKIT_FRONTEND_CONFIG` setting, plus
  `default_currency` from `CRUDKIT_DEFAULT_CURRENCY` and `crudkit_version`
  (the installed package version), rendered as JSON into `<script id="crudkit-config" type="application/json">` by the
  `crudkit_frontend.context_processors.crudkit_config` context processor.

At startup the SPA parses that script tag (`frontend/utils/appConfig.ts`) and
merges it over defaults: `app_name`, `org_name`, `logo_url`, `brand_color`
(any CSS color; replaces the blue accent — buttons, selection, focus rings —
in both themes), `auth_mode` (`password` or `saml`), `storage_prefix`,
`conversation_link_pattern`, `default_currency`, `crudkit_version` (shown under
the logo in the icon rail).
Branding is therefore a runtime concern of the host project — nothing is
compiled into the bundle.

Set `CRUDKIT_FRONTEND_LOGIN_REQUIRED = True` to redirect anonymous users to
`LOGIN_URL` instead of serving the shell; by default the shell is public and
the SPA authenticates against the API (JWT via `/api/v1/token/`, or session
auth).
