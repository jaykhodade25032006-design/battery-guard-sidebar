"""Clean, professional 2-tab Windows Side Screen Bar with workload-aware battery protection."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
import time
import tkinter as tk
import winsound

from battery_data import (
    BatteryMonitor,
    BatterySnapshot,
    add_to_startup,
    is_startup_enabled,
    remove_from_startup,
)

# Clean Dark SaaS / Fluent Palette
BG = "#0B0F19"
HEADER_BG = "#070A12"
CARD = "#131A2A"
CARD_ALT = "#0F1523"
BORDER = "#1F2A40"
INPUT_BG = "#0A0F1C"
INPUT_BD = "#334155"
TEXT = "#F8FAFC"
SUBTEXT = "#CBD5E1"
MUTED = "#94A3B8"
ACCENT = "#38BDF8"
ACCENT_DARK = "#0284C7"
GREEN = "#10B981"
AMBER = "#F59E0B"
RED = "#EF4444"
INDIGO = "#6366F1"

ALERT_THEMES = {
    "ok": ("#062B1F", "#15803D", GREEN),
    "info": ("#0F2142", "#2563EB", ACCENT),
    "warn": ("#381C06", "#D97706", AMBER),
    "crit": ("#3B0B10", "#DC2626", RED),
}

HOTKEY_MAP = {
    "F9": (0x4000, 0x78),
    "F8": (0x4000, 0x77),
    "Ctrl+Alt+B": (0x4003, 0x42),
}
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012


class HoverButton(tk.Button):
    def __init__(self, master: tk.Widget, normal_bg: str, hover_bg: str, **kw) -> None:
        super().__init__(master, bg=normal_bg, activebackground=hover_bg, relief="flat", bd=0, cursor="hand2", **kw)
        self._normal_bg = normal_bg
        self._hover_bg = hover_bg
        self.bind("<Enter>", lambda _e: self.config(bg=self._hover_bg))
        self.bind("<Leave>", lambda _e: self.config(bg=self._normal_bg))

    def set_colors(self, normal_bg: str, hover_bg: str, fg: str | None = None) -> None:
        self._normal_bg = normal_bg
        self._hover_bg = hover_bg
        kw = {"bg": normal_bg, "activebackground": hover_bg}
        if fg is not None:
            kw["fg"] = fg
        self.config(**kw)


class AlertToast(tk.Toplevel):
    """Clean floating notification toast in the bottom-right corner."""

    def __init__(
        self,
        parent: tk.Tk,
        title: str,
        message: str,
        accent: str,
        on_snooze: callable | None = None,
        duration_ms: int = 12000,
    ) -> None:
        super().__init__(parent)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.97)
        self.configure(bg=accent)

        w, h = 344, 118
        sw = parent.winfo_screenwidth()
        sh = parent.winfo_screenheight()
        self.geometry(f"{w}x{h}+{sw - w - 20}+{sh - h - 62}")

        inner = tk.Frame(self, bg=CARD, padx=14, pady=11)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        top = tk.Frame(inner, bg=CARD)
        top.pack(fill="x")
        tk.Label(top, text=title, bg=CARD, fg=accent, font=("Segoe UI", 9, "bold")).pack(side="left")
        HoverButton(
            top, text="×", normal_bg=CARD, hover_bg=BORDER, fg=MUTED, activeforeground=TEXT,
            font=("Segoe UI", 10, "bold"), padx=4, command=self.destroy
        ).pack(side="right")

        tk.Label(
            inner, text=message, bg=CARD, fg=TEXT, font=("Segoe UI", 8),
            wraplength=312, justify="left", anchor="w"
        ).pack(fill="x", pady=(5, 8))

        actions = tk.Frame(inner, bg=CARD)
        actions.pack(fill="x")
        if on_snooze is not None:
            HoverButton(
                actions, text="Snooze 30m", normal_bg=INPUT_BD, hover_bg="#475569", fg=TEXT,
                activeforeground=TEXT, font=("Segoe UI", 8), padx=9, pady=3,
                command=lambda: (on_snooze(), self.destroy()),
            ).pack(side="right", padx=(6, 0))
        HoverButton(
            actions, text="Got it", normal_bg=accent, hover_bg=accent, fg=BG,
            activeforeground=BG, font=("Segoe UI", 8, "bold"), padx=12, pady=3, command=self.destroy
        ).pack(side="right")

        self.after(duration_ms, lambda: self.destroy() if self.winfo_exists() else None)


class BatterySidebarApp:
    WIDTH_EXPANDED = 328
    WIDTH_COLLAPSED = 44
    HEIGHT = 594

    def __init__(self) -> None:
        self.monitor = BatteryMonitor()
        self.snapshot = BatterySnapshot()
        self.collapsed = False
        self.hidden = False
        self.active_tab = "dashboard"
        self.snooze_until = 0.0
        self._last_alert_key = ""
        self._alert_cooldowns: dict[str, float] = {}
        self._ac_session_notified = False
        self._batt_low_notified = False
        self._batt_heavy_notified_at = 0.0
        self._drag_y = 0
        self._custom_y: int | None = None
        self._active_toast: AlertToast | None = None
        self._hotkey_thread_id: int | None = None
        self._hide_hint_shown = False

        self.root = tk.Tk()
        self.root.title("Battery Guard")
        self.root.overrideredirect(True)
        self.root.configure(bg=BG)
        self.root.attributes("-topmost", self.monitor.state.always_on_top)
        self.root.attributes("-alpha", 0.97)

        self._build_ui()
        self._position_window()

        self._running = True
        threading.Thread(target=self._poll_loop, daemon=True).start()
        threading.Thread(target=self._hotkey_loop, daemon=True).start()
        self.root.after(150, self._refresh_ui_loop)

    # --- Global Hotkey (F9) ---
    def _hotkey_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._hotkey_thread_id = kernel32.GetCurrentThreadId()

        hk_name = self.monitor.state.toggle_hotkey
        mods, vk = HOTKEY_MAP.get(hk_name, HOTKEY_MAP["F9"])
        ok = user32.RegisterHotKey(None, 1, mods, vk)
        if not ok:
            mods, vk = HOTKEY_MAP["Ctrl+Alt+B"]
            ok = user32.RegisterHotKey(None, 1, mods, vk)
            if ok:
                self.monitor.state.toggle_hotkey = "Ctrl+Alt+B"
                self.root.after(0, lambda: self._set_status_msg("F9 busy; press Ctrl+Alt+B to reopen.", AMBER))

        msg = wintypes.MSG()
        while self._running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == WM_HOTKEY and msg.wParam == 1:
                self.root.after(0, self.toggle_visibility)
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        user32.UnregisterHotKey(None, 1)

    def _restart_hotkey_listener(self) -> None:
        if self._hotkey_thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._hotkey_thread_id, WM_QUIT, 0, 0)
        threading.Thread(target=self._hotkey_loop, daemon=True).start()

    # --- Window Geometry ---
    def _position_window(self) -> None:
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = self.WIDTH_COLLAPSED if self.collapsed else self.WIDTH_EXPANDED
        h = 176 if self.collapsed else min(self.HEIGHT, sh - 60)
        x = (sw - w) if self.monitor.state.dock_side == "right" else 0
        y = max(16, (sh - h) // 2) if self._custom_y is None else max(0, min(sh - h, self._custom_y))
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_y = event.y_root - self.root.winfo_y()

    def _on_drag(self, event: tk.Event) -> None:
        self._custom_y = event.y_root - self._drag_y
        self._position_window()

    # --- UI Construction ---
    def _build_ui(self) -> None:
        # Collapsed pill
        self.collapsed_frame = tk.Frame(self.root, bg=CARD, highlightbackground=ACCENT, highlightthickness=1)
        self.btn_expand = HoverButton(
            self.collapsed_frame, text="‹\n\n--\n%", normal_bg=CARD, hover_bg=BORDER,
            fg=TEXT, activeforeground=TEXT, font=("Segoe UI", 9, "bold"), command=self.toggle_collapse
        )
        self.btn_expand.pack(fill="both", expand=True, padx=2, pady=4)

        # Main container
        self.main_frame = tk.Frame(self.root, bg=BG, highlightbackground=BORDER, highlightthickness=1)
        self.main_frame.pack(fill="both", expand=True)

        tk.Frame(self.main_frame, bg=ACCENT, height=2).pack(fill="x")

        # Header
        header = tk.Frame(self.main_frame, bg=HEADER_BG, height=40)
        header.pack(fill="x")
        header.bind("<Button-1>", self._start_drag)
        header.bind("<B1-Motion>", self._on_drag)

        brand = tk.Frame(header, bg=HEADER_BG)
        brand.pack(side="left", padx=12, pady=8)
        brand.bind("<Button-1>", self._start_drag)
        brand.bind("<B1-Motion>", self._on_drag)

        self.status_dot = tk.Canvas(brand, width=9, height=9, bg=HEADER_BG, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(0, 7))
        self.dot_id = self.status_dot.create_oval(1, 1, 8, 8, fill=GREEN, width=0)

        t_lbl = tk.Label(brand, text="Battery Guard", bg=HEADER_BG, fg=TEXT, font=("Segoe UI", 10, "bold"))
        t_lbl.pack(side="left")
        t_lbl.bind("<Button-1>", self._start_drag)
        t_lbl.bind("<B1-Motion>", self._on_drag)

        self.hk_pill = tk.Label(
            brand, text=self.monitor.state.toggle_hotkey, bg=CARD, fg=ACCENT,
            font=("Segoe UI", 7, "bold"), padx=5, pady=1
        )
        self.hk_pill.pack(side="left", padx=(7, 0))

        ic = dict(normal_bg=HEADER_BG, hover_bg=BORDER, fg=MUTED, activeforeground=TEXT, font=("Segoe UI", 9), padx=6, pady=2)
        HoverButton(header, text="×", command=self.hide_sidebar, **ic).pack(side="right", padx=(1, 8))
        HoverButton(header, text="›", command=self.toggle_collapse, **ic).pack(side="right", padx=1)
        HoverButton(header, text="⇄", command=self.toggle_dock, **ic).pack(side="right", padx=1)
        self.btn_pin = HoverButton(header, text="Pin", command=self.toggle_pin, **ic)
        self.btn_pin.pack(side="right", padx=1)
        self._update_pin_style()

        # Segmented Navigation Tabs
        tab_bar = tk.Frame(self.main_frame, bg=HEADER_BG, padx=12, pady=6)
        tab_bar.pack(fill="x")
        tab_wrap = tk.Frame(tab_bar, bg=CARD_ALT, highlightbackground=BORDER, highlightthickness=1, padx=3, pady=3)
        tab_wrap.pack(fill="x")

        self.btn_tab_dash = HoverButton(
            tab_wrap, text="Dashboard", normal_bg=CARD, hover_bg=BORDER, fg=TEXT, activeforeground=TEXT,
            font=("Segoe UI", 8, "bold"), pady=4, command=lambda: self.switch_tab("dashboard")
        )
        self.btn_tab_dash.pack(side="left", fill="x", expand=True, padx=(0, 2))

        self.btn_tab_bills = HoverButton(
            tab_wrap, text="Bills & Setup", normal_bg=CARD_ALT, hover_bg=BORDER, fg=MUTED, activeforeground=TEXT,
            font=("Segoe UI", 8, "bold"), pady=4, command=lambda: self.switch_tab("bills")
        )
        self.btn_tab_bills.pack(side="left", fill="x", expand=True, padx=(2, 0))

        # Body host
        self.body_host = tk.Frame(self.main_frame, bg=BG)
        self.body_host.pack(fill="both", expand=True, padx=12, pady=(8, 6))

        self.tab_dash = tk.Frame(self.body_host, bg=BG)
        self.tab_bills = tk.Frame(self.body_host, bg=BG)
        self._build_dashboard_tab(self.tab_dash)
        self._build_bills_tab(self.tab_bills)
        self.tab_dash.pack(fill="both", expand=True)

        # Clean Footer Status Bar
        self.lbl_footer = tk.Label(
            self.main_frame, text=f"Press {self.monitor.state.toggle_hotkey} anytime to hide or reopen.",
            bg=HEADER_BG, fg=MUTED, font=("Segoe UI", 7), anchor="w", padx=12, pady=6
        )
        self.lbl_footer.pack(fill="x", side="bottom")

    def _build_dashboard_tab(self, parent: tk.Frame) -> None:
        # 1. Hero Battery & Health Card
        c1 = self._card(parent, pad_y=12)
        row1 = tk.Frame(c1, bg=CARD)
        row1.pack(fill="x")

        self.gauge_canvas = tk.Canvas(row1, width=92, height=92, bg=CARD, highlightthickness=0)
        self.gauge_canvas.pack(side="left", padx=(0, 12))
        self.gauge_canvas.create_oval(7, 7, 85, 85, outline=BORDER, width=7)
        self.gauge_arc = self.gauge_canvas.create_arc(7, 7, 85, 85, start=90, extent=0, style="arc", outline=GREEN, width=7)
        self.gauge_pct_txt = self.gauge_canvas.create_text(46, 41, text="--%", fill=TEXT, font=("Segoe UI", 17, "bold"))
        self.gauge_sub_txt = self.gauge_canvas.create_text(46, 61, text="WAIT", fill=MUTED, font=("Segoe UI", 7, "bold"))

        info = tk.Frame(row1, bg=CARD)
        info.pack(side="left", fill="both", expand=True)

        self.lbl_status = tk.Label(info, text="LOADING", bg=BORDER, fg=TEXT, font=("Segoe UI", 7, "bold"), padx=8, pady=2)
        self.lbl_status.pack(anchor="w")

        self.lbl_health = tk.Label(info, text="Health: --%", bg=CARD, fg=TEXT, font=("Segoe UI", 11, "bold"), anchor="w")
        self.lbl_health.pack(fill="x", pady=(6, 1))
        self.lbl_cap = tk.Label(info, text="-- / -- Wh", bg=CARD, fg=MUTED, font=("Segoe UI", 8), anchor="w")
        self.lbl_cap.pack(fill="x")
        self.lbl_power = tk.Label(info, text="--W  •  --V  •  --", bg=CARD, fg=SUBTEXT, font=("Segoe UI", 8), anchor="w")
        self.lbl_power.pack(fill="x", pady=(5, 0))

        # 2. Workload Mode Card (Auto / Normal / Render & Game)
        c2 = self._card(parent, pad_y=10)
        w_hdr = tk.Frame(c2, bg=CARD)
        w_hdr.pack(fill="x", pady=(0, 6))
        tk.Label(w_hdr, text="WORKLOAD MODE", bg=CARD, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(side="left")
        self.lbl_workload_badge = tk.Label(
            w_hdr, text="Normal", bg=CARD_ALT, fg=GREEN, font=("Segoe UI", 7, "bold"), padx=6, pady=1
        )
        self.lbl_workload_badge.pack(side="right")

        seg = tk.Frame(c2, bg=INPUT_BG, highlightbackground=BORDER, highlightthickness=1, padx=2, pady=2)
        seg.pack(fill="x")
        self.mode_buttons: dict[str, HoverButton] = {}
        for key, label in [("auto", "Auto Detect"), ("normal", "Normal"), ("heavy", "Render / Game")]:
            b = HoverButton(
                seg, text=label, normal_bg=INPUT_BG, hover_bg=BORDER, fg=MUTED, activeforeground=TEXT,
                font=("Segoe UI", 8, "bold"), pady=4, command=lambda m=key: self.set_workload_mode(m)
            )
            b.pack(side="left", fill="x", expand=True, padx=1)
            self.mode_buttons[key] = b
        self._refresh_mode_buttons()

        self.lbl_workload_hint = tk.Label(
            c2, text="Auto-pauses unplug alerts during rendering or gaming.", bg=CARD, fg=MUTED, font=("Segoe UI", 7), anchor="w"
        )
        self.lbl_workload_hint.pack(fill="x", pady=(5, 0))

        # 3. Clean Energy & Lightbill Summary (2 Spacious Cards)
        bill_row = tk.Frame(parent, bg=BG)
        bill_row.pack(fill="x", pady=(0, 9))
        bill_row.columnconfigure(0, weight=1)
        bill_row.columnconfigure(1, weight=1)

        t_card = tk.Frame(bill_row, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=11, pady=9)
        t_card.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        tk.Label(t_card, text="TODAY'S BILL", bg=CARD, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(anchor="w")
        self.lbl_today_cost = tk.Label(t_card, text="₹0.00", bg=CARD, fg=ACCENT, font=("Segoe UI", 14, "bold"))
        self.lbl_today_cost.pack(anchor="w", pady=(2, 0))
        self.lbl_today_wh = tk.Label(t_card, text="0.0 Wh  •  Sess: 0.0 Wh", bg=CARD, fg=SUBTEXT, font=("Segoe UI", 7))
        self.lbl_today_wh.pack(anchor="w")

        y_card = tk.Frame(bill_row, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=11, pady=9)
        y_card.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        yh = tk.Frame(y_card, bg=CARD)
        yh.pack(fill="x")
        tk.Label(yh, text="1-YEAR BILL", bg=CARD, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(side="left")
        HoverButton(
            yh, text="Manage ›", normal_bg=CARD, hover_bg=BORDER, fg=ACCENT, activeforeground=ACCENT,
            font=("Segoe UI", 7, "bold"), command=lambda: self.switch_tab("bills")
        ).pack(side="right")
        self.lbl_yr_cost = tk.Label(y_card, text="₹0.00", bg=CARD, fg=TEXT, font=("Segoe UI", 14, "bold"))
        self.lbl_yr_cost.pack(anchor="w", pady=(2, 0))
        self.lbl_yr_kwh = tk.Label(y_card, text="0.000 kWh total", bg=CARD, fg=SUBTEXT, font=("Segoe UI", 7))
        self.lbl_yr_kwh.pack(anchor="w")

        # 4. Smart Health Protection Alert Card
        self.alert_card = tk.Frame(parent, bg=ALERT_THEMES["ok"][0], highlightbackground=ALERT_THEMES["ok"][1], highlightthickness=1, padx=12, pady=10)
        self.alert_card.pack(fill="both", expand=True)

        ah = tk.Frame(self.alert_card, bg=ALERT_THEMES["ok"][0])
        ah.pack(fill="x")
        self.lbl_alert_title = tk.Label(
            ah, text="OPTIMAL BATTERY STATE", bg=ALERT_THEMES["ok"][0], fg=GREEN, font=("Segoe UI", 8, "bold"), anchor="w"
        )
        self.lbl_alert_title.pack(side="left")
        self.btn_snooze = HoverButton(
            ah, text="Snooze 30m", normal_bg=INPUT_BD, hover_bg="#475569", fg=TEXT, activeforeground=TEXT,
            font=("Segoe UI", 7), padx=7, pady=1, command=self.snooze_alerts
        )
        self.btn_snooze.pack(side="right")

        self.lbl_alert_msg = tk.Label(
            self.alert_card,
            text="Healthy range (20%–80%). No action needed.",
            bg=ALERT_THEMES["ok"][0], fg=TEXT, font=("Segoe UI", 8), wraplength=274, justify="left", anchor="w"
        )
        self.lbl_alert_msg.pack(fill="x", pady=(5, 0))
        self._alert_hdr_frame = ah

    def _build_bills_tab(self, parent: tk.Frame) -> None:
        # 1. Tariff & Alert Limits Card
        c1 = self._card(parent, pad_y=9)
        tk.Label(c1, text="TARIFF & ALERT LIMITS", bg=CARD, fg=ACCENT, font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x", pady=(0, 6))

        r1 = tk.Frame(c1, bg=CARD)
        r1.pack(fill="x", pady=(0, 6))
        tk.Label(r1, text="Rate:", bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(side="left")
        self.var_curr = tk.StringVar(value=self.monitor.state.currency)
        self.var_rate = tk.StringVar(value=f"{self.monitor.state.rate_per_kwh:.2f}")
        self._entry(r1, self.var_curr, 3, "center").pack(side="left", padx=(6, 3))
        self._entry(r1, self.var_rate, 6, "right").pack(side="left", padx=2)
        tk.Label(r1, text="/kWh", bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(side="left", padx=(2, 0))

        self.btn_popup = HoverButton(
            r1, text="Popups", normal_bg=INPUT_BG, hover_bg=BORDER, fg=ACCENT, activeforeground=TEXT,
            font=("Segoe UI", 7, "bold"), padx=6, pady=2, command=self.toggle_popup
        )
        self.btn_popup.pack(side="right")
        self.btn_sound = HoverButton(
            r1, text="Sound", normal_bg=INPUT_BG, hover_bg=BORDER, fg=ACCENT, activeforeground=TEXT,
            font=("Segoe UI", 7, "bold"), padx=6, pady=2, command=self.toggle_sound
        )
        self.btn_sound.pack(side="right", padx=(0, 4))
        self._update_alert_toggles()

        r2 = tk.Frame(c1, bg=CARD)
        r2.pack(fill="x")
        self.var_low = tk.StringVar(value=str(self.monitor.state.low_alert_pct))
        self.var_adv = tk.StringVar(value=str(self.monitor.state.unplug_advisory_pct))
        self.var_high = tk.StringVar(value=str(self.monitor.state.high_alert_pct))

        tk.Label(r2, text="Min%", bg=CARD, fg=MUTED, font=("Segoe UI", 7)).pack(side="left")
        self._entry(r2, self.var_low, 3, "center").pack(side="left", padx=(3, 6))
        tk.Label(r2, text="Safe%", bg=CARD, fg=MUTED, font=("Segoe UI", 7)).pack(side="left")
        self._entry(r2, self.var_adv, 3, "center").pack(side="left", padx=(3, 6))
        tk.Label(r2, text="Max%", bg=CARD, fg=MUTED, font=("Segoe UI", 7)).pack(side="left")
        self._entry(r2, self.var_high, 3, "center").pack(side="left", padx=(3, 6))
        HoverButton(
            r2, text="Save", normal_bg=ACCENT, hover_bg=ACCENT_DARK, fg=BG, activeforeground=BG,
            font=("Segoe UI", 8, "bold"), padx=10, pady=2, command=self.apply_settings
        ).pack(side="right")

        # 2. 1-Year Monthly Bills Card
        c2 = self._card(parent, pad_y=9, expand=True)
        h2 = tk.Frame(c2, bg=CARD)
        h2.pack(fill="x", pady=(0, 6))
        tk.Label(h2, text="MONTHLY BILLS (1 YEAR)", bg=CARD, fg=ACCENT, font=("Segoe UI", 8, "bold")).pack(side="left")
        HoverButton(
            h2, text="↺ Restore", normal_bg=INPUT_BD, hover_bg="#475569", fg=TEXT, activeforeground=TEXT,
            font=("Segoe UI", 7, "bold"), padx=6, pady=1, command=self.restore_all
        ).pack(side="right")
        HoverButton(
            h2, text="Reset Today", normal_bg=INPUT_BG, hover_bg=BORDER, fg=MUTED, activeforeground=TEXT,
            font=("Segoe UI", 7), padx=6, pady=1, command=self.reset_today
        ).pack(side="right", padx=(0, 4))

        list_wrap = tk.Frame(c2, bg=CARD_ALT, highlightbackground=BORDER, highlightthickness=1)
        list_wrap.pack(fill="both", expand=True)

        canvas = tk.Canvas(list_wrap, bg=CARD_ALT, highlightthickness=0, height=160)
        sb = tk.Scrollbar(list_wrap, orient="vertical", command=canvas.yview)
        self.months_frame = tk.Frame(canvas, bg=CARD_ALT)
        self.months_frame.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.months_frame, anchor="nw", width=258)
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True, padx=3, pady=3)
        sb.pack(side="right", fill="y")

        # 3. Quick System Controls
        c3 = self._card(parent, pad_y=8, margin_bottom=0)
        row3 = tk.Frame(c3, bg=CARD)
        row3.pack(fill="x")

        self.btn_startup = HoverButton(
            row3, text="+ Add Startup", normal_bg="#1E3A8A", hover_bg="#2563EB", fg=TEXT,
            activeforeground=TEXT, font=("Segoe UI", 8, "bold"), padx=8, pady=4, command=self.toggle_startup
        )
        self.btn_startup.pack(side="left", fill="x", expand=True, padx=(0, 5))

        self.btn_hotkey = HoverButton(
            row3, text=f"Key: {self.monitor.state.toggle_hotkey}", normal_bg=INPUT_BG, hover_bg=BORDER,
            fg=ACCENT, activeforeground=ACCENT, font=("Segoe UI", 8, "bold"), padx=8, pady=4, command=self.cycle_hotkey
        )
        self.btn_hotkey.pack(side="left", padx=(0, 5))

        HoverButton(
            row3, text="Quit", normal_bg="#7F1D1D", hover_bg=RED, fg=TEXT,
            activeforeground=TEXT, font=("Segoe UI", 8, "bold"), padx=9, pady=4, command=self.quit_app
        ).pack(side="right")

        self._refresh_startup_button()
        self._render_monthly_list()

    def _card(self, parent: tk.Widget, pad_y: int = 10, expand: bool = False, margin_bottom: int = 9) -> tk.Frame:
        f = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=11, pady=pad_y)
        f.pack(fill="both" if expand else "x", expand=expand, pady=(0, margin_bottom))
        return f

    def _entry(self, parent: tk.Widget, var: tk.StringVar, width: int, justify: str) -> tk.Entry:
        return tk.Entry(
            parent, textvariable=var, width=width, bg=INPUT_BG, fg=TEXT, insertbackground=TEXT,
            highlightbackground=INPUT_BD, highlightthickness=1, bd=0, font=("Segoe UI", 8), justify=justify
        )

    def _set_status_msg(self, text: str, color: str = MUTED) -> None:
        self.lbl_footer.config(text=text, fg=color)

    def switch_tab(self, tab: str) -> None:
        self.active_tab = tab
        if tab == "dashboard":
            self.tab_bills.pack_forget()
            self.tab_dash.pack(fill="both", expand=True)
            self.btn_tab_dash.set_colors(CARD, BORDER, TEXT)
            self.btn_tab_bills.set_colors(CARD_ALT, BORDER, MUTED)
        else:
            self.tab_dash.pack_forget()
            self.tab_bills.pack(fill="both", expand=True)
            self.btn_tab_bills.set_colors(CARD, BORDER, TEXT)
            self.btn_tab_dash.set_colors(CARD_ALT, BORDER, MUTED)
            self._render_monthly_list()

    def _refresh_mode_buttons(self) -> None:
        active = self.monitor.state.workload_mode
        for key, btn in self.mode_buttons.items():
            if key == active:
                col = INDIGO if key == "heavy" else ACCENT
                btn.set_colors(col, col, BG)
            else:
                btn.set_colors(INPUT_BG, BORDER, MUTED)

    def set_workload_mode(self, mode: str) -> None:
        self.monitor.state.workload_mode = mode
        self.monitor.save_state()
        self._refresh_mode_buttons()
        self._last_alert_key = ""
        names = {"auto": "Auto Detect", "normal": "Normal Saver", "heavy": "Render / Gaming"}
        self._set_status_msg(f"Workload mode set to {names.get(mode, mode)}.", ACCENT)
        self._render_snapshot(self.snapshot)

    def _render_monthly_list(self) -> None:
        for child in self.months_frame.winfo_children():
            child.destroy()
        records = self.monitor.get_monthly_records()
        curr = self.monitor.state.currency
        if not records:
            tk.Label(self.months_frame, text="No monthly bills recorded yet.", bg=CARD_ALT, fg=MUTED, font=("Segoe UI", 8), pady=22).pack(fill="x")
            return
        for ym, rec in records:
            row = tk.Frame(self.months_frame, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=8, pady=5)
            row.pack(fill="x", pady=2)
            wh = float(rec.get("battery_wh", 0.0))
            kwh = float(rec.get("wall_kwh", 0.0))
            cost = float(rec.get("cost", 0.0))
            rcurr = rec.get("currency", curr)

            left = tk.Frame(row, bg=CARD)
            left.pack(side="left", fill="x", expand=True)
            tk.Label(left, text=f"{ym}  •  {rcurr}{cost:.2f}", bg=CARD, fg=TEXT, font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x")
            tk.Label(left, text=f"{wh:.1f} Wh charged  ({kwh:.3f} kWh)", bg=CARD, fg=MUTED, font=("Segoe UI", 7), anchor="w").pack(fill="x")

            HoverButton(
                row, text="Delete", normal_bg="#7F1D1D", hover_bg=RED, fg=TEXT, activeforeground=TEXT,
                font=("Segoe UI", 7, "bold"), padx=7, pady=2, command=lambda m=ym: self._delete_month(m)
            ).pack(side="right")

    def _delete_month(self, ym: str) -> None:
        if self.monitor.delete_month(ym):
            self._render_monthly_list()
            self._render_snapshot(self.snapshot)
            self._set_status_msg(f"Deleted {ym}. Click '↺ Restore' to undo.", AMBER)

    def _update_pin_style(self) -> None:
        pinned = self.monitor.state.always_on_top
        self.btn_pin.config(text="Pinned" if pinned else "Pin", fg=ACCENT if pinned else MUTED)

    def _update_alert_toggles(self) -> None:
        st = self.monitor.state
        self.btn_sound.set_colors(INPUT_BG, BORDER, ACCENT if st.sound_alerts else MUTED)
        self.btn_popup.set_colors(INPUT_BG, BORDER, ACCENT if st.popup_alerts else MUTED)

    def _refresh_startup_button(self) -> None:
        if is_startup_enabled():
            self.btn_startup.config(text="✓ Remove Startup")
            self.btn_startup.set_colors("#064E3B", "#065F46", TEXT)
        else:
            self.btn_startup.config(text="+ Add Startup")
            self.btn_startup.set_colors("#1E3A8A", "#2563EB", TEXT)

    # --- Actions ---
    def cycle_hotkey(self) -> None:
        order = ["F9", "F8", "Ctrl+Alt+B"]
        curr = self.monitor.state.toggle_hotkey
        nxt = order[(order.index(curr) + 1) % len(order)] if curr in order else "F9"
        self.monitor.state.toggle_hotkey = nxt
        self.monitor.save_state()
        self.btn_hotkey.config(text=f"Key: {nxt}")
        self.hk_pill.config(text=nxt)
        self._restart_hotkey_listener()
        self._set_status_msg(f"Reopen hotkey changed to {nxt}.", ACCENT)

    def hide_sidebar(self) -> None:
        self.hidden = True
        self.root.withdraw()
        if not self._hide_hint_shown:
            self._hide_hint_shown = True
            hk = self.monitor.state.toggle_hotkey
            self._show_toast(
                f"Sidebar Hidden — Press {hk} to Reopen",
                f"Bill tracking & render/gaming battery alerts stay active. Press {hk} anytime to reopen.",
                ACCENT,
                duration_ms=5000,
                allow_snooze=False,
            )

    def show_sidebar(self) -> None:
        self.hidden = False
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", self.monitor.state.always_on_top)
        self._position_window()

    def toggle_visibility(self) -> None:
        if self.hidden:
            self.show_sidebar()
        else:
            self.hide_sidebar()

    def toggle_startup(self) -> None:
        ok, msg = remove_from_startup() if is_startup_enabled() else add_to_startup()
        self._refresh_startup_button()
        self._set_status_msg(msg, GREEN if ok else RED)

    def toggle_pin(self) -> None:
        self.monitor.state.always_on_top = not self.monitor.state.always_on_top
        self.root.attributes("-topmost", self.monitor.state.always_on_top)
        self._update_pin_style()
        self.monitor.save_state()

    def toggle_dock(self) -> None:
        self.monitor.state.dock_side = "left" if self.monitor.state.dock_side == "right" else "right"
        self.monitor.save_state()
        self._position_window()

    def toggle_collapse(self) -> None:
        self.collapsed = not self.collapsed
        if self.collapsed:
            self.main_frame.pack_forget()
            self.collapsed_frame.pack(fill="both", expand=True)
        else:
            self.collapsed_frame.pack_forget()
            self.main_frame.pack(fill="both", expand=True)
        self._position_window()

    def toggle_sound(self) -> None:
        self.monitor.state.sound_alerts = not self.monitor.state.sound_alerts
        self._update_alert_toggles()
        self.monitor.save_state()

    def toggle_popup(self) -> None:
        self.monitor.state.popup_alerts = not self.monitor.state.popup_alerts
        self._update_alert_toggles()
        self.monitor.save_state()

    def snooze_alerts(self) -> None:
        self.snooze_until = time.time() + 1800
        self._set_status_msg("Alerts snoozed for 30 minutes.", AMBER)

    def reset_today(self) -> None:
        self.monitor.reset_today()
        self._render_snapshot(self.snapshot)
        self._set_status_msg("Today cleared. Click '↺ Restore' to undo.", AMBER)

    def restore_all(self) -> None:
        msg = self.monitor.restore_usage_and_defaults()
        st = self.monitor.state
        self.var_curr.set(st.currency)
        self.var_rate.set(f"{st.rate_per_kwh:.2f}")
        self.var_low.set(str(st.low_alert_pct))
        self.var_adv.set(str(st.unplug_advisory_pct))
        self.var_high.set(str(st.high_alert_pct))
        self.btn_hotkey.config(text=f"Key: {st.toggle_hotkey}")
        self.hk_pill.config(text=st.toggle_hotkey)
        self.root.attributes("-topmost", st.always_on_top)
        self._update_pin_style()
        self._update_alert_toggles()
        self._refresh_mode_buttons()
        self._position_window()
        self._render_monthly_list()
        self.snooze_until = 0.0
        self._last_alert_key = ""
        self._set_status_msg(msg, GREEN)
        self._render_snapshot(self.snapshot)

    def apply_settings(self) -> None:
        curr = self.var_curr.get().strip() or "₹"
        try:
            rate = max(0.0, float(self.var_rate.get().strip()))
        except ValueError:
            rate = self.monitor.state.rate_per_kwh
        try:
            low = max(5, min(45, int(self.var_low.get().strip())))
        except ValueError:
            low = self.monitor.state.low_alert_pct
        try:
            adv = max(low + 5, min(90, int(self.var_adv.get().strip())))
        except ValueError:
            adv = self.monitor.state.unplug_advisory_pct
        try:
            high = max(adv, min(100, int(self.var_high.get().strip())))
        except ValueError:
            high = self.monitor.state.high_alert_pct

        st = self.monitor.state
        st.currency = curr
        st.rate_per_kwh = rate
        st.low_alert_pct = low
        st.unplug_advisory_pct = adv
        st.high_alert_pct = high
        self.monitor.save_state()

        self.var_curr.set(curr)
        self.var_rate.set(f"{rate:.2f}")
        self.var_low.set(str(low))
        self.var_adv.set(str(adv))
        self.var_high.set(str(high))
        self._last_alert_key = ""
        self._set_status_msg(f"Saved: {curr}{rate:.2f}/kWh | {low}%–{high}%", GREEN)
        self._render_snapshot(self.snapshot)

    def quit_app(self) -> None:
        self._running = False
        if self._hotkey_thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._hotkey_thread_id, WM_QUIT, 0, 0)
        self.monitor.save_state()
        self.root.destroy()

    # --- Loops & Rendering ---
    def _poll_loop(self) -> None:
        while self._running:
            try:
                self.snapshot = self.monitor.poll()
            except Exception:
                pass
            time.sleep(2.0)

    def _refresh_ui_loop(self) -> None:
        if not self._running:
            return
        self._render_snapshot(self.snapshot)
        self.root.after(1000, self._refresh_ui_loop)

    def _show_toast(
        self, title: str, msg: str, accent: str, duration_ms: int = 12000, allow_snooze: bool = True
    ) -> None:
        if self._active_toast and self._active_toast.winfo_exists():
            self._active_toast.destroy()
        self._active_toast = AlertToast(
            self.root, title, msg, accent, on_snooze=self.snooze_alerts if allow_snooze else None, duration_ms=duration_ms
        )

    def _set_alert_card(self, theme_key: str, title: str, msg: str) -> None:
        bg, bd, col = ALERT_THEMES[theme_key]
        self.alert_card.config(bg=bg, highlightbackground=bd)
        self._alert_hdr_frame.config(bg=bg)
        self.lbl_alert_title.config(text=title, bg=bg, fg=col)
        self.lbl_alert_msg.config(text=msg, bg=bg)

    def _render_snapshot(self, s: BatterySnapshot) -> None:
        if s.timestamp == 0:
            return

        arrow = "›" if self.monitor.state.dock_side == "left" else "‹"
        self.btn_expand.config(text=f"{arrow}\n\n{s.percent}%\n{'⚡' if s.charging else '🔋'}")

        st = self.monitor.state
        if s.charging:
            badge_txt, badge_bg, ring_col, sub_txt = "CHARGING", "#065F46", ACCENT, "⚡ AC"
        elif s.ac_online:
            badge_txt, badge_bg, ring_col, sub_txt = "PLUGGED IN", "#1E40AF", GREEN, "AC ON"
        else:
            badge_txt, badge_bg = "ON BATTERY", "#334155"
            ring_col = RED if s.percent <= st.low_alert_pct else (AMBER if s.percent <= 35 else GREEN)
            sub_txt = "BATT"

        self.status_dot.itemconfig(self.dot_id, fill=ring_col)
        self.lbl_status.config(text=badge_txt, bg=badge_bg)
        self.gauge_canvas.itemconfig(self.gauge_arc, extent=-359.9 * (max(0, min(100, s.percent)) / 100.0), outline=ring_col)
        self.gauge_canvas.itemconfig(self.gauge_pct_txt, text=f"{s.percent}%")
        self.gauge_canvas.itemconfig(self.gauge_sub_txt, text=sub_txt, fill=ring_col)

        hp = s.health_percent
        full_wh = s.full_charge_capacity_mwh / 1000.0
        des_wh = s.design_capacity_mwh / 1000.0
        h_col, h_lbl = (GREEN, "Good") if hp >= 80 else ((AMBER, "Fair") if hp >= 65 else (RED, "Degraded"))
        self.lbl_health.config(text=f"Health: {hp:.1f}% ({h_lbl})", fg=h_col if hp > 0 else MUTED)
        self.lbl_cap.config(text=f"{full_wh:.1f} / {des_wh:.1f} Wh capacity")

        p_str = f"+{s.charge_rate_mw / 1000.0:.1f}W" if (s.charging and s.charge_rate_mw > 0) else (
            f"-{s.discharge_rate_mw / 1000.0:.1f}W" if s.discharge_rate_mw > 0 else "0.0W"
        )
        v_str = f"{s.voltage_mv / 1000.0:.2f}V" if s.voltage_mv > 0 else "--V"
        est_str = f"{s.life_time_sec // 3600}h {(s.life_time_sec % 3600) // 60:02d}m" if (s.life_time_sec is not None and not s.ac_online) else ("AC" if s.ac_online else "--")
        self.lbl_power.config(text=f"{p_str}  •  {v_str}  •  CPU {s.cpu_percent:.0f}%  •  GPU {s.gpu_percent:.0f}%")

        # Workload status indicator
        if s.heavy_active:
            self.lbl_workload_badge.config(text=s.heavy_reason or "Heavy Task", fg=INDIGO, bg="#1E1B4B")
            self.lbl_workload_hint.config(text="Heavy load active: AC power kept on; unplug alerts paused.")
        else:
            self.lbl_workload_badge.config(text="Normal", fg=GREEN, bg=CARD_ALT)
            self.lbl_workload_hint.config(text="Auto-pauses unplug alerts during rendering or gaming.")

        # Bills summary
        c = st.currency
        rate = st.rate_per_kwh
        self.lbl_today_cost.config(text=f"{c}{st.today_wall_kwh * rate:.2f}")
        self.lbl_today_wh.config(text=f"{st.today_battery_wh:.1f} Wh  •  Sess: {self.monitor.session_battery_wh:.1f} Wh")

        yr_records = self.monitor.get_monthly_records()
        yr_kwh = sum(float(r.get("wall_kwh", 0.0)) for _, r in yr_records)
        yr_cost = sum(float(r.get("cost", 0.0)) for _, r in yr_records)
        self.lbl_yr_cost.config(text=f"{c}{yr_cost:.2f}")
        self.lbl_yr_kwh.config(text=f"{yr_kwh:.3f} kWh ({len(yr_records)} mo)")

        if self.active_tab == "bills":
            self._render_monthly_list()

        # --- Smart Workload-Aware Alerts (Session-Latched: No Repeated Spam) ---
        now = time.time()
        if s.ac_online:
            self._batt_low_notified = False
            self._batt_heavy_notified_at = 0.0
        else:
            self._ac_session_notified = False

        should_notify = False
        toast_title = ""
        toast_accent = AMBER
        msg = ""

        if s.heavy_active:
            if not s.ac_online:
                title = "HIGH USAGE — PLUG IN CHARGER!"
                msg = (
                    f"{s.heavy_reason} (CPU {s.cpu_percent:.0f}% / GPU {s.gpu_percent:.0f}%). "
                    "Plug in charger now to prevent battery drain & heat wear."
                )
                self._set_alert_card("crit", title, msg)
                if (now - self._batt_heavy_notified_at) >= 1800.0:
                    should_notify = True
                    self._batt_heavy_notified_at = now
                    toast_title, toast_accent = "⚡ High CPU/GPU — Plug In Charger!", RED
            else:
                title = "RENDER / GAMING POWER MODE"
                msg = f"{s.heavy_reason} on AC power. Unplug alerts are paused so your render/game runs uninterrupted."
                self._set_alert_card("info", title, msg)
        else:
            if s.ac_online and s.percent >= st.high_alert_pct:
                title = "UNPLUG CHARGER — NO PLUG-IN NEEDED"
                msg = f"At {s.percent}% (≥{st.high_alert_pct}%). Normal workload doesn't require AC — unplug to prevent battery wear."
                self._set_alert_card("warn", title, msg)
                if not self._ac_session_notified:
                    should_notify = True
                    self._ac_session_notified = True
                    toast_title, toast_accent = "⚡ Unplug Charger (Health Protection)", AMBER
            elif s.ac_online and s.percent >= st.unplug_advisory_pct:
                # Quiet sidebar-only advisory (no popup/sound)
                title = "PLUG-IN NOT REQUIRED"
                msg = f"Battery is at {s.percent}% (≥{st.unplug_advisory_pct}%). You can unplug for everyday tasks to lower heat wear."
                self._set_alert_card("info", title, msg)
            elif (not s.ac_online) and s.percent <= st.low_alert_pct:
                title = "PLUG IN CHARGER — LOW BATTERY"
                msg = f"At {s.percent}% (≤{st.low_alert_pct}%). Plug in now to prevent deep-discharge cell damage."
                self._set_alert_card("crit", title, msg)
                if not self._batt_low_notified:
                    should_notify = True
                    self._batt_low_notified = True
                    toast_title, toast_accent = "🪫 Low Battery — Plug In Soon", RED
            elif hp > 0 and hp < 80:
                self._set_alert_card(
                    "ok",
                    f"WEAR NOTICE • {hp:.1f}% HEALTH",
                    f"Keep everyday charge between {st.low_alert_pct}%–{st.high_alert_pct}%. Switch to Render/Game mode when rendering."
                )
            else:
                self._set_alert_card("ok", "OPTIMAL BATTERY STATE", f"Healthy range ({st.low_alert_pct}%–{st.high_alert_pct}%). All good.")

        if should_notify and now >= self.snooze_until:
            if not self.hidden and self.collapsed:
                self.toggle_collapse()
            if st.popup_alerts:
                self._show_toast(toast_title, msg, toast_accent)
            if st.sound_alerts:
                threading.Thread(target=lambda: winsound.MessageBeep(winsound.MB_ICONEXCLAMATION), daemon=True).start()

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    BatterySidebarApp().run()
