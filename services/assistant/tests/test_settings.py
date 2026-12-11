from assistant.settings import Settings, get_settings


def test_defaults(settings):
    assert settings.model_dump() == {
        "port": 8002,
        "transit_mcp_url": "http://127.0.0.1:8001/mcp",
        "transit_timeout_s": 15,
        "aws_region": "eu-north-1",
        "model_id": "eu.anthropic.claude-sonnet-5-5",
        "model_fallback_id": "eu.anthropic.claude-sonnet-5",
        "model_effort": "low",
        "model_max_tokens": 1000,
        "model_timeout_s": 20,
        "explain_max_tokens": 600,
        "explain_max_chars": 500,
        "conversation_ttl_minutes": 60,
        "conversation_max": 1000,
        "message_max_chars": 500,
        "place_question_max_chars": 120,
        "more_walking_radius_m": 1000,
        "walk_line_max_minutes": 60,
        "langfuse_public_key": None,
        "langfuse_secret_key": None,
        "langfuse_base_url": "http://localhost:3001",
    }


def test_environment_wins(monkeypatch):
    monkeypatch.setenv("MODEL_ID", "eu.anthropic.claude-haiku-5-5")
    assert Settings(_env_file=None).model_id == "eu.anthropic.claude-haiku-5-5"


def test_get_settings_is_cached():
    assert get_settings() is get_settings()
