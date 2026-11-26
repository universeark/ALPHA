"""ALPHA Text-to-Speech Service using Piper"""
import asyncio
import io
import wave
import subprocess
import tempfile
import os
from pathlib import Path
from typing import AsyncGenerator, Optional, Dict, Any, List
from dataclasses import dataclass

import numpy as np
import re
try:
    import piper
    HAS_PIPER = True
except ImportError:
    piper = None
    HAS_PIPER = False

try:
    import edge_tts
    import av
    HAS_EDGE_TTS = True
except ImportError:
    edge_tts = None
    av = None
    HAS_EDGE_TTS = False

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# Neural voices across 25+ languages via free Edge TTS
EDGE_VOICE_MAP: Dict[str, str] = {
    "hi": "hi-IN-MadhurNeural",
    "gu": "gu-IN-NiranjanNeural",
    "mr": "mr-IN-ManoharNeural",
    "ta": "ta-IN-ValluvarNeural",
    "te": "te-IN-MohanNeural",
    "bn": "bn-IN-BashkarNeural",
    "kn": "kn-IN-GaganNeural",
    "ml": "ml-IN-MidhunNeural",
    "pa": "pa-IN-OjasNeural",
    "ur": "ur-IN-SalmanNeural",
    "es": "es-ES-AlvaroNeural",
    "fr": "fr-FR-HenriNeural",
    "de": "de-DE-ConradNeural",
    "it": "it-IT-DiegoNeural",
    "pt": "pt-BR-AntonioNeural",
    "ru": "ru-RU-DmitryNeural",
    "ja": "ja-JP-KeitaNeural",
    "ko": "ko-KR-InJoonNeural",
    "zh": "zh-CN-YunxiNeural",
    "ar": "ar-SA-HamedNeural",
    "tr": "tr-TR-AhmetNeural",
    "vi": "vi-VN-NamMinhNeural",
    "id": "id-ID-ArdiNeural",
    "nl": "nl-NL-MaartenNeural",
    "pl": "pl-PL-MarekNeural",
    "uk": "uk-UA-OstapNeural",
    "th": "th-TH-NiwatNeural",
    "en": "en-US-GuyNeural",
}


def detect_text_language(text: str, hint: Optional[str] = None) -> str:
    """Detect language from Unicode script or explicit language code hint."""
    if hint and hint.strip().lower() not in ("", "auto"):
        return hint.strip().lower().split("-")[0][:2]

    for ch in text:
        cp = ord(ch)
        if 0x0900 <= cp <= 0x097F:
            return "hi"  # Devanagari (Hindi/Marathi)
        if 0x0A80 <= cp <= 0x0AFF:
            return "gu"  # Gujarati
        if 0x0980 <= cp <= 0x09FF:
            return "bn"  # Bengali
        if 0x0B80 <= cp <= 0x0BFF:
            return "ta"  # Tamil
        if 0x0C00 <= cp <= 0x0C7F:
            return "te"  # Telugu
        if 0x0C80 <= cp <= 0x0CFF:
            return "kn"  # Kannada
        if 0x0D00 <= cp <= 0x0D7F:
            return "ml"  # Malayalam
        if 0x0A00 <= cp <= 0x0A7F:
            return "pa"  # Gurmukhi
        if 0x0600 <= cp <= 0x06FF:
            return "ar"  # Arabic script
        if 0x0400 <= cp <= 0x04FF:
            return "ru"  # Cyrillic
        if 0xAC00 <= cp <= 0xD7AF or 0x1100 <= cp <= 0x11FF:
            return "ko"  # Hangul
        if 0x3040 <= cp <= 0x30FF:
            return "ja"  # Hiragana / Katakana
        if 0x4E00 <= cp <= 0x9FFF:
            return "zh"  # CJK
        if 0x0E00 <= cp <= 0x0E7F:
            return "th"  # Thai

    # Light Latin-script European heuristics when hint == 'auto'
    low = f" {text.lower()} "
    if any(c in text for c in "ñ¿¡"):
        return "es"
    if any(w in low for w in (" bonjour ", " merci ", " je suis ", " c'est ", " avec ", " pour ")):
        return "fr"
    if any(c in text for c in "ßäöü") or any(w in low for w in (" danke ", " bitte ", " ich bin ", " und ")):
        return "de"
    if any(w in low for w in (" hola ", " gracias ", " buenos ", " cómo ", " estás ")):
        return "es"
    if any(w in low for w in (" olá ", " obrigado ", " você ", " não ")):
        return "pt"
    return "en"


@dataclass
class TTSConfig:
    """TTS service configuration."""
    voice: str = "en_US-lessac-medium"
    speaker_id: int = 0
    speed: float = 1.0
    length_scale: float = 1.0
    noise_scale: float = 0.667
    noise_w: float = 0.8
    sentence_silence: float = 0.2


@dataclass
class TTSResult:
    """Result of text-to-speech synthesis."""
    audio_data: bytes
    sample_rate: int
    duration: float
    phonemes: Optional[List[str]] = None


class TTSService:
    """Text-to-Speech service using Piper."""
    
    def __init__(self):
        self._voice: Optional[piper.Voice] = None
        self._config = TTSConfig(
            voice=settings.tts.voice,
            speaker_id=settings.tts.speaker_id,
            speed=settings.tts.speed,
            length_scale=settings.tts.length_scale,
            noise_scale=settings.tts.noise_scale,
            noise_w=settings.tts.noise_w,
            sentence_silence=settings.tts.sentence_silence,
        )
        self._initialized = False
        self._sample_rate = 22050  # Piper default
    
    async def initialize(self) -> None:
        """Initialize Piper voice."""
        if self._initialized:
            return
        
        if not HAS_PIPER:
            logger.warning("tts_disabled", msg="piper-tts is not installed")
            return
        
        logger.info("tts_initializing", voice=self._config.voice)
        
        try:
            # Load Piper voice in thread pool
            loop = asyncio.get_event_loop()
            model_p = self._get_model_path()
            config_p = self._get_config_path()
            
            self._voice = await loop.run_in_executor(
                None,
                lambda: piper.PiperVoice.load(
                    model_path=str(model_p),
                    config_path=str(config_p),
                )
            )
            
            self._sample_rate = self._voice.config.sample_rate
            self._initialized = True
            logger.info("tts_initialized", sample_rate=self._sample_rate)
            
        except Exception as e:
            logger.error("tts_init_failed", error=str(e))
            self._initialized = False
    
    def _get_model_path(self) -> str:
        """Get path to Piper model file."""
        # Check common locations
        workspace_models = Path(__file__).resolve().parent.parent.parent.parent / "models" / "piper" / self._config.voice / f"{self._config.voice}.onnx"
        possible_paths = [
            workspace_models,
            Path.cwd() / "models" / "piper" / self._config.voice / f"{self._config.voice}.onnx",
            Path.home() / ".local" / "share" / "piper" / "voices" / self._config.voice / f"{self._config.voice}.onnx",
            Path("/usr/share/piper/voices") / self._config.voice / f"{self._config.voice}.onnx",
            Path("/opt/piper/voices") / self._config.voice / f"{self._config.voice}.onnx",
        ]
        
        for path in possible_paths:
            if path.exists():
                return str(path)
        
        # Try to download if not found
        return self._download_model()
    
    def _get_config_path(self) -> str:
        """Get path to Piper config file."""
        model_path = Path(self._get_model_path())
        config_path = model_path.with_suffix(".onnx.json")
        if config_path.exists():
            return str(config_path)
        return str(model_path).replace(".onnx", ".onnx.json")
    
    def _download_model(self) -> str:
        """Download Piper model if not found."""
        import urllib.request
        
        model_dir = Path(__file__).resolve().parent.parent.parent.parent / "models" / "piper" / self._config.voice
        model_dir.mkdir(parents=True, exist_ok=True)
        
        model_path = model_dir / f"{self._config.voice}.onnx"
        config_path = model_dir / f"{self._config.voice}.onnx.json"
        
        # Format language path for HuggingFace (e.g. en_US-lessac-medium -> en/en_US/lessac/medium)
        parts = self._config.voice.split("-")
        if len(parts) >= 3:
            lang_family = parts[0].split("_")[0]
            subpath = f"{lang_family}/{parts[0]}/{parts[1]}/{parts[2]}"
        else:
            subpath = self._config.voice
        
        base_url = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{subpath}"
        model_url = f"{base_url}/{self._config.voice}.onnx"
        config_url = f"{base_url}/{self._config.voice}.onnx.json"
        
        logger.info("tts_downloading_model", voice=self._config.voice, url=model_url)
        
        req = urllib.request.Request(model_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req) as resp, open(model_path, "wb") as f:
            f.write(resp.read())
            
        req_cfg = urllib.request.Request(config_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req_cfg) as resp, open(config_path, "wb") as f:
            f.write(resp.read())
        
        return str(model_path)
    
    async def _synthesize_edge_wav(
        self,
        text: str,
        lang_code: str,
        voice: Optional[str] = None,
        speed: float = 1.0,
    ) -> Optional[TTSResult]:
        """Synthesize fluent multilingual neural speech via edge-tts and convert to 22050Hz WAV."""
        if not HAS_EDGE_TTS:
            return None
        voice_name = (voice if voice and "Neural" in voice else None) or EDGE_VOICE_MAP.get(lang_code, EDGE_VOICE_MAP["en"])
        clamped_speed = max(0.65, min(1.6, float(speed or 1.0)))
        rate_pct = int(round((clamped_speed - 1.0) * 100))
        rate_str = f"{rate_pct:+d}%"
        try:
            comm = edge_tts.Communicate(text, voice_name, rate=rate_str)
            mp3_bytes = bytearray()
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    mp3_bytes.extend(chunk["data"])
            if not mp3_bytes:
                return None

            def _decode_to_wav() -> bytes:
                resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=22050)
                pcm = bytearray()
                with av.open(io.BytesIO(bytes(mp3_bytes)), mode="r") as container:
                    for frame in container.decode(audio=0):
                        for rframe in resampler.resample(frame):
                            pcm.extend(rframe.to_ndarray().tobytes())
                buf = io.BytesIO()
                with wave.open(buf, "wb") as wav:
                    wav.setnchannels(1)
                    wav.setsampwidth(2)
                    wav.setframerate(22050)
                    wav.writeframes(bytes(pcm))
                return buf.getvalue()

            wav_data = await asyncio.get_event_loop().run_in_executor(None, _decode_to_wav)
            if len(wav_data) <= 44:
                return None
            duration = (len(wav_data) - 44) / (22050 * 2)
            return TTSResult(audio_data=wav_data, sample_rate=22050, duration=duration)
        except Exception as e:
            logger.warning("edge_tts_failed_falling_back", lang=lang_code, error=str(e))
            return None

    @staticmethod
    def _clean_for_speech(text: str) -> str:
        """Normalize markdown, URLs, code blocks, and file paths for natural speech."""
        clean = re.sub(r"```[\s\S]*?```", " Code snippet ready in the artifact vault. ", text or "")
        clean = re.sub(r"https?://\S+", "", clean)
        clean = re.sub(r"(?:[A-Za-z]:\\|/)[\w\\/. -]+/([\w.-]+)", r"\1", clean)
        clean = re.sub(r"`([^`]+)`", r"\1", clean)
        clean = re.sub(r"^\s*[-*•]\s+", "", clean, flags=re.MULTILINE)
        clean = re.sub(r"[*_#~>|]", "", clean)
        clean = re.sub(r"\s{2,}", " ", clean).strip()
        return clean

    async def synthesize(
        self,
        text: str,
        language: Optional[str] = None,
        stream: bool = False,
        voice: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> TTSResult:
        """Synthesize text to speech in English (local Piper) or neural personas across 28+ languages."""
        if not self._initialized:
            await self.initialize()

        clean = self._clean_for_speech(text)
        if not clean:
            return TTSResult(
                audio_data=b"",
                sample_rate=self._sample_rate,
                duration=0.0,
            )

        eff_speed = max(0.65, min(1.6, float(speed or self._config.speed or 1.0)))
        req_voice = (voice or "").strip()
        target_lang = detect_text_language(clean, hint=language)

        # Explicit neural voice persona OR non-English language -> Edge Neural TTS
        use_neural = bool(HAS_EDGE_TTS and ((req_voice and "Neural" in req_voice) or target_lang != "en"))
        if use_neural:
            edge_res = await self._synthesize_edge_wav(clean, target_lang, voice=req_voice or None, speed=eff_speed)
            if edge_res and edge_res.audio_data:
                return edge_res

        loop = asyncio.get_event_loop()

        def _synthesize():
            # Local offline Piper for English (and fallback if offline)
            if self._voice:
                buf = io.BytesIO()
                syn_cfg = None
                try:
                    from piper import SynthesisConfig
                    syn_cfg = SynthesisConfig(
                        speaker_id=self._config.speaker_id,
                        length_scale=round(max(0.55, min(1.6, self._config.length_scale / eff_speed)), 3),
                        noise_scale=self._config.noise_scale,
                        noise_w_scale=self._config.noise_w,
                    )
                except Exception:
                    syn_cfg = None
                with wave.open(buf, "wb") as wav:
                    wav.setnchannels(1)
                    wav.setsampwidth(2)
                    wav.setframerate(self._sample_rate)
                    gen = self._voice.synthesize(clean, syn_config=syn_cfg) if syn_cfg else self._voice.synthesize(clean)
                    for chunk in gen:
                        wav.writeframes(chunk.audio_int16_bytes)
                audio_data = buf.getvalue()
                duration = max(0.0, (len(audio_data) - 44) / (self._sample_rate * 2))
                return audio_data, duration

            # Fallback to pyttsx3 (SAPI5 Windows TTS)
            try:
                import pyttsx3
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                    temp_p = tf.name
                engine = pyttsx3.init()
                engine.save_to_file(clean, temp_p)
                engine.runAndWait()
                with open(temp_p, "rb") as f:
                    data = f.read()
                try:
                    os.remove(temp_p)
                except Exception:
                    pass
                return data, len(data) / (22050 * 2)
            except Exception as e:
                logger.error("tts_fallback_failed", error=str(e))
                return b"", 0.0

        audio_data, duration = await loop.run_in_executor(None, _synthesize)

        return TTSResult(
            audio_data=audio_data,
            sample_rate=self._sample_rate,
            duration=duration,
        )
    
    async def synthesize_streaming(
        self,
        text: str,
        language: Optional[str] = None,
        voice: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> AsyncGenerator[bytes, None]:
        """Stream synthesize text to speech cleanly across Piper & Neural engines."""
        if not self._initialized:
            await self.initialize()
        if not text or not text.strip():
            return

        target_lang = detect_text_language(text, hint=language)
        if not self._voice or target_lang != "en" or (voice and "Neural" in voice):
            res = await self.synthesize(text, language=language, voice=voice, speed=speed)
            if res and res.audio_data:
                yield res.audio_data
            return

        loop = asyncio.get_event_loop()
        queue: asyncio.Queue = asyncio.Queue()
        sentinel = object()

        def _synthesize_stream():
            try:
                for chunk in self._voice.synthesize(self._clean_for_speech(text)):
                    asyncio.run_coroutine_threadsafe(queue.put(chunk.audio_int16_bytes), loop).result()
            finally:
                asyncio.run_coroutine_threadsafe(queue.put(sentinel), loop).result()

        loop.run_in_executor(None, _synthesize_stream)
        while True:
            chunk = await queue.get()
            if chunk is sentinel:
                break
            yield chunk
    
    async def synthesize_to_file(
        self,
        text: str,
        output_path: str,
        language: Optional[str] = None,
    ) -> TTSResult:
        """Synthesize text to audio file."""
        if not self._initialized:
            await self.initialize()
        
        loop = asyncio.get_event_loop()
        
        def _synthesize_file():
            with wave.open(output_path, "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)  # 16-bit
                wav_file.setframerate(self._sample_rate)
                
                for chunk in self._voice.synthesize_stream_raw(
                    text,
                    speaker_id=self._config.speaker_id,
                    length_scale=self._config.length_scale,
                    noise_scale=self._config.noise_scale,
                    noise_w=self._config.noise_w,
                    sentence_silence=self._config.sentence_silence,
                ):
                    wav_file.writeframes(chunk)
            
            # Get duration
            with wave.open(output_path, "rb") as wav_file:
                frames = wav_file.getnframes()
                duration = frames / self._sample_rate
            
            return duration
        
        duration = await loop.run_in_executor(None, _synthesize_file)
        
        with open(output_path, "rb") as f:
            audio_data = f.read()
        
        return TTSResult(
            audio_data=audio_data,
            sample_rate=self._sample_rate,
            duration=duration,
        )
    
    def get_voice_info(self) -> Dict[str, Any]:
        """Get voice information."""
        if not self._voice:
            return {"voice": self._config.voice, "initialized": False}
        
        return {
            "voice": self._config.voice,
            "sample_rate": self._sample_rate,
            "speaker_count": len(self._voice.config.speaker_id_map) if self._voice.config.speaker_id_map else 1,
            "language": self._voice.config.language.get("code", "unknown"),
            "initialized": True,
        }
    
    async def list_available_voices(self) -> List[Dict[str, Any]]:
        """List local Piper voice plus curated persona and multilingual Edge Neural voices."""
        voices: List[Dict[str, Any]] = [
            {"id": self._config.voice, "name": "Piper Local (Offline Fast)", "language": "en", "engine": "piper", "quality": "local"},
            {"id": "en-US-GuyNeural", "name": "Guy (US Neural)", "language": "en", "engine": "edge-tts", "quality": "neural"},
            {"id": "en-US-JennyNeural", "name": "Jenny (US Neural)", "language": "en", "engine": "edge-tts", "quality": "neural"},
            {"id": "en-GB-RyanNeural", "name": "Ryan (UK Neural)", "language": "en", "engine": "edge-tts", "quality": "neural"},
            {"id": "en-IN-PrabhatNeural", "name": "Prabhat (Indian English)", "language": "en", "engine": "edge-tts", "quality": "neural"},
            {"id": "en-IN-NeerjaNeural", "name": "Neerja (Indian English)", "language": "en", "engine": "edge-tts", "quality": "neural"},
            {"id": "hi-IN-SwaraNeural", "name": "Swara (Hindi Female)", "language": "hi", "engine": "edge-tts", "quality": "neural"},
            {"id": "gu-IN-DhwaniNeural", "name": "Dhwani (Gujarati Female)", "language": "gu", "engine": "edge-tts", "quality": "neural"},
        ]
        seen = {v["id"] for v in voices}
        for lang_code, voice_id in EDGE_VOICE_MAP.items():
            if voice_id in seen:
                continue
            voices.append({
                "id": voice_id,
                "name": f"{voice_id} ({lang_code.upper()})",
                "language": lang_code,
                "engine": "edge-tts",
                "quality": "neural",
            })
        return voices
    
    async def shutdown(self) -> None:
        """Shutdown TTS service."""
        self._voice = None
        self._initialized = False
        logger.info("tts_shutdown")


# Global instance
tts_service = TTSService()