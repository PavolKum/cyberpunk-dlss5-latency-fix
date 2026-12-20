"""Unattended Cyberpunk 2077 benchmark orchestrator with FvSDK PCL, Parsec VDD & watchdog."""
from __future__ import annotations

import contextlib
import json
import math
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

from .config import get_option_snapshot, transactional_config
from .cyberpunk_parser import parse_benchmark_dir
from .deploy import is_deployed, parse_optiscaler_log
from .fvsdk import FvSdkRecorder, parse_fvsdk_csv
from .gpu_monitor import GpuMonitor, parse_gpu_csv
from .ledger import append_result
from .parsec_vdd import parsec_virtual_display
from .paths import (
    BACKUPS_DIR,
    CP2077_BIN_DIR,
    CP2077_EXE,
    RUNS_DIR,
    USER_SETTINGS_JSON,
    get_benchmark_results_dir,
)
from .steam import read_steam_state


def _kill_process_by_name(exe_name: str) -> None:
    target = exe_name.lower()
    for p in psutil.process_iter(["name", "pid"]):
        try:
            if (p.info.get("name") or "").lower() == target:
                p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass


def _list_benchmark_dirs(bench_root: Path) -> set[Path]:
    if not bench_root.exists():
        return set()
    return {p for p in bench_root.iterdir() if p.is_dir() and p.name.startswith("benchmark_")}


def _wait_for_stable_result(
    bench_root: Path,
    before: set[Path],
    wait_timeout_s: float = 30.0,
) -> Path | None:
    """Detect the newly created benchmark_* folder and wait until summary.json & frames.csv stabilize."""
    deadline = time.monotonic() + wait_timeout_s
    candidate: Path | None = None
    while time.monotonic() < deadline:
        after = _list_benchmark_dirs(bench_root)
        new_dirs = sorted(after - before, key=lambda p: p.stat().st_mtime, reverse=True)
        if new_dirs:
            candidate = new_dirs[0]
            summary = candidate / "summary.json"
            frames = candidate / "frames.csv"
            if summary.exists() and frames.exists() and summary.stat().st_size > 100 and frames.stat().st_size > 100:
                s1 = (summary.stat().st_size, frames.stat().st_size)
                time.sleep(1.5)
                s2 = (summary.stat().st_size, frames.stat().st_size)
                if s1 == s2:
                    return candidate
        time.sleep(0.5)
    return candidate


def snapshot_stock_state(tag: str = "latest") -> Path:
    """Save clean snapshot of UserSettings.json and bin/x64 manifest into backups/<tag>/."""
    dest = BACKUPS_DIR / tag
    dest.mkdir(parents=True, exist_ok=True)
    if USER_SETTINGS_JSON.exists():
        shutil.copy2(USER_SETTINGS_JSON, dest / "UserSettings.json")
    manifest = []
    if CP2077_BIN_DIR.exists():
        for entry in sorted(CP2077_BIN_DIR.iterdir(), key=lambda p: p.name.lower()):
            st = entry.stat()
            manifest.append(
                {
                    "name": entry.name,
                    "is_dir": entry.is_dir(),
                    "size": st.st_size,
                    "mtime_utc": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                }
            )
    (dest / "bin_x64_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    steam = read_steam_state()
    (dest / "steam_state.json").write_text(json.dumps(steam.__dict__, indent=2), encoding="utf-8")
    return dest


def run_benchmark(
    profile_name: str,
    campaign: str = "stock",
    category: str = "stock_dlss45",
    user_settings_overrides: dict[str, Any] | None = None,
    optiscaler_overrides: dict[str, dict[str, Any]] | None = None,
    use_parsec: bool = False,
    parsec_hz: int = 144,
    timeout_s: float = 240.0,
    allow_updating: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Execute one complete unattended Cyberpunk 2077 benchmark with FvSDK PCL & GPU telemetry."""
    steam = read_steam_state()
    if steam.is_updating and not allow_updating:
        raise RuntimeError(
            f"Steam is still updating Cyberpunk 2077 (StateFlags={steam.state_flags}, "
            f"build={steam.build_id} -> {steam.target_build_id}, "
            f"dl={steam.download_pct:.1f}%, stage={steam.stage_pct:.1f}%)."
        )

    ts_utc = datetime.now(timezone.utc)
    run_id = f"{ts_utc.strftime('%Y%m%d_%H%M%S')}_{campaign}_{profile_name}"
    run_dir = RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    bench_root = get_benchmark_results_dir()
    before_dirs = _list_benchmark_dirs(bench_root)

    fv_csv = run_dir / "fvsdk_frames.csv"
    gpu_csv = run_dir / "gpu.csv"
    fv_rec = FvSdkRecorder(fv_csv)
    gpu_mon = GpuMonitor(gpu_csv, interval_s=0.5)

    effective_overrides = dict(user_settings_overrides or {})
    if use_parsec:
        # Route Cyberpunk to secondary display (Parsec Virtual Display at 3440x1440)
        # Use BorderlessWindowed (flip-model tearing) so IddCx doesn't force DWM VSync throttling.
        effective_overrides.setdefault("OutputMonitor", {"value": 2, "index": 1})
        effective_overrides.setdefault("WindowMode", {"value": "BorderlessWindowed", "index": 1})

    status = "OK"
    err_msg = ""
    cp_metrics = None
    fv_metrics = None
    gpu_metrics = None
    applied_cfg: dict[str, Any] = {}
    pre_snapshot: dict[str, Any] = {}
    parsec_info: dict[str, Any] | None = None
    game_pid = 0
    wall_s = 0.0

    disp_ctx = (
        parsec_virtual_display(3440, 1440, parsec_hz, pin_nvidia_gpu=True)
        if use_parsec
        else contextlib.nullcontext(None)
    )

    with disp_ctx as pinfo:
        parsec_info = pinfo
        if use_parsec:
            time.sleep(1.0)  # allow Windows display topology to settle before game init

        with transactional_config(effective_overrides, optiscaler_overrides) as applied:
            applied_cfg = applied
            pre_snapshot = get_option_snapshot()
            (run_dir / "effective_settings_pre.json").write_text(json.dumps(pre_snapshot, indent=2), encoding="utf-8")

            fv_started = fv_rec.start()
            gpu_mon.start()
            opti_log_src = CP2077_BIN_DIR / "OptiScaler.log"
            if opti_log_src.exists():
                opti_log_src.unlink(missing_ok=True)
            t_start = time.monotonic()
            try:
                cmd = [str(CP2077_EXE), "--launcher-skip", "-benchmark", "-skipStartScreen"]
                proc = subprocess.Popen(cmd, cwd=str(CP2077_BIN_DIR))
                game_pid = proc.pid
                fv_rec.set_target_pid(game_pid)
                try:
                    rc = proc.wait(timeout=timeout_s)
                    if rc != 0:
                        status = f"EXIT_{rc}"
                        err_msg = f"Cyberpunk2077.exe exited with code {rc}"
                except subprocess.TimeoutExpired:
                    status = "TIMEOUT"
                    err_msg = f"Exceeded timeout ({timeout_s}s)"
                    proc.kill()
                    _kill_process_by_name("Cyberpunk2077.exe")
            finally:
                wall_s = time.monotonic() - t_start
                time.sleep(0.5)  # allow final pipe frames to flush
                gpu_mon.stop()
                fv_rec.stop()

    new_dir = _wait_for_stable_result(bench_root, before_dirs, wait_timeout_s=25.0)
    if new_dir is not None and (new_dir / "summary.json").exists() and (new_dir / "frames.csv").exists():
        archived_dir = run_dir / "cp2077_benchmark"
        shutil.copytree(new_dir, archived_dir, dirs_exist_ok=True)
        cp_metrics = parse_benchmark_dir(archived_dir)
        # Verify Cyberpunk honored our key requested graphics settings (catch silent fallback to defaults)
        if status == "OK":
            mismatches = []
            req_pt = pre_snapshot.get("RayTracedPathTracing")
            if isinstance(req_pt, bool) and cp_metrics.path_tracing_enabled != req_pt:
                mismatches.append(f"PathTracing(req={req_pt},got={cp_metrics.path_tracing_enabled})")
            req_rr = pre_snapshot.get("DLSS_D")
            if isinstance(req_rr, bool) and cp_metrics.dlss_rr_enabled != req_rr:
                mismatches.append(f"DLSS_D(req={req_rr},got={cp_metrics.dlss_rr_enabled})")
            req_fg = pre_snapshot.get("DLSSFrameGen")
            if isinstance(req_fg, bool) and cp_metrics.dlss_fg_enabled != req_fg:
                mismatches.append(f"DLSSFrameGen(req={req_fg},got={cp_metrics.dlss_fg_enabled})")
            if mismatches:
                status = "SETTINGS_MISMATCH"
                err_msg = "Cyberpunk ignored UserSettings.json: " + ", ".join(mismatches)
    else:
        if status == "OK":
            status = "NO_RESULT"
            err_msg = "No new benchmarkResults directory detected after game exit"

    trim_s = cp_metrics.duration_s if cp_metrics is not None else None
    fv_metrics = parse_fvsdk_csv(fv_csv, target_pid=game_pid, trim_window_s=trim_s)
    gpu_metrics = parse_gpu_csv(gpu_csv)

    opti_log_info = None
    opti_log_src = CP2077_BIN_DIR / "OptiScaler.log"
    if opti_log_src.exists():
        shutil.copy2(opti_log_src, run_dir / "OptiScaler.log")
        opti_log_info = parse_optiscaler_log(run_dir / "OptiScaler.log")

    mfg_val = pre_snapshot.get("DLSS_MultiFrameGeneration", {})
    mfg_str = mfg_val.get("value", "") if isinstance(mfg_val, dict) else str(mfg_val)
    if pre_snapshot.get("DLSSFrameGen") is False:
        mfg_str = "Off"

    preset_val = pre_snapshot.get("DLSS_BackendPreset", {})
    preset_str = preset_val.get("value", "") if isinstance(preset_val, dict) else str(preset_val)

    disp_target = f"parsec_{parsec_info['width']}x{parsec_info['height']}@{parsec_info['hz']}" if parsec_info else "primary_3440x1440@144"

    summary_payload = {
        "run_id": run_id,
        "timestamp_utc": ts_utc.isoformat(),
        "campaign": campaign,
        "profile": profile_name,
        "category": category,
        "status": status,
        "error": err_msg,
        "wall_seconds": round(wall_s, 2),
        "steam_build": steam.build_id,
        "game_pid": game_pid,
        "display_target": disp_target,
        "parsec_info": parsec_info,
        "fvsdk_started": fv_started,
        "fvsdk_start_error": fv_rec.error,
        "applied_overrides": applied_cfg,
        "settings_snapshot": pre_snapshot,
        "cyberpunk": cp_metrics.to_dict() if cp_metrics else None,
        "fvsdk": fv_metrics.to_dict() if fv_metrics else None,
        "gpu": gpu_metrics.to_dict() if gpu_metrics else None,
        "optiscaler_log": opti_log_info,
        "notes": notes,
    }
    (run_dir / "metrics.json").write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    ledger_row = {
        "run_id": run_id,
        "timestamp_utc": ts_utc.isoformat(),
        "campaign": campaign,
        "profile": profile_name,
        "category": category,
        "status": status,
        "steam_build": steam.build_id,
        "game_version": cp_metrics.game_version if cp_metrics else "",
        "resolution": cp_metrics.resolution if cp_metrics else "",
        "path_tracing": cp_metrics.path_tracing_enabled if cp_metrics else pre_snapshot.get("RayTracedPathTracing", ""),
        "dlss_preset": preset_str,
        "mfg_mode": mfg_str,
        "real_fps": cp_metrics.real_avg_fps if cp_metrics else math.nan,
        "real_p1_fps": cp_metrics.real_p1_low_fps if cp_metrics else math.nan,
        "real_p01_fps": cp_metrics.real_p01_low_fps if cp_metrics else math.nan,
        "real_ft_p99_ms": cp_metrics.real_frametime_p99_ms if cp_metrics else math.nan,
        "reported_fps": cp_metrics.reported_avg_fps if cp_metrics else math.nan,
        "fv_displayed_fps": fv_metrics.displayed_avg_fps if fv_metrics else math.nan,
        "fv_p1_fps": fv_metrics.p1_low_fps if fv_metrics else math.nan,
        "fv_ft_p99_ms": fv_metrics.frametime_p99_ms if fv_metrics else math.nan,
        "fv_pcl_mean_ms": fv_metrics.pc_latency_mean_ms if fv_metrics else math.nan,
        "fv_pcl_p95_ms": fv_metrics.pc_latency_p95_ms if fv_metrics else math.nan,
        "display_target": disp_target,
        "effective_mfg": cp_metrics.effective_mfg_ratio if cp_metrics else math.nan,
        "vram_peak_mb": gpu_metrics.vram_peak_mb if gpu_metrics else math.nan,
        "power_avg_w": gpu_metrics.power_avg_w if gpu_metrics else math.nan,
        "temp_max_c": gpu_metrics.temp_max_c if gpu_metrics else math.nan,
        "power_throttle_pct": gpu_metrics.power_throttle_pct if gpu_metrics else math.nan,
        "notes": err_msg or notes,
    }
    append_result(ledger_row)
    return summary_payload
