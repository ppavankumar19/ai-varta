"""Test-wide safety: never use real services from the developer's .env.

config.py calls load_dotenv() without override, so values set here win over .env.
"""
import os

os.environ["LLM_PROVIDER"] = "none"          # tests must never call a real LLM API (cost, keys, flakiness)
for key in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY"):
    os.environ[key] = ""
os.environ["PUBLISHERS"] = "console"         # and never post to Telegram
