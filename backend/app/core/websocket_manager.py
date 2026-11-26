"""ALPHA WebSocket Manager for Real-time HUD Communication"""
import asyncio
import json
import uuid
from datetime import datetime
from typing import Dict, Set, Optional, Any, Callable, List
from dataclasses import dataclass, field
from enum import Enum

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class WSMessageType(str, Enum):
    """WebSocket message types."""
    # System
    CONNECT = "connect"
    DISCONNECT = "disconnect"
    PING = "ping"
    PONG = "pong"
    ERROR = "error"
    
    # State
    STATE_CHANGE = "state.change"
    STATE_SYNC = "state.sync"
    
    # Pipeline
    PIPELINE_START = "pipeline.start"
    PIPELINE_UPDATE = "pipeline.update"
    PIPELINE_COMPLETE = "pipeline.complete"
    
    # Chat/Reply
    USER_MESSAGE = "user.message"
    ASSISTANT_REPLY = "assistant.reply"
    REPLY_TOKEN = "reply.token"
    REPLY_COMPLETE = "reply.complete"
    
    # Voice
    VOICE_START = "voice.start"
    VOICE_STOP = "voice.stop"
    VOICE_TRANSCRIPT = "voice.transcript"
    VOICE_TRANSCRIPT_PARTIAL = "voice.transcript.partial"
    VOICE_AUDIO_LEVEL = "voice.audio_level"
    
    # TTS
    TTS_START = "tts.start"
    TTS_CHUNK = "tts.chunk"
    TTS_COMPLETE = "tts.complete"
    
    # Metrics
    METRICS = "metrics"
    
    # Logs
    LOG = "log"
    
    # Alerts
    ALERT = "alert"
    
    # Artifacts
    ARTIFACT_CREATE = "artifact.create"
    ARTIFACT_UPDATE = "artifact.update"
    
    # Desktop
    DESKTOP_ACTION = "desktop.action"
    DESKTOP_RESULT = "desktop.result"
    SCREENSHOT = "screenshot"
    
    # Home Assistant
    HA_DEVICES = "ha.devices"
    HA_STATE_CHANGE = "ha.state_change"
    HA_SERVICE_CALL = "ha.service_call"
    
    # Skills
    SKILL_LIST = "skill.list"
    SKILL_INSTALL = "skill.install"
    SKILL_EXECUTE = "skill.execute"
    
    # Automations
    AUTOMATION_LIST = "automation.list"
    AUTOMATION_RUN = "automation.run"
    
    # Files
    FS_READ = "fs.read"
    FS_WRITE = "fs.write"
    FS_WATCH = "fs.watch"


class WSMessage(BaseModel):
    """WebSocket message envelope."""
    type: WSMessageType
    payload: Dict[str, Any] = Field(default_factory=dict)
    request_id: Optional[str] = None
    timestamp: str = Field(default_factory=lambda: datetime.utcnow().isoformat())


@dataclass
class ClientConnection:
    """Represents a connected WebSocket client."""
    websocket: WebSocket
    client_id: str
    connected_at: datetime
    subscriptions: Set[str] = field(default_factory=set)
    metadata: Dict[str, Any] = field(default_factory=dict)
    last_ping: datetime = field(default_factory=datetime.utcnow)


class WebSocketManager:
    """Manages WebSocket connections and message routing."""
    
    def __init__(self):
        self._connections: Dict[str, ClientConnection] = {}
        self._handlers: Dict[WSMessageType, List[Callable]] = {}
        self._broadcast_queue: asyncio.Queue = asyncio.Queue()
        self._running = False
        self._broadcast_task: Optional[asyncio.Task] = None
    
    async def connect(self, websocket: WebSocket, client_id: Optional[str] = None) -> ClientConnection:
        """Accept new WebSocket connection."""
        await websocket.accept()
        
        client_id = client_id or str(uuid.uuid4())[:8]
        connection = ClientConnection(
            websocket=websocket,
            client_id=client_id,
            connected_at=datetime.utcnow(),
        )
        
        self._connections[client_id] = connection
        
        # Send welcome message
        await self.send_to_client(client_id, WSMessage(
            type=WSMessageType.CONNECT,
            payload={"client_id": client_id, "message": "Connected to ALPHA core"},
        ))
        
        logger.info("ws_client_connected", client_id=client_id, total=len(self._connections))
        return connection
    
    async def disconnect(self, client_id: str) -> None:
        """Disconnect a client."""
        if client_id in self._connections:
            del self._connections[client_id]
            logger.info("ws_client_disconnected", client_id=client_id, total=len(self._connections))
    
    async def send_to_client(self, client_id: str, message: WSMessage) -> bool:
        """Send message to specific client."""
        if client_id not in self._connections:
            return False
        
        connection = self._connections[client_id]
        try:
            await connection.websocket.send_text(message.model_dump_json())
            return True
        except Exception as e:
            logger.warning("ws_send_failed", client_id=client_id, error=str(e))
            await self.disconnect(client_id)
            return False
    
    async def broadcast(self, message: WSMessage, exclude: Optional[Set[str]] = None) -> int:
        """Broadcast message to all connected clients."""
        exclude = exclude or set()
        sent = 0
        
        for client_id, connection in list(self._connections.items()):
            if client_id in exclude:
                continue
            
            try:
                await connection.websocket.send_text(message.model_dump_json())
                sent += 1
            except Exception as e:
                logger.warning("ws_broadcast_failed", client_id=client_id, error=str(e))
                await self.disconnect(client_id)
        
        return sent
    
    async def broadcast_to_subscribers(self, topic: str, message: WSMessage) -> int:
        """Broadcast to clients subscribed to a topic."""
        sent = 0
        for client_id, connection in list(self._connections.items()):
            if topic in connection.subscriptions:
                try:
                    await connection.websocket.send_text(message.model_dump_json())
                    sent += 1
                except Exception:
                    await self.disconnect(client_id)
        return sent
    
    def register_handler(self, msg_type: WSMessageType, handler: Callable) -> None:
        """Register a message handler."""
        if msg_type not in self._handlers:
            self._handlers[msg_type] = []
        self._handlers[msg_type].append(handler)
    
    async def handle_message(self, client_id: str, message: WSMessage) -> None:
        """Route message to registered handlers."""
        handlers = self._handlers.get(message.type, [])
        for handler in handlers:
            try:
                await handler(client_id, message)
            except Exception as e:
                logger.error("ws_handler_error", type=message.type, error=str(e))
    
    async def start_broadcast_loop(self) -> None:
        """Start background broadcast processing."""
        self._running = True
        self._broadcast_task = asyncio.create_task(self._broadcast_loop())
    
    async def stop_broadcast_loop(self) -> None:
        """Stop background broadcast processing."""
        self._running = False
        if self._broadcast_task:
            self._broadcast_task.cancel()
            try:
                await self._broadcast_task
            except asyncio.CancelledError:
                pass
    
    async def _broadcast_loop(self) -> None:
        """Process broadcast queue."""
        while self._running:
            try:
                message, exclude = await asyncio.wait_for(
                    self._broadcast_queue.get(),
                    timeout=1.0
                )
                await self.broadcast(message, exclude)
            except asyncio.TimeoutError:
                continue
            except Exception as e:
                logger.error("broadcast_loop_error", error=str(e))
    
    def queue_broadcast(self, message: WSMessage, exclude: Optional[Set[str]] = None) -> None:
        """Queue a broadcast message (non-blocking)."""
        self._broadcast_queue.put_nowait((message, exclude or set()))
    
    def get_connection_count(self) -> int:
        """Get number of active connections."""
        return len(self._connections)
    
    def get_client_info(self, client_id: str) -> Optional[Dict]:
        """Get client connection info."""
        if client_id not in self._connections:
            return None
        conn = self._connections[client_id]
        return {
            "client_id": conn.client_id,
            "connected_at": conn.connected_at.isoformat(),
            "subscriptions": list(conn.subscriptions),
            "metadata": conn.metadata,
        }


# Global WebSocket manager instance
ws_manager = WebSocketManager()


# Convenience functions for common broadcasts
async def broadcast_state_change(state: str) -> None:
    """Broadcast state change to all clients."""
    await ws_manager.broadcast(WSMessage(
        type=WSMessageType.STATE_CHANGE,
        payload={"state": state},
    ))


async def broadcast_pipeline_update(steps: List[str], active: int) -> None:
    """Broadcast pipeline update."""
    await ws_manager.broadcast(WSMessage(
        type=WSMessageType.PIPELINE_UPDATE,
        payload={"steps": steps, "active": active},
    ))


async def broadcast_reply_token(token: str, is_final: bool = False) -> None:
    """Broadcast reply token for streaming."""
    await ws_manager.broadcast(WSMessage(
        type=WSMessageType.REPLY_TOKEN if not is_final else WSMessageType.REPLY_COMPLETE,
        payload={"token": token, "final": is_final},
    ))


async def broadcast_metrics(metrics: Dict[str, Any]) -> None:
    """Broadcast system metrics."""
    await ws_manager.broadcast(WSMessage(
        type=WSMessageType.METRICS,
        payload=metrics,
    ))


async def broadcast_log(tag: str, message: str) -> None:
    """Broadcast log entry."""
    await ws_manager.broadcast(WSMessage(
        type=WSMessageType.LOG,
        payload={"tag": tag, "message": message, "timestamp": datetime.utcnow().isoformat()},
    ))


async def broadcast_alert(message: str) -> None:
    """Broadcast alert."""
    await ws_manager.broadcast(WSMessage(
        type=WSMessageType.ALERT,
        payload={"message": message, "timestamp": datetime.utcnow().isoformat()},
    ))


async def broadcast_transcript(text: str, is_final: bool = False) -> None:
    """Broadcast voice transcript."""
    await ws_manager.broadcast(WSMessage(
        type=WSMessageType.VOICE_TRANSCRIPT if is_final else WSMessageType.VOICE_TRANSCRIPT_PARTIAL,
        payload={"text": text, "final": is_final},
    ))


async def broadcast_audio_level(level: float) -> None:
    """Broadcast audio level for visualizer."""
    await ws_manager.broadcast(WSMessage(
        type=WSMessageType.VOICE_AUDIO_LEVEL,
        payload={"level": level},
    ))