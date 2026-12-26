"""Every value that can be tuned (CLAUDE.md: settings, not constants). No credentials:
Bedrock uses the standard AWS chain."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"  # services/assistant/.env


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    port: int = 8002

    transit_mcp_url: str = "http://127.0.0.1:8001/mcp"
    transit_timeout_s: float = 15

    # The model, on Amazon Bedrock. "eu." keeps processing inside Europe.
    aws_region: str = "eu-north-1"
    model_id: str = "eu.anthropic.claude-haiku-5-5"
    model_fallback_id: str = "eu.anthropic.claude-haiku-5-5"  # a refusal is tried once more
    model_effort: str = "low"
    model_max_tokens: int = 2000  # includes the model's thinking
    model_timeout_s: float = 20
    agent_max_steps: int = 5  # tool calls per rider message; then it must reply
    reply_max_chars: int = 700  # a longer reply is not shown
    history_max_messages: int = 40  # older turns are dropped

    # Conversations live in memory only.
    # Idle time. Riding and a stop on the way send nothing here, and the next destination
    # must outlive both.
    conversation_ttl_minutes: float = 240
    conversation_max: int = 1000
    message_max_chars: int = 500

    # Tracing: off unless both keys are set (docs/langfuse.md). Never commit them.
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str = "http://localhost:3001"  # 3000 is Punto's web app

    more_walking_radius_m: int = 1000  # transit allows 100-1500
    walk_line_max_minutes: int = 60  # "or walk: N min" above the cards up to this

    @field_validator("langfuse_public_key", "langfuse_secret_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value):
        return value or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
