"""Ultra-simple two-key DLSS 5 controller: F5 = OFF, F6 = ON (all other keys untouched)."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from .live_ab import (
    MOD_NOREPEAT,
    VK_F6,
    HudToast,
    OptiScalerLogState,
)

VK_F5 = 0x74


def main() -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ok5 = user32.RegisterHotKey(None, 1, MOD_NOREPEAT, VK_F5)
    ok6 = user32.RegisterHotKey(None, 2, MOD_NOREPEAT, VK_F6)
    if not (ok5 and ok6):
        print(f"ERROR: RegisterHotKey failed (F5={ok5}, F6={ok6})", flush=True)
        return

    log_state = OptiScalerLogState()
    toast = HudToast()
    print("========================================", flush=True)
    print("  DLSS 5 Simple Switcher                ", flush=True)
    print("    F5 -> DLSS 5 : OFF                  ", flush=True)
    print("    F6 -> DLSS 5 : ON                   ", flush=True)
    print("  (All other keys untouched)            ", flush=True)
    print("========================================", flush=True)

    msg = wintypes.MSG()
    WM_HOTKEY = 0x0312
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message != WM_HOTKEY:
                continue
            desired = msg.wParam == 2  # F5=False (OFF), F6=True (ON)
            res = log_state.set_enabled(desired)
            if res.ok:
                if desired:
                    print(f"[{time.strftime('%H:%M:%S')}] F6 -> DLSS 5 : ON  ({res.latency_ms:.0f} ms)", flush=True)
                    toast.show("DLSS 5 : ON", accent="#34d399", duration_s=1.2)
                else:
                    print(f"[{time.strftime('%H:%M:%S')}] F5 -> DLSS 5 : OFF ({res.latency_ms:.0f} ms)", flush=True)
                    toast.show("DLSS 5 : OFF", accent="#38bdf8", duration_s=1.2)
            else:
                print(f"[{time.strftime('%H:%M:%S')}] STATE UNKNOWN ({res.message})", flush=True)
                toast.show("Click game window & retry", accent="#f59e0b", duration_s=1.4)
    except KeyboardInterrupt:
        pass
    finally:
        user32.UnregisterHotKey(None, 1)
        user32.UnregisterHotKey(None, 2)
        toast.close()


if __name__ == "__main__":
    main()
