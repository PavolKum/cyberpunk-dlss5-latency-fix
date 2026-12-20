"""Live zero-pause DLSS 5 preset & blinded X/Y A/B switcher for Cyberpunk 2077.

Features:
- One-press idempotent named hotkeys (F6 = NR Off, F7 = DLSS 5 Active)
- Blinded coded pair (F8 = X, F10 = Y, F11 = Reveal, Shift+F11 = Reshuffle)
  that suspends F6/F7 while active and hides the answer key until explicit reveal
- Never touches Cyberpunk F5 (Quick Save), F9 (Quick Load), or F12 (Steam)
- Drives OptiScaler's internal [DlssNr] ToggleKey (VK_F20 = 0x83) via SendInput
- Confirms every transition directly from OptiScaler.log (never trusts keypress alone)
- Brief click-through, non-focus-stealing Win32 HUD toast (clears in 1.6s, no persistent overlay)
- Pre-populates 3 verified OptiScaler/NRProfiles/*.ini files for 2-click Insert-menu profile swaps
"""
from __future__ import annotations

import ctypes
import json
import queue
import random
import re
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import apply_optiscaler_ini_overrides, apply_user_settings_overrides
from .deploy import deploy_dlss5, is_deployed
from .paths import CP2077_BIN_DIR, REPO_ROOT

OPTISCALER_LOG = CP2077_BIN_DIR / "OptiScaler.log"
NR_PROFILES_DIR = CP2077_BIN_DIR / "OptiScaler" / "NRProfiles"
INTERNAL_TOGGLE_VK = 0x83  # VK_F20 — unused by physical keyboards, Cyberpunk, CET, and Windows

# User hotkeys (verified unbound in Cyberpunk inputUserMappings.xml, CET, Steam, OptiScaler)
VK_F6 = 0x75
VK_F7 = 0x76
VK_F8 = 0x77
VK_F10 = 0x79
VK_F11 = 0x7A
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

_TOGGLE_LOG_RE = re.compile(
    r"Neural Rendering toggle key pressed, setting DlssNrEnabled to (true|false)", re.I
)
_INIT_ENABLED_RE = re.compile(r"DlssNr\.Enabled:\s*(true|false)", re.I)


NR_PROFILE_TEMPLATES: dict[str, dict[str, Any]] = {
    "01 Showcase - Ultra 2Pass A100": {
        "Preset": 1,
        "Style": 2,
        "WorkingScale": "1.0",
        "Passes": 2,
        "Pass2Preset": 1,
        "Pass2Style": 2,
        "Intensity": "1.3",
        "LocalStructure": "1.3",
        "LocalTone": "1.15",
        "TransferStrength": "1.0",
        "ColourStrength": "1.0",
        "AutoMask": "true",
        "VitEvery": 1,
        "SpatialCompression": "false",
        "DetailReuse": "false",
        "EditCache": "false",
        "KernelSet": "auto",
    },
    "02 Showcase - Max 1Pass A100": {
        "Preset": 1,
        "Style": 2,
        "WorkingScale": "1.0",
        "Passes": 1,
        "Intensity": "1.2",
        "LocalStructure": "1.2",
        "LocalTone": "1.1",
        "TransferStrength": "1.0",
        "ColourStrength": "1.0",
        "AutoMask": "true",
        "VitEvery": 2,
        "SpatialCompression": "false",
        "DetailReuse": "false",
        "EditCache": "false",
        "KernelSet": "NVFP4 (RTX 50)",
    },
    "03 Combat Best - NVFP4 A75 Spatial": {
        "Preset": 1,
        "Style": 2,
        "WorkingScale": "0.75",
        "Passes": 1,
        "Intensity": "1.15",
        "LocalStructure": "1.15",
        "LocalTone": "1.1",
        "TransferStrength": "1.0",
        "ColourStrength": "1.0",
        "AutoMask": "true",
        "VitEvery": 2,
        "SpatialCompression": "true",
        "DetailReuse": "false",
        "EditCache": "false",
        "KernelSet": "NVFP4 (RTX 50)",
    },
    "04 Combat PT - NVFP4 A67 Spatial": {
        "Preset": 1,
        "Style": 2,
        "WorkingScale": "0.67",
        "Passes": 1,
        "Intensity": "1.15",
        "LocalStructure": "1.15",
        "LocalTone": "1.1",
        "TransferStrength": "1.0",
        "ColourStrength": "1.0",
        "AutoMask": "true",
        "VitEvery": 2,
        "SpatialCompression": "true",
        "DetailReuse": "false",
        "EditCache": "false",
        "KernelSet": "NVFP4 (RTX 50)",
    },
    "05 Combat Fast - Preset B75 Spatial": {
        "Preset": 2,
        "Style": 2,
        "WorkingScale": "0.75",
        "Passes": 1,
        "Intensity": "1.2",
        "LocalStructure": "1.2",
        "LocalTone": "1.1",
        "TransferStrength": "1.0",
        "ColourStrength": "1.0",
        "AutoMask": "true",
        "VitEvery": 2,
        "SpatialCompression": "true",
        "DetailReuse": "false",
        "EditCache": "false",
        "KernelSet": "auto",
    },
    "06 Combat Fastest - Preset B67 Spatial": {
        "Preset": 2,
        "Style": 2,
        "WorkingScale": "0.67",
        "Passes": 1,
        "Intensity": "1.2",
        "LocalStructure": "1.2",
        "LocalTone": "1.1",
        "TransferStrength": "1.0",
        "ColourStrength": "1.0",
        "AutoMask": "true",
        "VitEvery": 2,
        "SpatialCompression": "true",
        "DetailReuse": "false",
        "EditCache": "false",
        "KernelSet": "auto",
    },
}


def install_nr_profiles() -> list[Path]:
    """Write verified Version=1 NRProfiles INI files into Cyberpunk's OptiScaler/NRProfiles/."""
    if not is_deployed():
        deploy_dlss5(stack="janblade", proxy_name="dxgi.dll", include_wilsjo2_nvfp4=True)
    NR_PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, kv in NR_PROFILE_TEMPLATES.items():
        lines = [
            "; OptiScaler NR profile generated by CyberpunkDLSS5 harness",
            "[Profile]",
            "Version=1",
            "SavedFrom=Cyberpunk2077.exe",
            "",
            "[DlssNr]",
        ]
        for k, v in kv.items():
            lines.append(f"{k}={v}")
        path = NR_PROFILES_DIR / f"{name}.ini"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        written.append(path)
    return written


def prepare_live_session(
    nr_profile: str = "03 Combat Best - NVFP4 A75 Spatial",
    dlss_mode: str = "Balanced",
    start_nr_enabled: bool = True,
) -> dict[str, Any]:
    """Configure shared Cyberpunk + OptiScaler settings for live visual A/B play."""
    if not is_deployed():
        deploy_dlss5(stack="janblade", proxy_name="dxgi.dll", include_wilsjo2_nvfp4=True)
    profiles = install_nr_profiles()

    if nr_profile not in NR_PROFILE_TEMPLATES:
        raise ValueError(f"Unknown nr_profile={nr_profile!r}; choose from {list(NR_PROFILE_TEMPLATES)}")

    dlss_idx = {"Balanced": 3, "Performance": 4, "Quality": 2}.get(dlss_mode, 4)
    us_overrides = {
        "WindowMode": {"value": "BorderlessWindowed", "index": 1},
        "DLSS_BackendPreset": "Transformer2",
        "DLSS": {"value": dlss_mode, "index": dlss_idx},
        "DLSS_D": True,
        "RayTracing": False,
        "RayTracedPathTracing": True,
        "FrameGeneration": {"value": "DLSS", "index": 1},
        "DLSSFrameGen": True,
        "DLSS_MultiFrameGeneration": {"value": "Dynamic", "index": 0},
        "DLSS_DynamicMultiFrameGeneration_TargetFPS": {"value": "144", "index": 1},
        "ReflexMode": "Enabled + Boost",
    }

    nr_cfg = dict(NR_PROFILE_TEMPLATES[nr_profile])
    nr_cfg["Enabled"] = "true" if start_nr_enabled else "false"
    nr_cfg["ToggleKey"] = INTERNAL_TOGGLE_VK
    nr_cfg["FrameStats"] = "false"
    nr_cfg["KernelProfile"] = "false"

    ini_overrides = {
        "Log": {"LogLevel": 1, "LogToFile": "true"},
        "FrameGen": {"FGInput": "nofg", "FGOutput": "nofg"},
        "XeFG": {"LowLatencyOutput": "reflex"},
        "Framerate": {"LowLatencyInput": "game"},
        "Spoofing": {"StreamlineSpoofing": "false"},
        "DlssNr": nr_cfg,
    }

    applied_us = apply_user_settings_overrides(us_overrides)
    applied_ini = apply_optiscaler_ini_overrides(ini_overrides)
    return {
        "active_nr_profile": nr_profile,
        "dlss_mode": dlss_mode,
        "start_nr_enabled": start_nr_enabled,
        "internal_toggle_vk": hex(INTERNAL_TOGGLE_VK),
        "installed_nr_profiles": [p.name for p in profiles],
        "user_settings": applied_us,
        "optiscaler": applied_ini,
    }


# --- Win32 SendInput for internal VK_F20 ---
class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("_pad", ctypes.c_ubyte * 32)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


def send_vk_pulse(vk: int = INTERNAL_TOGGLE_VK, hold_s: float = 0.065) -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    inp_down = _INPUT(type=1)
    inp_down.u.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
    inp_up = _INPUT(type=1)
    inp_up.u.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0x0002, time=0, dwExtraInfo=0)
    user32.SendInput(1, ctypes.byref(inp_down), ctypes.sizeof(_INPUT))
    time.sleep(hold_s)
    user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(_INPUT))


# --- Click-through, non-focus-stealing Win32 HUD Toast ---
class HudToast:
    """Tiny topmost click-through toast overlay (never steals focus, auto-hides)."""

    def __init__(self) -> None:
        self._q: queue.Queue[tuple[str, str, float] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def show(self, title: str, accent: str = "#38bdf8", duration_s: float = 1.6) -> None:
        self._q.put((title, accent, duration_s))

    def close(self) -> None:
        self._q.put(None)
        self._thread.join(timeout=2.0)

    def _run(self) -> None:
        try:
            import tkinter as tk
        except Exception:
            return

        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.88)
        root.configure(bg="#111418")
        root.geometry("+28+28")

        frame = tk.Frame(root, bg="#111418", highlightbackground="#38bdf8", highlightthickness=2, padx=14, pady=8)
        frame.pack()
        lbl = tk.Label(frame, text="", fg="#f3f4f6", bg="#111418", font=("Segoe UI Semibold", 15))
        lbl.pack()
        root.withdraw()

        # Apply WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW so it never steals focus or clicks
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        GWL_EXSTYLE = -20
        ex = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        ctypes.windll.user32.SetWindowLongW(
            hwnd, GWL_EXSTYLE, ex | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        )

        hide_after_id: str | None = None

        def _hide() -> None:
            nonlocal hide_after_id
            hide_after_id = None
            root.withdraw()

        def _poll() -> None:
            nonlocal hide_after_id
            try:
                while True:
                    item = self._q.get_nowait()
                    if item is None:
                        root.destroy()
                        return
                    text, accent, dur = item
                    lbl.configure(text=text)
                    frame.configure(highlightbackground=accent)
                    root.deiconify()
                    # Re-assert SW_SHOWNOACTIVATE so focus stays in Cyberpunk
                    ctypes.windll.user32.ShowWindow(hwnd, 4)
                    ctypes.windll.user32.SetWindowPos(hwnd, -1, 28, 28, 0, 0, 0x0010 | 0x0001 | 0x0002)
                    if hide_after_id is not None:
                        root.after_cancel(hide_after_id)
                    hide_after_id = root.after(int(dur * 1000), _hide)
            except queue.Empty:
                pass
            root.after(40, _poll)

        root.after(40, _poll)
        try:
            root.mainloop()
        except Exception:
            pass


# --- Log-backed NR state verifier ---
@dataclass
class TransitionResult:
    ok: bool
    target_enabled: bool
    actual_enabled: bool | None
    toggled: bool
    latency_ms: float
    message: str


class OptiScalerLogState:
    """Tails OptiScaler.log to know the true, verified DlssNrEnabled state."""

    def __init__(self, log_path: Path = OPTISCALER_LOG) -> None:
        self.log_path = log_path
        self.offset = 0
        self.known_enabled: bool | None = None
        self._last_inode: tuple[int, int] | None = None
        self.sync()

    def sync(self) -> bool | None:
        if not self.log_path.exists():
            self.offset = 0
            self._last_inode = None
            return self.known_enabled
        st = self.log_path.stat()
        ident = (st.st_ino, int(st.st_ctime))
        if self._last_inode != ident or st.st_size < self.offset:
            # New game launch / log rotated
            self.offset = 0
            self.known_enabled = None
            self._last_inode = ident

        with self.log_path.open("r", encoding="utf-8", errors="replace") as fh:
            fh.seek(self.offset)
            chunk = fh.read()
            self.offset = fh.tell()

        for line in chunk.splitlines():
            m = _TOGGLE_LOG_RE.search(line)
            if m:
                self.known_enabled = m.group(1).lower() == "true"
                continue
            m2 = _INIT_ENABLED_RE.search(line)
            if m2 and self.known_enabled is None:
                self.known_enabled = m2.group(1).lower() == "true"
        return self.known_enabled

    def set_enabled(self, desired: bool, timeout_s: float = 1.5) -> TransitionResult:
        """Idempotently set DlssNrEnabled to `desired`, confirming via OptiScaler.log."""
        self.sync()
        if self.known_enabled is desired:
            return TransitionResult(
                ok=True,
                target_enabled=desired,
                actual_enabled=self.known_enabled,
                toggled=False,
                latency_ms=0.0,
                message="already in target state (no-op)",
            )

        t0 = time.monotonic()
        send_vk_pulse(INTERNAL_TOGGLE_VK)
        deadline = t0 + timeout_s
        while time.monotonic() < deadline:
            time.sleep(0.025)
            prev = self.known_enabled
            cur = self.sync()
            if cur is not None and (cur != prev or cur == desired):
                dt_ms = (time.monotonic() - t0) * 1000.0
                if cur == desired:
                    return TransitionResult(True, desired, cur, True, dt_ms, "verified from OptiScaler.log")
                # Log toggled to the opposite of desired (e.g. state was unknown before press); press once more!
                send_vk_pulse(INTERNAL_TOGGLE_VK)
                deadline2 = time.monotonic() + timeout_s
                while time.monotonic() < deadline2:
                    time.sleep(0.025)
                    cur2 = self.sync()
                    if cur2 == desired:
                        return TransitionResult(
                            True,
                            desired,
                            cur2,
                            True,
                            (time.monotonic() - t0) * 1000.0,
                            "resynced & verified from OptiScaler.log",
                        )
                return TransitionResult(
                    False, desired, self.known_enabled, True, (time.monotonic() - t0) * 1000.0, "resync timeout"
                )

        return TransitionResult(
            False,
            desired,
            self.known_enabled,
            True,
            (time.monotonic() - t0) * 1000.0,
            "timeout waiting for OptiScaler.log confirmation (is Cyberpunk running/active?)",
        )


class LiveABController:
    """Global Win32 hotkey daemon for named exploration + blinded X/Y comparison."""

    def __init__(self, active_profile_label: str = "DLSS 5 · Optimized (B75)", enable_toast: bool = True) -> None:
        self.active_profile_label = active_profile_label
        self.log_state = OptiScalerLogState()
        self.toast = HudToast() if enable_toast else None
        self.blind_mode = False
        self.mapping: dict[str, bool] = {}  # {'X': bool, 'Y': bool}
        self._reshuffle_pair(announce=False)

    def _reshuffle_pair(self, announce: bool = True) -> None:
        vals = [False, True]
        random.shuffle(vals)
        self.mapping = {"X": vals[0], "Y": vals[1]}
        if announce and self.toast:
            self.toast.show("Blind Pair Reshuffled (X / Y)", accent="#a78bfa", duration_s=1.5)

    def _label_for(self, enabled: bool) -> str:
        return self.active_profile_label if enabled else "DLSS 4.5 · NR Off"

    def _notify(self, text: str, accent: str = "#38bdf8", dur: float = 1.6) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)
        if self.toast:
            self.toast.show(text, accent=accent, duration_s=dur)

    def handle_named(self, desired: bool) -> TransitionResult | None:
        if self.blind_mode:
            self._notify("Blind Mode active (use F8=X, F10=Y, F11=Reveal)", accent="#f59e0b", dur=1.4)
            return None
        res = self.log_state.set_enabled(desired)
        if res.ok:
            lbl = self._label_for(desired)
            suffix = "" if not res.toggled else f" ({res.latency_ms:.0f} ms)"
            print(f"[{time.strftime('%H:%M:%S')}] NAMED -> {lbl} [verified={res.actual_enabled}]{suffix}", flush=True)
            if self.toast:
                self.toast.show(lbl, accent="#34d399" if desired else "#60a5fa", duration_s=1.5)
        else:
            self._notify(f"STATE UNKNOWN ({res.message})", accent="#ef4444", dur=2.2)
        return res

    def handle_coded(self, code: str) -> TransitionResult:
        if not self.blind_mode:
            self.blind_mode = True
            self._reshuffle_pair(announce=False)
            print(f"[{time.strftime('%H:%M:%S')}] Entered Blind A/B mode (F6/F7 suspended; answer key hidden).", flush=True)
        desired = self.mapping[code]
        res = self.log_state.set_enabled(desired)
        if res.ok:
            # Never log or show the answer key while in blind mode!
            print(f"[{time.strftime('%H:%M:%S')}] BLIND -> {code} (verified, {res.latency_ms:.0f} ms)", flush=True)
            if self.toast:
                self.toast.show(f"Slot {code}", accent="#a78bfa", duration_s=1.4)
        else:
            self._notify(f"Slot {code} UNKNOWN ({res.message})", accent="#ef4444", dur=2.2)
        return res

    def handle_reveal(self, reshuffle: bool = False) -> None:
        if reshuffle:
            self.blind_mode = True
            self._reshuffle_pair(announce=True)
            print(f"[{time.strftime('%H:%M:%S')}] Reshuffled new Blind A/B pair (answer key hidden).", flush=True)
            return
        x_lbl = self._label_for(self.mapping["X"])
        y_lbl = self._label_for(self.mapping["Y"])
        self.blind_mode = False
        msg = f"REVEAL: X = {x_lbl} | Y = {y_lbl}"
        self._notify(msg, accent="#f59e0b", dur=3.5)

    def run_forever(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hotkeys = [
            (1, MOD_NOREPEAT, VK_F6),
            (2, MOD_NOREPEAT, VK_F7),
            (3, MOD_NOREPEAT, VK_F8),
            (4, MOD_NOREPEAT, VK_F10),
            (5, MOD_NOREPEAT, VK_F11),
            (6, MOD_NOREPEAT | MOD_SHIFT, VK_F11),
            (7, MOD_NOREPEAT | MOD_SHIFT, VK_F6),
        ]
        registered: list[int] = []
        for hid, mods, vk in hotkeys:
            if not user32.RegisterHotKey(None, hid, mods, vk):
                print(f"WARNING: Could not register hotkey id={hid} vk={hex(vk)}", flush=True)
            else:
                registered.append(hid)

        print("============================================================", flush=True)
        print(" Cyberpunk 2077 Live DLSS 5 A/B Switcher (RUNNING)", flush=True)
        print("------------------------------------------------------------", flush=True)
        print(f"  Active DLSS 5 profile : {self.active_profile_label}", flush=True)
        print("  F6         -> DLSS 4.5 · NR Off  (named, idempotent)", flush=True)
        print("  F7         -> DLSS 5 · Active    (named, idempotent)", flush=True)
        print("  F8         -> Blind Slot X       (auto-enters Blind Mode)", flush=True)
        print("  F10        -> Blind Slot Y       (F9 Quick Load untouched!)", flush=True)
        print("  F11        -> Reveal X/Y & exit Blind Mode", flush=True)
        print("  Shift+F11  -> Reshuffle fresh Blind X/Y pair", flush=True)
        print("  Shift+F6   -> Exit switcher cleanly", flush=True)
        print("  Insert     -> OptiScaler menu (NRProfiles: A100 / NVFP4 / B75)", flush=True)
        print("============================================================", flush=True)

        msg = wintypes.MSG()
        WM_HOTKEY = 0x0312
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    hid = msg.wParam
                    if hid == 1:
                        self.handle_named(False)
                    elif hid == 2:
                        self.handle_named(True)
                    elif hid == 3:
                        self.handle_coded("X")
                    elif hid == 4:
                        self.handle_coded("Y")
                    elif hid == 5:
                        self.handle_reveal(reshuffle=False)
                    elif hid == 6:
                        self.handle_reveal(reshuffle=True)
                    elif hid == 7:
                        self._notify("Switcher exiting cleanly", accent="#9ca3af", dur=0.8)
                        break
        except KeyboardInterrupt:
            pass
        finally:
            for hid in registered:
                user32.UnregisterHotKey(None, hid)
            if self.toast:
                self.toast.close()
