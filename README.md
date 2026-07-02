# NL → SQL Dashboard (stateless)

Ask a database questions in plain English. An LLM (Claude) reads your schema,
writes the SQL, and runs it — with a safety layer that **classifies every query
and forces confirmation on anything destructive**.

No app database. Connection details live in `.env` (or are typed into the UI
for the session only) and the introspected schema is held in memory.

## Pipeline

```
Connect DB ─► introspect schema (tables, columns, FKs) ─► build text context
   │
User question ─► Claude (schema as cached prompt) ─► SQL + explanation
   │
Parser classifies the SQL (your code, not the LLM):
   read        → run immediately (LIMIT enforced)
   write       → impact summary → confirm once
   destructive → impact summary → type table name → execute (in a transaction)
   blocked     → refused
```

## LLM provider — no API key needed

The backend defaults to `LLM_PROVIDER=cli`, which shells out to the **Claude Code
CLI** (`claude -p`). The CLI signs in with your **Claude.ai Pro/Max subscription**,
so no Anthropic API key is required. One-time setup:

```powershell
winget install OpenJS.NodeJS.LTS          # installs Node.js (needed for the CLI)
# open a NEW terminal so PATH refreshes, then:
npm install -g @anthropic-ai/claude-code  # installs the `claude` CLI
claude                                     # run once; sign in with your subscription
```

Verify it works headlessly:

```powershell
claude -p "say hello" --output-format json
```

To use the API instead, set `LLM_PROVIDER=api` and `ANTHROPIC_API_KEY` in `.env`
(and uncomment `anthropic` in `requirements.txt`).

## Setup

```powershell
cd C:\Lakshmi-portfolio\AI_project
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

copy .env.example .env       # defaults to LLM_PROVIDER=cli — no key needed
python seed_example.py       # optional: creates example.db to play with
```

Edit `requirements.txt` to install only the DB driver you need
(Postgres `psycopg2-binary`, MySQL `pymysql`; SQLite needs none).

## Run

```bash
uvicorn backend.main:app --reload
```

Open http://127.0.0.1:8000

- Connection string for the example DB: `sqlite:///./example.db`
- Try: *"fetch all orders with amount over 100, newest first"*
- Try a guarded one: *"delete orders that are refunded"* → you get an impact
  summary and must confirm before it runs.

## Deploy a public link (Render, free)

A cloud server can't use the local `claude` CLI subscription, so hosted
deployments use the **API provider**. Set `LLM_PROVIDER=api` and provide an
`ANTHROPIC_API_KEY`. The included `render.yaml` does this for you:

1. Push this repo to GitHub (done).
2. Get an API key at https://console.anthropic.com/ → **API Keys**.
   Set a monthly spend limit under **Billing → Limits** (the endpoint is public).
3. On https://render.com → **New + → Blueprint** → connect this repo.
   Render reads `render.yaml`; paste your `ANTHROPIC_API_KEY` when prompted.
4. Deploy → you get a permanent URL like `https://smart-db-assistant.onrender.com`.

> ⚠️ A public dashboard lets anyone connect a DB and run queries against it, and
> every question spends your API credit. Never point `TARGET_DB_URL` at a real
> database on a public deploy, set an Anthropic spend cap, and prefer read-only
> DB users. Consider adding an access code before sharing widely.

The free Render tier sleeps after inactivity, so the first request after idle
takes ~50s to wake.

## Safety model

- **Use a read-only DB user** for read-only dashboards — the strongest control.
  The app's guard is defense-in-depth on top of DB grants, not a replacement.
- Generated `SELECT`s get a `LIMIT` injected (`MAX_ROWS`, default 1000).
- `DROP` / `TRUNCATE` / WHERE-less `DELETE`/`UPDATE` require typing the table name.
- Confirmation tokens are single-use, expire in 2 minutes, and are bound to the
  exact SQL — you can't approve one query and run another.
- Multiple statements and `GRANT`/admin commands are blocked outright.

## Files

| File | Role |
|------|------|
| `backend/db.py` | SQLAlchemy connect + schema introspection (engine-agnostic) |
| `backend/llm.py` | Claude call → `{sql, explanation}` (schema sent as cached prompt) |
| `backend/sql_guard.py` | Deterministic classify / block / LIMIT (via `sqlglot`) |
| `backend/impact.py` | Blast-radius analysis for destructive ops |
| `backend/main.py` | FastAPI endpoints + confirmation-token flow |
| `frontend/index.html` | Single-page dashboard UI |

## Going multi-user later

This MVP is single-process and stateless by design. To let many people save
connections, add the **app DB** (SQLite first, then Postgres) for: users,
encrypted connection strings, query history, and the destructive-op audit log.
The pipeline above doesn't change — you're only adding persistence around it.
