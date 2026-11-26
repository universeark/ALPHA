"""ALPHA WebSocket Endpoint for Real-time HUD Communication"""
import asyncio
import json
from typing import Dict, Any, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query, Depends
from fastapi.security import APIKeyQuery

from app.core.config import settings
from app.core.logging import get_logger
from app.core.websocket_manager import (
    ws_manager,
    WSMessageType,
    WSMessage,
    broadcast_state_change,
    broadcast_pipeline_update,
    broadcast_reply_token,
    broadcast_metrics,
    broadcast_log,
    broadcast_alert,
    broadcast_transcript,
    broadcast_audio_level,
)

logger = get_logger(__name__)

router = APIRouter()

# Optional API key auth for WebSocket
api_key_query = APIKeyQuery(name="api_key", auto_error=False)


async def get_optional_api_key(api_key: str = Depends(api_key_query)) -> Optional[str]:
    """Get API key from query param."""
    return api_key


@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    client_id: Optional[str] = Query(None),
    api_key: Optional[str] = Depends(get_optional_api_key),
):
    """Main WebSocket endpoint for HUD communication."""
    
    # Verify API key if required
    if settings.security.api_key_enabled and api_key not in settings.security.api_keys:
        await websocket.close(code=4001, reason="Invalid API key")
        return
    
    # Connect client
    connection = await ws_manager.connect(websocket, client_id)
    client_id = connection.client_id
    
    logger.info("ws_client_connected", client_id=client_id)
    
    try:
        # Send initial state sync
        await websocket.send_text(WSMessage(
            type=WSMessageType.STATE_SYNC,
            payload={
                "client_id": client_id,
                "server_time": asyncio.get_event_loop().time(),
            },
        ).model_dump_json())
        
        # Message handling loop
        while True:
            try:
                data = await websocket.receive_text()
                message = WSMessage.model_validate_json(data)
                
                # Handle message
                await _handle_ws_message(client_id, message)
                
            except WebSocketDisconnect:
                break
            except json.JSONDecodeError:
                logger.warning("ws_invalid_json", client_id=client_id)
            except Exception as e:
                logger.error("ws_message_error", client_id=client_id, error=str(e))
                await websocket.send_text(WSMessage(
                    type=WSMessageType.ERROR,
                    payload={"error": str(e)},
                ).model_dump_json())
    
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error("ws_connection_error", client_id=client_id, error=str(e))
    finally:
        await ws_manager.disconnect(client_id)
        logger.info("ws_client_disconnected", client_id=client_id)


async def _handle_ws_message(client_id: str, message: WSMessage) -> None:
    """Handle incoming WebSocket message from client."""
    
    # Ping/Pong
    if message.type == WSMessageType.PING:
        await ws_manager.send_to_client(client_id, WSMessage(
            type=WSMessageType.PONG,
            payload={"timestamp": message.timestamp},
        ))
        return
    
    # State change request
    if message.type == WSMessageType.STATE_CHANGE:
        state = message.payload.get("state")
        if state:
            # This would trigger backend state change
            # For now, just broadcast
            await broadcast_state_change(state)
        return
    
    # Voice commands
    if message.type == WSMessageType.VOICE_START:
        # Start listening
        await broadcast_log("VOICE", "Live microphone started via HUD")
        # Would integrate with STT service
        return
    
    if message.type == WSMessageType.VOICE_STOP:
        # Stop listening
        await broadcast_log("VOICE", "Live microphone stopped via HUD")
        return
    
    # Desktop action
    if message.type == WSMessageType.DESKTOP_ACTION:
        action_name = message.payload.get("action")
        params = message.payload.get("params", {})
        request_id = message.request_id or "ws"
        
        from app.services import desktop_service, DesktopAction
        action = DesktopAction(action=action_name, params=params, request_id=request_id)
        result = await desktop_service.execute_action(action)
        
        await ws_manager.send_to_client(client_id, WSMessage(
            type=WSMessageType.DESKTOP_RESULT,
            payload=result.__dict__,
            request_id=request_id,
        ))
        return
    
    # Home Assistant commands
    if message.type == WSMessageType.HA_SERVICE_CALL:
        from app.services import ha_service, HAService
        service = HAService(
            domain=message.payload.get("domain", ""),
            service=message.payload.get("service", ""),
            service_data=message.payload.get("service_data", {}),
            target=message.payload.get("target"),
        )
        success = await ha_service.call_service(service)
        
        await ws_manager.send_to_client(client_id, WSMessage(
            type=WSMessageType.HA_SERVICE_CALL,
            payload={"success": success, "service": f"{service.domain}.{service.service}"},
            request_id=message.request_id,
        ))
        return
    
    # Subscribe to topics
    if message.type == "subscribe":
        topics = message.payload.get("topics", [])
        connection = ws_manager._connections.get(client_id)
        if connection:
            connection.subscriptions.update(topics)
        return
    
    # Unsubscribe
    if message.type == "unsubscribe":
        topics = message.payload.get("topics", [])
        connection = ws_manager._connections.get(client_id)
        if connection:
            connection.subscriptions.difference_update(topics)
        return
    
    # Get metrics snapshot
    if message.type == WSMessageType.METRICS:
        from app.services import metrics_service
        metrics = await metrics_service.get_current()
        await ws_manager.send_to_client(client_id, WSMessage(
            type=WSMessageType.METRICS,
            payload=metrics.__dict__,
            request_id=message.request_id,
        ))
        return
    
    # Get entities
    if message.type == "ha.get_entities":
        from app.services import ha_service
        entities = await ha_service.get_entities()
        await ws_manager.send_to_client(client_id, WSMessage(
            type="ha.entities",
            payload={"entities": [e.__dict__ for e in entities]},
            request_id=message.request_id,
        ))
        return
    
    # Unknown message type
    logger.warning("ws_unknown_message_type", client_id=client_id, type=message.type)


# Additional WebSocket endpoints for specific features

@router.websocket("/ws/audio")
async def websocket_audio(websocket: WebSocket):
    """WebSocket for streaming audio (STT/TTS)."""
    await websocket.accept()
    
    try:
        while True:
            data = await websocket.receive_bytes()
            # Handle audio chunk for STT
            # This would stream to STT service
            pass
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error("ws_audio_error", error=str(e))
    finally:
        await websocket.close()


@router.websocket("/ws/metrics")
async def websocket_metrics(websocket: WebSocket, interval: float = Query(1.0)):
    """WebSocket for streaming metrics at specified interval."""
    await websocket.accept()
    
    try:
        while True:
            from app.services import metrics_service
            metrics = await metrics_service.get_current()
            await websocket.send_text(WSMessage(
                type=WSMessageType.METRICS,
                payload=metrics.__dict__,
            ).model_dump_json())
            await asyncio.sleep(interval)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error("ws_metrics_error", error=str(e))
    finally:
        await websocket.close()