"""Tests for ALPHA WebSocket Messaging Envelope"""
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.core.websocket_manager import WSMessage, WSMessageType


def test_ws_message_serialization():
    """Verify WSMessage serializes and deserializes properly."""
    msg = WSMessage(
        type=WSMessageType.PING,
        payload={"ping_id": 42},
        request_id="req_001",
    )
    json_str = msg.model_dump_json()
    assert "ping" in json_str
    assert "req_001" in json_str

    deserialized = WSMessage.model_validate_json(json_str)
    assert deserialized.type == WSMessageType.PING
    assert deserialized.payload["ping_id"] == 42
    assert deserialized.request_id == "req_001"


def test_ws_message_types():
    """Verify common message type enums."""
    assert WSMessageType.CONNECT == "connect"
    assert WSMessageType.DISCONNECT == "disconnect"
    assert WSMessageType.USER_MESSAGE == "user.message"
    assert WSMessageType.ASSISTANT_REPLY == "assistant.reply"
    assert WSMessageType.METRICS == "metrics"
    assert WSMessageType.DESKTOP_ACTION == "desktop.action"
