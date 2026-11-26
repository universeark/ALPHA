"""ALPHA Windows Laptop Hardware, App Discovery, File & Power Control Service."""
import asyncio
import base64
import ctypes
import json
import os
import shutil
import subprocess
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent.parent.parent

PROTECTED_PROCESSES = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "services.exe", "lsass.exe", "svchost.exe", "winlogon.exe",
    "fontdrvhost.exe", "dwm.exe", "explorer.exe", "audiodg.exe", "memory compression",
}

FRIENDLY_APPS: Dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "files": "explorer.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "terminal": "wt.exe",
    "windows terminal": "wt.exe",
    "task manager": "taskmgr.exe",
    "control panel": "control.exe",
    "device manager": "devmgmt.msc",
    "settings": "ms-settings:",
    "wifi settings": "ms-settings:network-wifi",
    "bluetooth settings": "ms-settings:bluetooth",
    "display settings": "ms-settings:display",
    "sound settings": "ms-settings:sound",
    "chrome": "chrome",
    "google chrome": "chrome",
    "brave": "brave",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "vscode": "code",
    "vs code": "code",
    "code": "code",
    "spotify": "spotify:",
    "whatsapp": "whatsapp:",
    "snipping tool": "snippingtool.exe",
}


class LaptopService:
    """Comprehensive Windows laptop hardware, app, file, and system control."""

    def __init__(self):
        self._apps_cache: Optional[List[Dict[str, str]]] = None
        self._apps_cache_time: float = 0.0

    # ==================== Volume (PyCaw + COM-safe) ====================

    def _with_volume_endpoint(self, fn):
        """Run a PyCaw volume operation safely inside a COM apartment."""
        import pythoncom
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        from comtypes import CLSCTX_ALL
        from ctypes import cast, POINTER

        pythoncom.CoInitialize()
        try:
            devices = AudioUtilities.GetSpeakers()
            if hasattr(devices, "EndpointVolume"):
                ep = devices.EndpointVolume
            else:
                interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                ep = cast(interface, POINTER(IAudioEndpointVolume))
            return fn(ep)
        except Exception as e:
            return {"success": False, "error": str(e)}
        finally:
            pythoncom.CoUninitialize()

    def _get_volume_sync(self) -> Dict[str, Any]:
        return self._with_volume_endpoint(
            lambda ep: {
                "success": True,
                "volume": int(round(ep.GetMasterVolumeLevelScalar() * 100)),
                "muted": bool(ep.GetMute()),
            }
        )

    def _set_volume_sync(self, level: Optional[int] = None, muted: Optional[bool] = None) -> Dict[str, Any]:
        def _apply(ep):
            if level is not None:
                clamped = max(0, min(100, int(level)))
                ep.SetMasterVolumeLevelScalar(clamped / 100.0, None)
            if muted is not None:
                ep.SetMute(1 if muted else 0, None)
            return {
                "success": True,
                "volume": int(round(ep.GetMasterVolumeLevelScalar() * 100)),
                "muted": bool(ep.GetMute()),
            }

        return self._with_volume_endpoint(_apply)

    async def get_volume(self) -> Dict[str, Any]:
        return await asyncio.get_event_loop().run_in_executor(None, self._get_volume_sync)

    async def set_volume(self, level: Optional[int] = None, muted: Optional[bool] = None) -> Dict[str, Any]:
        return await asyncio.get_event_loop().run_in_executor(None, lambda: self._set_volume_sync(level, muted))

    # ==================== Display Brightness (WMI) ====================

    def _with_wmi_display(self, fn):
        """Run a WMI display query or mutation safely inside a COM apartment."""
        import pythoncom
        import wmi

        pythoncom.CoInitialize()
        try:
            return fn(wmi.WMI(namespace="wmi"))
        except Exception as e:
            return {"success": False, "error": str(e)}
        finally:
            pythoncom.CoUninitialize()

    def _get_brightness_sync(self) -> Dict[str, Any]:
        def _read(c):
            monitors = c.WmiMonitorBrightness()
            if not monitors:
                return {"success": False, "error": "No adjustable internal display found."}
            return {"success": True, "brightness": int(monitors[0].CurrentBrightness)}

        return self._with_wmi_display(_read)

    def _set_brightness_sync(self, level: int) -> Dict[str, Any]:
        clamped = max(0, min(100, int(level)))

        def _write(c):
            methods = c.WmiMonitorBrightnessMethods()
            if not methods:
                return {"success": False, "error": "Display brightness control not supported on this monitor."}
            for m in methods:
                m.WmiSetBrightness(clamped, 0)
            return {"success": True, "brightness": clamped}

        return self._with_wmi_display(_write)

    async def get_brightness(self) -> Dict[str, Any]:
        return await asyncio.get_event_loop().run_in_executor(None, self._get_brightness_sync)

    async def set_brightness(self, level: int) -> Dict[str, Any]:
        return await asyncio.get_event_loop().run_in_executor(None, lambda: self._set_brightness_sync(level))

    # ==================== Battery, Network & Power ====================

    async def get_battery_info(self) -> Dict[str, Any]:
        bat = psutil.sensors_battery()
        if not bat:
            return {"present": False}
        secs = bat.secsleft
        mins_left = round(secs / 60) if isinstance(secs, int) and secs > 0 else None
        return {
            "present": True,
            "percent": int(bat.percent),
            "plugged_in": bool(bat.power_plugged),
            "minutes_remaining": mins_left,
        }

    def _get_network_sync(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {"wifi_ssid": None, "wifi_signal": None, "adapters": []}
        try:
            wlan = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True, text=True, timeout=4,
            )
            if wlan.returncode == 0 and wlan.stdout:
                for line in wlan.stdout.splitlines():
                    if ":" not in line:
                        continue
                    k, v = [p.strip() for p in line.split(":", 1)]
                    if k == "SSID":
                        info["wifi_ssid"] = v
                    elif k == "Signal":
                        info["wifi_signal"] = v
        except Exception:
            pass

        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        for name, st in stats.items():
            if not st.isup or "loopback" in name.lower():
                continue
            ipv4 = next((a.address for a in addrs.get(name, []) if a.family.name == "AF_INET"), None)
            if ipv4:
                info["adapters"].append({"name": name, "ipv4": ipv4, "speed_mbps": st.speed})
        return info

    async def get_network_status(self) -> Dict[str, Any]:
        return await asyncio.get_event_loop().run_in_executor(None, self._get_network_sync)

    async def power_action(self, action: str) -> Dict[str, Any]:
        act = action.strip().lower()
        loop = asyncio.get_event_loop()

        if act == "lock":
            await loop.run_in_executor(None, lambda: ctypes.windll.user32.LockWorkStation())
            return {"success": True, "action": "lock"}
        if act == "screen_off":
            # WM_SYSCOMMAND (0x0112), SC_MONITORPOWER (0xF170), 2 (off)
            await loop.run_in_executor(
                None, lambda: ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF170, 2)
            )
            return {"success": True, "action": "screen_off"}
        if act == "sleep":
            await loop.run_in_executor(
                None, lambda: subprocess.Popen("rundll32.exe powrprof.dll,SetSuspendState 0,1,0", shell=True)
            )
            return {"success": True, "action": "sleep"}
        if act == "restart":
            await loop.run_in_executor(
                None, lambda: subprocess.Popen("shutdown /r /t 10 /c \"ALPHA scheduled restart in 10 seconds\"", shell=True)
            )
            return {"success": True, "action": "restart", "delay_seconds": 10}
        if act == "shutdown":
            await loop.run_in_executor(
                None, lambda: subprocess.Popen("shutdown /s /t 10 /c \"ALPHA scheduled shutdown in 10 seconds\"", shell=True)
            )
            return {"success": True, "action": "shutdown", "delay_seconds": 10}
        if act == "abort_shutdown":
            await loop.run_in_executor(None, lambda: subprocess.Popen("shutdown /a", shell=True))
            return {"success": True, "action": "abort_shutdown"}

        return {"success": False, "error": f"Unknown power action: {action}"}

    # ==================== Smart Installed App Discovery & Launch ====================

    def _discover_apps_sync(self, force_refresh: bool = False) -> List[Dict[str, str]]:
        if not force_refresh and self._apps_cache and (time.time() - self._apps_cache_time) < 300:
            return self._apps_cache

        apps: List[Dict[str, str]] = []
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=8,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = json.loads(proc.stdout)
                if isinstance(raw, dict):
                    raw = [raw]
                for item in raw:
                    name = (item.get("Name") or "").strip()
                    app_id = (item.get("AppID") or "").strip()
                    if name and app_id:
                        apps.append({"name": name, "app_id": app_id})
        except Exception as e:
            logger.warning("discover_start_apps_failed", error=str(e))

        self._apps_cache = apps
        self._apps_cache_time = time.time()
        return apps

    async def discover_apps(self, query: str = "") -> List[Dict[str, str]]:
        apps = await asyncio.get_event_loop().run_in_executor(None, self._discover_apps_sync)
        if not query.strip():
            return apps
        q = query.strip().lower()
        return [a for a in apps if q in a["name"].lower()]

    async def launch_app_smart(self, app_name: str, args: str = "") -> Dict[str, Any]:
        raw = app_name.strip()
        key = raw.lower()
        loop = asyncio.get_event_loop()

        # 1. Exact/friendly alias
        if key in FRIENDLY_APPS:
            target = FRIENDLY_APPS[key]
            if target.endswith(":"):
                await loop.run_in_executor(None, lambda: os.startfile(target))
                return {"success": True, "launched": raw, "target": target, "method": "uri"}
            cmd = f'start "" "{target}" {args}'.strip()
            await loop.run_in_executor(None, lambda: subprocess.Popen(cmd, shell=True))
            return {"success": True, "launched": raw, "target": target, "method": "alias"}

        # 2. Direct path if exists
        if Path(raw).exists():
            await loop.run_in_executor(None, lambda: os.startfile(raw))
            return {"success": True, "launched": raw, "method": "path"}

        # 3. Search installed Windows Start Apps
        matches = await self.discover_apps(raw)
        if matches:
            # Prefer exact match, else shortest matching name
            exact = next((m for m in matches if m["name"].lower() == key), None)
            best = exact or min(matches, key=lambda m: len(m["name"]))
            app_id = best["app_id"]
            await loop.run_in_executor(
                None,
                lambda: subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"]),
            )
            return {
                "success": True,
                "launched": best["name"],
                "app_id": app_id,
                "method": "start_apps",
            }

        # 4. Last resort shell start
        try:
            await loop.run_in_executor(None, lambda: subprocess.Popen(f'start "" "{raw}" {args}', shell=True))
            return {"success": True, "launched": raw, "method": "shell"}
        except Exception as e:
            return {"success": False, "error": f"Could not find or launch '{app_name}': {e}"}

    # ==================== Files, Large Files, Explorer & Recycle Bin ====================

    def resolve_laptop_path(self, path: str) -> Path:
        raw = (path or ".").strip()
        low = raw.lower()
        shortcuts = {
            "desktop": Path.home() / "Desktop",
            "~/desktop": Path.home() / "Desktop",
            "downloads": Path.home() / "Downloads",
            "~/downloads": Path.home() / "Downloads",
            "documents": Path.home() / "Documents",
            "~/documents": Path.home() / "Documents",
            "pictures": Path.home() / "Pictures",
            "home": Path.home(),
            "~": Path.home(),
        }
        if low in shortcuts:
            return shortcuts[low]
        for prefix, base in shortcuts.items():
            if low.startswith(prefix + "/") or low.startswith(prefix + "\\"):
                rel = raw[len(prefix) + 1:]
                return base / rel
        p = Path(raw)
        return p if p.is_absolute() else (WORKSPACE_ROOT / p)

    async def manage_files(
        self,
        action: str,
        path: str = ".",
        content: str = "",
        pattern: str = "*",
        dest_path: str = "",
    ) -> Dict[str, Any]:
        target = self.resolve_laptop_path(path)
        loop = asyncio.get_event_loop()

        if action == "open_explorer":
            if not target.exists():
                return {"success": False, "error": f"Path not found: {target}"}
            await loop.run_in_executor(None, lambda: os.startfile(str(target)))
            return {"success": True, "opened": str(target)}

        if action == "empty_recycle_bin":
            proc = await loop.run_in_executor(
                None,
                lambda: subprocess.run(
                    ["powershell", "-NoProfile", "-Command", "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"],
                    capture_output=True, text=True, timeout=10,
                ),
            )
            return {"success": proc.returncode == 0, "detail": "Recycle Bin emptied."}

        if action == "write":
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return {"success": True, "path": str(target), "bytes": len(content.encode("utf-8"))}

        if action == "append":
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "a", encoding="utf-8") as f:
                f.write(content)
            return {"success": True, "path": str(target)}

        if not target.exists():
            return {"success": False, "error": f"Path not found: {target}"}

        if action == "list":
            if target.is_file():
                return {"success": True, "files": [target.name]}
            entries = sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:60]
            return {
                "success": True,
                "directory": str(target),
                "entries": [f"{e.name}{'/' if e.is_dir() else ''}" for e in entries],
            }

        if action == "search":
            matches = [str(m.relative_to(target)) for m in target.rglob(pattern or "*")][:40]
            return {"success": True, "root": str(target), "matches": matches}

        if action == "read":
            if not target.is_file():
                return {"success": False, "error": "Target is a directory."}
            text = target.read_text(encoding="utf-8", errors="replace")[:5000]
            return {"success": True, "file": target.name, "path": str(target), "content": text}

        if action == "move":
            if not dest_path:
                return {"success": False, "error": "dest_path is required for move."}
            dest = self.resolve_laptop_path(dest_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target), str(dest))
            return {"success": True, "from": str(target), "to": str(dest)}

        if action == "largest_files":
            def _scan_large():
                files = []
                for root, _, filenames in os.walk(target):
                    for fn in filenames:
                        fp = Path(root) / fn
                        try:
                            sz = fp.stat().st_size
                            files.append((sz, str(fp)))
                        except OSError:
                            continue
                files.sort(reverse=True)
                return [
                    {"path": p, "size_mb": round(sz / (1024 * 1024), 2)}
                    for sz, p in files[:15]
                ]

            largest = await loop.run_in_executor(None, _scan_large)
            return {"success": True, "directory": str(target), "largest_files": largest}

        return {"success": False, "error": f"Unknown file action: {action}"}

    # ==================== Process Management ====================

    async def manage_processes(self, action: str, name: str = "") -> Dict[str, Any]:
        if action == "list":
            procs = []
            for p in psutil.process_iter(["pid", "name", "memory_percent"]):
                try:
                    procs.append({
                        "pid": p.info["pid"],
                        "name": p.info["name"],
                        "ram_pct": round(p.info["memory_percent"] or 0.0, 1),
                    })
                except Exception:
                    continue
            procs.sort(key=lambda x: x["ram_pct"], reverse=True)
            return {"success": True, "top_processes": procs[:15]}

        if action == "close":
            target = name.strip().lower()
            if not target:
                return {"success": False, "error": "Process name required."}
            if target in PROTECTED_PROCESSES or f"{target}.exe" in PROTECTED_PROCESSES:
                return {"success": False, "error": f"Refused to terminate protected Windows process '{name}'."}
            closed = []
            for p in psutil.process_iter(["pid", "name"]):
                try:
                    pname = (p.info["name"] or "").lower()
                    if target in pname and pname not in PROTECTED_PROCESSES:
                        p.terminate()
                        closed.append({"pid": p.info["pid"], "name": p.info["name"]})
                except Exception:
                    continue
            return {"success": len(closed) > 0, "closed": closed}

        return {"success": False, "error": f"Unknown process action: {action}"}

    # ==================== YouTube & Webcam ====================

    async def play_youtube(self, query: str) -> Dict[str, Any]:
        q = query.strip()
        loop = asyncio.get_event_loop()

        def _find_top_video():
            try:
                proc = subprocess.run(
                    ["yt-dlp", "--get-id", "--get-title", "--no-playlist", f"ytsearch1:{q}"],
                    capture_output=True, text=True, timeout=10,
                )
                lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
                if len(lines) >= 2:
                    return lines[0], f"https://www.youtube.com/watch?v={lines[1]}"
            except Exception:
                pass
            return q, f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"

        title, url = await loop.run_in_executor(None, _find_top_video)
        await loop.run_in_executor(None, lambda: webbrowser.open(url))
        return {"success": True, "title": title, "url": url}

    async def capture_webcam(self) -> Dict[str, Any]:
        def _snap():
            import cv2
            cap = cv2.VideoCapture(0)
            if not cap.isOpened():
                return None, "No webcam detected or camera is in use."
            try:
                for _ in range(4):  # warm up exposure
                    cap.read()
                ok, frame = cap.read()
                if not ok or frame is None:
                    return None, "Failed to capture webcam frame."
                out_dir = Path(settings.system.data_dir) / "screenshots"
                out_dir.mkdir(parents=True, exist_ok=True)
                fpath = out_dir / f"webcam_{int(time.time() * 1000)}.jpg"
                cv2.imwrite(str(fpath), frame)
                _, buf = cv2.imencode(".jpg", frame)
                return {
                    "filepath": str(fpath),
                    "base64": base64.b64encode(buf.tobytes()).decode("ascii"),
                }, None
            finally:
                cap.release()

        data, err = await asyncio.get_event_loop().run_in_executor(None, _snap)
        if err:
            return {"success": False, "error": err}
        return {"success": True, **data}

    # ==================== Combined Status Snapshot ====================

    async def get_full_status(self) -> Dict[str, Any]:
        vol_res, bright_res, bat_res, net_res = await asyncio.gather(
            self.get_volume(),
            self.get_brightness(),
            self.get_battery_info(),
            self.get_network_status(),
        )
        return {
            "volume": vol_res.get("volume") if vol_res.get("success") else None,
            "muted": vol_res.get("muted") if vol_res.get("success") else False,
            "brightness": bright_res.get("brightness") if bright_res.get("success") else None,
            "battery": bat_res,
            "network": net_res,
        }


laptop_service = LaptopService()
