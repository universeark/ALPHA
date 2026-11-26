"""ALPHA Standalone Local Voice Assistant
100% Free, 100% Local Voice Pipeline using Faster-Whisper + Piper TTS.
"""
import sys
import os
import asyncio
import collections
import time
import io
import wave
from pathlib import Path
import numpy as np

# Ensure backend directory is in sys.path
backend_dir = Path(__file__).resolve().parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

import sounddevice as sd
import winsound

from app.core.config import settings
from app.services.stt_service import stt_service
from app.services.tts_service import tts_service
from app.services.llm_service import llm_service, LLMMessage
from app.services.memory_service import memory_service
from app.services.agent_service import agent_service


class AlphaVoiceAssistant:
    """Hands-free, local voice assistant for ALPHA."""
    
    def __init__(
        self,
        sample_rate: int = 16000,
        silence_threshold: float = 0.02,
        language: str | None = None,
        speed: float = 1.0,
        voice: str | None = None,
    ):
        self.sample_rate = sample_rate
        self.silence_threshold = silence_threshold
        self.language = (language or settings.stt.language or "en").strip().lower()
        self.speed = max(0.65, min(1.6, float(speed or 1.0)))
        self.voice = voice
        self.history = [
            LLMMessage(
                role="system",
                content=(
                    "You are ALPHA, an advanced, highly capable, intelligent AI assistant inspired by JARVIS. "
                    "Keep your verbal spoken responses concise, direct, helpful, and natural. "
                    "Avoid formatting symbols like markdown asterisks or code blocks in spoken responses."
                ),
            )
        ]
        self._running = False
        
    async def initialize(self):
        """Initialize local AI voice models."""
        print("\n" + "=" * 50)
        print("  🤖 ALPHA // NEURAL VOICE SYSTEM")
        print("  100% Free, Local Speech-to-Text & Text-to-Speech")
        print("=" * 50 + "\n")
        
        print("  [1/3] Loading local STT (Faster-Whisper)...")
        await stt_service.initialize()
        print("        ✓ Whisper engine ready.")
        
        print("  [2/3] Loading local TTS (Piper Voice)...")
        await tts_service.initialize()
        print("        ✓ Piper neural voice ready.")
        
        print("  [3/3] Initializing LLM brain & Agentic Skills...")
        await memory_service.initialize()
        await llm_service.initialize()
        print("        ✓ Reasoning engine & 15 JARVIS skills ready.")
        
        # Audio test greeting
        await self.speak("ALPHA voice system is online. How may I assist you?")
        print("\n" + "-" * 50)
        print("  🎙️ READY. [ENTER] talk | 'w' Hey-ALPHA wake mode | 'q' quit")
        print("-" * 50 + "\n")

    async def speak(self, text: str, language: str | None = None):
        """Synthesize and speak text out loud through PC speakers in the target language."""
        if not text.strip():
            return
            
        import re
        clean_text = re.sub(r'[*_#`~>\[\]\(\)]', '', text).strip()
        print(f"\n🗣️ ALPHA: {clean_text}")
        tts_result = await tts_service.synthesize(clean_text, language=language, voice=self.voice, speed=self.speed)
        
        if tts_result and tts_result.audio_data:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: winsound.PlaySound(tts_result.audio_data, winsound.SND_MEMORY)
            )

    def record_utterance(self, max_duration: float = 10.0, silence_limit: float = 1.3) -> np.ndarray:
        """Record audio from microphone with auto ambient noise calibration."""
        chunk_duration = 0.1  # 100ms chunks
        chunk_size = int(chunk_duration * self.sample_rate)
        
        audio_buffer = []
        pre_roll = collections.deque(maxlen=5)  # 500ms pre-speech ring buffer so first syllable is never clipped
        silence_time = 0.0
        speech_detected = False
        start_time = time.time()
        
        with sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32") as stream:
            # Calibrate ambient noise floor for 200ms
            calib_chunks = []
            for _ in range(2):
                c, _ = stream.read(chunk_size)
                calib_chunks.append(c.flatten())
            ambient_rms = float(np.sqrt(np.mean(np.concatenate(calib_chunks) ** 2)))
            active_threshold = max(0.008, ambient_rms * 1.8 + 0.004)
            
            print(f"  🎤 Listening... (Calibrated threshold: {active_threshold:.3f})", end="\r", flush=True)
            
            while True:
                chunk, _ = stream.read(chunk_size)
                chunk_flat = chunk.flatten()
                
                # Calculate volume (RMS)
                rms = float(np.sqrt(np.mean(chunk_flat ** 2)))
                bars = min(25, int(rms * 120))
                
                if rms > active_threshold:
                    if not speech_detected:
                        audio_buffer.extend(pre_roll)
                        pre_roll.clear()
                    speech_detected = True
                    silence_time = 0.0
                    audio_buffer.append(chunk_flat)
                    print(f"  🎙️ [RECORDING] Volume: {'█' * bars}{'░' * (25 - bars)} ({rms:.3f})", end="\r", flush=True)
                else:
                    if speech_detected:
                        audio_buffer.append(chunk_flat)
                        silence_time += chunk_duration
                        print(f"  ⏳ [PAUSE {silence_time:.1f}s] {'█' * bars}{'░' * (25 - bars)}", end="\r", flush=True)
                        if silence_time >= silence_limit:
                            break
                    else:
                        pre_roll.append(chunk_flat)
                        print(f"  🎤 [READY] Volume: {'█' * bars}{'░' * (25 - bars)}", end="\r", flush=True)
                            
                # Check maximum duration timeout
                if time.time() - start_time > max_duration:
                    break
                    
        print(" " * 65, end="\r", flush=True)
        if not audio_buffer:
            return np.zeros(0, dtype=np.float32)
            
        return np.concatenate(audio_buffer)

    async def process_voice_turn(self):
        """Execute one complete voice conversation turn."""
        loop = asyncio.get_event_loop()
        
        # 1. Record audio
        audio_np = await loop.run_in_executor(None, self.record_utterance)
        
        if len(audio_np) < int(0.5 * self.sample_rate):
            print("  ⚠ No speech detected. Press [ENTER] to try again.\n")
            return
            
        # 2. Transcribe speech (multilingual auto-detect via Groq Whisper Turbo / local Faster-Whisper)
        print("  🧠 Transcribing speech...", end="\r", flush=True)
        pcm16 = (np.clip(audio_np, -1.0, 1.0) * 32767.0).astype(np.int16)
        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm16.tobytes())

        stt_result = await stt_service.transcribe_audio(wav_buf.getvalue(), language=self.language)
        user_text = (stt_result.text or "").strip()
        detected_lang = stt_result.language or self.language
        
        if not user_text:
            print("  ⚠ Could not understand audio. Please try again.\n")
            return
            
        print(f"\n👤 YOU ({detected_lang}): {user_text}")
        
        # Check for quit command
        if user_text.lower().strip() in ("exit", "quit", "goodbye", "bye", "अलविदा", "આવજો"):
            await self.speak("Shutting down voice interface. Goodbye, Aryan.", language="en")
            self._running = False
            return
            
        # 3. Autonomous JARVIS Agent Reasoning & Tools
        print("  ⚡ ALPHA thinking & checking tools...", end="\r", flush=True)
        result = await agent_service.run(user_text, session_id="voice_terminal", language=detected_lang)
        tools_used = result.get("tools_used") or []
        if tools_used:
            print(f"  🛠️  Skills used: {', '.join(dict.fromkeys(tools_used))}")
        reply_text = result.get("reply") or "Directive received."
        reply_lang = result.get("language") or detected_lang

        # 4. Speak response in matching language
        await self.speak(reply_text, language=reply_lang)
        print()

    def listen_for_wake_word(self, keywords: tuple[str, ...] = (
        "alpha", "alfa", "hey alpha", "अल्फा", "अलफा", "અલ્ફા", "આલ્ફા", "アルファ", "ألفا", "阿尔法"
    )) -> bool:
        """Continuously monitor mic for multilingual wake word ('alpha' / 'hey alpha') with low CPU usage."""
        chunk_duration = 0.1
        chunk_size = int(chunk_duration * self.sample_rate)
        window_chunks: list[np.ndarray] = []
        max_window = 16  # 1.6s rolling window

        with sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32") as stream:
            calib = [stream.read(chunk_size)[0].flatten() for _ in range(3)]
            ambient = float(np.sqrt(np.mean(np.concatenate(calib) ** 2)))
            thresh = max(0.012, ambient * 2.0 + 0.005)
            print(f"  👂 Wake-Word standby active (say 'Hey ALPHA', threshold {thresh:.3f})...", flush=True)

            speech_run = 0
            while self._running:
                c, _ = stream.read(chunk_size)
                flat = c.flatten()
                window_chunks.append(flat)
                if len(window_chunks) > max_window:
                    window_chunks.pop(0)

                rms = float(np.sqrt(np.mean(flat ** 2)))
                if rms > thresh:
                    speech_run += 1
                else:
                    if speech_run >= 3 and len(window_chunks) >= 6:
                        audio_np = np.concatenate(window_chunks)
                        segments, _ = stt_service._model.transcribe(audio_np, language=None, beam_size=2, vad_filter=True)
                        heard = " ".join(s.text for s in segments).strip().lower()
                        if any(kw in heard for kw in keywords):
                            print(f"  ✨ Wake word detected: '{heard}'")
                            return True
                    speech_run = 0
        return False

    async def run_wake_loop(self):
        """Hands-free continuous 'Hey ALPHA' wake-word conversation loop."""
        loop = asyncio.get_event_loop()
        base_kw = [k.lower() for k in (settings.wake_word.keywords or ["alpha", "hey alpha"])]
        multi_kw = ["alfa", "अल्फा", "अलफा", "અલ્ફા", "આલ્ફા", "アルファ", "ألفا", "阿尔法"]
        keywords = tuple(dict.fromkeys(base_kw + multi_kw))
        while self._running:
            triggered = await loop.run_in_executor(None, lambda: self.listen_for_wake_word(keywords))
            if not triggered or not self._running:
                break
            await self.speak("Yes? Listening.")
            await self.process_voice_turn()

    async def run_loop(self, wake_mode: bool = False):
        """Main interaction loop."""
        await self.initialize()
        self._running = True

        if wake_mode:
            await self.run_wake_loop()
            return

        loop = asyncio.get_event_loop()
        while self._running:
            try:
                prompt_key = await loop.run_in_executor(
                    None,
                    lambda: input("Press [ENTER] to talk ('w' wake mode, 'q' quit): ")
                )
                choice = prompt_key.strip().lower()
                if choice == "q":
                    await self.speak("Voice interface closed.")
                    break
                if choice == "w":
                    await self.run_wake_loop()
                    break

                await self.process_voice_turn()
            except (KeyboardInterrupt, asyncio.CancelledError):
                break
            except Exception as e:
                print(f"\n  ✗ Error: {e}\n")


async def main():
    wake_flag = "--wake" in sys.argv
    lang = "auto" if "--auto" in sys.argv else None
    speed = 1.0
    voice = None
    for i, arg in enumerate(sys.argv):
        if arg == "--lang" and i + 1 < len(sys.argv):
            lang = sys.argv[i + 1]
        elif arg == "--speed" and i + 1 < len(sys.argv):
            try:
                speed = float(sys.argv[i + 1])
            except ValueError:
                pass
        elif arg == "--voice" and i + 1 < len(sys.argv):
            voice = sys.argv[i + 1]
    assistant = AlphaVoiceAssistant(language=lang, speed=speed, voice=voice)
    await assistant.run_loop(wake_mode=wake_flag)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nALPHA Voice Assistant stopped.")
