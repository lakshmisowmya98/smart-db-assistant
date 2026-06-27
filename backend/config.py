"""Configuration loaded from environment / .env file.

This app is stateless: there is no app database. The only persistent config
lives in the environment. Connection details that users type into the UI live
only in server memory for the lifetime of the process.
"""
import os

from dotenv import load_dotenv

load_dotenv()

# Which LLM provider to use: "cli" (claude CLI + subscription, no key) or "api".
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "cli").strip().lower()
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "120"))

# CLI provider settings
CLAUDE_CLI = os.getenv("CLAUDE_CLI", "claude")   # command name or full path
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "")     # blank = CLI default; e.g. "sonnet"

# API provider settings (only used when LLM_PROVIDER=api)
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-opus-4-8")

# Optional default connection string for single-user / local use.
TARGET_DB_URL = os.getenv("TARGET_DB_URL", "")

MAX_ROWS = int(os.getenv("MAX_ROWS", "1000"))
QUERY_TIMEOUT = int(os.getenv("QUERY_TIMEOUT", "30"))
