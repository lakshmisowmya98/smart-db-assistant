"""LLM layer — turn a natural-language request into SQL.

Two providers, selected by LLM_PROVIDER in .env:

  cli  (default) — shells out to the `claude` CLI in headless mode
                   (`claude -p`). Uses your Claude.ai subscription login.
                   NO API key required.
  api            — calls the Anthropic API with ANTHROPIC_API_KEY.

Both return {sql, explanation}. The model only proposes SQL; sql_guard enforces
the safety rules independently of what comes back.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile

from . import config

SYSTEM_RULES = """You are a careful SQL generator for a {dialect} database.

Rules:
- Generate exactly ONE SQL statement that answers the user's request.
- Strongly prefer SELECT. Only generate INSERT/UPDATE/DELETE/DROP/TRUNCATE when
  the user clearly and explicitly asks to modify or remove data.
- NEVER write a bare `DELETE FROM table` or `UPDATE table` without a WHERE clause
  unless the user explicitly says "all rows" or "every row".
- Use only the tables and columns listed in the schema below. Do not invent names.
- Use JOINs based on the foreign-key relationships shown.

Database schema:
{schema}

Respond with ONLY a single JSON object and nothing else (no markdown, no code
fence, no commentary):
{{"sql": "<the SQL statement>", "explanation": "<one sentence describing it>"}}
"""


def generate_sql(user_text: str, schema_text: str, dialect: str) -> dict[str, str]:
    """Dispatch to the configured provider. Returns {sql, explanation}."""
    system = SYSTEM_RULES.format(dialect=dialect, schema=schema_text)
    if config.LLM_PROVIDER == "api":
        raw = _via_api(system, user_text)
    else:
        raw = _via_cli(system, user_text)
    return _parse(raw)


# ---------- CLI provider (no API key) ----------

def _via_cli(system: str, user_text: str) -> str:
    """Run the `claude` CLI in headless mode and return its result text.

    - The whole prompt (rules + schema + request) is sent on stdin to avoid
      command-line length limits with large schemas.
    - We run from a neutral temp directory so the CLI does NOT load this
      project's CLAUDE.md / settings into every SQL request.
    """
    prompt = f"{system}\n\nUser request: {user_text}\n"
    is_windows = os.name == "nt"

    cmd = [config.CLAUDE_CLI, "-p", "--output-format", "json"]
    if config.CLAUDE_MODEL:
        cmd += ["--model", config.CLAUDE_MODEL]

    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=config.LLM_TIMEOUT,
            cwd=tempfile.gettempdir(),     # avoid loading project context
            shell=is_windows,              # Windows needs the shell for the .cmd shim
        )
    except FileNotFoundError as e:
        raise RuntimeError(
            "The `claude` CLI was not found. Install it with "
            "`npm install -g @anthropic-ai/claude-code` and run `claude` once to log in, "
            "or set LLM_PROVIDER=api in .env."
        ) from e
    except subprocess.TimeoutExpired as e:
        raise RuntimeError("claude CLI timed out.") from e

    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI failed: {proc.stderr.strip() or proc.stdout.strip()}")

    # --output-format json wraps the reply: {"type":"result","result":"<text>",...}
    try:
        envelope = json.loads(proc.stdout)
        return envelope.get("result", proc.stdout)
    except json.JSONDecodeError:
        return proc.stdout


# ---------- API provider (needs ANTHROPIC_API_KEY) ----------

_api_client = None


def _via_api(system: str, user_text: str) -> str:
    global _api_client
    import anthropic

    if _api_client is None:
        _api_client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)

    response = _api_client.messages.create(
        model=config.ANTHROPIC_MODEL,
        max_tokens=2000,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user_text}],
    )
    return next((b.text for b in response.content if b.type == "text"), "")


# ---------- shared parsing ----------

def _parse(raw: str) -> dict[str, str]:
    """Extract {sql, explanation} from the model's text, tolerating fences."""
    text = raw.strip()
    # Strip ```json ... ``` fences if present.
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
    # Grab the first {...} block.
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise RuntimeError(f"Could not find JSON in model output:\n{raw[:500]}")
    data = json.loads(match.group(0))
    return {"sql": str(data["sql"]).strip(), "explanation": str(data.get("explanation", "")).strip()}
