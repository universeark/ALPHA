"""ALPHA Services Package"""
from app.services.stt_service import stt_service, STTService, TranscriptionResult
from app.services.tts_service import tts_service, TTSService, TTSResult
from app.services.llm_service import llm_service, LLMService, LLMProvider, LLMTaskType, LLMMessage, LLMResponse, LLMStreamChunk
from app.services.desktop_service import desktop_service, DesktopService, DesktopAction, DesktopResult
from app.services.ha_service import ha_service, HomeAssistantService, HADevice, HAService, HAConnectionState
from app.services.metrics_service import metrics_service, MetricsService, SystemMetrics
from app.services.memory_service import memory_service, MemoryService
from app.services.laptop_service import laptop_service, LaptopService
from app.services.rag_service import rag_service, RAGService
from app.services.agent_service import agent_service, AgentService

__all__ = [
    # STT
    "stt_service",
    "STTService",
    "TranscriptionResult",
    # TTS
    "tts_service",
    "TTSService",
    "TTSResult",
    # LLM
    "llm_service",
    "LLMService",
    "LLMProvider",
    "LLMTaskType",
    "LLMMessage",
    "LLMResponse",
    "LLMStreamChunk",
    # Desktop
    "desktop_service",
    "DesktopService",
    "DesktopAction",
    "DesktopResult",
    # Home Assistant
    "ha_service",
    "HomeAssistantService",
    "HADevice",
    "HAService",
    "HAConnectionState",
    # Metrics
    "metrics_service",
    "MetricsService",
    "SystemMetrics",
    # Memory, Laptop, RAG & Agent
    "memory_service",
    "MemoryService",
    "laptop_service",
    "LaptopService",
    "rag_service",
    "RAGService",
    "agent_service",
    "AgentService",
]