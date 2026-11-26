"""ALPHA Desktop Automation Service for Windows"""
import asyncio
import base64
import io
import os
import subprocess
import time
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass

try:
    import pyautogui
    import pywinauto
    from pywinauto import Application, Desktop as PwDesktop
    from pywinauto.findwindows import ElementNotFoundError
    import uiautomation as auto
    import pytesseract
    from PIL import Image, ImageGrab
    import mss
    import numpy as np
    HAS_DESKTOP_LIBS = True
except ImportError:
    pyautogui = None
    pywinauto = None
    Application = None
    PwDesktop = None
    ElementNotFoundError = Exception
    auto = None
    pytesseract = None
    Image = None
    ImageGrab = None
    mss = None
    np = None
    HAS_DESKTOP_LIBS = False

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# Configure pyautogui if available
if pyautogui:
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.1


@dataclass
class DesktopAction:
    """Desktop action request."""
    action: str
    params: Dict[str, Any]
    request_id: str


@dataclass
class DesktopResult:
    """Desktop action result."""
    success: bool
    result: Any = None
    error: Optional[str] = None
    request_id: str = ""


class DesktopService:
    """Desktop automation service for Windows."""
    
    def __init__(self):
        self._initialized = False
        self._tesseract_path = settings.desktop.tesseract_path
        self._screenshot_dir = Path(settings.system.data_dir) / "screenshots"
        self._active_app: Optional[Application] = None
    
    async def initialize(self) -> None:
        """Initialize desktop automation."""
        if self._initialized:
            return
        
        # Create screenshot directory
        self._screenshot_dir.mkdir(parents=True, exist_ok=True)
        
        # Configure Tesseract
        if self._tesseract_path:
            pytesseract.pytesseract.tesseract_cmd = self._tesseract_path
        else:
            # Try to find tesseract
            possible_paths = [
                r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                "/usr/bin/tesseract",
                "/usr/local/bin/tesseract",
            ]
            for path in possible_paths:
                if Path(path).exists():
                    pytesseract.pytesseract.tesseract_cmd = path
                    break
        
        # Test Tesseract
        try:
            version = pytesseract.get_tesseract_version()
            logger.info("tesseract_found", version=str(version))
        except Exception as e:
            logger.warning("tesseract_not_found", error=str(e))
        
        self._initialized = True
        logger.info("desktop_service_initialized")
    
    # ==================== Mouse & Keyboard ====================
    
    async def mouse_move(self, x: int, y: int, duration: float = 0.2) -> DesktopResult:
        """Move mouse to coordinates."""
        try:
            pyautogui.moveTo(x, y, duration=duration)
            return DesktopResult(success=True, result={"x": x, "y": y})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def mouse_click(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
        clicks: int = 1,
        interval: float = 0.1,
    ) -> DesktopResult:
        """Click at coordinates or current position."""
        try:
            if x is not None and y is not None:
                pyautogui.click(x, y, button=button, clicks=clicks, interval=interval)
            else:
                pyautogui.click(button=button, clicks=clicks, interval=interval)
            return DesktopResult(success=True, result={"button": button, "clicks": clicks})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def mouse_drag(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        duration: float = 0.5,
        button: str = "left",
    ) -> DesktopResult:
        """Drag from start to end coordinates."""
        try:
            pyautogui.moveTo(start_x, start_y)
            pyautogui.dragTo(end_x, end_y, duration=duration, button=button)
            return DesktopResult(success=True)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def mouse_scroll(self, clicks: int, x: Optional[int] = None, y: Optional[int] = None) -> DesktopResult:
        """Scroll mouse wheel."""
        try:
            if x is not None and y is not None:
                pyautogui.scroll(clicks, x=x, y=y)
            else:
                pyautogui.scroll(clicks)
            return DesktopResult(success=True, result={"clicks": clicks})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def key_press(self, key: str, presses: int = 1, interval: float = 0.05) -> DesktopResult:
        """Press a key."""
        try:
            pyautogui.press(key, presses=presses, interval=interval)
            return DesktopResult(success=True, result={"key": key, "presses": presses})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def key_down(self, key: str) -> DesktopResult:
        """Hold key down."""
        try:
            pyautogui.keyDown(key)
            return DesktopResult(success=True, result={"key": key})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def key_up(self, key: str) -> DesktopResult:
        """Release key."""
        try:
            pyautogui.keyUp(key)
            return DesktopResult(success=True, result={"key": key})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def hotkey(self, *keys: str) -> DesktopResult:
        """Press hotkey combination."""
        try:
            pyautogui.hotkey(*keys)
            return DesktopResult(success=True, result={"keys": list(keys)})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def type_text(self, text: str, interval: float = 0.02) -> DesktopResult:
        """Type text."""
        try:
            pyautogui.write(text, interval=interval)
            return DesktopResult(success=True, result={"length": len(text)})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    # ==================== Window Management ====================
    
    async def get_windows(self) -> DesktopResult:
        """Get list of all visible windows."""
        try:
            windows = []
            for window in PwDesktop(backend="uia").windows():
                try:
                    if window.is_visible() and window.window_text():
                        rect = window.rectangle()
                        windows.append({
                            "title": window.window_text(),
                            "class_name": window.class_name(),
                            "handle": window.handle,
                            "rect": {
                                "left": rect.left,
                                "top": rect.top,
                                "right": rect.right,
                                "bottom": rect.bottom,
                                "width": rect.width(),
                                "height": rect.height(),
                            },
                            "process_id": window.process_id(),
                        })
                except Exception:
                    continue
            
            return DesktopResult(success=True, result={"windows": windows, "count": len(windows)})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def find_window(self, title: str = None, class_name: str = None, process_name: str = None) -> DesktopResult:
        """Find window by criteria."""
        try:
            windows = PwDesktop(backend="uia").windows()
            
            for window in windows:
                try:
                    if not window.is_visible():
                        continue
                    
                    match = True
                    if title and title.lower() not in window.window_text().lower():
                        match = False
                    if class_name and class_name.lower() not in window.class_name().lower():
                        match = False
                    if process_name:
                        try:
                            import psutil
                            proc = psutil.Process(window.process_id())
                            if process_name.lower() not in proc.name().lower():
                                match = False
                        except Exception:
                            match = False
                    
                    if match:
                        rect = window.rectangle()
                        return DesktopResult(success=True, result={
                            "title": window.window_text(),
                            "class_name": window.class_name(),
                            "handle": window.handle,
                            "rect": {
                                "left": rect.left,
                                "top": rect.top,
                                "right": rect.right,
                                "bottom": rect.bottom,
                                "width": rect.width(),
                                "height": rect.height(),
                            },
                            "process_id": window.process_id(),
                        })
                except Exception:
                    continue
            
            return DesktopResult(success=False, error="Window not found")
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def focus_window(self, handle: int = None, title: str = None) -> DesktopResult:
        """Bring window to foreground."""
        try:
            if handle:
                window = PwDesktop(backend="uia").window(handle=handle)
            elif title:
                window = PwDesktop(backend="uia").window(title=title)
            else:
                return DesktopResult(success=False, error="No window specified")
            
            window.set_focus()
            return DesktopResult(success=True)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def move_resize_window(
        self,
        handle: int = None,
        title: str = None,
        x: int = None,
        y: int = None,
        width: int = None,
        height: int = None,
    ) -> DesktopResult:
        """Move and/or resize window."""
        try:
            if handle:
                window = PwDesktop(backend="uia").window(handle=handle)
            elif title:
                window = PwDesktop(backend="uia").window(title=title)
            else:
                return DesktopResult(success=False, error="No window specified")
            
            rect = window.rectangle()
            new_left = x if x is not None else rect.left
            new_top = y if y is not None else rect.top
            new_width = width if width is not None else rect.width()
            new_height = height if height is not None else rect.height()
            
            window.move_window(new_left, new_top, new_width, new_height)
            return DesktopResult(success=True)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def minimize_window(self, handle: int = None, title: str = None) -> DesktopResult:
        """Minimize window."""
        try:
            if handle:
                window = PwDesktop(backend="uia").window(handle=handle)
            elif title:
                window = PwDesktop(backend="uia").window(title=title)
            else:
                return DesktopResult(success=False, error="No window specified")
            
            window.minimize()
            return DesktopResult(success=True)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def maximize_window(self, handle: int = None, title: str = None) -> DesktopResult:
        """Maximize window."""
        try:
            if handle:
                window = PwDesktop(backend="uia").window(handle=handle)
            elif title:
                window = PwDesktop(backend="uia").window(title=title)
            else:
                return DesktopResult(success=False, error="No window specified")
            
            window.maximize()
            return DesktopResult(success=True)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def close_window(self, handle: int = None, title: str = None) -> DesktopResult:
        """Close window."""
        try:
            if handle:
                window = PwDesktop(backend="uia").window(handle=handle)
            elif title:
                window = PwDesktop(backend="uia").window(title=title)
            else:
                return DesktopResult(success=False, error="No window specified")
            
            window.close()
            return DesktopResult(success=True)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    # ==================== Screenshots & OCR ====================
    
    async def take_screenshot(
        self,
        region: Optional[Tuple[int, int, int, int]] = None,
        save: bool = True,
    ) -> DesktopResult:
        """Take screenshot of screen or region."""
        try:
            if region:
                left, top, width, height = region
                screenshot = ImageGrab.grab(bbox=(left, top, left + width, top + height))
            else:
                screenshot = ImageGrab.grab()
            
            result_data = {
                "width": screenshot.width,
                "height": screenshot.height,
                "mode": screenshot.mode,
            }
            
            if save:
                timestamp = int(time.time() * 1000)
                filename = f"screenshot_{timestamp}.png"
                filepath = self._screenshot_dir / filename
                screenshot.save(filepath)
                result_data["filepath"] = str(filepath)
                result_data["filename"] = filename
            
            # Also return as base64 for immediate use
            buffer = io.BytesIO()
            screenshot.save(buffer, format="PNG")
            result_data["base64"] = base64.b64encode(buffer.getvalue()).decode()
            
            return DesktopResult(success=True, result=result_data)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def take_window_screenshot(self, handle: int = None, title: str = None, save: bool = True) -> DesktopResult:
        """Take screenshot of specific window."""
        try:
            if handle:
                window = PwDesktop(backend="uia").window(handle=handle)
            elif title:
                window = PwDesktop(backend="uia").window(title=title)
            else:
                return DesktopResult(success=False, error="No window specified")
            
            rect = window.rectangle()
            screenshot = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom))
            
            result_data = {
                "width": screenshot.width,
                "height": screenshot.height,
            }
            
            if save:
                timestamp = int(time.time() * 1000)
                filename = f"window_{timestamp}.png"
                filepath = self._screenshot_dir / filename
                screenshot.save(filepath)
                result_data["filepath"] = str(filepath)
                result_data["filename"] = filename
            
            buffer = io.BytesIO()
            screenshot.save(buffer, format="PNG")
            result_data["base64"] = base64.b64encode(buffer.getvalue()).decode()
            
            return DesktopResult(success=True, result=result_data)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def ocr_image(
        self,
        image_path: str = None,
        base64_image: str = None,
        region: Optional[Tuple[int, int, int, int]] = None,
        lang: str = "eng",
    ) -> DesktopResult:
        """Perform OCR on image."""
        try:
            if image_path:
                image = Image.open(image_path)
            elif base64_image:
                image_data = base64.b64decode(base64_image)
                image = Image.open(io.BytesIO(image_data))
            else:
                # Take screenshot of region or full screen
                screenshot_result = await self.take_screenshot(region=region, save=False)
                if not screenshot_result.success:
                    return screenshot_result
                image = Image.open(io.BytesIO(base64.b64decode(screenshot_result.result["base64"])))
            
            # Preprocess for better OCR
            image = image.convert("L")  # Grayscale
            
            # Perform OCR
            text = pytesseract.image_to_string(image, lang=lang)
            
            # Get detailed data
            data = pytesseract.image_to_data(image, lang=lang, output_type=pytesseract.Output.DICT)
            
            words = []
            for i in range(len(data["text"])):
                if data["text"][i].strip():
                    words.append({
                        "text": data["text"][i],
                        "confidence": data["conf"][i],
                        "bbox": {
                            "x": data["left"][i],
                            "y": data["top"][i],
                            "width": data["width"][i],
                            "height": data["height"][i],
                        }
                    })
            
            return DesktopResult(success=True, result={
                "text": text.strip(),
                "words": words,
                "word_count": len(words),
            })
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    # ==================== UI Automation (UIA) ====================
    
    async def uia_find_element(
        self,
        name: str = None,
        control_type: str = None,
        automation_id: str = None,
        class_name: str = None,
        depth: int = 10,
    ) -> DesktopResult:
        """Find UI element using UIA."""
        try:
            desktop = auto.GetRootControl()
            
            def search(control, current_depth=0):
                if current_depth > depth:
                    return None
                
                match = True
                if name and name.lower() not in (control.Name or "").lower():
                    match = False
                if control_type and control_type.lower() != control.ControlTypeName.lower():
                    match = False
                if automation_id and automation_id != control.AutomationId:
                    match = False
                if class_name and class_name.lower() not in (control.ClassName or "").lower():
                    match = False
                
                if match:
                    return control
                
                for child in control.GetChildren():
                    result = search(child, current_depth + 1)
                    if result:
                        return result
                return None
            
            element = search(desktop)
            
            if element:
                rect = element.BoundingRectangle
                return DesktopResult(success=True, result={
                    "name": element.Name,
                    "control_type": element.ControlTypeName,
                    "automation_id": element.AutomationId,
                    "class_name": element.ClassName,
                    "rect": {
                        "left": rect.left,
                        "top": rect.top,
                        "right": rect.right,
                        "bottom": rect.bottom,
                        "width": rect.width(),
                        "height": rect.height(),
                    },
                    "is_enabled": element.IsEnabled,
                    "is_visible": element.IsVisible,
                })
            
            return DesktopResult(success=False, error="Element not found")
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def uia_click_element(
        self,
        name: str = None,
        control_type: str = None,
        automation_id: str = None,
    ) -> DesktopResult:
        """Click UI element."""
        try:
            result = await self.uia_find_element(name=name, control_type=control_type, automation_id=automation_id)
            if not result.success:
                return result
            
            element_info = result.result
            # Click at center of element
            rect = element_info["rect"]
            center_x = (rect["left"] + rect["right"]) // 2
            center_y = (rect["top"] + rect["bottom"]) // 2
            
            return await self.mouse_click(center_x, center_y)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def uia_get_text(
        self,
        name: str = None,
        control_type: str = None,
        automation_id: str = None,
    ) -> DesktopResult:
        """Get text from UI element."""
        try:
            result = await self.uia_find_element(name=name, control_type=control_type, automation_id=automation_id)
            if not result.success:
                return result
            
            # Get the actual element to read text
            desktop = auto.GetRootControl()
            # This is simplified - in practice you'd need to re-find the element
            return DesktopResult(success=True, result={"text": result.result.get("name", "")})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    # ==================== Application Launch ====================
    
    async def launch_application(self, path: str, args: str = "", working_dir: str = "") -> DesktopResult:
        """Launch application."""
        try:
            full_cmd = f'"{path}" {args}'.strip()
            if working_dir:
                proc = subprocess.Popen(full_cmd, cwd=working_dir, shell=True)
            else:
                proc = subprocess.Popen(full_cmd, shell=True)
            
            # Wait a bit for window to appear
            await asyncio.sleep(1)
            
            return DesktopResult(success=True, result={
                "pid": proc.pid,
                "command": full_cmd,
            })
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def kill_process(self, process_name: str = None, pid: int = None) -> DesktopResult:
        """Kill process by name or PID."""
        try:
            import psutil
            
            if pid:
                proc = psutil.Process(pid)
                proc.terminate()
                return DesktopResult(success=True, result={"pid": pid})
            
            if process_name:
                killed = []
                for proc in psutil.process_iter(['pid', 'name']):
                    if process_name.lower() in proc.info['name'].lower():
                        proc.terminate()
                        killed.append(proc.info['pid'])
                
                return DesktopResult(success=True, result={"killed_pids": killed})
            
            return DesktopResult(success=False, error="No process specified")
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    # ==================== Clipboard ====================
    
    async def get_clipboard(self) -> DesktopResult:
        """Get clipboard content."""
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                    text = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
                elif win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_TEXT):
                    text = win32clipboard.GetClipboardData(win32clipboard.CF_TEXT)
                else:
                    text = ""
            finally:
                win32clipboard.CloseClipboard()
            
            return DesktopResult(success=True, result={"text": text})
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    async def set_clipboard(self, text: str) -> DesktopResult:
        """Set clipboard content."""
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
            finally:
                win32clipboard.CloseClipboard()
            
            return DesktopResult(success=True)
        except Exception as e:
            return DesktopResult(success=False, error=str(e))
    
    # ==================== Execute Action ====================
    
    async def execute_action(self, action: DesktopAction) -> DesktopResult:
        """Execute desktop action by name."""
        action_map = {
            "mouse_move": self.mouse_move,
            "mouse_click": self.mouse_click,
            "mouse_drag": self.mouse_drag,
            "mouse_scroll": self.mouse_scroll,
            "key_press": self.key_press,
            "key_down": self.key_down,
            "key_up": self.key_up,
            "hotkey": self.hotkey,
            "type_text": self.type_text,
            "get_windows": self.get_windows,
            "find_window": self.find_window,
            "focus_window": self.focus_window,
            "move_resize_window": self.move_resize_window,
            "minimize_window": self.minimize_window,
            "maximize_window": self.maximize_window,
            "close_window": self.close_window,
            "take_screenshot": self.take_screenshot,
            "take_window_screenshot": self.take_window_screenshot,
            "ocr_image": self.ocr_image,
            "uia_find_element": self.uia_find_element,
            "uia_click_element": self.uia_click_element,
            "uia_get_text": self.uia_get_text,
            "launch_application": self.launch_application,
            "kill_process": self.kill_process,
            "get_clipboard": self.get_clipboard,
            "set_clipboard": self.set_clipboard,
        }
        
        handler = action_map.get(action.action)
        if not handler:
            return DesktopResult(
                success=False,
                error=f"Unknown action: {action.action}",
                request_id=action.request_id,
            )
        
        try:
            result = await handler(**action.params)
            result.request_id = action.request_id
            return result
        except Exception as e:
            logger.error("desktop_action_failed", action=action.action, error=str(e))
            return DesktopResult(
                success=False,
                error=str(e),
                request_id=action.request_id,
            )
    
    def get_available_actions(self) -> List[Dict[str, Any]]:
        """Get list of available desktop actions."""
        return [
            {"name": "mouse_move", "description": "Move mouse to coordinates", "params": ["x", "y", "duration"]},
            {"name": "mouse_click", "description": "Click at coordinates", "params": ["x", "y", "button", "clicks"]},
            {"name": "mouse_drag", "description": "Drag from start to end", "params": ["start_x", "start_y", "end_x", "end_y", "duration"]},
            {"name": "mouse_scroll", "description": "Scroll mouse wheel", "params": ["clicks", "x", "y"]},
            {"name": "key_press", "description": "Press a key", "params": ["key", "presses", "interval"]},
            {"name": "hotkey", "description": "Press key combination", "params": ["keys..."]},
            {"name": "type_text", "description": "Type text", "params": ["text", "interval"]},
            {"name": "get_windows", "description": "List all visible windows", "params": []},
            {"name": "find_window", "description": "Find window by title/class/process", "params": ["title", "class_name", "process_name"]},
            {"name": "focus_window", "description": "Bring window to foreground", "params": ["handle", "title"]},
            {"name": "take_screenshot", "description": "Take screenshot", "params": ["region", "save"]},
            {"name": "ocr_image", "description": "OCR on image/screen", "params": ["image_path", "base64_image", "region", "lang"]},
            {"name": "launch_application", "description": "Launch application", "params": ["path", "args", "working_dir"]},
            {"name": "get_clipboard", "description": "Get clipboard text", "params": []},
            {"name": "set_clipboard", "description": "Set clipboard text", "params": ["text"]},
        ]


# Global instance
desktop_service = DesktopService()