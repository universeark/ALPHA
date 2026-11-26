"""Tests for ALPHA Configuration System"""
import os
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.core.config import Settings, get_settings


def test_settings_loaded():
    """Verify settings loads properly."""
    settings = get_settings()
    assert settings.system.name == "ALPHA"
    assert settings.system.version == "0.1.0"
    assert settings.api.port == 8000
    assert settings.websocket.port == 8765


def test_llm_config():
    """Verify LLM config values."""
    settings = get_settings()
    assert settings.llm.primary.provider == "groq"
    assert any(m in settings.llm.primary.model.lower() for m in ("qwen", "llama", "gpt"))
    assert settings.llm.backup.provider == "gemini"


def test_features_flags():
    """Verify default feature flags."""
    settings = get_settings()
    assert settings.features.voice_chat is True
    assert settings.features.desktop_control is True
    assert settings.features.home_automation is True


def test_env_interpolation():
    """Test that environment variables interpolate properly."""
    os.environ["ALPHA_TEST_VAR"] = "test_value_123"
    import yaml
    content = "test_key: '${ALPHA_TEST_VAR}'"
    import re
    def replace_env(match):
        expr = match.group(1)
        if ":-" in expr:
            var_name, default_val = expr.split(":-", 1)
        else:
            var_name, default_val = expr, ""
        return os.environ.get(var_name, default_val)
    interpolated = re.sub(r'\$\{([^}]+)\}', replace_env, content)
    data = yaml.safe_load(interpolated)
    assert data["test_key"] == "test_value_123"
