"""ALPHA Speech-to-Text Service using Faster-Whisper"""
import asyncio
import io
import wave
import numpy as np
from typing import AsyncGenerator, Optional, Dict, Any, List
from dataclasses import dataclass
from pathlib import Path

try:
    from faster_whisper import WhisperModel
    HAS_WHISPER = True
except ImportError:
    WhisperModel = None
    HAS_WHISPER = False

try:
    import webrtcvad
    HAS_VAD = True
except ImportError:
    webrtcvad = None
    HAS_VAD = False

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# Normalize Whisper / Groq verbose_json language names to ISO-639-1 codes
LANG_NAME_TO_ISO: Dict[str, str] = {
    "english": "en", "hindi": "hi", "gujarati": "gu", "marathi": "mr",
    "tamil": "ta", "telugu": "te", "bengali": "bn", "kannada": "kn",
    "malayalam": "ml", "punjabi": "pa", "urdu": "ur", "spanish": "es",
    "french": "fr", "german": "de", "italian": "it", "portuguese": "pt",
    "russian": "ru", "japanese": "ja", "korean": "ko", "chinese": "zh",
    "arabic": "ar", "turkish": "tr", "vietnamese": "vi", "indonesian": "id",
    "dutch": "nl", "polish": "pl", "ukrainian": "uk", "thai": "th",
}


HALLUCINATION_PHRASES = frozenset({
    "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "bye", "bye.", "you", "you.", "subtitles by", "amara.org",
})


def _trim_and_normalize_audio(samples: np.ndarray, sample_rate: int = 16000) -> tuple[np.ndarray, float]:
    """Trim leading/trailing silence with 150ms padding and normalize soft mic gain."""
    if samples is None or len(samples) == 0:
        return np.zeros(0, dtype=np.float32), 0.0

    abs_s = np.abs(samples)
    peak = float(np.max(abs_s))
    rms = float(np.sqrt(np.mean(samples ** 2)))
    if peak < 0.002:
        return samples, rms

    # Detect active frames (30ms windows) above noise threshold
    win = max(1, int(sample_rate * 0.03))
    thresh = max(0.004, peak * 0.05)
    active = abs_s > thresh
    nz = np.flatnonzero(active)
    if len(nz) > 0:
        pad = int(sample_rate * 0.15)
        start = max(0, int(nz[0]) - pad)
        end = min(len(samples), int(nz[-1]) + pad)
        samples = samples[start:end]
        rms = float(np.sqrt(np.mean(samples ** 2)))
        peak = float(np.max(np.abs(samples)))

    # Gently boost quiet laptop microphones without clipping loud speech
    if 0.003 < peak < 0.25:
        gain = min(8.0, 0.35 / peak)
        samples = np.clip(samples * gain, -0.95, 0.95).astype(np.float32)

    return samples, rms


def normalize_lang_code(lang: Optional[str]) -> str:
    if not lang:
        return "en"
    low = lang.strip().lower()
    if low == "auto":
        return "auto"
    if len(low) == 2:
        return low
    if "-" in low:
        return low.split("-")[0]
    return LANG_NAME_TO_ISO.get(low, low[:2] if len(low) >= 2 else "en")


@dataclass
class TranscriptionResult:
    """Result of speech transcription."""
    text: str
    language: str
    language_probability: float
    duration: float
    segments: List[Dict[str, Any]]
    is_final: bool = True


@dataclass
class STTConfig:
    """STT service configuration."""
    model: str = "large-v3"
    device: str = "auto"
    compute_type: str = "float16"
    language: str = "en"
    beam_size: int = 5
    vad_filter: bool = True
    vad_parameters: Dict = None


class STTService:
    """Speech-to-Text service using Faster-Whisper."""
    
    def __init__(self):
        self._model: Optional[WhisperModel] = None
        self._vad: Optional[webrtcvad.Vad] = None
        self._config = STTConfig(
            model=settings.stt.model,
            device=settings.stt.device,
            compute_type=settings.stt.compute_type,
            language=settings.stt.language,
            beam_size=settings.stt.beam_size,
            vad_filter=settings.stt.vad_filter,
            vad_parameters=settings.stt.vad_parameters or {},
        )
        self._initialized = False
        self._sample_rate = settings.audio.sample_rate
    
    async def initialize(self) -> None:
        """Initialize Whisper model and VAD."""
        if self._initialized:
            return
        
        if not HAS_WHISPER:
            logger.warning("stt_disabled", msg="faster-whisper is not installed")
            return
        
        logger.info("stt_initializing", model=self._config.model, device=self._config.device)
        
        # Initialize VAD if available
        if webrtcvad:
            try:
                self._vad = webrtcvad.Vad(int(self._config.vad_parameters.get("aggressiveness", 3)))
            except Exception:
                self._vad = None
        
        # Determine safe device and compute type (e.g. int8 for CPU)
        device = "cpu" if self._config.device in ("auto", "cpu") else self._config.device
        compute_type = "int8" if device == "cpu" and self._config.compute_type in ("float16", "auto") else self._config.compute_type
        
        # Initialize Whisper model in thread pool (blocking call)
        loop = asyncio.get_event_loop()
        self._model = await loop.run_in_executor(
            None,
            lambda: WhisperModel(
                self._config.model,
                device=device,
                compute_type=compute_type,
            )
        )
        
        self._initialized = True
        logger.info("stt_initialized")
    
    def is_speech(self, audio_chunk: bytes) -> bool:
        """Check if audio chunk contains speech using VAD."""
        if not self._vad:
            return True
        
        # WebRTC VAD requires 10, 20, or 30ms frames at 8000, 16000, 32000, 48000 Hz
        frame_duration = 30  # ms
        frame_size = int(self._sample_rate * frame_duration / 1000) * 2  # 16-bit = 2 bytes
        
        if len(audio_chunk) != frame_size:
            # Pad or trim to correct size
            if len(audio_chunk) < frame_size:
                audio_chunk = audio_chunk + b'\x00' * (frame_size - len(audio_chunk))
            else:
                audio_chunk = audio_chunk[:frame_size]
        
        try:
            return self._vad.is_speech(audio_chunk, self._sample_rate)
        except Exception:
            return True
    
    def _decode_audio_safely(self, audio_data: bytes) -> Optional[np.ndarray]:
        """Safely decode audio bytes into 16kHz float32 numpy array."""
        if not audio_data or len(audio_data) < 4:
            return None

        # 1. Standard WAV format (starts with 'RIFF')
        if audio_data.startswith(b"RIFF") and len(audio_data) >= 44:
            try:
                with wave.open(io.BytesIO(audio_data), "rb") as wav:
                    n_channels = wav.getnchannels()
                    sampwidth = wav.getsampwidth()
                    framerate = wav.getframerate()
                    n_frames = wav.getnframes()
                    if n_frames == 0:
                        return None
                    raw_frames = wav.readframes(n_frames)

                    if sampwidth == 2:
                        samples = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0
                    elif sampwidth == 4:
                        samples = np.frombuffer(raw_frames, dtype=np.int32).astype(np.float32) / 2147483648.0
                    elif sampwidth == 1:
                        samples = (np.frombuffer(raw_frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
                    else:
                        samples = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0

                    if n_channels > 1:
                        samples = samples[::n_channels]

                    if framerate != 16000 and len(samples) > 0:
                        new_len = int(len(samples) * 16000 / framerate)
                        indices = np.linspace(0, len(samples) - 1, new_len)
                        samples = np.interp(indices, np.arange(len(samples)), samples).astype(np.float32)

                    return samples
            except Exception as e:
                logger.warning("wav_decode_failed_trying_container", error=str(e))

        # 2. Container formats via Faster-Whisper decode_audio (PyAV: WebM, OGG, MP3, etc.)
        try:
            from faster_whisper.audio import decode_audio
            return decode_audio(io.BytesIO(audio_data), sampling_rate=16000)
        except Exception as e:
            logger.debug("container_decode_failed_trying_raw", error=str(e))

        # 3. Fallback: Raw 16-bit PCM (ensure even byte length)
        try:
            even_bytes = len(audio_data) - (len(audio_data) % 2)
            if even_bytes >= 2:
                return np.frombuffer(audio_data[:even_bytes], dtype=np.int16).astype(np.float32) / 32768.0
        except Exception as e:
            logger.warning("raw_pcm_decode_failed", error=str(e))

        return None

    async def _transcribe_groq_whisper(
        self,
        samples: np.ndarray,
        language: Optional[str] = None,
    ) -> Optional[TranscriptionResult]:
        """Use Groq whisper-large-v3-turbo for high-accuracy 99-language transcription."""
        groq_key = (
            (settings.stt.cloud_fallback.api_key if settings.stt.cloud_fallback else "")
            or settings.llm.primary.api_key
        )
        if not groq_key:
            return None
        try:
            from groq import AsyncGroq

            buf = io.BytesIO()
            pcm_i16 = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
            with wave.open(buf, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(pcm_i16.tobytes())

            client = AsyncGroq(api_key=groq_key)
            try:
                kwargs: Dict[str, Any] = {
                    "file": ("audio.wav", buf.getvalue()),
                    "model": "whisper-large-v3-turbo",
                    "response_format": "verbose_json",
                }
                if language and language != "auto":
                    kwargs["language"] = normalize_lang_code(language)
                res = await client.audio.transcriptions.create(**kwargs)
            finally:
                await client.close()

            detected = normalize_lang_code(getattr(res, "language", None) or language or "en")
            duration = float(getattr(res, "duration", 0.0) or (len(samples) / 16000.0))
            return TranscriptionResult(
                text=(getattr(res, "text", "") or "").strip(),
                language=detected,
                language_probability=1.0,
                duration=duration,
                segments=[],
                is_final=True,
            )
        except Exception as e:
            logger.debug("groq_whisper_fallback_to_local", error=str(e))
            return None

    async def transcribe_audio(
        self,
        audio_data: bytes,
        language: Optional[str] = None,
        is_final: bool = True,
        prefer_local: bool = False,
    ) -> TranscriptionResult:
        """Transcribe audio data to text in any language (Groq Whisper Turbo + local Faster-Whisper)."""
        if not self._initialized:
            await self.initialize()

        loop = asyncio.get_event_loop()
        raw_samples = await loop.run_in_executor(None, lambda: self._decode_audio_safely(audio_data))
        if raw_samples is None or len(raw_samples) < 160:
            return TranscriptionResult(
                text="",
                language="en",
                language_probability=1.0,
                duration=0.0,
                segments=[],
                is_final=is_final,
            )

        samples, rms = _trim_and_normalize_audio(raw_samples, self._sample_rate)

        if language == "auto":
            effective_lang = None
        elif language:
            effective_lang = normalize_lang_code(language)
        else:
            cfg_lang = None if not self._config.language or self._config.language == "auto" else normalize_lang_code(self._config.language)
            effective_lang = cfg_lang

        # Skip silent audio quickly before calling cloud STT
        cloud_enabled = bool(settings.stt.cloud_fallback and settings.stt.cloud_fallback.enabled)
        if not prefer_local and cloud_enabled and len(samples) >= 3200 and rms > 0.0025:
            cloud_res = await self._transcribe_groq_whisper(samples, effective_lang)
            if cloud_res and cloud_res.text:
                low_txt = cloud_res.text.strip().lower()
                if rms < 0.007 and cloud_res.duration < 1.6 and low_txt in HALLUCINATION_PHRASES:
                    cloud_res.text = ""
                else:
                    cloud_res.is_final = is_final
                    return cloud_res

        def _transcribe():
            try:
                segments, info = self._model.transcribe(
                    samples,
                    language=effective_lang,
                    beam_size=self._config.beam_size,
                    vad_filter=self._config.vad_filter,
                    vad_parameters=self._config.vad_parameters,
                )
                return list(segments), info
            except Exception as e:
                logger.warning("stt_transcription_exception", error=str(e))
                return [], type("TranscriptionInfo", (), {
                    "language": effective_lang or "en",
                    "language_probability": 1.0,
                    "duration": float(len(samples) / 16000.0),
                })()

        segments, info = await loop.run_in_executor(None, _transcribe)
        text = " ".join(seg.text for seg in segments).strip()

        segment_list = [
            {
                "start": seg.start,
                "end": seg.end,
                "text": seg.text,
                "avg_logprob": seg.avg_logprob,
                "compression_ratio": seg.compression_ratio,
                "no_speech_prob": seg.no_speech_prob,
            }
            for seg in segments
        ]

        return TranscriptionResult(
            text=text,
            language=normalize_lang_code(info.language),
            language_probability=info.language_probability,
            duration=info.duration,
            segments=segment_list,
            is_final=is_final,
        )
    
    async def transcribe_streaming(
        self,
        audio_chunks: AsyncGenerator[bytes, None],
        language: Optional[str] = None,
    ) -> AsyncGenerator[TranscriptionResult, None]:
        """Stream transcribe audio chunks (for real-time)."""
        if not self._initialized:
            await self.initialize()
        
        # Buffer for accumulating audio
        buffer = bytearray()
        min_buffer_size = self._sample_rate * 2  # 1 second minimum
        max_buffer_size = self._sample_rate * 30  # 30 seconds maximum
        
        async for chunk in audio_chunks:
            buffer.extend(chunk)
            
            # Process when we have enough audio
            if len(buffer) >= min_buffer_size:
                # Keep buffer manageable
                if len(buffer) > max_buffer_size:
                    buffer = buffer[-max_buffer_size:]
                
                # Transcribe current buffer
                result = await self.transcribe_audio(
                    bytes(buffer),
                    language=language,
                    is_final=False,
                )
                
                if result.text.strip():
                    yield result
        
        # Final transcription with remaining buffer
        if buffer:
            result = await self.transcribe_audio(bytes(buffer), language=language, is_final=True)
            if result.text.strip():
                yield result
    
    async def transcribe_file(self, file_path: str) -> TranscriptionResult:
        """Transcribe audio file."""
        if not self._initialized:
            await self.initialize()
        
        loop = asyncio.get_event_loop()
        
        def _transcribe_file():
            segments, info = self._model.transcribe(
                file_path,
                language=self._config.language if self._config.language != "auto" else None,
                beam_size=self._config.beam_size,
                vad_filter=self._config.vad_filter,
                vad_parameters=self._config.vad_parameters,
            )
            return list(segments), info
        
        segments, info = await loop.run_in_executor(None, _transcribe_file)
        
        text = " ".join(seg.text for seg in segments).strip()
        
        return TranscriptionResult(
            text=text,
            language=info.language,
            language_probability=info.language_probability,
            duration=info.duration,
            segments=[
                {
                    "start": seg.start,
                    "end": seg.end,
                    "text": seg.text,
                    "avg_logprob": seg.avg_logprob,
                }
                for seg in segments
            ],
        )
    
    def get_model_info(self) -> Dict[str, Any]:
        """Get model information."""
        return {
            "engine": "faster-whisper",
            "model": self._config.model,
            "device": self._config.device,
            "compute_type": self._config.compute_type,
            "initialized": self._initialized,
        }
    
    async def shutdown(self) -> None:
        """Shutdown STT service."""
        self._model = None
        self._vad = None
        self._initialized = False
        logger.info("stt_shutdown")


# Global instance
stt_service = STTService()