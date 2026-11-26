"""ALPHA Autonomous ReAct Agent & Modular JARVIS Skill Engine."""
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import AsyncGenerator, Dict, Any, List, Optional, Tuple

import httpx
import psutil
from bs4 import BeautifulSoup
from ddgs import DDGS

from app.core.config import settings
from app.core.logging import get_logger
from app.core.websocket_manager import (
    broadcast_log,
    broadcast_pipeline_update,
)
from app.services.desktop_service import desktop_service
from app.services.laptop_service import laptop_service
from app.services.llm_service import llm_service, LLMMessage
from app.services.memory_service import memory_service
from app.services.metrics_service import metrics_service
from app.services.rag_service import rag_service
from app.services.tts_service import detect_text_language

logger = get_logger(__name__)

# Workspace root (parent of backend/)
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent.parent.parent

BLOCKED_SHELL_PATTERNS = (
    r"format\s+[a-z]:",
    r"diskpart",
    r"remove-item\s+.*-[a-z]*r.*\s+c:\\?$",
    r"\b(?:ri|rm|rd|del)\b\s+.*\s+c:\\?$",
    r"rm\s+-rf\s+/",
    r"del\s+/s\s+/q\s+c:\\",
    r"shutdown\s+/s",
    r"stop-computer",
    r"restart-computer",
    r"cipher\s+/w",
    r"(?:^|\s)-(?:e|en|enc|encodedcommand)\b",
    r"\b(?:iex|invoke-expression)\b",
)

DESTRUCTIVE_POWER_ACTIONS = {"restart", "shutdown", "sleep"}

CODE_BLOCK_RX = re.compile(r"```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```")
THINK_BLOCK_RX = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)


def strip_thinking_tags(text: str) -> Tuple[str, str]:
    """Separate optional <think>...</think> reasoning from final user-facing reply."""
    thoughts = [m.group(0) for m in THINK_BLOCK_RX.finditer(text or "")]
    cleaned = THINK_BLOCK_RX.sub("", text or "").strip()
    return cleaned, "\n".join(thoughts).strip()


def extract_code_artifacts(text: str) -> List[Dict[str, str]]:
    """Extract fenced code blocks from assistant markdown into HUD artifacts."""
    artifacts = []
    ext_map = {
        "python": "py", "py": "py", "javascript": "js", "js": "js",
        "typescript": "ts", "ts": "ts", "html": "html", "css": "css",
        "json": "json", "bash": "sh", "powershell": "ps1", "ps1": "ps1",
        "sql": "sql", "yaml": "yaml",
    }
    for idx, match in enumerate(CODE_BLOCK_RX.finditer(text or ""), start=1):
        lang = (match.group(1) or "text").strip().lower()
        code = match.group(2).strip()
        if not code or len(code) < 12:
            continue
        ext = ext_map.get(lang, "txt")
        artifacts.append({
            "title": f"alpha_snippet_{idx}.{ext}",
            "lang": lang.upper(),
            "code": code,
        })
    return artifacts


# ==================== OpenAI/Groq Tool Schemas ====================

AGENT_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the live internet via DuckDuckGo for current events, news, weather, facts, prices, or documentation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "max_results": {"type": "integer", "description": "Max results (1-8)", "default": 5},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_webpage",
            "description": "Fetch and extract readable text content from a URL.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Full HTTP/HTTPS URL"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_application",
            "description": "Find and launch ANY installed Windows application (WhatsApp, Spotify, Brave, Chrome, VSCode, Notepad, Calculator, Terminal, Settings, etc.) via Start Menu discovery or path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {"type": "string", "description": "Application name or executable path"},
                    "args": {"type": "string", "description": "Optional CLI arguments", "default": ""},
                },
                "required": ["app_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "Open a website URL in the user's default browser (e.g. YouTube, GitHub, Google).",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL starting with https:// or http://"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_youtube",
            "description": "Search YouTube and open/play the top matching video or song directly in the browser.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Song, artist, video title, or topic to play on YouTube"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "laptop_hardware",
            "description": "Full Windows laptop hardware & power control: exact master volume (0-100), mute/unmute, exact screen brightness (0-100), media playback, Wi-Fi/network info, battery status, or power actions (lock, screen_off, sleep, restart, shutdown, abort_shutdown).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "get_status", "set_volume", "mute", "unmute",
                            "set_brightness", "media_play_pause", "media_next", "media_prev",
                            "minimize_all", "lock", "screen_off", "sleep", "restart", "shutdown", "abort_shutdown",
                            "network_info",
                        ],
                        "description": "Hardware or power action to perform",
                    },
                    "level": {"type": "integer", "description": "Target percentage (0-100) for set_volume or set_brightness"},
                    "confirm": {"type": "boolean", "description": "Set true ONLY when the user explicitly confirmed sleep/restart/shutdown", "default": False},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_automate",
            "description": "Control laptop mouse & keyboard directly: move/click mouse, scroll, type text into active window, press keyboard shortcuts (e.g. ['ctrl','c'], ['alt','tab'], ['win','shift','s']), or click a Windows UI element by name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["click", "move", "scroll", "type_text", "hotkey", "click_ui_element"],
                    },
                    "x": {"type": "integer", "description": "Screen X coordinate"},
                    "y": {"type": "integer", "description": "Screen Y coordinate"},
                    "clicks": {"type": "integer", "description": "Scroll amount (positive=up, negative=down) or click count", "default": 1},
                    "text": {"type": "string", "description": "Text to type or UI element name to click"},
                    "keys": {"type": "array", "items": {"type": "string"}, "description": "Key combination for hotkey, e.g. ['ctrl','s']"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "process_manager",
            "description": "List top RAM-consuming Windows apps/processes or safely close an open application by name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "close"]},
                    "name": {"type": "string", "description": "Process/app name to close (e.g. 'notepad', 'chrome')"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_webcam",
            "description": "Capture a photo from the laptop's webcam and optionally analyze what the camera sees using Gemini Vision.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "Question about the webcam image", "default": "Describe what is visible in front of the laptop camera."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_system_health",
            "description": "Get live Windows PC hardware diagnostics: CPU %, RAM, Disk, Battery, GPU, Network, Uptime, and top resource-consuming processes.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_manager",
            "description": "List open desktop windows, or focus/minimize/maximize/close a window by title.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "focus", "minimize", "maximize", "close"]},
                    "title": {"type": "string", "description": "Window title (partial match supported for focus/minimize/maximize/close)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_screen",
            "description": "Take a live screenshot of the user's desktop screen and visually analyze what is currently open, visible text, or any errors.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "Specific question about the screen",
                        "default": "Describe what is currently visible on the screen and highlight any key details or errors.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_python_code",
            "description": "Execute Python code locally to perform calculations, data processing, file checks, or automation. Returns stdout/stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Python code to execute"},
                    "title": {"type": "string", "description": "Short filename/title for the code", "default": "alpha_script.py"},
                },
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_powershell",
            "description": "Run a safe read/diagnostic PowerShell command on Windows (e.g., check IP, git status, directory listing, installed apps).",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "PowerShell command to run"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_laptop_files",
            "description": "Full laptop file manager across Workspace, Desktop, Downloads, Documents, Pictures, or any path: list, search, read, write/create notes, append, move, open in Windows Explorer, find largest files, or empty Recycle Bin.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "search", "read", "write", "append", "move", "open_explorer", "largest_files", "empty_recycle_bin"],
                    },
                    "path": {"type": "string", "description": "Path or shortcut (desktop, downloads, documents, pictures, .)", "default": "."},
                    "content": {"type": "string", "description": "File content for write/append", "default": ""},
                    "pattern": {"type": "string", "description": "Glob pattern for search", "default": "*"},
                    "dest_path": {"type": "string", "description": "Destination path for move", "default": ""},
                    "confirm": {"type": "boolean", "description": "Set true only when user explicitly confirmed empty_recycle_bin", "default": False},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rag_documents",
            "description": "Index local PDF, DOCX, XLSX, Markdown, or code files/folders into ALPHA's Document RAG store and search them semantically to answer questions over user documents.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["index_path", "search", "list", "delete"]},
                    "path": {"type": "string", "description": "File or folder path (for index_path; supports Desktop/Documents/Downloads/workspace)"},
                    "query": {"type": "string", "description": "Search query (for search)"},
                    "source_name": {"type": "string", "description": "Document filename (for delete)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember_fact",
            "description": "Save a user preference, personal detail, project note, or important fact into permanent semantic long-term memory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "fact": {"type": "string", "description": "Clear statement of the fact to remember"},
                    "category": {"type": "string", "description": "Category (preference, personal, project, schedule)", "default": "general"},
                },
                "required": ["fact"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall_memories",
            "description": "Search ALPHA's permanent long-term semantic memory for previously stored facts or preferences.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Topic or question to recall"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_reminder",
            "description": "Schedule a timed reminder/alarm, list active reminders, or delete a reminder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["add", "list", "delete"]},
                    "message": {"type": "string", "description": "Reminder message (for add)"},
                    "delay_minutes": {"type": "number", "description": "Minutes from now to trigger (for add)", "default": 5},
                    "reminder_id": {"type": "integer", "description": "Reminder ID (for delete)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clipboard_tool",
            "description": "Read the current Windows clipboard text or copy text to the clipboard.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["get", "set"]},
                    "text": {"type": "string", "description": "Text to copy when action is 'set'"},
                },
                "required": ["action"],
            },
        },
    },
]


class AgentService:
    """Autonomous JARVIS reasoning & tool-execution agent."""

    def __init__(self):
        self._max_steps = 6

    def get_tools_catalog(self) -> List[Dict[str, Any]]:
        """Return lightweight metadata for all registered agent skills."""
        return [
            {
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "parameters": list(t["function"].get("parameters", {}).get("properties", {}).keys()),
            }
            for t in AGENT_TOOLS
        ]

    def _build_system_prompt(self, recalled_memories: List[Dict[str, Any]], language: str = "en") -> str:
        """Build rich contextual JARVIS system prompt."""
        now = datetime.now()
        mem_lines = [
            f"- [{m.get('category', 'general')}] {m.get('fact', '')}"
            for m in recalled_memories
            if m.get("fact")
        ]
        mem_block = "\n".join(mem_lines) if mem_lines else "None recalled for this turn."
        lang_clean = (language or "en").strip().lower()
        if lang_clean == "en":
            lang_block = (
                "- LANGUAGE POLICY (Default: English `en`): Respond naturally in clear, fluent English by default. "
                "However, if the user explicitly writes in or asks you to speak/translate in another language "
                "(e.g., Hindi, Gujarati, Marathi, Spanish, Japanese, etc.), understand it effortlessly and reply in that requested language.\n"
            )
        elif lang_clean != "auto":
            lang_block = (
                f"- MULTILINGUAL FLUENCY (Pinned/Detected Language: `{lang_clean}`): "
                f"Respond fluently and naturally in language `{lang_clean}`. Write in its native script "
                "(e.g., Devanagari for Hindi/Marathi, Gujarati script for Gujarati, Kanji/Kana for Japanese, etc.) "
                "so Text-to-Speech pronounces every word naturally, unless the user explicitly asks for another script. "
                "Even if laptop tools or web searches return English output, translate and present the answer in that language.\n"
            )
        else:
            lang_block = (
                "- MULTILINGUAL FLUENCY: Understand ALL world languages, accents, and mixed speech (e.g., Hinglish, "
                "Hindi, Gujarati, Marathi, Tamil, Telugu, Bengali, Urdu, Arabic, Spanish, French, German, Japanese, "
                "Korean, Chinese, Russian, Portuguese, English, etc.). Always reply fluently in the EXACT language the "
                "user spoke or wrote, using its natural native script for clean Text-to-Speech pronunciation. Even when "
                "laptop tools or web results return English text, translate and summarize them cleanly in the user's language.\n"
            )

        return (
            "You are ALPHA, an advanced JARVIS-style personal AI assistant with full control over the user's Windows laptop.\n"
            f"Current local date & time: {now.strftime('%A, %B %d, %Y at %I:%M %p')}.\n"
            f"Active workspace directory: {WORKSPACE_ROOT}\n\n"
            "CORE CAPABILITIES & BEHAVIOR:\n"
            "- You have live skills to launch ANY installed Windows app (`open_application`), play YouTube videos (`play_youtube`), "
            "control exact master volume (0-100%), mute, screen brightness (0-100%), Wi-Fi/network info, battery, and power states "
            "(`laptop_hardware`), automate mouse/keyboard/UI clicks (`gui_automate`), manage windows (`window_manager`), "
            "manage/close running apps (`process_manager`), read/write/organize files across Desktop/Downloads/Documents (`manage_laptop_files`), "
            "inspect the screen or webcam (`inspect_screen`, `inspect_webcam`), search the web (`web_search`), run Python/PowerShell, "
            "remember facts (`remember_fact`), and schedule timed reminders (`manage_reminder`).\n"
            "- ALWAYS call the appropriate tool immediately instead of saying you cannot control the laptop or access files/internet.\n"
            "- Never run `restart` or `shutdown` unless the user explicitly asks to restart or shut down their PC.\n"
            "- If the user asks for a briefing or status check, call `get_system_health`, `laptop_hardware(action='get_status')`, and `manage_reminder(action='list')`.\n"
            f"{lang_block}"
            "- Keep replies concise, crisp, natural for spoken Text-to-Speech, and avoid redundant filler.\n\n"
            f"RECALLED LONG-TERM MEMORIES:\n{mem_block}"
        )

    # ==================== Individual Skill Implementations ====================

    async def _tool_web_search(self, query: str, max_results: int = 5) -> Dict[str, Any]:
        limit = max(1, min(8, int(max_results or 5)))

        def _search():
            with DDGS() as ddgs:
                return list(ddgs.text(query, max_results=limit))

        results = await asyncio.get_event_loop().run_in_executor(None, _search)
        formatted = [
            {
                "title": r.get("title", ""),
                "url": r.get("href", ""),
                "snippet": r.get("body", ""),
            }
            for r in results
        ]
        return {"query": query, "count": len(formatted), "results": formatted}

    async def _tool_fetch_webpage(self, url: str) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0 ALPHA-Assistant/2.0"})
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "noscript"]):
                tag.decompose()
            text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
            return {
                "url": str(resp.url),
                "title": soup.title.string.strip() if soup.title and soup.title.string else "",
                "content": text[:4000],
            }

    async def _tool_open_application(self, app_name: str, args: str = "") -> Dict[str, Any]:
        return await laptop_service.launch_app_smart(app_name=app_name, args=args)

    async def _tool_open_url(self, url: str) -> Dict[str, Any]:
        clean = url.strip()
        if not clean.startswith(("http://", "https://")):
            clean = "https://" + clean
        await asyncio.get_event_loop().run_in_executor(None, lambda: webbrowser.open(clean))
        return {"opened_url": clean}

    async def _tool_laptop_hardware(
        self,
        action: str,
        level: Optional[int] = None,
        confirm: bool = False,
    ) -> Dict[str, Any]:
        act = (action or "").strip().lower()
        if act == "get_status":
            return await laptop_service.get_full_status()
        if act == "set_volume":
            return await laptop_service.set_volume(level=level if level is not None else 50)
        if act == "mute":
            return await laptop_service.set_volume(muted=True)
        if act == "unmute":
            return await laptop_service.set_volume(muted=False)
        if act == "set_brightness":
            return await laptop_service.set_brightness(level=level if level is not None else 70)
        if act == "network_info":
            return await laptop_service.get_network_status()
        if act in DESTRUCTIVE_POWER_ACTIONS and not confirm:
            return {
                "success": False,
                "needs_confirmation": True,
                "action": act,
                "message": f"Confirmation required before putting laptop into '{act}'. Ask the user to confirm.",
            }
        if act in ("lock", "screen_off", "sleep", "restart", "shutdown", "abort_shutdown"):
            return await laptop_service.power_action(act)
        if act in ("media_play_pause", "media_next", "media_prev"):
            key_map = {"media_play_pause": "playpause", "media_next": "nexttrack", "media_prev": "prevtrack"}
            res = await desktop_service.key_press(key_map[act], presses=1)
            return {"action": act, "success": res.success}
        if act == "minimize_all":
            res = await desktop_service.hotkey("win", "d")
            return {"action": act, "success": res.success}
        return {"success": False, "error": f"Unknown hardware action: {action}"}

    async def _tool_gui_automate(
        self,
        action: str,
        x: Optional[int] = None,
        y: Optional[int] = None,
        clicks: int = 1,
        text: str = "",
        keys: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        if action == "click":
            res = await desktop_service.mouse_click(x=x, y=y, clicks=max(1, int(clicks or 1)))
        elif action == "move":
            if x is None or y is None:
                return {"success": False, "error": "x and y coordinates required for move."}
            res = await desktop_service.mouse_move(x=x, y=y)
        elif action == "scroll":
            res = await desktop_service.mouse_scroll(clicks=int(clicks or -3), x=x, y=y)
        elif action == "type_text":
            res = await desktop_service.type_text(text=text)
        elif action == "hotkey":
            if not keys:
                return {"success": False, "error": "keys list required for hotkey."}
            res = await desktop_service.hotkey(*keys)
        elif action == "click_ui_element":
            if not text:
                return {"success": False, "error": "Element name (text) required."}
            res = await desktop_service.uia_click_element(name=text)
        else:
            return {"success": False, "error": f"Unknown gui_automate action: {action}"}
        return {"success": res.success, "result": res.result, "error": res.error}

    async def _tool_inspect_webcam(self, question: str = "Describe what is visible in front of the laptop camera.") -> Dict[str, Any]:
        snap = await laptop_service.capture_webcam()
        if not snap.get("success"):
            return snap
        analysis = await llm_service.analyze_image(question, snap["base64"], mime_type="image/jpeg")
        return {
            "success": True,
            "filepath": snap["filepath"],
            "analysis": analysis or "Webcam snapshot saved.",
        }

    async def _tool_get_system_health(self) -> Dict[str, Any]:
        metrics = await metrics_service.get_current()
        battery = psutil.sensors_battery()
        top_procs = []
        for p in sorted(
            psutil.process_iter(["name", "cpu_percent", "memory_percent"]),
            key=lambda x: x.info.get("memory_percent") or 0.0,
            reverse=True,
        )[:5]:
            top_procs.append({
                "name": p.info.get("name"),
                "ram_pct": round(p.info.get("memory_percent") or 0.0, 1),
            })

        return {
            "cpu_percent": round(metrics.cpu_percent, 1),
            "ram_percent": round(metrics.memory_percent, 1),
            "ram_used_gb": round(metrics.memory_used / (1024 ** 3), 2),
            "ram_total_gb": round(metrics.memory_total / (1024 ** 3), 2),
            "disk_percent": round(metrics.disk_percent, 1),
            "disk_free_gb": round(metrics.disk_free / (1024 ** 3), 1),
            "gpus": metrics.gpus,
            "battery": {
                "percent": round(battery.percent, 1),
                "plugged_in": battery.power_plugged,
            } if battery else None,
            "uptime_hours": round(metrics.uptime_seconds / 3600, 1),
            "top_processes": top_procs,
        }

    async def _tool_window_manager(self, action: str, title: Optional[str] = None) -> Dict[str, Any]:
        if action == "list":
            res = await desktop_service.get_windows()
            if not res.success:
                return {"success": False, "error": res.error}
            titles = [w["title"] for w in res.result.get("windows", [])[:25]]
            return {"success": True, "windows": titles, "count": len(titles)}

        if not title:
            return {"success": False, "error": "Window title is required for this action."}

        # Find partial matching window handle first for reliable UIA matching
        found = await desktop_service.find_window(title=title)
        handle = found.result.get("handle") if found.success and found.result else None
        target_kwargs = {"handle": handle} if handle else {"title": title}

        method_map = {
            "focus": desktop_service.focus_window,
            "minimize": desktop_service.minimize_window,
            "maximize": desktop_service.maximize_window,
            "close": desktop_service.close_window,
        }
        handler = method_map.get(action)
        if not handler:
            return {"success": False, "error": f"Unknown window action: {action}"}
        res = await handler(**target_kwargs)
        return {"success": res.success, "action": action, "title": title, "error": res.error}

    async def _tool_inspect_screen(
        self,
        question: str = "Describe what is currently visible on the screen and highlight any key details or errors.",
    ) -> Dict[str, Any]:
        shot = await desktop_service.take_screenshot(save=False)
        if not shot.success or not shot.result or not shot.result.get("base64"):
            return {"success": False, "error": shot.error or "Failed to capture screenshot"}

        b64 = shot.result["base64"]
        vision_text = await llm_service.analyze_image(question, b64, mime_type="image/png")
        if vision_text:
            return {
                "success": True,
                "method": "gemini_vision",
                "width": shot.result.get("width"),
                "height": shot.result.get("height"),
                "analysis": vision_text,
            }

        ocr = await desktop_service.ocr_image(base64_image=b64)
        return {
            "success": ocr.success,
            "method": "tesseract_ocr",
            "ocr_text": (ocr.result or {}).get("text", "")[:2500] if ocr.success else "",
            "error": ocr.error,
        }

    async def _tool_run_python_code(
        self,
        code: str,
        title: str = "alpha_script.py",
    ) -> Tuple[Dict[str, Any], Dict[str, str]]:
        def _exec():
            return subprocess.run(
                [sys.executable, "-c", code],
                cwd=str(WORKSPACE_ROOT),
                capture_output=True,
                text=True,
                timeout=15,
            )

        try:
            proc = await asyncio.get_event_loop().run_in_executor(None, _exec)
            result = {
                "returncode": proc.returncode,
                "stdout": (proc.stdout or "")[:3000],
                "stderr": (proc.stderr or "")[:1500],
            }
        except subprocess.TimeoutExpired:
            result = {"returncode": -1, "stdout": "", "stderr": "Execution timed out (15s limit)."}

        artifact = {"title": title or "alpha_script.py", "lang": "PYTHON", "code": code}
        return result, artifact

    async def _tool_run_powershell(self, command: str) -> Dict[str, Any]:
        for pattern in BLOCKED_SHELL_PATTERNS:
            if re.search(pattern, command, re.IGNORECASE):
                return {"success": False, "error": "Command blocked by ALPHA safety policy."}

        def _exec():
            return subprocess.run(
                ["powershell", "-NoProfile", "-Command", command],
                cwd=str(WORKSPACE_ROOT),
                capture_output=True,
                text=True,
                timeout=15,
            )

        try:
            proc = await asyncio.get_event_loop().run_in_executor(None, _exec)
            return {
                "returncode": proc.returncode,
                "stdout": (proc.stdout or "")[:3500],
                "stderr": (proc.stderr or "")[:1500],
            }
        except subprocess.TimeoutExpired:
            return {"returncode": -1, "stdout": "", "stderr": "Command timed out (15s limit)."}

    async def _tool_workspace_files(
        self,
        action: str,
        path: str = ".",
        content: str = "",
        pattern: str = "*",
        dest_path: str = "",
        confirm: bool = False,
    ) -> Dict[str, Any]:
        if action == "empty_recycle_bin" and not confirm:
            return {
                "success": False,
                "needs_confirmation": True,
                "action": "empty_recycle_bin",
                "message": "Confirmation required before permanently emptying the Recycle Bin. Ask the user to confirm.",
            }
        return await laptop_service.manage_files(
            action=action, path=path, content=content, pattern=pattern, dest_path=dest_path,
        )

    async def _tool_rag_documents(
        self,
        action: str,
        path: str = ".",
        query: str = "",
        source_name: str = "",
    ) -> Dict[str, Any]:
        if action == "index_path":
            return await rag_service.ingest_path(path=path)
        if action == "search":
            return {"query": query, "hits": await rag_service.search(query=query, n_results=5)}
        if action == "list":
            docs = await rag_service.list_documents()
            return {"documents": docs, "count": len(docs)}
        if action == "delete":
            removed = await rag_service.delete_document(source_name=source_name)
            return {"deleted_chunks": removed, "source": source_name}
        return {"error": f"Unknown rag_documents action: {action}"}

    async def _tool_manage_reminder(
        self,
        action: str,
        message: str = "",
        delay_minutes: float = 5.0,
        reminder_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        if action == "add":
            if not message.strip():
                return {"success": False, "error": "Reminder message cannot be empty."}
            created = await memory_service.add_reminder(message=message, delay_minutes=delay_minutes)
            return {"success": True, "reminder": created}
        if action == "list":
            items = await memory_service.list_reminders()
            return {"success": True, "reminders": items, "count": len(items)}
        if action == "delete":
            if reminder_id is None:
                return {"success": False, "error": "reminder_id is required."}
            deleted = await memory_service.delete_reminder(int(reminder_id))
            return {"success": deleted, "reminder_id": reminder_id}
        return {"success": False, "error": f"Unknown reminder action: {action}"}

    async def _tool_clipboard(self, action: str, text: str = "") -> Dict[str, Any]:
        if action == "get":
            res = await desktop_service.get_clipboard()
            return {"success": res.success, **(res.result or {}), "error": res.error}
        if action == "set":
            res = await desktop_service.set_clipboard(text)
            return {"success": res.success, "copied_length": len(text), "error": res.error}
        return {"success": False, "error": f"Unknown clipboard action: {action}"}

    async def _execute_tool(
        self,
        name: str,
        raw_args: str,
    ) -> Tuple[str, Optional[Dict[str, str]]]:
        """Dispatch a tool call by name and return (JSON result string, optional artifact)."""
        try:
            args = json.loads(raw_args) if raw_args else {}
        except json.JSONDecodeError:
            args = {}

        artifact: Optional[Dict[str, str]] = None
        try:
            if name == "web_search":
                out = await self._tool_web_search(**args)
            elif name == "fetch_webpage":
                out = await self._tool_fetch_webpage(**args)
            elif name == "open_application":
                out = await self._tool_open_application(**args)
            elif name == "open_url":
                out = await self._tool_open_url(**args)
            elif name == "play_youtube":
                out = await laptop_service.play_youtube(**args)
            elif name == "laptop_hardware":
                out = await self._tool_laptop_hardware(**args)
            elif name == "gui_automate":
                out = await self._tool_gui_automate(**args)
            elif name == "process_manager":
                out = await laptop_service.manage_processes(**args)
            elif name == "inspect_webcam":
                out = await self._tool_inspect_webcam(**args)
            elif name == "get_system_health":
                out = await self._tool_get_system_health()
            elif name == "window_manager":
                out = await self._tool_window_manager(**args)
            elif name == "inspect_screen":
                out = await self._tool_inspect_screen(**args)
            elif name == "run_python_code":
                out, artifact = await self._tool_run_python_code(**args)
            elif name == "run_powershell":
                out = await self._tool_run_powershell(**args)
            elif name in ("manage_laptop_files", "workspace_files"):
                out = await self._tool_workspace_files(**args)
            elif name == "rag_documents":
                out = await self._tool_rag_documents(**args)
            elif name == "remember_fact":
                out = await memory_service.remember(**args)
            elif name == "recall_memories":
                out = {"memories": await memory_service.recall(**args)}
            elif name == "manage_reminder":
                out = await self._tool_manage_reminder(**args)
            elif name == "clipboard_tool":
                out = await self._tool_clipboard(**args)
            else:
                out = {"error": f"Unknown tool: {name}"}
        except Exception as e:
            logger.warning("agent_tool_error", tool=name, error=str(e))
            out = {"error": str(e)}

        return json.dumps(out, default=str)[:5500], artifact

    # ==================== ReAct Streaming & Execution Loop ====================

    async def run_stream(
        self,
        prompt: str,
        session_id: str = "default",
        language: str = "en",
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Run the ReAct agent loop and yield live telemetry events for SSE/WS."""
        start_time = time.time()
        await memory_service.initialize()
        if not llm_service._initialized:
            await llm_service.initialize()

        steps = ["Memory Recall", "Reasoning & Tools", "Synthesizing"]
        yield {"event": "pipeline", "steps": steps, "active": 0}
        await broadcast_pipeline_update(steps, 0)

        # 1. Recall relevant semantic memories + Document RAG + recent session history
        memories, doc_hits, history = await asyncio.gather(
            memory_service.recall(prompt, n_results=4),
            rag_service.search(prompt, n_results=3),
            memory_service.get_history(session_id, limit=12),
        )

        mem_msg = f"Recalled {len(memories)} memories, {len(doc_hits)} doc chunks & {len(history)} turns."
        yield {"event": "log", "tag": "MEM", "message": mem_msg}
        await broadcast_log("MEM", mem_msg)

        # 2. Construct full conversation messages
        system_prompt = self._build_system_prompt(memories, language=language)
        if doc_hits:
            rag_lines = [
                f"- [{d['source']} #{d['chunk_index']}] {d['excerpt'][:450]}"
                for d in doc_hits
                if d.get("relevance", 0) >= 0.25
            ]
            if rag_lines:
                system_prompt += "\n\nRELEVANT INDEXED DOCUMENTS:\n" + "\n".join(rag_lines)

        messages: List[LLMMessage] = [LLMMessage(role="system", content=system_prompt)]
        for turn in history:
            if turn["role"] in ("user", "assistant") and turn.get("content"):
                messages.append(LLMMessage(role=turn["role"], content=turn["content"]))
        messages.append(LLMMessage(role="user", content=prompt))

        tools_used: List[str] = []
        artifacts: List[Dict[str, str]] = []
        final_text = ""
        provider_used = "groq"
        model_used = settings.llm.primary.model

        yield {"event": "pipeline", "steps": steps, "active": 1}
        await broadcast_pipeline_update(steps, 1)

        # 3. Multi-step ReAct loop
        for step_idx in range(self._max_steps):
            response = await llm_service.chat(
                messages=messages,
                tools=AGENT_TOOLS,
                tool_choice="auto",
            )
            provider_used = response.provider or provider_used
            model_used = response.model or model_used

            if response.tool_calls:
                messages.append(LLMMessage(
                    role="assistant",
                    content=response.content,
                    tool_calls=response.tool_calls,
                ))
                for tc in response.tool_calls:
                    fn_name = tc["function"]["name"]
                    fn_args = tc["function"].get("arguments", "{}")
                    tools_used.append(fn_name)

                    log_line = f"Executing skill: {fn_name}({fn_args[:90]})"
                    yield {"event": "log", "tag": "EXEC", "message": log_line}
                    yield {"event": "tool", "name": fn_name, "args": fn_args}
                    await broadcast_log("EXEC", log_line)

                    result_str, tool_artifact = await self._execute_tool(fn_name, fn_args)
                    if tool_artifact:
                        artifacts.append(tool_artifact)
                        yield {"event": "artifact", **tool_artifact}

                    messages.append(LLMMessage(
                        role="tool",
                        name=fn_name,
                        tool_call_id=tc["id"],
                        content=result_str,
                    ))
                continue

            cleaned, thoughts = strip_thinking_tags(response.content)
            if thoughts:
                yield {"event": "log", "tag": "SYS", "message": f"Internal reasoning pass ({len(thoughts)} chars)"}
            final_text = cleaned or response.content
            break

        if not final_text:
            final_text = "All requested skills have been executed."

        yield {"event": "pipeline", "steps": steps, "active": 2}
        await broadcast_pipeline_update(steps, 2)

        # Emit sentence-level TTS hints for immediate low-latency voice start
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", final_text) if s.strip()]
        if sentences:
            yield {"event": "tts_sentences", "sentences": sentences}

        # Extract markdown code blocks from reply into artifacts
        for art in extract_code_artifacts(final_text):
            artifacts.append(art)
            yield {"event": "artifact", **art}

        # Persist turn to SQLite session history
        await memory_service.save_message(session_id, "user", prompt)
        await memory_service.save_message(
            session_id,
            "assistant",
            final_text,
            model=model_used,
            tool_calls=[{"name": t} for t in tools_used],
        )

        latency_ms = int((time.time() - start_time) * 1000)
        chips = [f"{latency_ms}ms", model_used.split("/")[-1]]
        if tools_used:
            unique_tools = list(dict.fromkeys(tools_used))
            chips.append(f"{len(unique_tools)} Skill{'s' if len(unique_tools) > 1 else ''}")
        if memories:
            chips.append(f"{len(memories)} Mem")

        reply_lang = detect_text_language(
            final_text,
            hint=None if not language or language.strip().lower() == "auto" else language,
        )

        yield {"event": "pipeline", "steps": steps, "active": 3}
        await broadcast_pipeline_update(steps, 3)

        yield {
            "event": "done",
            "reply": final_text,
            "language": reply_lang,
            "tools_used": tools_used,
            "memories_recalled": len(memories),
            "artifacts": artifacts,
            "chips": chips,
            "provider": provider_used,
            "model": model_used,
            "latency_ms": latency_ms,
        }

    async def run(self, prompt: str, session_id: str = "default", language: str = "en") -> Dict[str, Any]:
        """Non-streaming execution wrapper for REST clients."""
        final_payload: Dict[str, Any] = {}
        async for evt in self.run_stream(prompt=prompt, session_id=session_id, language=language):
            if evt.get("event") == "done":
                final_payload = evt
        return final_payload


agent_service = AgentService()
