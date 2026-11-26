"""ALPHA API Routes"""
from fastapi import APIRouter, HTTPException, Depends, Query, BackgroundTasks, Header, UploadFile, File
from fastapi.responses import StreamingResponse, FileResponse
from pydantic import BaseModel, Field
from typing import Dict, Any, List, Optional
from dataclasses import asdict
import asyncio
import io

from app.core.config import settings
from app.core.logging import get_logger
from app.core.websocket_manager import WSMessageType, WSMessage
from app.services import (
    stt_service, tts_service, llm_service, desktop_service, ha_service, metrics_service,
    memory_service, laptop_service, rag_service, agent_service,
    TranscriptionResult, TTSResult, LLMMessage, LLMTaskType, LLMProvider,
    DesktopAction, HAService, SystemMetrics,
)

logger = get_logger(__name__)

router = APIRouter()


async def verify_api_key(
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    api_key: Optional[str] = Query(None),
) -> None:
    """Enforce API key authentication when security.api_key_enabled is True."""
    if not settings.security.api_key_enabled:
        return
    token = x_api_key or api_key
    if not token or token not in settings.security.api_keys:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


# ==================== Request/Response Models ====================

class STTRequest(BaseModel):
    audio_base64: str
    language: Optional[str] = None
    is_final: bool = True


class TTSRequest(BaseModel):
    text: str
    language: Optional[str] = None
    stream: bool = False
    voice: Optional[str] = None
    speed: float = 1.0


class LLMChatRequest(BaseModel):
    messages: List[Dict[str, Any]]
    tools: Optional[List[Dict]] = None
    tool_choice: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    task_type: str = "chat"
    provider: Optional[str] = None
    stream: bool = True


class DesktopActionRequest(BaseModel):
    action: str
    params: Dict[str, Any] = Field(default_factory=dict)


class HAServiceRequest(BaseModel):
    domain: str
    service: str
    service_data: Dict[str, Any] = Field(default_factory=dict)
    target: Optional[Dict[str, Any]] = None


class ConfigUpdateRequest(BaseModel):
    key: str
    value: Any


class AgentChatRequest(BaseModel):
    prompt: str
    session_id: str = "default"
    language: str = "en"


class MemoryAddRequest(BaseModel):
    fact: str
    category: str = "general"


class ReminderAddRequest(BaseModel):
    message: str
    delay_minutes: float = 5.0


# ==================== Health & System ====================

@router.get("/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "service": "ALPHA",
        "version": settings.system.version,
    }


@router.get("/system/info")
async def system_info():
    """Get system information and subsystem counts."""
    summary = metrics_service.get_summary()
    mem_count, reminders, rag_docs = await asyncio.gather(
        memory_service.get_memory_count(),
        memory_service.list_reminders(),
        rag_service.list_documents(),
    )
    return {
        "system": summary,
        "config": {
            "stt_engine": settings.stt.engine,
            "stt_model": settings.stt.model,
            "tts_engine": settings.tts.engine,
            "tts_voice": settings.tts.voice,
            "llm_primary": settings.llm.primary.provider,
            "llm_primary_model": settings.llm.primary.model,
            "llm_backup": settings.llm.backup.provider,
            "llm_backup_model": settings.llm.backup.model,
            "desktop_enabled": settings.desktop.enabled,
            "ha_enabled": settings.home_assistant.enabled,
        },
        "subsystems": {
            "tools_count": len(agent_service.get_tools_catalog()),
            "memories_count": mem_count,
            "reminders_count": len(reminders),
            "rag_docs_count": len(rag_docs),
            "stt_ready": stt_service._initialized,
            "tts_ready": tts_service._initialized,
            "llm_ready": llm_service._initialized,
        },
    }


# ==================== Agentic ReAct Endpoints ====================

@router.post("/agent/chat", dependencies=[Depends(verify_api_key)])
async def agent_chat(request: AgentChatRequest):
    """Execute autonomous JARVIS agent turn with tool calls & memory."""
    try:
        return await agent_service.run(
            prompt=request.prompt,
            session_id=request.session_id,
            language=request.language,
        )
    except Exception as e:
        logger.error("agent_chat_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/agent/stream", dependencies=[Depends(verify_api_key)])
async def agent_stream(request: AgentChatRequest):
    """Stream live JARVIS agent thoughts, tool invocations, artifacts, and reply via SSE."""
    import json

    async def event_gen():
        try:
            async for evt in agent_service.run_stream(
                prompt=request.prompt,
                session_id=request.session_id,
                language=request.language,
            ):
                yield f"data: {json.dumps(evt, default=str)}\n\n"
        except Exception as e:
            logger.error("agent_stream_failed", error=str(e))
            yield f"data: {json.dumps({'event': 'error', 'error': str(e)})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@router.get("/agent/tools")
async def agent_tools():
    """List all registered JARVIS agent skills."""
    tools = agent_service.get_tools_catalog()
    return {"tools": tools, "count": len(tools)}


@router.get("/agent/history/{session_id}")
async def agent_history(session_id: str, limit: int = Query(30, ge=1, le=100)):
    """Get persistent conversation history for a session."""
    history = await memory_service.get_history(session_id=session_id, limit=limit)
    return {"session_id": session_id, "messages": history}


@router.delete("/agent/history/{session_id}", dependencies=[Depends(verify_api_key)])
async def clear_agent_history(session_id: str):
    """Clear conversation history for a session."""
    deleted = await memory_service.clear_history(session_id=session_id)
    return {"session_id": session_id, "deleted": deleted}


# ==================== Memory & Reminder Endpoints ====================

@router.get("/memory/list")
async def memory_list(limit: int = Query(50, ge=1, le=200)):
    """List long-term semantic memories."""
    items = await memory_service.list_memories(limit=limit)
    return {"memories": items, "count": len(items)}


@router.post("/memory/add", dependencies=[Depends(verify_api_key)])
async def memory_add(request: MemoryAddRequest):
    """Add a new long-term semantic memory."""
    item = await memory_service.remember(fact=request.fact, category=request.category)
    return item


@router.get("/memory/search")
async def memory_search(q: str, limit: int = Query(5, ge=1, le=20)):
    """Semantic search over long-term memories."""
    items = await memory_service.recall(query=q, n_results=limit)
    return {"query": q, "memories": items}


@router.delete("/memory/{memory_id}", dependencies=[Depends(verify_api_key)])
async def memory_delete(memory_id: str):
    """Delete a semantic memory by ID."""
    await memory_service.delete_memory(memory_id)
    return {"deleted": memory_id}


@router.get("/reminders")
async def reminders_list(include_triggered: bool = False):
    """List scheduled reminders."""
    items = await memory_service.list_reminders(include_triggered=include_triggered)
    return {"reminders": items, "count": len(items)}


@router.post("/reminders", dependencies=[Depends(verify_api_key)])
async def reminders_add(request: ReminderAddRequest):
    """Schedule a new timed reminder."""
    return await memory_service.add_reminder(
        message=request.message,
        delay_minutes=request.delay_minutes,
    )


@router.delete("/reminders/{reminder_id}", dependencies=[Depends(verify_api_key)])
async def reminders_delete(reminder_id: int):
    """Cancel/delete a scheduled reminder."""
    ok = await memory_service.delete_reminder(reminder_id)
    return {"deleted": ok, "id": reminder_id}


# ==================== Laptop Hardware & Control Endpoints ====================

class LaptopVolumeRequest(BaseModel):
    level: Optional[int] = None
    muted: Optional[bool] = None


class LaptopBrightnessRequest(BaseModel):
    level: int


class LaptopPowerRequest(BaseModel):
    action: str


@router.get("/laptop/status")
async def laptop_status():
    """Get live Windows laptop volume, brightness, battery, and network status."""
    return await laptop_service.get_full_status()


@router.post("/laptop/volume", dependencies=[Depends(verify_api_key)])
async def laptop_volume(request: LaptopVolumeRequest):
    """Set master volume (0-100) or mute state."""
    return await laptop_service.set_volume(level=request.level, muted=request.muted)


@router.post("/laptop/brightness", dependencies=[Depends(verify_api_key)])
async def laptop_brightness(request: LaptopBrightnessRequest):
    """Set display brightness (0-100)."""
    return await laptop_service.set_brightness(level=request.level)


@router.post("/laptop/power", dependencies=[Depends(verify_api_key)])
async def laptop_power(request: LaptopPowerRequest):
    """Execute laptop power action (lock, screen_off, sleep, restart, shutdown, abort_shutdown)."""
    return await laptop_service.power_action(action=request.action)


@router.get("/laptop/apps")
async def laptop_apps(q: str = ""):
    """List or search installed Windows Start Menu applications."""
    apps = await laptop_service.discover_apps(query=q)
    return {"apps": apps[:80], "count": len(apps)}


# ==================== Document RAG Endpoints ====================

class RAGIndexPathRequest(BaseModel):
    path: str


@router.get("/rag/documents")
async def rag_list_documents():
    """List documents indexed in ChromaDB Document RAG."""
    docs = await rag_service.list_documents()
    return {"documents": docs, "count": len(docs)}


@router.post("/rag/index", dependencies=[Depends(verify_api_key)])
async def rag_index_path(request: RAGIndexPathRequest):
    """Index a local file or directory into Document RAG."""
    return await rag_service.ingest_path(path=request.path)


@router.post("/rag/upload", dependencies=[Depends(verify_api_key)])
async def rag_upload_file(file: UploadFile = File(...)):
    """Upload and index a PDF, DOCX, XLSX, Markdown, or text file into Document RAG."""
    data = await file.read()
    return await rag_service.ingest_bytes(filename=file.filename or "document.txt", data=data)


@router.get("/rag/search")
async def rag_search_documents(q: str, limit: int = Query(5, ge=1, le=20)):
    """Semantic search over indexed documents."""
    hits = await rag_service.search(query=q, n_results=limit)
    return {"query": q, "hits": hits}


@router.delete("/rag/documents/{source_name}", dependencies=[Depends(verify_api_key)])
async def rag_delete_document(source_name: str):
    """Delete an indexed document by source filename."""
    deleted = await rag_service.delete_document(source_name=source_name)
    return {"deleted_chunks": deleted, "source": source_name}


# ==================== STT Endpoints ====================

@router.post("/stt/transcribe", response_model=TranscriptionResult)
async def transcribe_audio(request: STTRequest):
    """Transcribe base64 encoded audio."""
    import base64
    
    try:
        audio_data = base64.b64decode(request.audio_base64)
        result = await stt_service.transcribe_audio(
            audio_data,
            language=request.language,
            is_final=request.is_final,
        )
        return result
    except Exception as e:
        logger.error("stt_transcribe_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/stt/info")
async def stt_info():
    """Get STT service info."""
    return stt_service.get_model_info()


# ==================== TTS Endpoints ====================

@router.post("/tts/synthesize")
async def synthesize_speech(request: TTSRequest):
    """Synthesize text to speech."""
    try:
        if request.stream:
            async def audio_stream():
                async for chunk in tts_service.synthesize_streaming(
                    request.text,
                    request.language,
                    voice=request.voice,
                    speed=request.speed,
                ):
                    yield chunk
            
            return StreamingResponse(
                audio_stream(),
                media_type="audio/wav",
                headers={"Content-Disposition": "attachment; filename=speech.wav"},
            )
        else:
            result = await tts_service.synthesize(
                request.text,
                request.language,
                voice=request.voice,
                speed=request.speed,
            )
            return StreamingResponse(
                io.BytesIO(result.audio_data),
                media_type="audio/wav",
                headers={"Content-Disposition": "attachment; filename=speech.wav"},
            )
    except Exception as e:
        logger.error("tts_synthesize_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/tts/voices")
async def list_voices():
    """List available TTS voices."""
    return await tts_service.list_available_voices()


@router.get("/tts/info")
async def tts_info():
    """Get TTS service info."""
    return tts_service.get_voice_info()


# ==================== LLM Endpoints ====================

@router.post("/llm/chat")
async def llm_chat(request: LLMChatRequest):
    """Chat with LLM (streaming or non-streaming)."""
    try:
        messages = [LLMMessage(**m) for m in request.messages]
        
        if request.stream:
            async def stream_response():
                async for chunk in llm_service.chat_stream(
                    messages=messages,
                    tools=request.tools,
                    tool_choice=request.tool_choice,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                    task_type=LLMTaskType(request.task_type),
                    provider=LLMProvider(request.provider) if request.provider else None,
                ):
                    yield f"data: {chunk.model_dump_json()}\n\n"
                yield "data: [DONE]\n\n"
            
            return StreamingResponse(
                stream_response(),
                media_type="text/event-stream",
            )
        else:
            response = await llm_service.chat(
                messages=messages,
                tools=request.tools,
                tool_choice=request.tool_choice,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                task_type=LLMTaskType(request.task_type),
                provider=LLMProvider(request.provider) if request.provider else None,
            )
            return response
    except Exception as e:
        logger.error("llm_chat_failed", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/llm/models")
async def list_models():
    """List available models."""
    return llm_service.get_available_models()


# ==================== Desktop Endpoints ====================

@router.post("/desktop/action", dependencies=[Depends(verify_api_key)])
async def desktop_action(request: DesktopActionRequest):
    """Execute desktop action."""
    action = DesktopAction(
        action=request.action,
        params=request.params,
        request_id=str(asyncio.current_task().get_name()) if asyncio.current_task() else "api",
    )
    result = await desktop_service.execute_action(action)
    return result


@router.get("/desktop/actions")
async def list_desktop_actions():
    """List available desktop actions."""
    return {"actions": desktop_service.get_available_actions()}


@router.get("/desktop/windows")
async def list_windows():
    """List all visible windows."""
    return await desktop_service.get_windows()


@router.post("/desktop/screenshot")
async def take_screenshot(region: Optional[List[int]] = None, save: bool = True):
    """Take screenshot."""
    region_tuple = tuple(region) if region else None
    return await desktop_service.take_screenshot(region=region_tuple, save=save)


@router.post("/desktop/ocr")
async def ocr_image(
    image_path: Optional[str] = None,
    base64_image: Optional[str] = None,
    region: Optional[List[int]] = None,
    lang: str = "eng",
):
    """OCR on image."""
    region_tuple = tuple(region) if region else None
    return await desktop_service.ocr_image(
        image_path=image_path,
        base64_image=base64_image,
        region=region_tuple,
        lang=lang,
    )


@router.post("/desktop/launch", dependencies=[Depends(verify_api_key)])
async def launch_app(path: str, args: str = "", working_dir: str = ""):
    """Launch application."""
    return await desktop_service.launch_application(path, args, working_dir)


@router.post("/desktop/clipboard/get")
async def get_clipboard():
    """Get clipboard content."""
    return await desktop_service.get_clipboard()


@router.post("/desktop/clipboard/set")
async def set_clipboard(text: str):
    """Set clipboard content."""
    return await desktop_service.set_clipboard(text)


# ==================== Home Assistant Endpoints ====================

@router.get("/ha/entities")
async def get_entities():
    """Get all HA entities."""
    entities = await ha_service.get_entities()
    return {"entities": [asdict(e) for e in entities], "count": len(entities)}


@router.get("/ha/entities/{entity_id}")
async def get_entity(entity_id: str):
    """Get single HA entity."""
    entity = await ha_service.get_entity(entity_id)
    if not entity:
        raise HTTPException(status_code=404, detail="Entity not found")
    return asdict(entity)


@router.get("/ha/entities/domain/{domain}")
async def get_entities_by_domain(domain: str):
    """Get entities by domain."""
    entities = await ha_service.get_entities_by_domain(domain)
    return {"entities": [asdict(e) for e in entities], "count": len(entities)}


@router.get("/ha/areas")
async def get_areas():
    """Get HA areas."""
    return {"areas": await ha_service.get_areas()}


@router.get("/ha/devices")
async def get_devices():
    """Get HA devices."""
    return {"devices": await ha_service.get_devices()}


@router.get("/ha/services")
async def get_services():
    """Get available HA services."""
    return {"services": await ha_service.get_services()}


@router.post("/ha/service")
async def call_service(request: HAServiceRequest):
    """Call HA service."""
    service = HAService(**request.model_dump())
    success = await ha_service.call_service(service)
    return {"success": success}


# Convenience endpoints
@router.post("/ha/turn_on/{entity_id}")
async def ha_turn_on(entity_id: str, **kwargs):
    return {"success": await ha_service.turn_on(entity_id, **kwargs)}


@router.post("/ha/turn_off/{entity_id}")
async def ha_turn_off(entity_id: str):
    return {"success": await ha_service.turn_off(entity_id)}


@router.post("/ha/toggle/{entity_id}")
async def ha_toggle(entity_id: str):
    return {"success": await ha_service.toggle(entity_id)}


@router.post("/ha/light/brightness/{entity_id}")
async def ha_light_brightness(entity_id: str, brightness: int):
    return {"success": await ha_service.set_light_brightness(entity_id, brightness)}


@router.post("/ha/light/color/{entity_id}")
async def ha_light_color(entity_id: str, rgb: List[int]):
    return {"success": await ha_service.set_light_color(entity_id, rgb)}


@router.post("/ha/climate/temperature/{entity_id}")
async def ha_climate_temp(entity_id: str, temperature: float):
    return {"success": await ha_service.set_climate_temperature(entity_id, temperature)}


@router.post("/ha/lock/{entity_id}")
async def ha_lock(entity_id: str):
    return {"success": await ha_service.lock(entity_id)}


@router.post("/ha/unlock/{entity_id}")
async def ha_unlock(entity_id: str):
    return {"success": await ha_service.unlock(entity_id)}


@router.post("/ha/cover/open/{entity_id}")
async def ha_cover_open(entity_id: str):
    return {"success": await ha_service.open_cover(entity_id)}


@router.post("/ha/cover/close/{entity_id}")
async def ha_cover_close(entity_id: str):
    return {"success": await ha_service.close_cover(entity_id)}


@router.post("/ha/cover/position/{entity_id}")
async def ha_cover_position(entity_id: str, position: int):
    return {"success": await ha_service.set_cover_position(entity_id, position)}


@router.post("/ha/media/play/{entity_id}")
async def ha_media_play(entity_id: str):
    return {"success": await ha_service.media_play(entity_id)}


@router.post("/ha/media/pause/{entity_id}")
async def ha_media_pause(entity_id: str):
    return {"success": await ha_service.media_pause(entity_id)}


@router.post("/ha/media/volume/{entity_id}")
async def ha_media_volume(entity_id: str, volume: float):
    return {"success": await ha_service.media_volume_set(entity_id, volume)}


@router.post("/ha/script/{script_id}")
async def ha_run_script(script_id: str):
    return {"success": await ha_service.run_script(script_id)}


@router.post("/ha/automation/{automation_id}")
async def ha_trigger_automation(automation_id: str):
    return {"success": await ha_service.trigger_automation(automation_id)}


@router.get("/ha/state")
async def ha_state():
    """Get HA connection state."""
    return {"state": ha_service.get_connection_state().value}


# ==================== Metrics Endpoints ====================

@router.get("/metrics/current")
async def get_current_metrics():
    """Get current system metrics."""
    metrics = await metrics_service.get_current()
    return asdict(metrics)


@router.get("/metrics/summary")
async def get_metrics_summary():
    """Get metrics summary."""
    return metrics_service.get_summary()


# ==================== Config Endpoints ====================

@router.get("/config")
async def get_config():
    """Get current configuration (sanitized)."""
    # Return sanitized config without secrets
    return {
        "system": settings.system.model_dump(),
        "audio": settings.audio.model_dump(),
        "stt": {k: v for k, v in settings.stt.model_dump().items() if "key" not in k.lower()},
        "tts": {k: v for k, v in settings.tts.model_dump().items() if "key" not in k.lower()},
        "llm": {
            "router": settings.llm.router.model_dump(),
            "primary": {k: v for k, v in settings.llm.primary.model_dump().items() if "key" not in k.lower()},
            "backup": {k: v for k, v in settings.llm.backup.model_dump().items() if "key" not in k.lower()},
        },
        "tools": settings.tools.model_dump(),
        "memory": settings.memory.model_dump(),
        "metrics": settings.metrics.model_dump(),
        "desktop": settings.desktop.model_dump(),
        "home_assistant": {k: v for k, v in settings.home_assistant.model_dump().items() if "token" not in k.lower()},
        "features": settings.features.model_dump(),
    }


@router.post("/config/reload")
async def reload_config():
    """Reload configuration from file."""
    from app.core.config import get_settings
    get_settings.cache_clear()
    new_settings = get_settings()
    return {"status": "reloaded", "version": new_settings.system.version}
