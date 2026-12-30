"""Battery telemetry, heavy-task detection (render/gaming), 1-year month-wise bills, and startup toggle."""

from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import winreg
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Optional

IS_FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
DATA_DIR = (Path(os.environ.get("LOCALAPPDATA", APP_DIR)) / "BatteryGuard") if IS_FROZEN else APP_DIR
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATA_FILE = DATA_DIR / "battery_usage.json"
SIDEBAR_SCRIPT = APP_DIR / "battery_sidebar.py"
STARTUP_DIR = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
STARTUP_LAUNCHER = STARTUP_DIR / "BatteryGuardSidebar.vbs"

HEAVY_APP_KEYWORDS = {
    "blender": "Blender",
    "ffmpeg": "FFmpeg Render",
    "afterfx": "After Effects",
    "adobe premiere": "Premiere Pro",
    "premiere": "Premiere Pro",
    "resolve": "DaVinci Resolve",
    "handbrake": "HandBrake",
    "obs64": "OBS Studio",
    "unreal": "Unreal Engine",
    "unity": "Unity",
    "cinema 4d": "Cinema 4D",
    "maya": "Maya",
    "houdini": "Houdini",
    "eldenring": "Elden Ring",
    "valorant": "Valorant",
    "cs2": "CS2",
    "cyberpunk": "Cyberpunk 2077",
    "gta5": "GTA V",
    "fortnite": "Fortnite",
    "minecraft": "Minecraft",
    "robloxplayer": "Roblox",
}


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


@dataclass
class BatterySnapshot:
    percent: int = 0
    ac_online: bool = False
    charging: bool = False
    discharging: bool = False
    life_time_sec: Optional[int] = None
    design_capacity_mwh: int = 83000
    full_charge_capacity_mwh: int = 0
    remaining_capacity_mwh: int = 0
    charge_rate_mw: int = 0
    discharge_rate_mw: int = 0
    voltage_mv: int = 0
    health_percent: float = 0.0
    cpu_percent: float = 0.0
    gpu_percent: float = 0.0
    heavy_active: bool = False
    heavy_reason: str = ""
    timestamp: float = 0.0


@dataclass
class UsageState:
    currency: str = "₹"
    rate_per_kwh: float = 7.50
    charger_efficiency: float = 0.85
    high_alert_pct: int = 80
    unplug_advisory_pct: int = 65
    low_alert_pct: int = 20
    workload_mode: str = "auto"  # "auto" | "normal" | "heavy"
    sound_alerts: bool = True
    popup_alerts: bool = True
    always_on_top: bool = True
    dock_side: str = "right"
    toggle_hotkey: str = "F9"
    design_capacity_mwh: int = 0
    today_date: str = ""
    today_battery_wh: float = 0.0
    today_wall_kwh: float = 0.0
    total_battery_wh: float = 0.0
    total_wall_kwh: float = 0.0
    monthly_history: dict = field(default_factory=dict)
    backup_today_battery_wh: float = 0.0
    backup_today_wall_kwh: float = 0.0
    backup_total_battery_wh: float = 0.0
    backup_total_wall_kwh: float = 0.0
    backup_deleted_month: dict = field(default_factory=dict)
    has_backup: bool = False


RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_NAME = "BatteryGuardSidebar"


def is_startup_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, RUN_REG_NAME)
            return True
    except FileNotFoundError:
        return STARTUP_LAUNCHER.exists()
    except Exception:
        return False


def add_to_startup() -> tuple[bool, str]:
    try:
        if IS_FROZEN:
            cmd = f'"{sys.executable}"'
        else:
            py_exe = Path(sys.executable)
            pyw_exe = py_exe.with_name("pythonw.exe")
            exe_path = str(pyw_exe if pyw_exe.exists() else py_exe)
            cmd = f'"{exe_path}" "{SIDEBAR_SCRIPT}"'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, RUN_REG_NAME, 0, winreg.REG_SZ, cmd)
        if STARTUP_LAUNCHER.exists():
            STARTUP_LAUNCHER.unlink()
        return True, "Added to Windows Startup"
    except Exception as exc:
        return False, f"Startup add failed: {exc}"


def remove_from_startup() -> tuple[bool, str]:
    try:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, RUN_REG_NAME)
        except FileNotFoundError:
            pass
        if STARTUP_LAUNCHER.exists():
            STARTUP_LAUNCHER.unlink()
        return True, "Removed from Windows Startup"
    except Exception as exc:
        return False, f"Startup remove failed: {exc}"


def _run_hidden(cmd: list[str], timeout: int = 8) -> str:
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        startupinfo=startupinfo,
        creationflags=creationflags,
    )
    if res.returncode != 0:
        return ""
    return res.stdout.strip()


def _run_powershell(script: str, timeout: int = 8) -> str:
    return _run_hidden(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], timeout=timeout)


def detect_design_capacity_from_report() -> int:
    ps_static = (
        "$d = Get-CimInstance -Namespace root\\wmi -ClassName BatteryStaticData "
        "-ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty DesignedCapacity; "
        "if ($d) { $d }"
    )
    out = _run_powershell(ps_static)
    if out.isdigit() and int(out) > 0:
        return int(out)

    tmp_path = Path(tempfile.gettempdir()) / "curio_battery_report_tmp.html"
    try:
        _run_powershell(f'powercfg /batteryreport /output "{tmp_path}"', timeout=12)
        if tmp_path.exists():
            html = tmp_path.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r"DESIGN CAPACITY.*?([\d,]+)\s*mWh", html, re.IGNORECASE | re.DOTALL)
            if m:
                val = int(m.group(1).replace(",", ""))
                if val > 0:
                    return val
    except Exception:
        pass
    finally:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass
    return 0


def query_fast_power_status() -> tuple[int, bool, bool, Optional[int]]:
    status = SYSTEM_POWER_STATUS()
    ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
    if not ok:
        return 0, False, False, None
    pct = int(status.BatteryLifePercent)
    if pct == 255:
        pct = 0
    ac_online = status.ACLineStatus == 1
    charging = bool(status.BatteryFlag & 8)
    life = None if status.BatteryLifeTime == 0xFFFFFFFF else int(status.BatteryLifeTime)
    return pct, ac_online, charging, life


def _ft_to_int(ft: FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def query_system_times() -> tuple[int, int, int]:
    idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    return _ft_to_int(idle), _ft_to_int(kernel), _ft_to_int(user)


def detect_heavy_process() -> str:
    """Fast tasklist scan for rendering / video / gaming apps."""
    out = _run_hidden(["tasklist", "/FO", "CSV", "/NH"], timeout=4)
    if not out:
        return ""
    lower = out.lower()
    for key, label in HEAVY_APP_KEYWORDS.items():
        if key in lower:
            return label
    return ""


def detect_gpu_percent() -> float:
    """Query GPU utilization % via nvidia-smi (fast) or Windows GPU Engine counter (Intel/AMD/NVIDIA)."""
    try:
        out = _run_hidden(
            ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
            timeout=3,
        )
        if out:
            vals = [float(line.strip()) for line in out.splitlines() if line.strip().replace(".", "", 1).isdigit()]
            if vals:
                return max(0.0, min(100.0, max(vals)))
    except Exception:
        pass

    ps_gpu = (
        "$c = (Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage' -ErrorAction SilentlyContinue)"
        ".CounterSamples | Measure-Object -Property CookedValue -Sum | Select-Object -ExpandProperty Sum; "
        "if ($c -ne $null) { [Math]::Round([Math]::Min(100, $c), 1) }"
    )
    out = _run_powershell(ps_gpu, timeout=5)
    try:
        return max(0.0, min(100.0, float(out))) if out else 0.0
    except ValueError:
        return 0.0


def query_wmi_battery_details() -> dict:
    ps = (
        "$s = Get-CimInstance -Namespace root\\wmi -ClassName BatteryStatus -ErrorAction SilentlyContinue | Select-Object -First 1; "
        "$f = Get-CimInstance -Namespace root\\wmi -ClassName BatteryFullChargedCapacity -ErrorAction SilentlyContinue | Select-Object -First 1; "
        "$obj = [PSCustomObject]@{ "
        "Charging = if($s){[bool]$s.Charging}else{$false}; "
        "Discharging = if($s){[bool]$s.Discharging}else{$false}; "
        "PowerOnline = if($s){[bool]$s.PowerOnline}else{$false}; "
        "RemainingCapacity = if($s){[int]$s.RemainingCapacity}else{0}; "
        "ChargeRate = if($s){[int]$s.ChargeRate}else{0}; "
        "DischargeRate = if($s){[int]$s.DischargeRate}else{0}; "
        "Voltage = if($s){[int]$s.Voltage}else{0}; "
        "FullChargedCapacity = if($f){[int]$f.FullChargedCapacity}else{0} "
        "}; $obj | ConvertTo-Json -Compress"
    )
    out = _run_powershell(ps, timeout=8)
    if not out:
        return {}
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {}


class BatteryMonitor:
    def __init__(self) -> None:
        self.state = self._load_state()
        self._rollover_day()
        self._prune_old_months()
        if self.state.design_capacity_mwh <= 0:
            detected = detect_design_capacity_from_report()
            self.state.design_capacity_mwh = detected if detected > 0 else 83000
            self.save_state()

        self.session_battery_wh: float = 0.0
        self.session_wall_kwh: float = 0.0
        self._backup_session_wh: float = 0.0
        self._backup_session_kwh: float = 0.0
        self.last_wmi: dict = {}
        self.last_wmi_time: float = 0.0
        self.last_proc_time: float = 0.0
        self.last_gpu_time: float = 0.0
        self.last_heavy_app: str = ""
        self.last_gpu_pct: float = 0.0
        self._prev_cpu_times = query_system_times()
        self._cpu_history: deque[float] = deque(maxlen=15)  # ~30s rolling window
        self._gpu_history: deque[float] = deque(maxlen=6)   # ~24s rolling window
        self._high_cpu_streak: int = 0
        self._high_gpu_streak: int = 0
        self._both_high_streak: int = 0
        self._heavy_hold_until: float = 0.0
        self._prev_remaining_mwh: Optional[int] = None
        self._prev_sample_time: Optional[float] = None

    def _load_state(self) -> UsageState:
        if DATA_FILE.exists():
            try:
                raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
                valid_keys = {f.name for f in UsageState.__dataclass_fields__.values()}
                filtered = {k: v for k, v in raw.items() if k in valid_keys}
                return UsageState(**filtered)
            except Exception:
                pass
        return UsageState(today_date=date.today().isoformat())

    def save_state(self) -> None:
        try:
            DATA_FILE.write_text(json.dumps(asdict(self.state), indent=2), encoding="utf-8")
        except Exception:
            pass

    def _ensure_current_month(self) -> str:
        ym = date.today().strftime("%Y-%m")
        if ym not in self.state.monthly_history or not isinstance(self.state.monthly_history[ym], dict):
            self.state.monthly_history[ym] = {
                "battery_wh": 0.0,
                "wall_kwh": 0.0,
                "cost": 0.0,
                "currency": self.state.currency,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
        return ym

    def _prune_old_months(self) -> None:
        today = date.today()
        cutoff_ym = f"{today.year - 1:04d}-{today.month:02d}"
        to_delete = [ym for ym in list(self.state.monthly_history.keys()) if ym < cutoff_ym]
        if to_delete:
            for ym in to_delete:
                del self.state.monthly_history[ym]
            self.save_state()

    def _rollover_day(self) -> None:
        today = date.today().isoformat()
        if self.state.today_date != today:
            self.state.today_date = today
            self.state.today_battery_wh = 0.0
            self.state.today_wall_kwh = 0.0
            self._ensure_current_month()
            self._prune_old_months()
            self.save_state()
        else:
            self._ensure_current_month()

    def get_monthly_records(self) -> list[tuple[str, dict]]:
        self._prune_old_months()
        items = list(self.state.monthly_history.items())
        items.sort(key=lambda kv: kv[0], reverse=True)
        return items

    def delete_month(self, ym: str) -> bool:
        if ym not in self.state.monthly_history:
            return False
        rec = self.state.monthly_history.pop(ym)
        self.state.backup_deleted_month = {ym: rec}
        self.state.has_backup = True
        self.state.total_battery_wh = sum(float(v.get("battery_wh", 0.0)) for v in self.state.monthly_history.values())
        self.state.total_wall_kwh = sum(float(v.get("wall_kwh", 0.0)) for v in self.state.monthly_history.values())
        if ym == date.today().strftime("%Y-%m"):
            self.state.today_battery_wh = 0.0
            self.state.today_wall_kwh = 0.0
            self.session_battery_wh = 0.0
            self.session_wall_kwh = 0.0
        self.save_state()
        return True

    def reset_today(self) -> None:
        self._backup_session_wh = self.session_battery_wh
        self._backup_session_kwh = self.session_wall_kwh
        self.state.backup_today_battery_wh = self.state.today_battery_wh
        self.state.backup_today_wall_kwh = self.state.today_wall_kwh
        self.state.backup_total_battery_wh = self.state.total_battery_wh
        self.state.backup_total_wall_kwh = self.state.total_wall_kwh
        self.state.has_backup = True

        self.session_battery_wh = 0.0
        self.session_wall_kwh = 0.0
        self.state.today_battery_wh = 0.0
        self.state.today_wall_kwh = 0.0
        self.save_state()

    def restore_usage_and_defaults(self) -> str:
        restored_parts = []
        if self.state.has_backup:
            if self.state.backup_deleted_month:
                for ym, rec in self.state.backup_deleted_month.items():
                    self.state.monthly_history[ym] = rec
                self.state.backup_deleted_month = {}
                self.state.total_battery_wh = sum(float(v.get("battery_wh", 0.0)) for v in self.state.monthly_history.values())
                self.state.total_wall_kwh = sum(float(v.get("wall_kwh", 0.0)) for v in self.state.monthly_history.values())
                restored_parts.append("deleted month")
            if self.state.backup_today_battery_wh > 0 or self._backup_session_wh > 0:
                self.session_battery_wh += self._backup_session_wh
                self.session_wall_kwh += self._backup_session_kwh
                self.state.today_battery_wh = max(self.state.today_battery_wh, self.state.backup_today_battery_wh)
                self.state.today_wall_kwh = max(self.state.today_wall_kwh, self.state.backup_today_wall_kwh)
                self.state.total_battery_wh = max(self.state.total_battery_wh, self.state.backup_total_battery_wh)
                self.state.total_wall_kwh = max(self.state.total_wall_kwh, self.state.backup_total_wall_kwh)
                restored_parts.append("today usage")
            self.state.has_backup = False

        self.state.currency = "₹"
        self.state.rate_per_kwh = 7.50
        self.state.charger_efficiency = 0.85
        self.state.high_alert_pct = 80
        self.state.unplug_advisory_pct = 65
        self.state.low_alert_pct = 20
        self.state.workload_mode = "auto"
        self.state.sound_alerts = True
        self.state.popup_alerts = True
        self.state.always_on_top = True
        self.state.dock_side = "right"
        self.state.toggle_hotkey = "F9"
        self.save_state()
        if restored_parts:
            return f"Restored {' & '.join(restored_parts)} + defaults."
        return "Restored recommended defaults."

    def _compute_cpu_percent(self) -> float:
        cur = query_system_times()
        d_idle = cur[0] - self._prev_cpu_times[0]
        d_kernel = cur[1] - self._prev_cpu_times[1]
        d_user = cur[2] - self._prev_cpu_times[2]
        self._prev_cpu_times = cur
        total = d_kernel + d_user
        if total <= 0:
            return 0.0
        busy = max(0, total - d_idle)
        return max(0.0, min(100.0, (busy / total) * 100.0))

    def poll(self, force_wmi: bool = False) -> BatterySnapshot:
        self._rollover_day()
        now = time.time()
        pct, ac_online, fast_charging, life_sec = query_fast_power_status()
        cpu_pct = self._compute_cpu_percent()
        self._cpu_history.append(cpu_pct)
        avg_cpu = sum(self._cpu_history) / len(self._cpu_history)

        if cpu_pct >= 55.0:
            self._high_cpu_streak += 1
        else:
            self._high_cpu_streak = 0

        if force_wmi or (now - self.last_wmi_time >= 5.0) or not self.last_wmi:
            wmi_data = query_wmi_battery_details()
            if wmi_data:
                self.last_wmi = wmi_data
                self.last_wmi_time = now

        if force_wmi or (now - self.last_proc_time >= 6.0):
            self.last_heavy_app = detect_heavy_process()
            self.last_proc_time = now

        if force_wmi or (now - self.last_gpu_time >= 4.0):
            self.last_gpu_pct = detect_gpu_percent()
            self.last_gpu_time = now
            self._gpu_history.append(self.last_gpu_pct)
            if self.last_gpu_pct >= 50.0:
                self._high_gpu_streak += 1
            else:
                self._high_gpu_streak = 0

        avg_gpu = (sum(self._gpu_history) / len(self._gpu_history)) if self._gpu_history else self.last_gpu_pct
        if cpu_pct >= 45.0 and self.last_gpu_pct >= 40.0:
            self._both_high_streak += 1
        else:
            self._both_high_streak = 0

        wmi = self.last_wmi
        full_mwh = int(wmi.get("FullChargedCapacity", 0) or 0)
        rem_mwh = int(wmi.get("RemainingCapacity", 0) or 0)
        charge_mw = int(wmi.get("ChargeRate", 0) or 0)
        discharge_mw = int(wmi.get("DischargeRate", 0) or 0)
        voltage_mv = int(wmi.get("Voltage", 0) or 0)
        wmi_charging = bool(wmi.get("Charging", False))
        wmi_discharging = bool(wmi.get("Discharging", False))

        is_charging = fast_charging or wmi_charging or (ac_online and charge_mw > 0)
        design_mwh = self.state.design_capacity_mwh or 83000
        health_pct = (full_mwh / design_mwh * 100.0) if (full_mwh > 0 and design_mwh > 0) else 0.0

        # Workload mode evaluation
        mode = self.state.workload_mode
        heavy_active = False
        heavy_reason = ""
        if mode == "heavy":
            heavy_active = True
            heavy_reason = self.last_heavy_app or "Render / Gaming Mode"
        elif mode == "auto":
            # Require sustained load (~12-20s) or high 30s rolling average so brief spikes are ignored
            if self._both_high_streak >= 6 or (avg_cpu >= 45.0 and avg_gpu >= 40.0 and len(self._cpu_history) >= 5):
                heavy_active = True
                base = f"Sustained CPU ({avg_cpu:.0f}%) & GPU ({avg_gpu:.0f}%)"
                heavy_reason = f"{self.last_heavy_app} • {base}" if self.last_heavy_app else base
            elif self._high_gpu_streak >= 4 or (avg_gpu >= 55.0 and len(self._gpu_history) >= 3):
                heavy_active = True
                heavy_reason = f"Sustained GPU ({avg_gpu:.0f}%)"
            elif self._high_cpu_streak >= 10 or (avg_cpu >= 60.0 and len(self._cpu_history) >= 8):
                heavy_active = True
                heavy_reason = f"Sustained CPU ({avg_cpu:.0f}%)"
            elif discharge_mw >= 30000:
                heavy_active = True
                heavy_reason = f"High power draw ({discharge_mw / 1000.0:.0f}W)"
            elif self.last_heavy_app:
                heavy_active = True
                heavy_reason = f"{self.last_heavy_app} active"

            if heavy_active:
                self._heavy_hold_until = now + 10.0
            elif now < self._heavy_hold_until:
                heavy_active = True
                heavy_reason = "Cooling down from heavy load"

        # Energy & 1-year month-wise cost tracking
        if self._prev_sample_time is not None:
            dt_hours = max(0.0, (now - self._prev_sample_time) / 3600.0)
            added_wh = 0.0
            if is_charging and dt_hours > 0:
                if (
                    self._prev_remaining_mwh is not None
                    and rem_mwh > self._prev_remaining_mwh
                    and (rem_mwh - self._prev_remaining_mwh) < 15000
                ):
                    added_wh = (rem_mwh - self._prev_remaining_mwh) / 1000.0
                elif charge_mw > 0:
                    added_wh = (charge_mw / 1000.0) * dt_hours

            if added_wh > 0:
                eff = max(0.5, min(1.0, self.state.charger_efficiency))
                wall_kwh = (added_wh / eff) / 1000.0
                self.session_battery_wh += added_wh
                self.session_wall_kwh += wall_kwh
                self.state.today_battery_wh += added_wh
                self.state.today_wall_kwh += wall_kwh
                self.state.total_battery_wh += added_wh
                self.state.total_wall_kwh += wall_kwh

                ym = self._ensure_current_month()
                rec = self.state.monthly_history[ym]
                rec["battery_wh"] = float(rec.get("battery_wh", 0.0)) + added_wh
                rec["wall_kwh"] = float(rec.get("wall_kwh", 0.0)) + wall_kwh
                rec["cost"] = float(rec.get("cost", 0.0)) + (wall_kwh * self.state.rate_per_kwh)
                rec["currency"] = self.state.currency
                rec["updated_at"] = datetime.now().isoformat(timespec="seconds")
                self.save_state()

        if rem_mwh > 0:
            self._prev_remaining_mwh = rem_mwh
        self._prev_sample_time = now

        return BatterySnapshot(
            percent=pct,
            ac_online=ac_online,
            charging=is_charging,
            discharging=wmi_discharging or (not ac_online),
            life_time_sec=life_sec,
            design_capacity_mwh=design_mwh,
            full_charge_capacity_mwh=full_mwh,
            remaining_capacity_mwh=rem_mwh,
            charge_rate_mw=charge_mw,
            discharge_rate_mw=discharge_mw,
            voltage_mv=voltage_mv,
            health_percent=health_pct,
            cpu_percent=cpu_pct,
            gpu_percent=self.last_gpu_pct,
            heavy_active=heavy_active,
            heavy_reason=heavy_reason,
            timestamp=now,
        )
