import os
import yaml
from dotenv import load_dotenv

load_dotenv()


def must_env(name: str) -> str:
    v = os.getenv(name)
    if not v:
        raise RuntimeError(f"Missing env var: {name}")
    return v


OPENAI_API_KEY = must_env("OPENAI_API_KEY")
TAVILY_API_KEY = must_env("TAVILY_API_KEY")

ALLOWLIST_PATH = os.getenv("ALLOWLIST_PATH", "data/allowlist_domains.yaml")
SOURCE_REGISTRY_PATH = os.getenv("SOURCE_REGISTRY_PATH", "data/source_registry.csv")
CURATED_DB_PATH = os.getenv("CURATED_DB_PATH", "data/curated.db")

ANSWER_MODEL = os.getenv("ANSWER_MODEL", "gpt-5-mini")
VERIFY_MODEL = os.getenv("VERIFY_MODEL", "gpt-5-nano")
ESCALATE_MODEL = os.getenv("ESCALATE_MODEL", "gpt-5.1-chat-latest")

# Scenario pipeline models
PARSER_MODEL = os.getenv("PARSER_MODEL", "gpt-5-nano")
EVALUATOR_MODEL = os.getenv("EVALUATOR_MODEL", "gpt-5-mini")
COMPOSER_MODEL = os.getenv("COMPOSER_MODEL", "gpt-5-mini")

MAX_ANSWER_OUTPUT_TOKENS = int(os.getenv("MAX_ANSWER_OUTPUT_TOKENS", "900"))
MAX_VERIFY_OUTPUT_TOKENS = int(os.getenv("MAX_VERIFY_OUTPUT_TOKENS", "600"))

ANSWER_REASONING_EFFORT = os.getenv("ANSWER_REASONING_EFFORT", "low")
VERIFY_REASONING_EFFORT = os.getenv("VERIFY_REASONING_EFFORT", "minimal")

CURATED_TIMEOUT_S = float(os.getenv("CURATED_TIMEOUT_S", "2.0"))
WEB_TIMEOUT_S = float(os.getenv("WEB_TIMEOUT_S", "6.0"))
ANSWER_TIMEOUT_S = float(os.getenv("ANSWER_TIMEOUT_S", "30.0"))
VERIFY_TIMEOUT_S = float(os.getenv("VERIFY_TIMEOUT_S", "10.0"))
SCENARIO_TIMEOUT_S = float(os.getenv("SCENARIO_TIMEOUT_S", "60.0"))

# Auth & rate limiting
API_KEY = os.getenv("API_KEY", "")  # Empty = no auth required (dev mode)
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "30"))


def load_allowlist_domains() -> list[str]:
    if not os.path.exists(ALLOWLIST_PATH):
        return []
    with open(ALLOWLIST_PATH, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    domains = data.get("domains") or []
    return [d.strip().lower() for d in domains if isinstance(d, str) and d.strip()]
