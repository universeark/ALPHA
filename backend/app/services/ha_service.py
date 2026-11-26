"""ALPHA Home Assistant Integration Service"""
import asyncio
import json
import uuid
from datetime import datetime
from typing import Dict, Any, List, Optional, Callable
from dataclasses import dataclass, field
from enum import Enum

try:
    import aiohttp
    HAS_AIOHTTP = True
except ImportError:
    aiohttp = None
    HAS_AIOHTTP = False

from app.core.config import settings
from app.core.logging import get_logger
from app.core.websocket_manager import broadcast_log

logger = get_logger(__name__)


class HAConnectionState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    AUTHENTICATING = "authenticating"
    ERROR = "error"


@dataclass
class HADevice:
    """Home Assistant device/entity."""
    entity_id: str
    name: str
    state: str
    attributes: Dict[str, Any] = field(default_factory=dict)
    device_class: Optional[str] = None
    unit_of_measurement: Optional[str] = None
    icon: Optional[str] = None
    area_id: Optional[str] = None
    device_id: Optional[str] = None
    last_updated: Optional[datetime] = None


@dataclass
class HAService:
    """Home Assistant service call."""
    domain: str
    service: str
    service_data: Dict[str, Any] = field(default_factory=dict)
    target: Optional[Dict[str, Any]] = None


class HomeAssistantService:
    """Home Assistant WebSocket integration."""
    
    def __init__(self):
        self._session: Optional[aiohttp.ClientSession] = None
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._state = HAConnectionState.DISCONNECTED
        self._url: str = settings.home_assistant.url
        self._token: str = settings.home_assistant.token
        self._entities: Dict[str, HADevice] = {}
        self._areas: Dict[str, Dict] = {}
        self._devices: Dict[str, Dict] = {}
        self._services: Dict[str, List[str]] = {}
        self._message_id = 0
        self._pending_requests: Dict[int, asyncio.Future] = {}
        self._running = False
        self._ws_task: Optional[asyncio.Task] = None
        self._reconnect_task: Optional[asyncio.Task] = None
        self._event_handlers: Dict[str, List[Callable]] = {}
    
    async def initialize(self) -> None:
        """Initialize Home Assistant connection."""
        if not settings.home_assistant.enabled:
            logger.info("ha_disabled")
            return
        
        if not HAS_AIOHTTP:
            logger.warning("ha_disabled_no_aiohttp", msg="aiohttp package not installed")
            return
        
        if not self._token:
            logger.warning("ha_no_token")
            return
        
        self._session = aiohttp.ClientSession()
        await self._connect()
        
        if settings.home_assistant.auto_discover:
            await self._discover()
        
        self._running = True
        self._ws_task = asyncio.create_task(self._ws_loop())
        logger.info("ha_service_initialized")
    
    async def _connect(self) -> None:
        """Connect to Home Assistant WebSocket."""
        ws_url = self._url.replace("http", "ws") + "/api/websocket"
        
        self._state = HAConnectionState.CONNECTING
        logger.info("ha_connecting", url=ws_url)
        
        try:
            self._ws = await self._session.ws_connect(
                ws_url,
                heartbeat=30,
                max_msg_size=10 * 1024 * 1024,
            )
            
            # Wait for auth_required
            msg = await self._ws.receive()
            if msg.type == aiohttp.WSMsgType.TEXT:
                data = json.loads(msg.data)
                if data.get("type") == "auth_required":
                    # Send auth
                    await self._ws.send_json({
                        "type": "auth",
                        "access_token": self._token,
                    })
                    
                    # Wait for auth result
                    auth_msg = await self._ws.receive()
                    auth_data = json.loads(auth_msg.data)
                    
                    if auth_data.get("type") == "auth_ok":
                        self._state = HAConnectionState.CONNECTED
                        logger.info("ha_authenticated")
                    else:
                        raise Exception(f"Auth failed: {auth_data}")
            
        except Exception as e:
            self._state = HAConnectionState.ERROR
            logger.error("ha_connect_failed", error=str(e))
            raise
    
    async def _discover(self) -> None:
        """Discover entities, areas, devices, services."""
        # Get states
        states = await self._send_command("get_states")
        if states:
            for entity in states:
                self._entities[entity["entity_id"]] = HADevice(
                    entity_id=entity["entity_id"],
                    name=entity["attributes"].get("friendly_name", entity["entity_id"]),
                    state=entity["state"],
                    attributes=entity["attributes"],
                    device_class=entity["attributes"].get("device_class"),
                    unit_of_measurement=entity["attributes"].get("unit_of_measurement"),
                    icon=entity["attributes"].get("icon"),
                    area_id=entity["attributes"].get("area_id"),
                    device_id=entity["attributes"].get("device_id"),
                    last_updated=datetime.fromisoformat(entity["last_updated"].replace("Z", "+00:00"))
                    if entity.get("last_updated") else None,
                )
        
        # Get config for areas/devices
        config = await self._send_command("get_config")
        if config:
            for area in config.get("areas", []):
                self._areas[area["area_id"]] = area
            for device in config.get("devices", []):
                self._devices[device["id"]] = device
        
        # Get services
        services = await self._send_command("get_services")
        if services:
            for domain, domain_services in services.items():
                self._services[domain] = list(domain_services.keys())
        
        logger.info("ha_discovered", entities=len(self._entities), areas=len(self._areas), devices=len(self._devices))
        await broadcast_log("HA", f"Discovered {len(self._entities)} entities")
    
    async def _ws_loop(self) -> None:
        """WebSocket message loop."""
        try:
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    await self._handle_message(data)
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logger.error("ha_ws_error", error=self._ws.exception())
                    break
        except Exception as e:
            logger.error("ha_ws_loop_error", error=str(e))
        finally:
            self._state = HAConnectionState.DISCONNECTED
            if self._running:
                await self._schedule_reconnect()
    
    async def _handle_message(self, data: Dict[str, Any]) -> None:
        """Handle incoming WebSocket message."""
        msg_type = data.get("type")
        msg_id = data.get("id")
        
        # Handle response to our requests
        if msg_id and msg_id in self._pending_requests:
            future = self._pending_requests.pop(msg_id)
            if not future.done():
                if data.get("success"):
                    future.set_result(data.get("result"))
                else:
                    future.set_exception(Exception(data.get("error", "Unknown error")))
            return
        
        # Handle events
        if msg_type == "event":
            event = data.get("event", {})
            event_type = event.get("event_type")
            event_data = event.get("data", {})
            
            if event_type == "state_changed":
                entity_id = event_data.get("entity_id")
                new_state = event_data.get("new_state")
                old_state = event_data.get("old_state")
                
                if new_state:
                    self._entities[entity_id] = HADevice(
                        entity_id=entity_id,
                        name=new_state["attributes"].get("friendly_name", entity_id),
                        state=new_state["state"],
                        attributes=new_state["attributes"],
                        device_class=new_state["attributes"].get("device_class"),
                        unit_of_measurement=new_state["attributes"].get("unit_of_measurement"),
                        icon=new_state["attributes"].get("icon"),
                        area_id=new_state["attributes"].get("area_id"),
                        device_id=new_state["attributes"].get("device_id"),
                        last_updated=datetime.fromisoformat(new_state["last_updated"].replace("Z", "+00:00"))
                        if new_state.get("last_updated") else None,
                    )
                    
                    # Notify handlers
                    for handler in self._event_handlers.get("state_changed", []):
                        try:
                            await handler(entity_id, new_state, old_state)
                        except Exception as e:
                            logger.error("ha_handler_error", error=str(e))
    
    def register_event_handler(self, event_type: str, handler: Callable) -> None:
        """Register event handler."""
        if event_type not in self._event_handlers:
            self._event_handlers[event_type] = []
        self._event_handlers[event_type].append(handler)
    
    def _get_next_id(self) -> int:
        self._message_id += 1
        return self._message_id
    
    async def _send_command(self, command_type: str, **kwargs) -> Optional[Any]:
        """Send command and wait for response."""
        if not self._ws or self._state != HAConnectionState.CONNECTED:
            return None
        
        msg_id = self._get_next_id()
        future = asyncio.get_event_loop().create_future()
        self._pending_requests[msg_id] = future
        
        await self._ws.send_json({
            "id": msg_id,
            "type": command_type,
            **kwargs,
        })
        
        try:
            return await asyncio.wait_for(future, timeout=10.0)
        except asyncio.TimeoutError:
            self._pending_requests.pop(msg_id, None)
            logger.warning("ha_command_timeout", command=command_type)
            return None
    
    # ==================== Public API ====================
    
    async def get_entities(self) -> List[HADevice]:
        """Get all entities."""
        return list(self._entities.values())
    
    async def get_entity(self, entity_id: str) -> Optional[HADevice]:
        """Get single entity."""
        return self._entities.get(entity_id)
    
    async def get_entities_by_area(self, area_id: str) -> List[HADevice]:
        """Get entities in area."""
        return [e for e in self._entities.values() if e.area_id == area_id]
    
    async def get_entities_by_domain(self, domain: str) -> List[HADevice]:
        """Get entities by domain (e.g., 'light', 'switch')."""
        return [e for e in self._entities.values() if e.entity_id.startswith(f"{domain}.")]
    
    async def call_service(self, service: HAService) -> bool:
        """Call Home Assistant service."""
        result = await self._send_command(
            "call_service",
            domain=service.domain,
            service=service.service,
            service_data=service.service_data,
            target=service.target,
        )
        return result is not None
    
    # Convenience methods
    async def turn_on(self, entity_id: str, **kwargs) -> bool:
        """Turn on entity."""
        domain = entity_id.split(".")[0]
        return await self.call_service(HAService(
            domain=domain,
            service="turn_on",
            service_data=kwargs,
            target={"entity_id": entity_id},
        ))
    
    async def turn_off(self, entity_id: str) -> bool:
        """Turn off entity."""
        domain = entity_id.split(".")[0]
        return await self.call_service(HAService(
            domain=domain,
            service="turn_off",
            target={"entity_id": entity_id},
        ))
    
    async def toggle(self, entity_id: str) -> bool:
        """Toggle entity."""
        domain = entity_id.split(".")[0]
        return await self.call_service(HAService(
            domain=domain,
            service="toggle",
            target={"entity_id": entity_id},
        ))
    
    async def set_light_brightness(self, entity_id: str, brightness: int) -> bool:
        """Set light brightness (0-255)."""
        return await self.call_service(HAService(
            domain="light",
            service="turn_on",
            service_data={"brightness": brightness},
            target={"entity_id": entity_id},
        ))
    
    async def set_light_color(self, entity_id: str, rgb: List[int]) -> bool:
        """Set light RGB color."""
        return await self.call_service(HAService(
            domain="light",
            service="turn_on",
            service_data={"rgb_color": rgb},
            target={"entity_id": entity_id},
        ))
    
    async def set_climate_temperature(self, entity_id: str, temperature: float) -> bool:
        """Set climate target temperature."""
        return await self.call_service(HAService(
            domain="climate",
            service="set_temperature",
            service_data={"temperature": temperature},
            target={"entity_id": entity_id},
        ))
    
    async def lock(self, entity_id: str) -> bool:
        """Lock lock."""
        return await self.call_service(HAService(
            domain="lock",
            service="lock",
            target={"entity_id": entity_id},
        ))
    
    async def unlock(self, entity_id: str) -> bool:
        """Unlock lock."""
        return await self.call_service(HAService(
            domain="lock",
            service="unlock",
            target={"entity_id": entity_id},
        ))
    
    async def open_cover(self, entity_id: str) -> bool:
        """Open cover."""
        return await self.call_service(HAService(
            domain="cover",
            service="open_cover",
            target={"entity_id": entity_id},
        ))
    
    async def close_cover(self, entity_id: str) -> bool:
        """Close cover."""
        return await self.call_service(HAService(
            domain="cover",
            service="close_cover",
            target={"entity_id": entity_id},
        ))
    
    async def set_cover_position(self, entity_id: str, position: int) -> bool:
        """Set cover position (0-100)."""
        return await self.call_service(HAService(
            domain="cover",
            service="set_cover_position",
            service_data={"position": position},
            target={"entity_id": entity_id},
        ))
    
    async def media_play(self, entity_id: str) -> bool:
        """Media play."""
        return await self.call_service(HAService(
            domain="media_player",
            service="media_play",
            target={"entity_id": entity_id},
        ))
    
    async def media_pause(self, entity_id: str) -> bool:
        """Media pause."""
        return await self.call_service(HAService(
            domain="media_player",
            service="media_pause",
            target={"entity_id": entity_id},
        ))
    
    async def media_volume_set(self, entity_id: str, volume: float) -> bool:
        """Set media volume (0-1)."""
        return await self.call_service(HAService(
            domain="media_player",
            service="volume_set",
            service_data={"volume_level": volume},
            target={"entity_id": entity_id},
        ))
    
    async def run_script(self, script_id: str) -> bool:
        """Run script."""
        return await self.call_service(HAService(
            domain="script",
            service="turn_on",
            target={"entity_id": f"script.{script_id}"},
        ))
    
    async def trigger_automation(self, automation_id: str) -> bool:
        """Trigger automation."""
        return await self.call_service(HAService(
            domain="automation",
            service="trigger",
            target={"entity_id": f"automation.{automation_id}"},
        ))
    
    async def get_areas(self) -> List[Dict]:
        """Get areas."""
        return list(self._areas.values())
    
    async def get_devices(self) -> List[Dict]:
        """Get devices."""
        return list(self._devices.values())
    
    async def get_services(self) -> Dict[str, List[str]]:
        """Get available services."""
        return self._services
    
    def get_connection_state(self) -> HAConnectionState:
        """Get connection state."""
        return self._state
    
    async def _schedule_reconnect(self) -> None:
        """Schedule reconnection."""
        if self._reconnect_task:
            self._reconnect_task.cancel()
        
        async def _reconnect():
            await asyncio.sleep(settings.home_assistant.reconnect_interval)
            if self._running:
                try:
                    await self._connect()
                    await self._discover()
                except Exception as e:
                    logger.error("ha_reconnect_failed", error=str(e))
                    await self._schedule_reconnect()
        
        self._reconnect_task = asyncio.create_task(_reconnect())
    
    async def shutdown(self) -> None:
        """Shutdown Home Assistant service."""
        self._running = False
        
        if self._ws_task:
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
        
        if self._reconnect_task:
            self._reconnect_task.cancel()
        
        if self._ws:
            await self._ws.close()
        
        if self._session:
            await self._session.close()
        
        self._state = HAConnectionState.DISCONNECTED
        logger.info("ha_service_shutdown")


# Global instance
ha_service = HomeAssistantService()