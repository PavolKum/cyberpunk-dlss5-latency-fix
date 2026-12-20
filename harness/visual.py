"""Deterministic visual fidelity capture & comparison (separate from timed FPS runs).

Captures primary 3440x1440 frames at fixed elapsed timestamps during the Cyberpunk benchmark
and computes SSIM / PSNR / mean absolute error / luminance & saturation drift against
Q0 (stock DLSS 4.5) and Q1 (full-res NVIDIA DLSS 5 reference).
"""
from __future__ import annotations

import ctypes
import json
import math
import subprocess
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

import numpy as np

from .config import transactional_config
from .paths import CP2077_BIN_DIR, CP2077_EXE

# Grab primary display via GDI BitBlt (zero extra Python deps, works reliably with Borderless/Fullscreen DXGI flip model)
def capture_primary_screen_rgb(out_png: Path | None = None) -> np.ndarray:
    """Capture primary monitor RGB array of shape (H, W, 3) uint8 via Win32 GDI."""
    user32 = ctypes.WinDLL("user32")
    gdi32 = ctypes.WinDLL("gdi32")

    w = user32.GetSystemMetrics(0)
    h = user32.GetSystemMetrics(1)

    hdc_screen = user32.GetDC(0)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
    old = gdi32.SelectObject(hdc_mem, hbmp)

    SRCCOPY = 0x00CC0020
    gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_screen, 0, 0, SRCCOPY)

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = w
    bmi.biHeight = -h  # top-down
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = 0  # BI_RGB

    buf = (ctypes.c_ubyte * (w * h * 4))()
    gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)

    gdi32.SelectObject(hdc_mem, old)
    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(hdc_mem)
    user32.ReleaseDC(0, hdc_screen)

    bgra = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 4))
    rgb = bgra[:, :, [2, 1, 0]].copy()

    if out_png is not None:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        # Save via ffmpeg (already available on this machine) or PIL if installed
        try:
            from PIL import Image
            Image.fromarray(rgb).save(out_png)
        except ImportError:
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f", "rawvideo",
                    "-pix_fmt", "rgb24",
                    "-s", f"{w}x{h}",
                    "-i", "-",
                    str(out_png),
                ],
                input=rgb.tobytes(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
    return rgb


def compute_image_similarity(img_a: np.ndarray, img_b: np.ndarray) -> dict[str, float]:
    """Compute PSNR, global & block-wise SSIM approximation, MAE, and luma/chroma delta."""
    # Downsample 2x for fast, noise-tolerant perceptual comparison
    a = img_a[::2, ::2, :].astype(np.float64)
    b = img_b[::2, ::2, :].astype(np.float64)
    if a.shape != b.shape:
        h = min(a.shape[0], b.shape[0])
        w = min(a.shape[1], b.shape[1])
        a = a[:h, :w, :]
        b = b[:h, :w, :]

    diff = a - b
    mae = float(np.mean(np.abs(diff)))
    mse = float(np.mean(diff * diff))
    psnr = 20.0 * math.log10(255.0 / math.sqrt(mse)) if mse > 1e-9 else 99.0

    # Luma (BT.709)
    ya = 0.2126 * a[:, :, 0] + 0.7152 * a[:, :, 1] + 0.0722 * a[:, :, 2]
    yb = 0.2126 * b[:, :, 0] + 0.7152 * b[:, :, 1] + 0.0722 * b[:, :, 2]

    # Block SSIM over 8x8 blocks
    bh = (ya.shape[0] // 8) * 8
    bw = (ya.shape[1] // 8) * 8
    ba = ya[:bh, :bw].reshape(bh // 8, 8, bw // 8, 8).transpose(0, 2, 1, 3).reshape(-1, 64)
    bb = yb[:bh, :bw].reshape(bh // 8, 8, bw // 8, 8).transpose(0, 2, 1, 3).reshape(-1, 64)

    mu_a = np.mean(ba, axis=1)
    mu_b = np.mean(bb, axis=1)
    var_a = np.var(ba, axis=1)
    var_b = np.var(bb, axis=1)
    cov = np.mean((ba - mu_a[:, None]) * (bb - mu_b[:, None]), axis=1)
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    ssim_map = ((2 * mu_a * mu_b + c1) * (2 * cov + c2)) / ((mu_a**2 + mu_b**2 + c1) * (var_a + var_b + c2))
    ssim = float(np.mean(ssim_map))

    # Gradient (edge sharpness) retention ratio
    gx_a = np.abs(np.diff(ya, axis=1)).mean()
    gx_b = np.abs(np.diff(yb, axis=1)).mean()
    edge_ratio = float(gx_a / gx_b) if gx_b > 1e-6 else 1.0

    return {
        "ssim": round(ssim, 4),
        "psnr_db": round(psnr, 2),
        "mae": round(mae, 2),
        "luma_delta": round(float(np.mean(ya) - np.mean(yb)), 2),
        "edge_ratio": round(edge_ratio, 4),
    }


def capture_benchmark_frames(
    out_dir: Path,
    user_settings_overrides: dict[str, Any] | None = None,
    optiscaler_overrides: dict[str, dict[str, Any]] | None = None,
    capture_offsets_s: tuple[float, ...] = (42.0, 56.0, 70.0, 84.0),
    timeout_s: float = 200.0,
) -> list[Path]:
    """Run Cyberpunk benchmark in BorderlessWindowed and grab PNGs at fixed wall offsets.

    Always run separately from timed FPS runs so screenshot capture never skews FPS.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    overrides = dict(user_settings_overrides or {})
    overrides.setdefault("WindowMode", {"value": "BorderlessWindowed", "index": 1})

    captured: list[Path] = []
    with transactional_config(overrides, optiscaler_overrides):
        proc = subprocess.Popen(
            [str(CP2077_EXE), "--launcher-skip", "-benchmark", "-skipStartScreen"],
            cwd=str(CP2077_BIN_DIR),
        )
        t0 = time.monotonic()
        try:
            for idx, target_s in enumerate(capture_offsets_s):
                while time.monotonic() - t0 < target_s:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.1)
                if proc.poll() is not None:
                    break
                png = out_dir / f"frame_{idx:02d}_{int(target_s)}s.png"
                capture_primary_screen_rgb(png)
                captured.append(png)
            proc.wait(timeout=max(10.0, timeout_s - (time.monotonic() - t0)))
        except subprocess.TimeoutExpired:
            proc.kill()
    return captured
