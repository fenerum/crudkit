# Changelog

## Unreleased

Security. Upgrade if people who may save views should not see every field, or if you
use `restricted_fields`. Reported by [@kta1kri](https://github.com/kta1kri).

- Saved view filters could ask about values the person may not see, including restricted
  fields and the password hashes of users. Filters are now checked when a view is saved and when it is
  opened: only model fields and a fixed set of lookups, only CrudKit types the person may view, no
  hidden fields, and linked records hidden by a row rule never match. See "What a filter may ask" in
  `docs/concepts.md`.
- The same check now covers `_order_by`, filtering by query parameter, and search through
  `search_fields` of linked records. Change log entries can't be filtered or sorted by `field_changes`.
- Merging and reordering refuse fields the person may not change, and merging only takes editable fields.
- Values prefilled through the address (`allowed_prefills`) skip fields the person may not change and
  linked records they may not view.
- Other places that gave away fields the person may not see: the conflicts of a blocked undo, error
  messages of dependent fields, and the assistant's related records and names of linked records. Imports no longer
  match linked records by a hidden name.
- An agent can't watch a field the person it runs as may not see, and changes to only such fields don't start it.
- AI fields are written without `Restrict.view` fields, since everyone reads the result. **May need a
  change:** a model whose AI fields need them writes its own `get_ai_context()`.
- **May need a change:** a saved view with a filter that is no longer allowed is refused with "You may not
  filter by ...". That is the case for `regex`, keys inside JSON fields, paths through models that are not
  CrudKit types (`owner__groups__name`), and filters neither the viewer nor the view's author may see, which includes a
  deactivated author. Save the view again as someone who may, or change the filter.

## 0.12.2 (2026-12-11)

- Fix change log entries, notes, external ids and work logs (`CHG`, `FEI`, `EXT`, `WLG`) getting
  slower with every type whose row rule calls `about_viewable_records`: each such type multiplied
  the cost of all of them, up to seconds per list and per live-update check. The rule now only
  follows the types the entries are really about, and checking one record only follows that
  record. Who sees what is unchanged. (#109)
- Lists read the records their rows are about, and check who may view the records they link to, in
  one query per type instead of one per row: change log entries, notes, external ids and work
  logs, and lists with links to types with row rules. So do MCP `list_records` and `get_record`. (#109)
- New `crudkit_api.testing.PerformanceChecks`: a project that adds
  `class PerformanceTests(PerformanceChecks, TestCase): pass` to its tests finds out when one of its
  record types makes a list, record, live update, search or MCP read slow. CrudKit runs the same
  checks on itself in CI. (#109)
- Work logs follow `restricted_feed`, as notes do: the time tracked on a record is hidden from
  people who may not see its activity, and starting a timer on it is refused for those who may
  not add to it. (#109)
- A record page's related tables leave out the columns the person may not see, instead of showing
  the field's raw name and `[undefined]`. The Edit button, Delete in the actions menu and the
  tables' delete icons are only there for people who may change or delete that type. (#109)

## 0.12.1 (2026-12-11)

- Board (kanban) cards deep in a long column can be dragged straight across to
  another column: every column now reaches the bottom of the board, so there
  is somewhere to drop at any height. The page stays where it was after the
  drop instead of jumping back up to the card's new spot, so several cards can
  be moved in a row. (#106)
- Records can be read and upserted by the ID an outside system gives them:
  `GET`, `PUT` and `PATCH /api/v1/<TYPE_ID>/external/<system>/<id>/`. A write updates the record
  linked to that ID (200), or creates one from the body and links it (201, with `Location`), so
  an integration needs no lookup first and makes no duplicates. `PUT` needs every required field;
  `PATCH` needs only the fields it changes on an existing record, and every required field to
  create one. Updating needs `change` on the type and the record, creating needs `add`; a record
  the person may not see is not found, never duplicated. Field access, dependent fields and
  `clean()` apply as for any create or update. Sending what is stored already writes and logs
  nothing. An ID linked to a deleted record is moved to the new one. Two requests racing to
  create the same ID: the second gets 409. (#103)
- Project-defined interactive tools at `/tools/<slug>`, registered through
  `CRUDKIT_ARTIFACTS`. Self-contained HTML runs in an isolated frame and can
  call named backend operations as the viewer, prepare unsaved create forms,
  and request validated, confirmed writes with ordinary history and undo.
  A tool can declare `record_types` to be offered on those records, as a tab
  and a menu entry, and reads the record it was opened for from
  `crudkit.context.record`.
  Includes a live book-pricing calculator in the demo. See
  [interactive tools](../docs/interactive-tools.md) for authoring and trust limits. (#104)
- New `CrudKitSettings.restricted_feed` (`Restrict.view` or `Restrict.edit`, default `None`): a
  record's notes and feed entries only some people may read or add to, while the record stays
  visible to everyone who may see it, e.g. HR notes on an employee in a company directory.
  `migrate` creates `<app>.view_<model>_feed` and `<app>.change_<model>_feed`, checked with
  `user.has_perm`, so groups and auth backends apply and superusers see everything. Reading
  follows from `FeedItem`'s row rule: the feed, the Inbox, MCP `get_record`'s feed, the
  assistant's `get_feed`, change log entries about notes and realtime hints. Adding is refused
  without the change permission: notes through the API (bulk edits included), feed entries
  through `?from_object=`, MCP `add_note` and the assistant's note proposals. The metadata
  carries `can_view_feed` and `can_add_notes`, and the SPA hides the feed and composer to match.
  System check `crudkit.E007` reports an invalid value. No migration. Models that don't set it
  behave as before, except that the SPA no longer shows the feed or the note form to people
  without permission to view or add feed items, whom the API already refused. (#107)
- `about_viewable_records` takes `feed_action`: a project model that is part of a record's
  activity (tasks on a record, say) passes its row rule's `action` to follow `restricted_feed`. (#107)
- Fix `update_or_create_external` raising `TypeError` when called with only a system and an ID.
  A record it creates is created by the system user unless `created_by`/`updated_by` are passed.
  (#102)

## 0.12.0 (2026-11-30)

- New `crudkit_skill` management command: writes a skill for coding agents (Claude Code and
  others) into the project, `.claude/skills/crudkit/SKILL.md` by default, `--dir` for another
  folder. It covers what CrudKit generates, adding a record type, `CrudKitSettings`, actions,
  field classes, setup and the usual mistakes, and matches the installed version. The same
  skill installs as a Claude Code plugin from this repository's marketplace, or with
  `npx skills add`. (#100)
- Change log entries, notes, external ids and work logs (`CHG`, `FEI`, `EXT`, `WLG`, and so the
  Inbox) are only listed for records the person may view: none for a type they may not view,
  all for a type without row rules, and for a type with row rules those about records in its
  authorized queryset. Filtered in the query, so pagination and counts stay right. Entries about
  no record, or about a removed record of a type with row rules, are for superusers only. The
  change log list and detail also leave the fields a person may not see out of `field_changes`.
  Previously anyone with `view_changelog` could read every entry, old values included.
  Behaviour change: these lists return fewer rows for people with row rules or without view
  permission on some types. (#99)
- New `CrudKitSettings.mcp_exclude_fields`: fields never given to MCP clients, the in-app
  assistant or agents, whatever the person may see (superusers too), while the app still shows
  them to whoever may see them. MCP reads, search, aggregates and `get_record`'s change log
  leave them out; filtering, sorting and grouping by them, writes, proposals and undo of a
  change to them are refused. The assistant's record tools, `default_ai_context()` (and so AI
  fields) and the `[Screen]` block leave them out too. Built on the restricted-field checks
  through `crudkit.field_access.for_ai()`, a context manager project code can use as well. New
  system check `crudkit.E006` for unknown names. The `[Screen]` block now also drops typed form
  values and list filters on restricted fields the person may not see, and an undo proposal
  that would write a field the person may not change is refused when it is made, not only when
  it is confirmed. (#99)
- Saved views on record types a person may not view are left out for them (menu, command
  palette, `_view=`, MCP and the assistant), and so are others' workspaces whose views are all
  left out. Opening such a view is now "not found" rather than a permission error. (#99)
- A linked record (a forward foreign key, serialized nested in the REST API, MCP `get_record` and
  the assistant) is only shown in full to people who may view it, by its model permission and
  row rules; anyone else gets `{"id": "<CK-ID>"}`, which the SPA shows as the bare ID without a
  link. Previously the whole related record was included whatever the person's permissions.
  `User` foreign keys are unchanged. (#99)
- New `crudkit.backends.ObjectPermissionBackend`: opt in through `AUTHENTICATION_BACKENDS` (after
  `ModelBackend`) and `user.has_perm("<app>.<action>_<model>", obj)` answers for a CrudKit record
  from the same model permissions, owner access and row rules the app applies
  (`crudkit.authorization.has_object_permission`). Without an object, or for a permission that
  doesn't name the record's model, it says no and `ModelBackend` answers as before. (#99)

## 0.11.1 (2026-11-28)

- Fix the active workspace's icon jumping in the rail: its label stays in place and only the
  background marks it as active. (#96)
- A feed entry's submit button (Send, Add call, ...) shows in the composer's tab bar again,
  besides the one below the form. (#97)

## 0.11.0 (2026-11-27)

- A light, dense, monochrome design is now the default look. Dark stays one click away and a
  stored choice is kept. One blue accent, zinc neutrals, borders instead of shadows, square
  status badges, and dense lists with mono right-aligned numbers. The `brand_color` hook still
  replaces the accent in both themes. Roboto and Roboto Mono ship self-hosted in the wheel
  (OFL-1.1), so the app no longer requests Google Fonts. Existing theme token names are
  unchanged; new ones are `--link`, `--accent-bg`, `--bg-selected`, `--bg-overlay` and
  `--fg-on-accent`. (#93)
- A new shell. An icon rail on the left holds Home, "All" plus one item per workspace, New
  workspace, Search, and the Inbox with a count of pending proposals; it replaces the
  workspace picker in the sidebar header. The sidebar lists the chosen workspace's views and
  can be collapsed, staying collapsed after a reload. List pages get their own header with the
  title, record count, Actions, New, the saved views as tabs, search and refresh. On narrow
  screens the assistant and then the sidebar open over the content, and record lists scroll
  sideways instead of squeezing their columns. (#93)
- Fix all of a model's views being highlighted at once in the sidebar. (#93)
- Workspace and view icons are picked from a dropdown of the icons the SPA can draw (new
  `crudkit.fields.IconField`, choices in `ICON_NAMES`; growing the list needs no migration).
  A workspace without an icon shows its initials in the rail; views get an optional `icon`
  shown in the sidebar instead of their layout's. Migration `0009_icons` adds `View.icon` and
  clears workspace icons the list doesn't offer, so those show initials until one is picked. (#93)

## 0.10.0 (2026-11-23)

- Add restricted fields: fields only some people may change, or even see, guarded by
  ordinary Django permissions, so roles are Django groups. Declare them with
  `CrudKitSettings.restricted_fields = {"special_terms": Restrict.edit, "margin": Restrict.view}`
  (`from crudkit.field_access import Restrict`). `migrate` creates
  `<app>.change_<model>_<field>`, and `view_...` for `Restrict.view`, to hand out like any
  other permission. Checks use `user.has_perm`, so superusers always have every field. The
  REST API, metadata, search, filters, history, undo, bulk edits, imports, MCP and the
  assistant all follow them: hidden fields are left out, read-only ones come back with
  `editable: false` and `role_restricted: true`, and changing them is refused. Sending a
  read-only value back unchanged is fine. The SPA drops hidden columns from shared views and
  layouts. System check `crudkit.E005` reports a wrong declaration. No migration. (#91)
- Let fields depend on other fields of the same record. `CrudKitSettings.dependent_fields =
  {"lost_reason": DependentField(when={"stage": "lost"}, required=True)}` makes a field apply
  only while other fields hold given values (hidden in forms and on the record page otherwise,
  and cleared on save), required while it applies, narrow its choices by another field
  (`options_from` + `options`), or only accept linked records that share a value with this one
  (`match`, e.g. a ticket of the deal's own customer; the picker filters to those). Every save
  through the app enforces the rules: forms, the REST API, bulk edit, import, MCP, the assistant,
  merge and undo. The metadata gains `depends_on` per field. System check `crudkit.E004`
  reports a wrongly declared rule. The demo shows a reading's finished date once it is finished.
  Declared in code, so no migration. (#90)
- Bulk edit now gives a skipped record's reason as plain text when the record's own validation
  refused it, instead of the raw error structure. (#90)

## 0.9.1 (2026-11-17)

- Fix a record of a type that extends another (multi-table inheritance) being named with the
  parent type's letters where another record links to it generically, such as a row in the
  activity feed. The feed tells an entry's kind from those letters, so an entry of an extending
  type, such as an email that extends a message, showed as a plain "posted" row without its
  fields, icon, wording or Reply. Generic links now carry the record's own letters, as its
  own `id` already did. (#88)

## 0.9.0 (2026-11-17)

- Let a project add its own kinds of entries to a record's feed, such as a logged call, a
  meeting or a sent email. `CrudKitSettings.feed_entry = FeedEntry(...)` on the entry's model
  says which fields the composer asks for and the feed shows, its icon and wording, an action
  to run once it is created (such as sending), which record types offer it, and whether it
  takes replies and files. The composer gets a tab for each kind next to Note, and creating
  with `?from_object=<CK-ID>` puts the new record on that record's feed. Its feed row follows
  the record: undoing or deleting it takes the row out. The metadata gains `feed_entry` and,
  for the requesting user, `feed_entries`. System check `crudkit.E003` reports a wrongly
  declared one. The demo logs calls and sends emails with files attached.
  **Breaking:** the feed no longer has a built-in Email tab, email or AI-suggestion rows, or
  the disabled Call tab, and no longer guesses icons and wording from model names.
  **Upgrade:** declare `feed_entry` on your email model and on the other models your feed
  shows (`compose=False` for those that only arrive from integrations); read `reply_to`
  instead of `reply_to_message` in `from_query_params`; give attachment models defaults for
  their required fields besides the link, the file, `filename` and `content_type`.
  `from_object` and `reply_to` must now name records the person can see.
  `FeedItem.get_content()` now asks any related record that has a `get_content()`. (#85)

- Celebrate milestones with confetti. The new `CrudKitSettings.celebrate`, e.g.
  `{"status": ["won", "closed"]}`, makes any write that moves a record into one of those
  values answer with `X-CrudKit-Celebrate: 1`. The SPA then plays a short confetti burst,
  unless the person prefers reduced motion. This covers edits, board drags, bulk edits,
  imports and actions. Undo and re-saves never celebrate. A `@crm_action` can also
  celebrate by answering `{"celebrate": true}`. (#84)

- Numbers in lists and read-only fields are grouped in thousands with the browser locale's
  separators, and number columns line up on the right. (#86)

## 0.8.0 (2026-11-03)

- Import records from a spreadsheet. Every list's actions menu offers "Import…", which
  opens `/<TYPE>/import`. There you upload an `.xlsx` or `.csv` file, match its columns to
  fields and preview every row before saving. The import is all or nothing and is one change
  set, labelled "Imported from <file>", so one Undo removes it. Linked records can be given by
  ID (`CUS12`) or by name. Choices can be given by label. Existing records can be updated,
  only updated or skipped when they match on their ID, a unique field or a field listed in
  the new `CrudKitSettings.import_match_fields`. Blank cells never clear a value. The commit
  shows as a task with a progress bar. The endpoint is
  `POST /api/v1/<TYPE>/import/` (multipart; `dry_run` previews). It needs the add
  permission, plus change for updates. The model metadata lists `import_match_fields`.
  `openpyxl` is now a dependency of the `api` extra. `CRUDKIT_IMPORT_MAX_ROWS` caps the rows
  (default 5000). (#80)
- `crudkit_api.services.create_object` and `patch_fields` take a ChangeLog `label`, and
  `patch_fields` takes `skip_unchanged`. (#80)

- Change many records at once. `POST /api/v1/<TYPE>/bulk/` sets the same fields on, deletes,
  or runs an action on up to 500 selected records. Records the person may not touch, or that
  fail their own checks, are skipped and named; the rest change together as one change set,
  so one Undo reverses them. An action run on many records shows one progress bar. In the
  SPA, the list's selection bar gains a select-all-on-page checkbox, Clear, Edit field, Run
  action and Delete, and shows from one selected record (Merge still needs two). Model
  metadata gains `can_change` and `can_delete`. `crudkit_api.services` gains `bulk_patch`,
  `bulk_delete`, `bulk_action`, `bulk_apply` and `delete_record`. (#81)

- Progress bars for long-running actions. An action calls `crudkit.jobs.progress(done,
  total)` and the person who ran it sees the bar move live, in a task tray on every page and
  on the record. `jobs.hand_off()` plus `jobs.resume(job_id)` carry a task on in a Celery
  task. Tasks are stored as `Job` (TYPE_ID `JOB`, migration `crudkit.0008_job`), visible only
  to the person who started them, and pushed over `ws/changes/` to that person alone. The
  action endpoint's answer, and MCP/assistant action outcomes, carry the task id as `job`.
  `crudkit_api.services.perform_tracked_action` returns the action's answer with its task. (#79)

## 0.7.0 (2026-10-27)

- Merge moves everything that points at a merged record to the one kept: every reverse
  foreign key, whatever its `on_delete`, and every generic foreign key (feed items, external
  ids, work logs, a project's own GFKs). The change log stays with the merged record. Before,
  only feed items and external ids moved; SET_NULL and PROTECT rows stayed on the deleted
  record without an error, because the guard (a delete collector dry run) only saw CASCADE
  children. Those children used to block the merge and now move too. Anything still pointing
  at the merged record afterwards (a one-to-one, many-to-many rows) fails the merge with a
  ValidationError naming the relation, and the merge rolls back. A project's
  `delete_and_merge_with` overrides that only repoint foreign keys can be deleted. (#75)

Fixes for the open bugs the behaviour spec recorded (#77). Bad input is now refused with a
400 instead of a 500:

- Foreign key fields check what they link to. A missing id is refused as "not found" and
  keeps the old link (it used to clear the link silently). An id of the wrong type is
  refused (it used to crash). A record the person may not view is refused as "not found",
  as generic links already were. Links to non-CrudKit models such as users only check that
  the row exists, so setting an owner still doesn't need permission to view users.
- `?_fields=` naming a field the type doesn't have is refused, naming the field.
- Merging with no duplicates, or across record types, is refused.
- An action that returns nothing answers `{}` instead of crashing. The run is still logged.
- Starting a second running timer through the API is refused ("already tracking time")
  instead of hitting the database constraint.
- Model metadata no longer lists hidden reverse relations (`related_name="+"`).
- Searching everything for a child type's id (e.g. an URG id) finds the record once, as its
  own type, instead of again as its parent type.
- Money fields report `amount_default_currency: null` when there is no exchange rate,
  instead of the unconverted foreign amount. The read-only field then shows just the amount.
  `format_amount` returns "N/A" when the record's own `amount` is empty instead of crashing.
- `set_exchange_rate` refuses a rate that overlaps an existing one and a rate that isn't a
  number.
- Deleting a record through the app sets "updated by", so history and live updates name the
  person who deleted it.
- An AI foreign-key answer that isn't a record id leaves the field empty instead of failing
  the whole AI job.

- The behaviour spec: plain-language Gherkin scenarios for every public behaviour, run with
  pytest-bdd, with a coverage guard in CI that fails on untagged surface. (#76)

## 0.6.5 (2026-10-21)

- MCP clients and the assistant can ask questions without fetching every row. New read tool
  `aggregate_records` counts, sums, averages or takes the min/max of a type's or saved view's
  records, grouped by up to two fields or date periods (`group_by: ["created_at:month"]`),
  with foreign key groups labelled. `list_records` and `get_record` take `fields` to return
  only the named columns (`get_record` then only includes `feed`/`changelog` if named), and
  the tool descriptions steer the AI to use both. Filters gain `<field>_from`/`<field>_to`
  for numbers, `<field>_isnull`, and list values matching any of them. `describe_types(type)`
  reports `columns` and `aggregatable` fields. (#73)

## 0.6.4 (2026-10-13)

- The browser tab title on a saved view shows the view's name instead of its id, prefixed
  with the badge count when the view has `show_badge_in_menu`. (#69)
- Saved views get `badge_filters`: extra `[field, comparator, value]` filters applied on top
  of the view's own filters, only for the menu badge and tab-title count. For example, a view
  of open chats can count just the unread ones. The list API applies them when `_badge` is
  passed alongside `_view`, and the view form edits them with the filter builder. Needs
  migration `crudkit.0007_view_badge_filters`. (#70)
- Create and edit forms show each field's `help_text` as a line under the field. It was only
  a placeholder before, so it disappeared once the field had a value. The email composer
  shows it as the field's hint. (#71)

## 0.6.3 (2026-10-08)

- The assistant can work in forms. With a create or edit form open (page or inline-create
  modal), it sees the form and what has been typed so far, and `fill_form` fills in fields
  for the user to review; `open_create_form` opens a new create form pre-filled (e.g. "start
  a reading for Kindred, high priority"). Filled fields are outlined briefly, and nothing is
  saved until the user clicks Save/Create. Chat only: background agents don't get these
  tools. The `[Screen]` block reports `/<TYPE>/create` and `/<CK-ID>/edit` as `create` /
  `edit` routes. (#66)
- Fix: a chat turn on a model with `CrudKitSettings.assistant_tools` no longer fails with
  `TypeError`; the per-model tools are passed to the agent as a toolset. (#67)

## 0.6.2 (2026-10-01)

- The assistant and agents can find the records that point at a record (association rows,
  children): `describe_object` lists them under `related` with their counts, `get_related`
  accepts the relation's accessor name, related name or TYPE_ID and names the valid relations
  when it can't match, and leaves out soft-deleted rows. The default `get_ai_context()` shows
  a foreign key's id next to its label (`case: Refund missing (CAS12)`), so the assistant can
  follow it. Agents previously guessed relation names and concluded there were none. (#64)
- Workspace views in the sidebar get a colored dot like My Views instead of the grid icon.
  (#63)

## 0.6.1 (2026-10-01)

- Kanban card order persists: when a kanban view's `order_by` is a numeric field (e.g.
  `sort_order`), dropping a card renumbers its column in that field through the new
  `POST /api/v1/<TYPE>/reorder/` (`{"field", "ids"}`; needs change permission, one change
  set). Without such a field, a card dropped within its own column snaps back instead of
  showing an order that's lost on reload. (#60)
- Search by CRM ID. Every model's list search (`_q`), the global `/api/v1/search/`, FK
  pickers, the MCP `search`/`list_records` tools and the assistant now match a record's CK-ID
  exactly and case-insensitively (`cus123` finds `CUS123`), alongside its `search_fields`.
  Models without `search_fields` are now included in global search (ID matches only), and a
  list search on them no longer returns every row. A `TYPE:` scoped search with a second colon
  no longer errors. (#56)
- `CRUDKIT_FRONTEND_CONFIG["brand_color"]` (any CSS color) replaces the indigo accent across
  the UI in both themes. The sidebar logo no longer sits on an accent-colored tile; `logo_url`
  is shown as-is. (#61)

## 0.6.0 (2026-09-29)

- Hardening of proposals, undo and agents (#58):
  - A filed `AssistantProposal` can't be edited (its `clean()` refuses, so a REST PATCH
    returns 400), and Confirm checks that both the confirming user and the proposal's creator
    may make the change. Previously a user could rewrite their own pending proposal to target
    any record and have a superuser confirm it.
  - Confirm and Skip are atomic: two at once apply a proposal once; the second gets 409.
  - Generic relation fields (`target`, `parent_object`, `related_object`) only accept records
    the requesting user can view, and answer 400 (not 500) for unknown ids.
  - Undoing a change set that touches an approval field or an approval-required action needs
    approval: MCP `undo` with the `write` scope proposes it, and agents leave it pending
    (`crudkit_api.services.revert_requires_approval`).
  - Only superusers may change what an agent that runs as another user does (its owner may
    still disable it); edits, merges and reverts all run the check. Agents may only be pointed
    at types exposed to the assistant (not CrudKit's bookkeeping; `CRUDKIT_MCP_MODELS` limits
    MCP only).
  - "Run now", "Dry run" and "Revert this run" are `requires_approval`, so agents and MCP
    clients can't start agents. Agent runs no longer load a model's `assistant_tools`.
  - `AIContext` fields are `approval_fields` (and `AIC` is `ai_exposed`); only the sidebar,
    not agents, is asked to propose edits to it. `model_types` must list known TYPE_IDs, and
    the rendered context is capped at `CRUDKIT_AI_CONTEXT_MAX_CHARS` (default 20000).
  - Proposal tools check foreign keys (the target must exist and be visible) and refuse
    read-only fields, instead of the serializer silently storing None or ignoring them;
    numeric choices are validated too. Proposals can't target CrudKit's own bookkeeping.
  - A record's change history needs `view_changelog` as well as seeing the record: the History
    tab, MCP `get_record`'s `changelog` and the assistant's `get_changelog`.
- Robustness (#58):
  - Many-to-many changes are logged (the sorted related ids before and after, in the current
    change set), shown in History, revertible with the usual conflict check, and matched by
    agents' `watch_fields`. Changes from the reverse side aren't logged.
  - Starting agent runs locks the agent's row, so concurrent triggers can't exceed
    `max_runs_per_day`.
  - `source`/`client` are documented as attribution only: an API client can present itself as
    the UI, so nothing authorizes on them (only `agent`, which no request can claim, changes
    behaviour).
  - The change log indexes from `crudkit 0004` are built by the new `crudkit 0006`, outside a
    transaction and `CONCURRENTLY` on PostgreSQL, so large change logs aren't locked for writes.
  - Agent triggers run as robust on-commit callbacks: a broken agent is logged and no longer
    fails the write that triggered it. A record with a queued run isn't queued again (runs
    stuck for over an hour don't count).
  - Scheduled agents are claimed atomically (overlapping beat ticks start them once), capped
    runs take the least recently worked-on records first, and the daily cap works with
    `USE_TZ = False`. Re-enabling an agent resets its failure count.
  - `update_or_create_external` logs only when something changed.
  - The MCP write limit no longer fails every write on a cache that stores nothing, and system
    checks report an invalid `CRUDKIT_MCP_WRITE_RATE` (`crudkit_mcp.E001`) and, with
    `CRUDKIT_MCP_WRITE_ENABLED`, a per-process cache (`crudkit_mcp.W001`).
  - Reverts run the model's `clean()` and report database errors as 400; concurrent reverts of
    one change set can't both pass; an action that deleted its record is logged as a delete;
    an action renamed since can't be undone (it can't be permission-checked).

- Background agents (`crudkit_assistant`, migration `crudkit_assistant 0005`). An `Agent`
  (TYPE_ID `AGT`) is saved instructions the assistant carries out without a person: when a
  record of its `model_type` is created or changed (optionally only when `watch_fields`
  changed, and only for records in its saved `view`), on an hourly/daily/weekly schedule, or on
  "Run now". By default it proposes changes for the Inbox; in auto mode it applies those that
  need no approval, as `run_as`. Each run is an `AgentRun` (`AGR`) with the summary, the
  proposals (the preview) and the change set it applied, which "Revert this run" undoes.
  "Dry run on latest matching record" shows what it would propose without saving anything.
  Guards: `max_records_per_run`, `max_runs_per_day`, and auto-disable after 3 failed runs in a
  row (noted on the agent's feed). Agents are triggered by ChangeLog entries, so plain ORM saves
  and changes made by agents don't trigger agents. Users see and edit their own agents and runs;
  `run_as` defaults to the creator and only superusers can change it. (#57)
  - Hosts add `crudkit_assistant.tasks.run_scheduled_agents` to `CELERY_BEAT_SCHEDULE` (every 5
    minutes) for scheduled agents.
  - The assistant has a new `propose_create` tool, so the sidebar can create records, agents
    included ("every Monday, flag at-risk customers"). `AssistantDeps` gains `source`, `client`,
    `agent_instructions` and `dry_run`; `AssistantProposal.apply()` takes an optional
    `change_set`, and `needs_approval()` tells whether a proposal needs a person.
  - New `CrudKitSettings.default_inlines`: inlines the detail page shows when no Layout exists
    (REST metadata `default_inlines`). New `CrudKitSettings.ai_exposed` lists one of CrudKit's own
    models in the MCP and assistant type listings (`Agent` sets it).
  - Notes added through the services layer (the assistant, MCP `add_note`, agents) are now logged
    as a ChangeLog create on the note, so undoing their change set removes the note.
  - SPA: agent runs show their summary and proposals; proposals and history entries from agents
    read "Agent: <name>".

- SPA: the "+" in a kanban column header opens the inline create modal, prefilled with the
  column's value; the modal is larger. (#55)
- Approvals. Models declare which changes need a person's approval:
  `@crm_action(..., requires_approval=True)` (the new keyword is optional) and
  `CrudKitSettings.approval_fields`; `crudkit.authorization.requires_approval(model, action, fields)`
  checks them. The rule binds MCP clients and agents; people in the UI and REST API are the
  approvers. REST metadata actions carry `requires_approval`, and the SPA shows a shield on them. (#54)
  - `crudkit_mcp`: a new `propose` OAuth scope (offered when `crudkit_assistant` is installed).
    The consent page is now a choice of Read only / Propose changes / Write directly (the last
    only with `CRUDKIT_MCP_WRITE_ENABLED`); the form field is `access` instead of the `write`
    checkbox, and tokens are granted `read`, `read propose` or `read write`. With `propose`, the
    write tools validate as before, then file a proposal and return
    `{"status": "pending_approval", "proposal": "ASP12"}`; `undo` proposes a revert. With `write`,
    approval-required actions and writes touching `approval_fields` are proposed too.
    `CRUDKIT_MCP_EXTRA_TOOLS` write tools need `write`. `describe_types` now reports `actions` as
    `{name: {"label", "requires_approval"}}` plus the type's `approval_fields`.
  - `crudkit_assistant`: `AssistantProposal` gets kind `create` (payload `{type, fields}`; the
    target is set once created), `source` (assistant, mcp, agent) and `client`; `session_key` may
    be blank (migration `crudkit_assistant 0004`). Confirm and Skip are `@crm_action`s
    (`POST /api/v1/ASP/<pk>/action/`), shared with the sidebar. A confirmed proposal is its own
    change set, logged with the proposal's source and client. Users see only their own proposals
    (superusers see all). `AssistantProposal.skip(user)` is now `mark_skipped(user)`. New
    `crudkit_assistant.proposals.create_proposal()`.
  - New `CrudKitSettings.owner_access`: signed-in users may view and change the rows they
    created without the Django model permission. `AssistantProposal` uses it.
  - `GET /api/v1/user/me/` reports `assistant.proposals`. New service `check_action()`.
  - SPA: a Proposals tab in the Inbox lists pending proposals from the sidebar and MCP clients,
    with Confirm and Skip; the Inbox menu item shows the pending count.
- AI context. New `AIContext` model (TYPE_ID `AIC`, migration `crudkit 0005`): markdown
  documents users maintain in the UI (ideal customer, why customers buy, tone of voice,
  playbooks), global or scoped to model types via `model_types`, with `active` and `order`.
  `crudkit.llm.ai_context(type_id)` renders the active ones, and every LLM feature reads it:
  the assistant's instructions carry the global documents and the ones for the type on
  screen, and AI fields get a "Company context" section in their prompt
  (`crudkit.ai_backend.process()` takes an optional `type_id`). The assistant proposes edits to
  these documents when the user teaches it something durable about the company. (#53)
- SPA: after a password login the SPA loads the full user profile, so the assistant appears
  without a reload. (#53)
- Undo and history. Every ChangeLog entry now records who made it and how: `action`
  (create/update/delete/restore/action/merge/revert), `source` (ui, api, mcp, assistant,
  agent, revert or system), `client` (the API `Client-Id` or MCP OAuth client), a `change_set`
  UUID shared by everything one request, tool call or confirmed proposal changed, and a
  `label`. Entry points set this with the new `crudkit.audit.audit()` context manager;
  outside one, entries are `system`. New ChangeLog fields and an index on the related object
  (migration `crudkit 0004`). (#52)
  - Deletes snapshot the deleted record's values and record the user who deleted it (it was
    the record's creator). `@crm_action` runs (REST and `services.run_action`), merges and
    `update_or_create_external` are now logged. File and image fields log correctly.
  - `ChangeLog.objects.create_from_objects()` takes optional `user`, `action` and `label`.
  - `GET /api/v1/<TYPE>/<pk>/history/` lists a record's changes grouped by change set;
    `POST /api/v1/changesets/<uuid>/revert/` undoes a change set (409 with the conflicts if
    the records changed since, unless `{"force": true}`; merges can't be reverted);
    `POST /api/v1/<TYPE>/<pk>/restore/` brings back a deleted record. Write responses carry
    the change set in `X-CrudKit-Change-Set`. New services `revert_change_set`,
    `restore_object`, `get_history`, `perform_action`.
  - SPA: a History tab on every record with per-change Revert, Undo in the toast after save
    and delete, and a Restore banner on deleted records.
  - `crudkit_mcp`: write tools return their `change_set`; a new `undo` tool reverts one;
    writes are limited per token by `CRUDKIT_MCP_WRITE_RATE` (default `"60/min"`).
  - `crudkit_assistant`: `get_changelog` returns each entry's change set; new
    `propose_revert` tool (a Confirm card, proposal kind `revert`, migration
    `crudkit_assistant 0003`); confirmed proposals can be undone from their card.
- `crudkit_assistant`: new `propose_bulk_patch` tool — one call drafts the same field change on
  up to 100 records, still one Confirm/Skip card (and permission check) per record, skipping
  records that already have the values. The prompt no longer asks for `get_object`, `get_feed`
  and `describe_object` on every record of a bulk change: the model reads the rows on screen (or
  `list_records`) and `describe_types(type)` once, so "set all of these to high priority" takes
  a few tool calls instead of three per record. (#51)
- `crudkit_assistant`: `describe_object` no longer fails on models with lazily translated
  `help_text`. (#50)
- Packaging: require `pydantic-ai-slim>=2.51` (the tested version); 1.x is incompatible with the
  assistant. (#49)

## 0.5.0 (2026-09-27)

- `crudkit_assistant`: the assistant is now a sidebar available on every page (toggle in the
  topbar or ⌘J / Ctrl+J), replacing the per-record floating window. The SPA reports what is on
  screen — open record and tab, or list type, saved view, search, filters, visible and
  selected rows — and each turn starts with a `[Screen]` block describing it; ids are re-read
  through the user's permissions. New read tools `search`, `describe_types`, `list_records`,
  `get_record`, `get_screen_rows`; record and propose tools take an optional `id` and default
  to the record on screen, so proposals can target any record the user may change.
  Conversations are saved (`AssistantConversation`, ASC, migration `0002`) and resume after a
  reload. The automatic briefing on connect is gone; the sidebar offers suggestions instead.
  Turns stream: the model's reasoning and reply appear as they are generated, and each tool
  call shows as a step ("Reading RDG3", "Drafting a change to RDG3") with a running timer,
  collapsing to "N steps · 38s" afterwards. Confirm/Skip apply immediately, also while a
  turn is running, and no longer start a model turn: the outcome is passed to the agent with
  the next message. "Confirm all / Skip all" resolves every waiting card (`confirm` takes
  `ids`).
  New WebSocket route `ws/assistant/` (the per-record route still works).
  **Breaking for custom `assistant_tools`:** `AssistantDeps` is now `user_id`, `session_key`,
  `screen`; `object_type_id`/`object_pk` remain as read-only properties derived from the open
  record. The user profile's `assistant` gains `enabled` — true only when `crudkit_assistant`
  is installed and an AI model is configured (`CRUDKIT_AI_MODEL` /
  `CRUDKIT_AI_MODEL_FACTORY`); the SPA hides the assistant otherwise. (#47)
- `crudkit_api`: new `crudkit_api.records` with the type descriptions, listing, saved-view and
  record reads the MCP tools used, now shared with the assistant. (#47)
- Demo: installs `crudkit_assistant` next to the realtime socket; set `DEMO_AI_MODEL` to a
  pydantic-ai model name to try the assistant. (#47)
- `crudkit_mcp`: `list_records` takes a saved `view` (VIW CK-ID) and returns its rows with the
  view's filters, ordering and columns applied; `describe_types` lists a type's views. Access
  follows the REST API's `_view`: the view must be public or the user's own, and the user must
  be able to view its type. (#42)
- `crudkit_api`: saved-view ordering moved out of `BasicFilter` into `get_order_fields` and
  `order_queryset` in `crudkit_api.filters`. (#42)
- `crudkit_frontend`: saved views get a visual filter editor instead of the raw JSON
  textarea — per-field value pickers (choices, yes/no, numbers, dates, related records),
  variables like "Current user" (`${user}`), and invalid filters highlighted in red and
  editable instead of breaking the form. (#43)
- `crudkit`: `View.clean()` rejects unknown filter comparators and entries that aren't
  exactly `[field, comparator, value]`, so they fail on save (400) instead of when the view
  is applied (500). (#43)
- `crudkit_frontend`: the sidebar shows the installed crudkit version (`crudkit vX.Y.Z`)
  at the bottom; exposed to the SPA as `crudkit_version` in the frontend config. (#41)
- `crudkit_frontend`: the command palette labels result groups with the type's name
  (`Companies (CMP)`) and adds a "Show all <type>" row when a type has more matches than
  shown, linking to its list filtered by the query. The search endpoint now returns one extra
  row per type (6, or 21 for a `CMP:` scoped search) so the palette can tell. (#44)
- Realtime change hints (new extra `crudkit[realtime]`; `crudkit[assistant]` now includes
  it): every save/delete of a TYPE_ID model sends `{model, id, action, by}` after commit to
  a new `ws/changes/` socket (saves only to users who may view that row; deletes without
  `id`/`by`), and the SPA invalidates the affected lists, details, menu,
  badges and worklog instead of polling. Polling and focus refetches only run while the
  socket is down. **Upgrade:** add `crudkit_api.routing.websocket_urlpatterns` to the
  project's ASGI `URLRouter`; it needs a shared `CHANNEL_LAYERS` (e.g. Redis) when running
  more than one process. Without a channel layer the socket closes (4503), and without the
  route the SPA gives up after three attempts; either way it keeps polling as before. (#45)
- `crudkit_api`: `crudkit_api.ws_auth.AuthenticatedConsumer` — the session-or-JWT-first-frame
  WebSocket auth, extracted from the assistant consumer. (#45)
- `crudkit_frontend`: the edit form no longer overwrites typed values when the record is
  refetched; it shows a "changed elsewhere — Reload" banner instead. (#45)

## 0.4.0 (2026-09-24)

- `crudkit_mcp` (new app, `crudkit[mcp]`): remote MCP server + OAuth 2.1 provider, moved from
  fenerum-crm. A fixed, type-parameterised tool set addressing records by TYPE_ID/CK-ID —
  `describe_types`, `search`, `list_records`, `get_record`, and — with
  `CRUDKIT_MCP_WRITE_ENABLED` and the `write` scope — `create_record`, `update_record`,
  `run_action`, `add_note`; all respecting model/row/action permissions. New settings `CRUDKIT_MCP_SERVER_NAME`, `CRUDKIT_MCP_WRITE_ENABLED`,
  `CRUDKIT_MCP_EXTRA_TOOLS`, `CRUDKIT_MCP_MODELS`, `CRUDKIT_MCP_BASE_URL`; new
  `CrudKitSettings.mcp_exclude`. The consent page always grants `read` and offers `write`
  as a checkbox. (#39)
- `crudkit`: `get_authorized_instance` moved from `crudkit_assistant.utils` to
  `crudkit.authorization`. (#39)
- `crudkit_api`: new `crudkit_api.services` with the search, feed, change log and mutation
  helpers shared by the REST API, the assistant and the MCP server. (#39)

## 0.3.1 (2026-09-22)

- `crudkit_frontend`: feed items whose related object isn't an email (chat messages, calls,
  meetings, ...) show the feed item's `body` instead of an empty frame. (#36)
- `crudkit_frontend`: views only appear in menus (sidebar, workspace tabs, command palette)
  when `show_in_menu` is set. The shared Workspace section and workspace tabs only list public
  views; per-type view tabs, the default-view pick and the command palette only list public or
  own views, so superusers no longer see other users' private views there. (#37)

## 0.3.0 (2026-09-21)

- `crudkit_frontend`: related-record pickers offer `+ Create <model> "<typed text>"`, which
  opens the target's create form in a modal (prefilled from the first `search_fields` entry)
  and selects the new record without leaving the form. Modals nest; Esc/Enter only affect the
  topmost one. (#34)
- `crudkit_api`: the metadata endpoint also returns `search_fields`, `can_create` (add
  permission for the requesting user) and `inline_create`. `build_model_metadata` takes an
  optional `user`. (#34)
- `crudkit`: new `CrudKitSettings.inline_create` (default `True`); set `False` to hide the
  inline create option for a model. (#34)
- `crudkit_frontend`: a failed Kanban/Swimlane drop shows the server's validation error
  instead of a generic message. (#31)
- `crudkit_frontend`: inline email images are hidden behind a toggle; image attachments
  preview on hover. (#32)

## 0.2.3 (2026-09-21)

- `crudkit_api`: `GET /api/v1/` no longer returns 403 under `CrudKitModelPermissions`.
  `has_permission` checks authentication first and honours DRF's
  `_ignore_model_permissions`; the API root (`CrudKitRouter`/`CrudKitAPIRootView`) now lists
  only the models the user may view. (#25)
- `crudkit_frontend`: the detail view wraps long (over 60 characters) and multiline text,
  with a Show more/less toggle when it overflows, instead of a single ellipsised line. (#26)
- `crudkit_api`: fix a 500 when listing FeedItem or ExternalObject rows; generic relations
  are no longer included in the list prefetch. (#27)
- `crudkit`: multi-table-inheritance children are reachable by their own CK-ID again; the
  parent's `CrudKitIDField` accepts the TYPE_IDs of its descendants. (#28)

## 0.2.2 (2026-09-19)

- `crudkit_api`: list endpoints no longer build a serializer per row. `GenericViewSet.list`
  reuses one serializer for the whole page, `GenericSerializer.build_nested_field` caches the
  generated nested field classes per (related model, depth), and the nested serializer behind a
  forward FK is built once per field instead of once per value. A 500-row page of a model with
  11 FKs went from a 216 MB to a 15 MB peak downstream (72 MB to 8.5 MB in the test suite's
  smaller fixtures) and serializes ~2.6x faster; the JSON is unchanged. Worker RSS on gunicorn
  no longer climbs from refetching kanban/swimlane views, which request `page_size=500`.

- Workspaces: new `Workspace` model (TYPE_ID `WSP`) — switchable sidebar
  apps that pin an ordered set of saved views as tabs, picked from a switcher
  in the sidebar header. Purely additive: deployments with no Workspace rows
  render exactly as before.

## 0.2.1 (2026-08-11)

- `crudkit_frontend`: asset URLs are no longer hardcoded to `/static/`. The
  SPA shell references its assets via `{% static %}` tags (so
  `ManifestStaticFilesStorage` users also get hashed, cache-busted URLs), and
  the JS bundle builds asset/chunk URLs at runtime from Django's
  `STATIC_URL`, exposed by the shell as `window.__CRUDKIT_STATIC_URL__` via
  the `crudkit_config` context processor. Projects with a custom
  `STATIC_URL` (e.g. `assets/`) now work out of the box.

- The distribution is published on PyPI as **`crudkit`** (the planned
  `django-crudkit` name was rejected as too similar to an existing project).
  The importable packages (`crudkit`, `crudkit_api`, `crudkit_assistant`,
  `crudkit_frontend`) are unchanged.
- `crudkit_frontend`: new Django app that ships the built CrudKit web SPA
  inside the wheel. The Vite build emits hashed assets into
  `crudkit_frontend/static/` and the SPA shell into
  `crudkit_frontend/templates/crudkit_frontend/index.html`, which is served
  by a catch-all `spa` view (include `crudkit_frontend.urls` last in your
  urlconf). Branding/configuration is injected at runtime via the
  `crudkit_config` context processor from the `CRUDKIT_FRONTEND_CONFIG`
  setting; set `CRUDKIT_FRONTEND_LOGIN_REQUIRED = True` to redirect
  anonymous users to `LOGIN_URL`.
- The React SPA source now lives in `frontend/` in this repository.

## 0.1.0 (unreleased)

Initial extraction of CrudKit from the Fenerum CRM monolith:

- `crudkit`: `BaseCrudKitModel` with typed CK-IDs, audit columns, soft delete,
  merge; `ChangeLog`, `FeedItem`, `ExternalObject`, `View`, `Layout`,
  `WorkLog`, `ExchangeRate`, `Snippet`; `MoneyField`/`CurrencyField`; AI
  fields with Celery processing; dashboard widget base classes.
- `crudkit_api`: generic DRF serializer/viewset/router over the `TYPE_ID`
  registry, metadata endpoints, saved-view filtering, pagination, JWT auth.
- `crudkit_assistant`: per-object AI assistant over Channels WebSockets with
  a Confirm-gated proposal flow.
