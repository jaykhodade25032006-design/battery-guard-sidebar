# ⚡ Battery Guard Pro — Windows Battery Health & Lightbill Sidebar

A lightweight, always-on-top Windows 10/11 desktop sidebar that monitors **battery health**, tracks **charging electricity cost** according to your local lightbill tariff, and gives **workload-aware battery protection alerts**.

## ✨ Features
- **Live Battery & Health Ring Gauge:** Shows current charge %, charging/AC status, **Battery Health %** (`Full Charge Capacity / Design Capacity`), wattage (`W`), voltage (`V`), CPU %, and estimated runtime.
- **Workload-Aware Protection (`Auto Detect` / `Normal` / `Render / Game`):**
  - **Normal use:** Alerts you when plugged in above your safe/max threshold (default `65%` / `80%`) so you can unplug and reduce Li-ion wear.
  - **Rendering / Gaming:** Automatically detects heavy apps (Blender, FFmpeg, Premiere, DaVinci Resolve, games, high CPU/wattage) — **pauses unplug alerts** while on AC, and **alerts you to plug in** if you're on battery.
- **Charging Consumption & 1-Year Monthly Bills:**
  - Tracks **Session**, **Today**, and **1-Year Monthly** charging energy (`Wh` / `kWh` wall draw) and cost in your local currency & tariff (e.g. `₹7.50 / kWh`).
  - Stores **12 months** of bill history locally in `battery_usage.json` with **per-month Delete** and **Restore** support.
- **Global Reopen Hotkey (`F9`):**
  - Click `×` to hide the sidebar in the background while bill tracking continues.
  - Press **`F9`** anywhere in Windows to reopen/toggle it (switchable to `F8` or `Ctrl+Alt+B`).
- **One-Click Windows Startup:** Toggle **+ Add Startup / ✓ Remove Startup** directly from the **Bills & Setup** tab.

## 🚀 How to Run

### Option 1: Standalone `.exe` (Recommended for everyone — no Python needed)
1. Go to the **Releases** page on GitHub and download `BatteryGuard.exe`.
2. Double-click `BatteryGuard.exe` to launch the sidebar.

### Option 2: Run from Source (Windows 10/11 + Python 3.10+)
No external `pip` packages are required — uses Python standard library + Windows APIs (`ctypes`, `tkinter`, WMI).

```powershell
git clone https://github.com/jaykhodade25032006-design/battery-guard-sidebar.git
cd battery-guard-sidebar
pythonw.exe battery_sidebar.py
```
Or double-click `launch_sidebar.vbs`.

## ⌨️ Controls
- **`F9`**: Hide / Reopen sidebar anytime
- **`Pin` / `Pinned`**: Toggle always-on-top
- **`⇄`**: Dock to Right or Left edge of the screen
- **`›` / `‹`**: Collapse into a slim edge pill
- **Drag header**: Move vertically along the screen edge
