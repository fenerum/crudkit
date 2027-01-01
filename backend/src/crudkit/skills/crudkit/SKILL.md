---
name: crudkit
description: Conventions for Django projects built on CrudKit (the `crudkit` package). Use when adding or changing a model that subclasses BaseCrudKitModel or has a TYPE_ID, a CrudKitSettings class, a @crm_action, AI fields, money fields, feed entries, permissions or row rules, CRUDKIT_ settings, or the assistant/MCP setup of a CrudKit app.
---

# Building on CrudKit

CrudKit turns Django models into a complete app. A model with a three-letter `TYPE_ID` gets a
REST API, a metadata endpoint, list/board/detail pages, search, history with undo, import, the
assistant and MCP tools, all generated at runtime. **The model is the whole surface.**

## First: match the installed version

```bash
python -c "import importlib.metadata as m; print(m.version('crudkit'))"   # or: uv run python -c ...
```

Read the docs at that tag, not `main`, since newer features may not be in this project yet:
`https://github.com/fenerum/crudkit/blob/v<version>/docs/concepts.md` (concepts, every
`CrudKitSettings` option) and `.../v<version>/backend/README.md` (setup, every setting). When
docs and code disagree, the installed package source is right:
`python -c "import crudkit, os; print(os.path.dirname(crudkit.__file__))"`.

## Don't write what CrudKit generates

Don't add serializers, viewsets, URL routes, admin-style templates or frontend code for a CrudKit
model. A new model, field or `@crm_action` shows up in the API (`/api/v1/<TYPE_ID>/`), the UI, the
assistant and MCP automatically. Custom code is for business logic: actions, row rules, tasks,
assistant tools, dashboard widgets and interactive tools.

## Interactive tool pages

Register trusted `Artifact` instances in `CRUDKIT_ARTIFACTS` (dotted paths).
Each has a unique slug, title, template_name, required can_access(user), named
`ArtifactOperation` handlers and optional create_types. Inputs subclass
`ArtifactInputs` (Pydantic, extra fields forbidden by default). Operations receive
`(user, inputs)`; writes set `write=True` and require confirmation in the host UI.
`record_types` (TYPE_IDs) also offers the tool on those records, as a tab and a
menu entry; the page then reads the record from `crudkit.context.record`
(`{id, type, label}`, or null). Handlers never receive it: pass the ID as an input.

Tools appear at `/tools/<slug>`, with `crudkit.call(name, inputs)` and
`crudkit.openCreateForm(type, values)` available in their self-contained HTML.
Preparing a form saves nothing. No CrudKit SPA rebuild is needed for project
templates. Bundle any React/library code into the document; network/CDN loads
and eval are blocked. Never add same-origin privileges to the iframe.

Handlers are trusted project code: check model/object/action and field access,
use permission-aware record reads and audited services, and recalculate prices
when saving. A read declaration cannot enforce side-effect freedom in Python.
Artifacts use normal viewer permissions; a handler invoking an LLM must also
use `field_access.for_ai()`. See `docs/interactive-tools.md` at the installed
version's tag for the full contract and security limits.

## Adding a model

```python
from django.db import models
from rest_framework.response import Response
from crudkit.decorators import crm_action
from crudkit.models import BaseCrudKitModel


class Ticket(BaseCrudKitModel):
    TYPE_ID = "TIC"

    subject = models.CharField(max_length=255)
    customer = models.ForeignKey("Customer", on_delete=models.PROTECT)

    class Meta:
        verbose_name = "ticket"

    class CrudKitSettings(BaseCrudKitModel.CrudKitSettings):
        search_fields = ["subject", "customer__name"]
```

- `TYPE_ID`: three uppercase letters, unique across the project *including crudkit's own*
  (`VIW`, `LAY`, `CHG`, `FEI`, `JOB`, `AIC`, …). `manage.py check` fails on a bad or duplicate
  one (`crudkit.E001`/`E002`); list taken ones with `crudkit.utils.get_model_types()`. Never
  change a TYPE_ID once records exist: it is part of every record ID, URL and link.
- Primary keys are **CK-IDs**: `"TIC42"` in Python and the API, a plain integer in the database.
  Refer to records by CK-ID in API calls, MCP tools, links and prompts; convert with
  `parse_ck_id` / `get_ck_id` (`crudkit.models`).
- `BaseCrudKitModel` already adds `created_by/at`, `updated_by/at`, `deleted` and `merged_into`.
  Don't add your own audit or soft-delete columns.
- Subclass `BaseCrudKitModel.CrudKitSettings` (not a fresh class) so the defaults stay.
- Then `makemigrations`. Never put settings-derived values (currency defaults, choices from
  settings) into migrations.

## CrudKitSettings options (see concepts.md for each)

`search_fields`, `allowed_prefills`, `inline_create`, `ai_trigger_children`, `assistant_prompt`,
`assistant_tools`, `mcp_exclude`, `mcp_exclude_fields`, `approval_fields`, `owner_access`,
`import_match_fields`, `celebrate`, `feed_entry`, `restricted_fields`, `restricted_feed`, `dependent_fields`,
`default_inlines`, and the hooks `get_authorized_queryset(user, queryset, action)` (row rules;
`action` is `view`/`add`/`change`/`delete`) and `has_action_permission(user, instance, action_name)`.

## Actions

```python
    @crm_action("Close ticket")                     # requires_approval=True: AI may only propose it
    def close(self, request):
        if self.status == "closed":
            return Response({"messages": ["Already closed"]}, status=400)
        self.status = "closed"
        self.save(update_fields=["status", "updated_at"])
        return Response({"messages": ["Ticket closed"]})
```

The method takes `(self, request)` and shows up as a button and an MCP/assistant tool. CrudKit
checks the `change` permission, logs the change and makes it undoable. Return a DRF `Response`
(`{"messages": [...]}`, status ≥ 400 for a refusal, `"celebrate": True` for confetti), a model
instance to open, a redirect, or nothing. For slow work, report progress with
`crudkit.jobs.progress(step, total=..., message=...)` or hand off to Celery with
`jobs.hand_off()` and finish it in a Celery task under `with jobs.resume(job_id):`.

## Field classes (`crudkit.fields`)

- `MoneyField` + `CurrencyField`: an amount and its currency, with conversion helpers.
- `AISummaryField`, `AICategoryField(choices=...)`, `AIBooleanField`, `AITagsField`,
  `AIForeignKeyField(to)`: filled by an LLM in the background after save, each from a `prompt=`.
  They need `CRUDKIT_AI_MODEL` and Celery.
- `IconField`, `ModelField` (a TYPE_ID), `FieldChoiceField`.
- `crudkit.models.WYSIWYGEditorField` for rich text.

## Writing records in your own code

- Every row needs `created_by` and `updated_by`. In commands, tasks and signals use
  `crudkit.utils.get_system_user()`, not an arbitrary user and not `None`.
- `Model.objects` still returns soft-deleted rows: filter `deleted=False` yourself. Delete with
  `instance.soft_delete()`, never `.delete()`.
- A plain `.save()` skips the change log and undo. To get them, plus validation and permission
  checks, go through `crudkit_api.services` (`create_object`, `patch_fields`, `delete_record`,
  `perform_action`), as the API, assistant and MCP do.
- Personal data (ID numbers, health, salary) goes in `mcp_exclude_fields` so no AI gets it; use
  `restricted_fields` when only some people may see or change a field, and `restricted_feed` when
  only some people may read or add notes and tracked time on a record everyone may see (an employee
  directory). Keep restricted fields out of `__str__`, `get_ai_context()`, action responses and widgets:
  CrudKit doesn't check what those return.
- Never pass a field name or lookup from a request straight to `.filter()` or `.order_by()`:
  `name__startswith` and `owner__password` answer questions about values the person may not see. Use
  `crudkit.lookups` (`apply_filter(queryset, field, comparator, value, user=...)`, `sortable(...)`).

## Tests

Every project should have this test class. It opens each record type as ordinary people on made-up
rows, and fails on slow views, e.g. a row rule with a query per row:

```python
from django.test import TestCase

from crudkit_api.testing import PerformanceChecks


class PerformanceTests(PerformanceChecks, TestCase):
    pass
```

## Project setup

Apps: `rest_framework`, `crudkit`, and as needed `crudkit_frontend`, `crudkit_assistant`,
`crudkit_mcp`. Set `REST_FRAMEWORK` to crudkit's permission class, pagination and filter backend,
add the `crudkit_frontend.context_processors.crudkit_config` context processor, and mount
`crudkit_api.urls` under `api/v1/`. **`crudkit_frontend.urls` must be the last URL pattern**,
because it serves the SPA for every path that is left. The assistant and live updates need an
ASGI router and a shared channel layer; MCP needs its OAuth URLs. The backend README has each
step and the `CRUDKIT_*` settings table.

## Before you finish

```bash
python manage.py check                      # crudkit.E00x: TYPE_IDs, feed entries, field settings
python manage.py makemigrations --check --dry-run
```

Then open `/api/v1/<TYPE_ID>/metadata/` as a normal user (not a superuser) to see the fields,
actions and permissions the UI and AI will get.
