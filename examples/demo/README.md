# CrudKit demo project

A from-scratch Django project on `crudkit`: three models (`Author` AUT,
`Book` BOK, `Reading` RDG) and the generic REST API — no per-model
serializers, viewsets or routes. `Reading` has choice and numeric fields plus
a `Mark finished` action, so it exercises the kanban, gallery, quadrant and
swimlane views.

The **Pricing calculator** under Tools uses live book prices to estimate an
order, prepare an unsaved `Quote` (QTE) form, or save a quote after confirmation.
The saved total is calculated on the server from current prices. Each book's
page offers the calculator too, starting from that book. See
[interactive tools](../../docs/interactive-tools.md) for the extension contract.

```
uv sync
uv run manage.py migrate
uv run manage.py seed        # admin/admin, sample data, saved views, Author layout
uv run manage.py runserver
```

(`seed` is idempotent; use `createsuperuser` instead if you want your own
credentials.)

Then explore:

- `POST /api/v1/token/` — JWT login
- `GET /api/v1/BOK/` — list books
- `GET /api/v1/BOK/metadata/` — the model schema the frontend renders from
- `POST /api/v1/BOK/` — create (`{"title": "...", "author": "AUT1"}`)
- `GET /api/v1/search/?_q=...` — global search

## The bundled web UI

The demo also wires up `crudkit_frontend`, which serves the CrudKit SPA at
`/`. Build the frontend once, then `runserver` serves the full UI:

```
cd ../../frontend
npm ci
npm run build     # emits assets + index.html into backend/src/crudkit_frontend/
cd ../examples/demo
uv run manage.py runserver
```

Then open http://localhost:8000/ and log in with your superuser. To try the
assistant sidebar (⌘J), set `DEMO_AI_MODEL` to a pydantic-ai model plus the
provider's API key, either in the environment or in a `.env` at the repository
root (gitignored; Conductor copies it into new workspaces):

```
# a hosted model
DEMO_AI_MODEL=anthropic:claude-sonnet-5
ANTHROPIC_API_KEY=...

# or a local OpenAI-compatible server (llama.cpp, Ollama, LM Studio, vLLM)
DEMO_AI_MODEL=openai-chat:qwen3.8-27b
OPENAI_BASE_URL=http://127.0.0.1:11434/v1
OPENAI_API_KEY=local
```

The model needs tool calling. The app name
comes from the `CRUDKIT_FRONTEND_CONFIG` setting ("CrudKit Demo" here).
