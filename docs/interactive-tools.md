# Interactive tools

A project can ship custom HTML, CSS and JavaScript on `/tools/<slug>` pages.
The Tools section of the sidebar lists the tools the signed-in person may
use. Definitions and source live in project code, so deploying a new tool
requires neither a CrudKit frontend rebuild nor a database record.

The demo's **Pricing calculator** reads book prices, calculates an estimate,
prepares an unsaved quote form and saves a quote after confirmation. Its source
is in `examples/demo/library/artifacts.py` and
`examples/demo/library/templates/library/pricing_calculator.html`.

## Register a tool

Define an `Artifact` instance in your Django app and register its dotted path:

```python
# settings.py
CRUDKIT_ARTIFACTS = ["shop.artifacts.pricing_calculator"]
```

```python
# shop/artifacts.py
from django.core.exceptions import PermissionDenied
from pydantic import Field

from crudkit.artifacts import Artifact, ArtifactInputs, ArtifactOperation
from crudkit.authorization import has_model_permission
from crudkit_api import records, services
from shop.models import Quote


class QuoteInputs(ArtifactInputs):
    product: str
    quantity: int = Field(ge=1, le=10000)
    name: str = Field(min_length=1, max_length=255)


def prices(user, inputs):
    return records.list_records(user, "PRD", fields=["name", "price"])


def save_quote(user, inputs):
    if not has_model_permission(user, Quote, "add"):
        raise PermissionDenied
    values = records.checked_fields(Quote, user, inputs.model_dump())
    # Quote.clean() calculates its total from the current product price.
    quote = services.create_object(Quote, values, user, label="Save quote")
    return {"id": str(quote.pk), "total": quote.total}


pricing_calculator = Artifact(
    slug="pricing-calculator",
    title="Pricing calculator",
    template_name="shop/pricing_calculator.html",
    can_access=lambda user: user.has_perm("shop.view_product"),
    operations={
        "prices": ArtifactOperation("Available prices", prices),
        "save-quote": ArtifactOperation("Save quote", save_quote, QuoteInputs, write=True),
    },
    create_types=("QTE",),
    record_types=("PRD",),
)
```

`slug` is unique and starts with a lowercase ASCII letter; remaining characters
are lowercase letters, digits, underscores or hyphens. Operation names follow
the same rules. `can_access(user)` is required and checked for listing, content
and every operation/form request. Unknown and inaccessible tools both return
not found. Responses use `Cache-Control: no-store`.

Handlers receive `(user, inputs)`, with inputs validated as a Pydantic model
derived from `ArtifactInputs`. Extra fields and non-finite numbers are rejected
by default; ordinary Pydantic value conversion applies. The default empty model
is useful for operations with no arguments. Return JSON-serializable data,
including Django-serializable Decimal values. Raise `ValueError` for user-visible
validation errors or Django's `PermissionDenied` for refusals. A validation
error from a model's `clean()`, as `services` raises it, is shown the same way.
Other failures return a generic error and are logged on the server.

Templates render with no request/user context; fetch business data through
operations. Ship a self-contained document with inline CSS/JavaScript and
optional data-URI images. The policy blocks external resources, connections,
nested frames, workers, form submission and runtime `eval`. Projects can bundle
React or another library into the document; CrudKit does not compile JSX, load
external packages or expose its own React tree.

## Tools on a record's page

`record_types` lists the TYPE_IDs a tool is made for. Every record of those
types then offers it twice: as a tab on the record's page, and as "Open
<title>" in the record's menu, which opens the tool's own page at
`/tools/<slug>?record=<CK-ID>`. Either way the tool starts with that record in
`crudkit.context.record`:

```js
const product = crudkit.context.record;   // {id, type, label}, or null without a record
if (product) select.value = product.id;
```

The tool also stays in the sidebar, where it opens without a record, so handle
`null`. A tool is only opened for a record of a declared type that the person
may view; otherwise it is not found. Deleted records offer no tools.

The context tells the page where it was opened, and nothing more: it is not
passed to handlers and grants no access. Send the ID as an ordinary input, and
check it in the handler as you would any other.

## JavaScript SDK

`window.crudkit` is installed before project scripts run. Its promise-returning
methods wait for the private bridge to connect:

```html
<button id="load">Load prices</button>
<pre id="result"></pre>
<script>
  document.getElementById('load').onclick = async () => {
    try {
      const prices = await crudkit.call('prices');
      document.getElementById('result').textContent = JSON.stringify(prices, null, 2);
    } catch (error) {
      document.getElementById('result').textContent = error.message;
    }
  };
</script>
```

- `crudkit.call(name, inputs = {})` invokes an operation registered for this
  tool and resolves to the handler's result. Writes wait for confirmation in
  CrudKit's own UI; cancellation rejects the promise.
- `crudkit.openCreateForm(type, values = {})` opens a normal create form. The
  type must be declared in `create_types` and the person must have add permission.
  The server checks writable field names and referenced records, then resolves
  foreign keys to canonical `{id, label}` values. A foreign key input may be a
  CK-ID or `{id, label}`. Values need not form a complete record; ordinary form
  validation applies when the person clicks Create. Preparing saves nothing
  and leaves the tool page.

Use `textContent` or your framework's escaping for data; avoid injecting it as
HTML. The bridge accepts JSON requests up to 64 KiB and at most 16 pending
requests. A malformed call (inputs that are not an object, say) is rejected at
once. Calls time out after five minutes and are not automatically retried.
A timeout does not prove a write failed: check its result before retrying.
Iframe navigation disconnects capabilities and cancels a pending confirmation;
reload the full page to reconnect.

## Writes and permissions

A write first validates inputs **without running its handler**. The host shows
the registered operation label and normalized inputs. Cancelling sends no
execution request. Confirming sends signed approval bound to the user, tool,
operation and exact inputs, expiring after five minutes. Access and permissions
are checked again on execution. The UI prevents double submission while pending.

Operations run in a database transaction. A handler or result-serialization
failure rolls back database changes. CrudKit services record changes in an audit
change set attributed to the viewer, with client `artifact:<slug>/<operation>`;
the response carries `X-CrudKit-Change-Set` if changes were logged, and the
confirmation's success notification then offers Undo. Ordinary history and undo
rules apply. External side effects cannot be rolled back by
the database: integration handlers must provide their own validation and
idempotency. Signed approval does not guarantee exactly-once execution.

Browser totals and identifiers are untrusted. Recalculate prices and discounts
when saving. Apply model/object/action checks with `crudkit.authorization`,
use permission-aware `records` readers/field checks, and use `services` for
validation and audit. The lower-level services do not replace every permission
check: check add permission before `create_object`, and object change permission
before `patch_fields`. Custom ORM reads must apply row and field permissions
themselves. Integration credentials stay in backend code.

The shared `records` listing/lookup helpers retain their existing model exposure
rules for MCP and the assistant. For an application model deliberately excluded
there, use `get_authorized_queryset` with the user-aware serializer instead.

Artifacts use normal viewer permissions, not automatic AI field-exclusion mode.
Their returned data is not sent to the assistant. A handler invoking an LLM must
additionally use `field_access.for_ai()` and respect the project's AI data policy.

## Trust boundary

Authors are trusted implementers deploying reviewed code. End users cannot
upload source, modify definitions or grant capabilities. Marking an operation
as a read cannot sandbox Python or prove it has no side effects.

The frame uses `sandbox="allow-scripts"`, without same-origin, popup,
top-navigation or form privileges. It receives no authentication token or app
storage. The host transfers a private message port to its first document;
ordinary window messages cannot invoke operations. The SDK verifies that the
port comes from the parent window. A `"null"` origin alone grants no trust.
Navigation/unmount closes ports and discards late responses.

Sandboxing and CSP reduce the impact of frontend mistakes. They do not promise
to safely run arbitrary hostile end-user code, block every exfiltration channel,
or provide CPU/memory isolation. Project source and Python handlers need review.
End-user authoring and sharing require a separate security design.

## HTTP interface

All endpoints use CrudKit's session/JWT authentication:

| Endpoint | Behavior |
| --- | --- |
| `GET /api/v1/artifacts/` | Accessible `{slug, title, record_types}` definitions |
| `GET /api/v1/artifacts/<slug>/` | Definition, HTML, operation labels/write flags, permitted create types and `context` |
| `GET /api/v1/artifacts/<slug>/?record=<CK-ID>` | The same, with `context.record` set to `{id, type, label}`; not found unless the record is of a declared type and viewable |
| `POST /api/v1/artifacts/<slug>/operations/<name>/` | `{inputs}`: reads return `{status: "completed", result}`; writes return `{status: "confirmation_required", label, inputs, confirmation}` without executing |
| Same operation endpoint | `{inputs, confirmation}` executes the reviewed write |
| `POST /api/v1/artifacts/<slug>/prepare-form/` | `{type, values}` returns checked `{type, values}` without saving |
