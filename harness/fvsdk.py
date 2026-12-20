"""Pure-Python NVIDIA FrameView SDK (FvSDK_x64.dll) per-frame latency & FPS collector.

Talks to the running NVIDIA FrameView SDK service (FvSvc) without requiring admin/UAC,
streaming live per-frame CSV records from FvSDK_GetPerFrameDataPipe:
    ProcessId,SwapChainAddress,QpcTime,MsBetweenPresents,MsBetweenDisplayChange,MsPCLatency
"""
from __future__ import annotations

import csv
import ctypes
import math
import threading
import time
from ctypes import wintypes
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

FVSDK_DLL = Path(r"C:\Program Files\NVIDIA Corporation\FrameViewSDK\bin\FvSDK_x64.dll")

# Verified fv_QueryInterface dispatch slots from FvSDK_x64.lib
_SLOT_CREATE_SESSION = 0
_SLOT_DESTROY_SESSION = 1
_SLOT_ENABLE_METRICS = 2
_SLOT_START_SESSION = 5
_SLOT_STOP_SESSION = 6
_SLOT_INITIALIZE = 7
_SLOT_SHUTDOWN = 8
_SLOT_GET_PER_FRAME_PIPE = 16

_METRIC_FRAME = 0x5BE0DB9E
_METRIC_AVG_SW_PC_LATENCY = 0x363AFFA0

_FV_SUCCESS = 0x00000000
_FV_SESSION_IN_PROGRESS = 0x00000014


@dataclass(frozen=True)
class FvSdkMetrics:
    csv_path: str
    available: bool
    error: str
    target_pid: int
    total_rows: int
    duration_s: float
    displayed_avg_fps: float
    present_avg_fps: float
    frametime_mean_ms: float
    frametime_median_ms: float
    frametime_p95_ms: float
    frametime_p99_ms: float
    frametime_p999_ms: float
    p1_low_fps: float
    p01_low_fps: float
    pct_over_10_42ms: float
    pc_latency_mean_ms: float
    pc_latency_median_ms: float
    pc_latency_p95_ms: float
    pc_latency_samples: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _empty(csv_path: Path, target_pid: int, error: str) -> FvSdkMetrics:
    nan = math.nan
    return FvSdkMetrics(
        csv_path=str(csv_path),
        available=False,
        error=error,
        target_pid=target_pid,
        total_rows=0,
        duration_s=nan,
        displayed_avg_fps=nan,
        present_avg_fps=nan,
        frametime_mean_ms=nan,
        frametime_median_ms=nan,
        frametime_p95_ms=nan,
        frametime_p99_ms=nan,
        frametime_p999_ms=nan,
        p1_low_fps=nan,
        p01_low_fps=nan,
        pct_over_10_42ms=nan,
        pc_latency_mean_ms=nan,
        pc_latency_median_ms=nan,
        pc_latency_p95_ms=nan,
        pc_latency_samples=0,
    )


def _tail_low_fps(vals_ms: np.ndarray, frac: float) -> float:
    if vals_ms.size == 0:
        return math.nan
    n = max(1, int(math.ceil(vals_ms.size * frac)))
    slow = np.partition(vals_ms, vals_ms.size - n)[-n:]
    m = float(np.mean(slow))
    return 1000.0 / m if m > 0 else math.nan


class FvSdkRecorder:
    """Streams live per-frame data from FvSDK_GetPerFrameDataPipe into a CSV file."""

    def __init__(self, output_csv: Path, target_pid: int | None = None) -> None:
        self.output_csv = output_csv
        self.target_pid = target_pid
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: str = ""
        self._dll: Any = None
        self._fns: dict[str, Any] = {}
        self._sess = ctypes.c_void_p()
        self._pipe = ctypes.c_void_p()
        self._started = False

    def set_target_pid(self, pid: int) -> None:
        self.target_pid = pid

    def start(self) -> bool:
        if not FVSDK_DLL.exists():
            self.error = f"FvSDK_x64.dll not found at {FVSDK_DLL}"
            return False
        try:
            dll = ctypes.CDLL(str(FVSDK_DLL))
            qi = dll.fv_QueryInterface
            qi.argtypes = [ctypes.c_uint32]
            qi.restype = ctypes.c_void_p

            fn_init = ctypes.CFUNCTYPE(ctypes.c_uint32)(qi(_SLOT_INITIALIZE))
            fn_shutdown = ctypes.CFUNCTYPE(ctypes.c_uint32)(qi(_SLOT_SHUTDOWN))
            fn_create = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))(qi(_SLOT_CREATE_SESSION))
            fn_destroy = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)(qi(_SLOT_DESTROY_SESSION))
            fn_enable = ctypes.CFUNCTYPE(
                ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32
            )(qi(_SLOT_ENABLE_METRICS))
            fn_start = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)(qi(_SLOT_START_SESSION))
            fn_stop = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)(qi(_SLOT_STOP_SESSION))
            fn_pipe = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                qi(_SLOT_GET_PER_FRAME_PIPE)
            )

            rc = fn_init()
            if rc != _FV_SUCCESS:
                self.error = f"FvSDK_Initialize failed: 0x{rc:x}"
                return False

            sess = ctypes.c_void_p()
            rc = fn_create(ctypes.byref(sess))
            if rc != _FV_SUCCESS:
                fn_shutdown()
                self.error = f"FvSDK_CreateSession failed: 0x{rc:x}"
                return False

            metrics = (ctypes.c_uint32 * 2)(_METRIC_FRAME, _METRIC_AVG_SW_PC_LATENCY)
            rc = fn_enable(sess, metrics, 2)
            if rc != _FV_SUCCESS:
                fn_destroy(sess)
                fn_shutdown()
                self.error = f"FvSDK_EnableMetrics failed: 0x{rc:x}"
                return False

            rc = fn_start(sess)
            if rc not in (_FV_SUCCESS, _FV_SESSION_IN_PROGRESS):
                fn_destroy(sess)
                fn_shutdown()
                self.error = f"FvSDK_StartSession failed: 0x{rc:x} (is FvSvc running?)"
                return False

            pipe = ctypes.c_void_p()
            rc = fn_pipe(sess, ctypes.byref(pipe))
            if rc != _FV_SUCCESS or not pipe.value:
                fn_stop(sess)
                fn_destroy(sess)
                fn_shutdown()
                self.error = f"FvSDK_GetPerFrameDataPipe failed: 0x{rc:x}"
                return False

            self._dll = dll
            self._fns = {
                "shutdown": fn_shutdown,
                "destroy": fn_destroy,
                "stop": fn_stop,
            }
            self._sess = sess
            self._pipe = pipe
            self._started = True
            self.output_csv.parent.mkdir(parents=True, exist_ok=True)
            self._stop.clear()
            self._thread = threading.Thread(target=self._reader_loop, daemon=True)
            self._thread.start()
            return True
        except Exception as exc:
            self.error = f"FvSDK start error: {exc}"
            return False

    def _reader_loop(self) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        buf_size = 65536
        buf = ctypes.create_string_buffer(buf_size)
        read_bytes = wintypes.DWORD(0)
        avail = wintypes.DWORD(0)
        remainder = ""
        header_written = False

        with self.output_csv.open("w", encoding="utf-8", newline="") as fh:
            while not self._stop.is_set():
                ok = kernel32.PeekNamedPipe(self._pipe, None, 0, None, ctypes.byref(avail), None)
                if not ok:
                    time.sleep(0.02)
                    continue
                if avail.value == 0:
                    time.sleep(0.01)
                    continue
                to_read = min(buf_size, avail.value)
                if kernel32.ReadFile(self._pipe, buf, to_read, ctypes.byref(read_bytes), None) and read_bytes.value > 0:
                    chunk = remainder + buf.raw[: read_bytes.value].decode("utf-8", errors="replace")
                    lines = chunk.splitlines(keepends=True)
                    if lines and not (lines[-1].endswith("\n") or lines[-1].endswith("\r")):
                        remainder = lines.pop()
                    else:
                        remainder = ""
                    target = self.target_pid
                    for raw in lines:
                        line = raw.strip()
                        if not line:
                            continue
                        if line.startswith("ProcessId,"):
                            if not header_written:
                                fh.write(line + "\n")
                                header_written = True
                            continue
                        if target is not None:
                            comma = line.find(",")
                            if comma <= 0:
                                continue
                            try:
                                pid = int(line[:comma])
                            except ValueError:
                                continue
                            if pid != target:
                                continue
                        if not header_written:
                            fh.write("ProcessId,SwapChainAddress,QpcTime,MsBetweenPresents,MsBetweenDisplayChange,MsPCLatency\n")
                            header_written = True
                        fh.write(line + "\n")
                    fh.flush()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        if self._started:
            try:
                self._fns["stop"](self._sess)
            except Exception:
                pass
            try:
                self._fns["destroy"](self._sess)
            except Exception:
                pass
            try:
                self._fns["shutdown"]()
            except Exception:
                pass
            self._started = False


def _qpc_freq() -> float:
    freq = ctypes.c_int64()
    ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(freq))
    return float(freq.value) if freq.value > 0 else 10_000_000.0


def parse_fvsdk_csv(
    csv_path: Path,
    target_pid: int = 0,
    trim_window_s: float | None = None,
) -> FvSdkMetrics:
    """Parse FvSDK per-frame CSV and compute displayed FPS, 1%/0.1% lows, and SW PC Latency."""
    if not csv_path.exists():
        return _empty(csv_path, target_pid, "FvSDK CSV not found")
    if csv_path.stat().st_size == 0:
        return _empty(csv_path, target_pid, "FvSDK CSV is empty (no matching process frames)")

    qpc_freq = _qpc_freq()
    seen_qpc: set[tuple[str, int]] = set()
    rows: list[tuple[float, float, float, float]] = []  # (time_s, present_ms, disp_ms, pcl_ms)
    with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        for r in reader:
            try:
                pid = int(r["ProcessId"])
            except (KeyError, ValueError, TypeError):
                continue
            if target_pid and pid != target_pid:
                continue
            try:
                sc = r.get("SwapChainAddress", "")
                qpc_raw = int(r["QpcTime"])
                key = (sc, qpc_raw)
                if key in seen_qpc:
                    continue
                seen_qpc.add(key)
                qpc = float(qpc_raw) / qpc_freq
                pres = float(r["MsBetweenPresents"])
                disp = float(r["MsBetweenDisplayChange"])
                pcl = float(r["MsPCLatency"])
            except (KeyError, ValueError, TypeError):
                continue
            # Filter uint64 wraparound sentinels (e.g. 1.84e15 ms on very first present)
            if not (0.0 <= pres < 10000.0):
                pres = 0.0
            if not (0.0 <= disp < 10000.0):
                disp = 0.0
            if not (0.0 <= pcl < 5000.0):
                pcl = 0.0
            rows.append((qpc, pres, disp, pcl))

    if not rows:
        return _empty(csv_path, target_pid, f"No FvSDK frames recorded for PID {target_pid}")

    # Slice to active benchmark window (skip startup menu/loading, drop final 1.5s exit teardown)
    if trim_window_s is not None and len(rows) > 20:
        t0, t1 = rows[0][0], rows[-1][0]
        if (t1 - t0) > (trim_window_s + 4.0):
            t_end = t1 - 1.5
            t_start = t_end - trim_window_s
            sliced = [x for x in rows if t_start <= x[0] <= t_end]
            if len(sliced) > 20:
                rows = sliced

    times = np.array([x[0] for x in rows], dtype=np.float64)
    pres_arr = np.array([x[1] for x in rows if x[1] > 0], dtype=np.float64)
    disp_arr = np.array([x[2] for x in rows if x[2] > 0], dtype=np.float64)
    pcl_arr = np.array([x[3] for x in rows if x[3] > 0], dtype=np.float64)

    duration_s = float(times[-1] - times[0]) if times.size >= 2 else math.nan
    ft = disp_arr if disp_arr.size > 0 else pres_arr

    disp_fps = (disp_arr.size / duration_s) if (duration_s and np.isfinite(duration_s) and duration_s > 0 and disp_arr.size) else (
        1000.0 / float(np.mean(disp_arr)) if disp_arr.size else math.nan
    )
    pres_fps = (pres_arr.size / duration_s) if (duration_s and np.isfinite(duration_s) and duration_s > 0 and pres_arr.size) else (
        1000.0 / float(np.mean(pres_arr)) if pres_arr.size else math.nan
    )

    return FvSdkMetrics(
        csv_path=str(csv_path),
        available=True,
        error="",
        target_pid=target_pid,
        total_rows=len(rows),
        duration_s=duration_s,
        displayed_avg_fps=disp_fps,
        present_avg_fps=pres_fps,
        frametime_mean_ms=float(np.mean(ft)) if ft.size else math.nan,
        frametime_median_ms=float(np.median(ft)) if ft.size else math.nan,
        frametime_p95_ms=float(np.percentile(ft, 95)) if ft.size else math.nan,
        frametime_p99_ms=float(np.percentile(ft, 99)) if ft.size else math.nan,
        frametime_p999_ms=float(np.percentile(ft, 99.9)) if ft.size else math.nan,
        p1_low_fps=_tail_low_fps(ft, 0.01),
        p01_low_fps=_tail_low_fps(ft, 0.001),
        pct_over_10_42ms=float(100.0 * np.mean(ft > 10.42)) if ft.size else math.nan,
        pc_latency_mean_ms=float(np.mean(pcl_arr)) if pcl_arr.size else math.nan,
        pc_latency_median_ms=float(np.median(pcl_arr)) if pcl_arr.size else math.nan,
        pc_latency_p95_ms=float(np.percentile(pcl_arr, 95)) if pcl_arr.size else math.nan,
        pc_latency_samples=int(pcl_arr.size),
    )
