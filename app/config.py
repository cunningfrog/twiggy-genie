"""Runtime settings, all read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _load_dotenv() -> None:
    """Tiny .env loader so local runs work without extra dependencies."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


@dataclass(frozen=True)
class Settings:
    # An empty value (e.g. a blank field in a hosting dashboard) means "use the SQLite default".
    database_url: str = os.getenv("DATABASE_URL") or f"sqlite:///{ROOT / 'twiggy.db'}"
    data_dir: Path = Path(os.getenv("DATA_DIR", str(ROOT / "data")))
    public_base_url: str = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000")

    # Auth
    session_token_ttl_hours: int = int(os.getenv("SESSION_TOKEN_TTL_HOURS", "720"))
    eval_token_ttl_hours: int = int(os.getenv("EVAL_TOKEN_TTL_HOURS", "72"))
    eval_token_enabled: bool = _bool("EVAL_TOKEN_ENABLED", True)

    # Ordering rules
    confirmation_ttl_seconds: int = int(os.getenv("CONFIRMATION_TTL_SECONDS", "300"))
    high_value_threshold: int = int(os.getenv("HIGH_VALUE_THRESHOLD", "2000"))
    max_quantity_per_item: int = int(os.getenv("MAX_QUANTITY_PER_ITEM", "50"))
    enforce_open_hours: bool = _bool("ENFORCE_OPEN_HOURS", False)
    rider_speed_kmph: float = float(os.getenv("RIDER_SPEED_KMPH", "20"))
    handover_minutes: int = int(os.getenv("HANDOVER_MINUTES", "5"))

    # Order simulator: real seconds per simulated minute
    sim_seconds_per_minute: float = float(os.getenv("SIM_SECONDS_PER_MINUTE", "4"))
    sim_tick_seconds: float = float(os.getenv("SIM_TICK_SECONDS", "2"))

    # Agent / LLM (any OpenAI-compatible endpoint: Groq, OpenRouter, Gemini, OpenAI)
    agent_mode: str = os.getenv("GENIE_AGENT", "auto")  # auto | llm | rules
    llm_base_url: str = os.getenv("LLM_BASE_URL") or "https://api.groq.com/openai/v1"
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_model: str = os.getenv("LLM_MODEL") or "llama-3.3-70b-versatile"
    llm_temperature: float = float(os.getenv("LLM_TEMPERATURE", "0.1"))
    llm_max_steps: int = int(os.getenv("LLM_MAX_STEPS", "8"))
    # USD per 1M tokens, used only for cost reporting in evals and traces
    llm_price_in: float = float(os.getenv("LLM_PRICE_IN_PER_M", "0.59"))
    llm_price_out: float = float(os.getenv("LLM_PRICE_OUT_PER_M", "0.79"))
    # Where Genie reaches the MCP server. Empty = this same app (PUBLIC_BASE_URL or the request host).
    genie_mcp_url: str = os.getenv("GENIE_MCP_URL", "")

    cors_origins: list[str] = field(
        default_factory=lambda: [o for o in os.getenv("CORS_ORIGINS", "*").split(",") if o]
    )

    @property
    def llm_enabled(self) -> bool:
        if self.agent_mode == "rules":
            return False
        return bool(self.llm_api_key)


settings = Settings()
