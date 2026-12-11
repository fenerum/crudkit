# Contributing

## Repository layout

- `backend/` — the `crudkit` Python package: `crudkit` (models, fields,
  registry), `crudkit_api` (generic DRF API), `crudkit_assistant` (AI assistant
  over WebSockets), `crudkit_frontend` (serves the bundled SPA; has no models).
- `frontend/` — the React SPA source. `npm run build` emits the built app
  straight into `backend/src/crudkit_frontend/`, so it ships inside the wheel.
  It is not a separate package and is never published to npm.
- `examples/demo/` — a minimal Django project built on the package; exercised
  end-to-end in CI.

See [docs/concepts.md](docs/concepts.md) for the core concepts (TYPE_IDs,
saved views, the metadata endpoint, the frontend config contract).

## Development setup

Backend (Python ≥ 3.12, [uv](https://docs.astral.sh/uv/)):

```bash
cd backend
uv sync --all-extras
uv run manage.py test crudkit crudkit_api crudkit_assistant crudkit_frontend crudkit_mcp tests
uv run pytest                    # the BDD behaviour spec, see tests/bdd/README.md
uv run ruff check src tests
uv run ty check                   # type check; new diagnostics fail, old ones are in ty-baseline.json
```

The behaviour spec (`backend/tests/bdd/` and `examples/demo/bdd/`) is the
readable specification of everything CrudKit does, executed with pytest-bdd.
A change in behaviour comes with its scenarios in the same PR; see
[backend/tests/bdd/README.md](backend/tests/bdd/README.md).

### Performance tests

```bash
cd backend
uv run manage.py test tests.performance.checks --settings=tests.performance.settings
```

They open what people open all the time (every type's list, record, metadata,
live-update check and MCP reads; the feed, search, dashboard and timer), as two
ordinary people, in a project with 31 generated types with row rules. They run
on every pull request and fail when a view

- goes over its limit: how many queries, and how many `SELECT`s in the largest
  one, as a row rule can put a thousand in a single query. Both are the same on
  every machine, so they are hard limits. The seconds aren't: that limit is many
  times what is normal, and only catches a real regression;
- takes more queries with more rows;
- costs more than in proportion to the number of types, for the views in
  `GrowthTests`.

Each run prints a table of the highest cost of each kind of view and the type it
was of, so that trends show in the CI log too.

The views, limits and sample rows are in `backend/src/crudkit_api/testing.py`
(`PerformanceChecks`), which projects run on their own types
(see [docs/concepts.md](docs/concepts.md#performance-checks)). CrudKit's own
limits are in `backend/tests/performance/checks.py`.

- **Add a view:** one for each record type goes in `_type_views`, any other in
  `views`. Then give it a limit in `checks.py`: run the tests, and round up what
  the table says a little.
- **Change a limit:** edit `limits` in `checks.py`, by kind of view (`"list"`) or
  for one type (`"list CHG"`). When a limit fails, first look for a query per
  row or per type that can be one query. Raise it only when the view has to do
  more than before, and say why in the pull request.
- **A new kind of rule or link between types** that all views pass through
  belongs in the generated types, `backend/tests/performance/models.py`.

### Frontend (Node 22)

```bash
cd frontend
npm install
npm run dev    # Vite dev server on :8100, proxies /api to :8000
npm test
npm run lint
npm run build  # builds into backend/src/crudkit_frontend/
```

End-to-end UI tests (Playwright) drive the built SPA served by the demo
project, so run `npm run build` first. The demo server is started
automatically on port 8765 (`E2E_PORT`) against a throwaway SQLite DB; your
`examples/demo/db.sqlite3` is never touched.

```bash
cd frontend
npx playwright install chromium   # once
npm run e2e                       # headless; `npm run e2e:ui` for the UI runner
```

The same journeys as readable BDD features run with pytest-playwright; they
boot the demo the same way (or use `--base-url` for a running server):

```bash
cd examples/demo
uv sync --group dev && uv run playwright install chromium   # once
uv run pytest
```

## Workflow

`main` is protected: every change goes through a pull request, and the
`backend`, `frontend`, and `e2e` checks must pass before merging. There are
no direct pushes.

CI runs the backend suite on a Python × Django matrix (plus a fresh-migrate
Postgres job and a migration-drift check), the frontend vitest suite and
production build, and an end-to-end job that installs the built wheel into a
clean venv and boots `examples/demo` against it.

## Releasing

1. Ensure `version` in `backend/pyproject.toml` and the `backend/CHANGELOG.md`
   entry (with date) are in place on `main`.
2. Tag the release commit `vX.Y.Z` and push the tag.
3. The `publish-python` workflow builds the SPA, then the sdist and wheel, and
   publishes to [PyPI](https://pypi.org/project/crudkit/) via Trusted
   Publishing (no tokens; the `pypi` GitHub environment provides the OIDC
   identity).

## Invariants

These hold for every change; they exist so downstream projects (notably
fenerum-crm) can upgrade safely:

- App labels stay `crudkit`, `crudkit_api`, `crudkit_assistant`, and
  `crudkit_frontend`.
- `crudkit/migrations/0001_squashed.py`: never edit `replaces`, never
  renumber. New schema changes are new migrations, generated under Django 5.1.
- No settings-derived values in migrations — see `CurrencyField.deconstruct()`
  in `backend/src/crudkit/fields.py` for the pattern.
- Public API symbols are frozen for 0.x unless coordinated with fenerum-crm:
  `BaseCrudKitModel`, `get_system_user`, `get_model_types`, `parse_ck_id`,
  `crm_action`, `crm_id`, the field classes, and friends.
- The built `index.html` must keep the `{{ csrf_token }}` and
  `{{ crudkit_config_json }}` placeholders. `frontend/scripts/postbuild.mjs`
  enforces this at build time and CI re-asserts it.
