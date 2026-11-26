"""Tests for ALPHA Voice Pipeline (Faster-Whisper & Piper TTS)"""
import sys
import asyncio
import pytest
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.services.tts_service import tts_service, detect_text_language
from app.services.stt_service import stt_service, normalize_lang_code, _trim_and_normalize_audio
import numpy as np


@pytest.mark.asyncio
async def test_tts_synthesis():
    """Verify Piper TTS synthesizes speech into a valid WAV file."""
    await tts_service.initialize()
    result = await tts_service.synthesize("ALPHA system test.")
    
    assert result is not None
    assert len(result.audio_data) > 0
    # Must be valid WAV container starting with RIFF
    assert result.audio_data.startswith(b"RIFF")
    assert b"WAVE" in result.audio_data[:12]
    assert result.duration > 0
    assert result.sample_rate > 0


@pytest.mark.asyncio
async def test_stt_transcription():
    """Verify Faster-Whisper transcribes speech audio accurately."""
    # First generate speech
    await tts_service.initialize()
    tts_result = await tts_service.synthesize("Testing voice input.")
    
    # Transcribe speech
    await stt_service.initialize()
    stt_result = await stt_service.transcribe_audio(tts_result.audio_data)
    
    assert stt_result is not None
    assert len(stt_result.text.strip()) > 0
    # Should contain 'Testing' or 'voice'
    text_lower = stt_result.text.lower()
    assert "testing" in text_lower or "voice" in text_lower or "input" in text_lower


@pytest.mark.asyncio
async def test_stt_model_info():
    """Verify STT service reports model information."""
    info = stt_service.get_model_info()
    assert "engine" in info
    assert "model" in info


def test_multilingual_language_detection_and_normalization():
    """Verify ISO normalization and Unicode/hint language detection across scripts."""
    assert normalize_lang_code("Hindi") == "hi"
    assert normalize_lang_code("Gujarati") == "gu"
    assert normalize_lang_code("gu-IN") == "gu"
    assert normalize_lang_code("auto") == "auto"
    assert detect_text_language("नमस्ते, मैं अल्फा हूँ।") == "hi"
    assert detect_text_language("કેમ છો? હું આલ્ફા છું.") == "gu"
    assert detect_text_language("こんにちは、アルファです。") == "ja"
    assert detect_text_language("مرحبا أنا ألفا") == "ar"
    assert detect_text_language("Hola, ¿cómo estás?", hint="es-ES") == "es"
    assert detect_text_language("Hello Aryan, how can I help?") == "en"


@pytest.mark.asyncio
async def test_multilingual_tts_synthesis():
    """Verify multilingual Edge Neural TTS synthesizes valid WAV audio for non-English text."""
    await tts_service.initialize()
    result = await tts_service.synthesize("नमस्ते, मैं अल्फा हूँ।", language="hi")
    assert result is not None
    assert len(result.audio_data) > 0
    assert result.audio_data.startswith(b"RIFF")
    assert b"WAVE" in result.audio_data[:12]
    assert result.duration > 0


@pytest.mark.asyncio
async def test_voice_speed_persona_and_audio_trimming():
    """Verify TTS speed/voice overrides and STT silence trimming + soft-mic normalization."""
    await tts_service.initialize()
    fast_res = await tts_service.synthesize(
        "Voice control calibration complete.",
        language="en",
        voice="en-US-JennyNeural",
        speed=1.25,
    )
    assert fast_res.audio_data.startswith(b"RIFF")
    assert fast_res.duration > 0

    # Quiet sine tone surrounded by 1 second of leading/trailing dead silence
    silence = np.zeros(16000, dtype=np.float32)
    t = np.linspace(0, 0.5, 8000, endpoint=False, dtype=np.float32)
    tone = 0.03 * np.sin(2 * np.pi * 440 * t)
    padded = np.concatenate([silence, tone, silence])
    trimmed, post_rms = _trim_and_normalize_audio(padded, 16000)
    assert len(trimmed) < len(padded)
    assert post_rms > 0.01
