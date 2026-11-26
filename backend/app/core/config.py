"""ALPHA Configuration Management"""
import os
from pathlib import Path
from typing import Optional, List
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from dotenv import load_dotenv
import yaml

# Load .env files if present
_env_paths = [
    Path(__file__).resolve().parent.parent.parent / ".env",
    Path(__file__).resolve().parent.parent.parent.parent / ".env",
    Path.cwd() / "backend" / ".env",
    Path.cwd() / ".env",
]
for _env_path in _env_paths:
    if _env_path.exists():
        load_dotenv(dotenv_path=_env_path, override=False)



class SystemConfig(BaseSettings):
    name: str = "ALPHA"
    version: str = "0.1.0"
    debug: bool = True
    data_dir: str = "data"
    log_level: str = "INFO"

    model_config = SettingsConfigDict(env_prefix="ALPHA_SYSTEM_")


class AudioConfig(BaseSettings):
    sample_rate: int = 16000
    channels: int = 1
    chunk_size: int = 1024
    vad_threshold: float = 0.5
    vad_frame_ms: int = 30

    model_config = SettingsConfigDict(env_prefix="ALPHA_AUDIO_")


class WakeWordConfig(BaseSettings):
    enabled: bool = True
    access_key: str = ""
    keywords: List[str] = ["alpha", "hey alpha"]
    sensitivities: List[float] = [0.7, 0.65]

    model_config = SettingsConfigDict(env_prefix="ALPHA_WAKE_WORD_")


class STTCloudFallbackConfig(BaseSettings):
    enabled: bool = False
    provider: str = "groq"
    api_key: str = ""
    model_config = SettingsConfigDict(extra="ignore")


class STTConfig(BaseSettings):
    engine: str = "faster-whisper"
    model: str = "large-v3"
    device: str = "auto"
    compute_type: str = "float16"
    language: str = "auto"
    beam_size: int = 5
    vad_filter: bool = True
    vad_parameters: dict = {}
    cloud_fallback: Optional[STTCloudFallbackConfig] = None
    cloud_fallback_enabled: bool = False
    cloud_fallback_provider: str = "groq"
    cloud_fallback_api_key: str = ""

    model_config = SettingsConfigDict(env_prefix="ALPHA_STT_", extra="ignore")


class TTSCloudFallbackConfig(BaseSettings):
    enabled: bool = False
    provider: str = "elevenlabs"
    api_key: str = ""
    voice_id: str = ""
    model_config = SettingsConfigDict(extra="ignore")


class TTSConfig(BaseSettings):
    engine: str = "piper"
    voice: str = "en_US-lessac-medium"
    speaker_id: int = 0
    speed: float = 1.0
    length_scale: float = 1.0
    noise_scale: float = 0.667
    noise_w: float = 0.8
    sentence_silence: float = 0.2
    cloud_fallback: Optional[TTSCloudFallbackConfig] = None
    cloud_fallback_enabled: bool = False
    cloud_fallback_provider: str = "elevenlabs"
    cloud_fallback_api_key: str = ""
    cloud_fallback_voice_id: str = ""

    model_config = SettingsConfigDict(env_prefix="ALPHA_TTS_", extra="ignore")


class LLMProviderConfig(BaseSettings):
    provider: str
    model: str
    api_key: str
    temperature: float = 0.7
    max_tokens: int = 4096
    top_p: float = 0.9

    model_config = SettingsConfigDict(env_prefix="ALPHA_LLM_")


class LLMRouterConfig(BaseSettings):
    strategy: str = "groq_first"
    task_routing: dict = {}

    model_config = SettingsConfigDict(env_prefix="ALPHA_LLM_ROUTER_")


class LLMConfig(BaseSettings):
    primary: LLMProviderConfig
    backup: LLMProviderConfig
    router: LLMRouterConfig

    model_config = SettingsConfigDict(env_prefix="ALPHA_LLM_")


class ToolsConfig(BaseSettings):
    enabled: bool = True
    parallel_execution: bool = True
    timeout_seconds: int = 30
    max_retries: int = 2

    model_config = SettingsConfigDict(env_prefix="ALPHA_TOOLS_")


class MemoryConfig(BaseSettings):
    enabled: bool = True
    persist_dir: str = "data/chroma"
    collection_name: str = "alpha_memory"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_device: str = "cpu"
    max_results: int = 10
    similarity_threshold: float = 0.7

    model_config = SettingsConfigDict(env_prefix="ALPHA_MEMORY_")


class MetricsConfig(BaseSettings):
    enabled: bool = True
    interval_seconds: int = 1
    broadcast_ws: bool = True
    gpu_monitoring: bool = True

    model_config = SettingsConfigDict(env_prefix="ALPHA_METRICS_")


class DesktopConfig(BaseSettings):
    enabled: bool = True
    platform: str = "windows"
    screenshot_enabled: bool = True
    ocr_enabled: bool = True
    tesseract_path: str = ""

    model_config = SettingsConfigDict(env_prefix="ALPHA_DESKTOP_")


class HomeAssistantConfig(BaseSettings):
    enabled: bool = True
    url: str = "http://homeassistant.local:8123"
    token: str = ""
    auto_discover: bool = True
    reconnect_interval: int = 30

    model_config = SettingsConfigDict(env_prefix="ALPHA_HOME_ASSISTANT_")


class WebSocketConfig(BaseSettings):
    host: str = "0.0.0.0"
    port: int = 8765
    ping_interval: int = 20
    ping_timeout: int = 10
    max_message_size: int = 10485760

    model_config = SettingsConfigDict(env_prefix="ALPHA_WEBSOCKET_")


class APIConfig(BaseSettings):
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: List[str] = []

    model_config = SettingsConfigDict(env_prefix="ALPHA_API_")


class FrontendConfig(BaseSettings):
    enabled: bool = True
    directory: str = "../frontend/public"
    spa_mode: bool = True

    model_config = SettingsConfigDict(env_prefix="ALPHA_FRONTEND_")


class SecurityConfig(BaseSettings):
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    jwt_expiry_hours: int = 24
    api_key_enabled: bool = False
    api_keys: List[str] = []

    model_config = SettingsConfigDict(env_prefix="ALPHA_SECURITY_")


class LoggingConfig(BaseSettings):
    level: str = "INFO"
    format: str = "json"
    file: str = "logs/alpha.log"
    max_size_mb: int = 100
    backup_count: int = 5

    model_config = SettingsConfigDict(env_prefix="ALPHA_LOGGING_")


class SchedulerConfig(BaseSettings):
    enabled: bool = True
    timezone: str = "UTC"

    model_config = SettingsConfigDict(env_prefix="ALPHA_SCHEDULER_")


class FeaturesConfig(BaseSettings):
    voice_chat: bool = True
    desktop_control: bool = True
    home_automation: bool = True
    code_generation: bool = True
    web_browsing: bool = True
    document_rag: bool = True
    proactive_suggestions: bool = False
    multi_user: bool = False

    model_config = SettingsConfigDict(env_prefix="ALPHA_FEATURES_")


class Settings(BaseSettings):
    system: SystemConfig = SystemConfig()
    audio: AudioConfig = AudioConfig()
    wake_word: WakeWordConfig = WakeWordConfig()
    stt: STTConfig = STTConfig()
    tts: TTSConfig = TTSConfig()
    llm: LLMConfig
    tools: ToolsConfig = ToolsConfig()
    memory: MemoryConfig = MemoryConfig()
    metrics: MetricsConfig = MetricsConfig()
    desktop: DesktopConfig = DesktopConfig()
    home_assistant: HomeAssistantConfig = HomeAssistantConfig()
    websocket: WebSocketConfig = WebSocketConfig()
    api: APIConfig = APIConfig()
    frontend: FrontendConfig = FrontendConfig()
    security: SecurityConfig
    logging: LoggingConfig = LoggingConfig()
    scheduler: SchedulerConfig = SchedulerConfig()
    features: FeaturesConfig = FeaturesConfig()

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )

    @classmethod
    def from_yaml(cls, yaml_path: str) -> "Settings":
        """Load settings from YAML file with environment variable interpolation."""
        with open(yaml_path, "r") as f:
            content = f.read()

        # Replace ${VAR} or ${VAR:-default} with environment variables
        import re
        def replace_env(match):
            expr = match.group(1)
            if ":-" in expr:
                var_name, default_val = expr.split(":-", 1)
            else:
                var_name, default_val = expr, ""
            return os.environ.get(var_name, default_val)

        content = re.sub(r'\$\{([^}]+)\}', replace_env, content)
        data = yaml.safe_load(content)

        # Flatten nested dicts for pydantic
        return cls(**data)


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    config_path = Path(__file__).parent.parent.parent.parent / "config" / "config.yaml"
    if config_path.exists():
        return Settings.from_yaml(str(config_path))
    return Settings()  # Fallback to env-only


settings = get_settings()