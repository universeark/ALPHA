"""Tests for ALPHA LLM Service Models and Routing"""
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.services.llm_service import (
    LLMService,
    LLMMessage,
    LLMResponse,
    LLMStreamChunk,
    LLMProvider,
    LLMTaskType,
)


def test_llm_messages():
    """Test LLMMessage instantiation and structure."""
    msg = LLMMessage(role="user", content="Hello ALPHA")
    assert msg.role == "user"
    assert msg.content == "Hello ALPHA"
    assert msg.tool_calls is None


def test_llm_response_structure():
    """Test LLMResponse structure."""
    resp = LLMResponse(
        content="Hello Aryan",
        model="llama-3.3-70b-versatile",
        provider="groq",
    )
    assert resp.content == "Hello Aryan"
    assert resp.provider == "groq"
    assert resp.finish_reason == "stop"


def test_tool_formatting():
    """Test tool formatting for Groq."""
    service = LLMService()
    tools = [
        {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "Get current weather",
                "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
            },
        }
    ]
    formatted_groq = service._format_tools_for_groq(tools)
    assert len(formatted_groq) == 1
    assert formatted_groq[0]["function"]["name"] == "get_weather"

    formatted_gemini = service._format_tools_for_gemini(tools)
    assert len(formatted_gemini) == 1
    assert formatted_gemini[0]["name"] == "get_weather"


def test_available_models():
    """Test available models list includes latest models."""
    service = LLMService()
    models = service.get_available_models()
    assert "groq" in models
    assert "gemini" in models
    assert "qwen/qwen3.8-27b" in models["groq"]
    assert "gemini-flash-latest" in models["gemini"]
