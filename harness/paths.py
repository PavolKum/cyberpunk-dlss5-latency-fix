"""Verified local paths for the Cyberpunk 2077 DLSS 5 optimization harness."""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKUPS_DIR = REPO_ROOT / "backups"
RUNS_DIR = REPO_ROOT / "runs"
RUNTIME_DIR = REPO_ROOT / "runtime"
PROFILES_DIR = REPO_ROOT / "profiles"
RESULTS_TSV = REPO_ROOT / "results.tsv"

STEAM_ROOT = Path(r"C:\Program Files (x86)\Steam")
STEAM_APP_ID = "1091500"
STEAM_MANIFEST = STEAM_ROOT / "steamapps" / f"appmanifest_{STEAM_APP_ID}.acf"

CP2077_ROOT = STEAM_ROOT / "steamapps" / "common" / "Cyberpunk 2077"
CP2077_BIN_DIR = CP2077_ROOT / "bin" / "x64"
CP2077_EXE = CP2077_BIN_DIR / "Cyberpunk2077.exe"

USER_SETTINGS_JSON = (
    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    / "CD Projekt Red"
    / "Cyberpunk 2077"
    / "UserSettings.json"
)

# Check OneDrive Documents first (Windows Known Folder Redirection), then local Documents.
_CANDIDATE_BENCHMARK_DIRS = [
    Path.home() / "OneDrive" / "Documents" / "CD Projekt Red" / "Cyberpunk 2077" / "benchmarkResults",
    Path.home() / "Documents" / "CD Projekt Red" / "Cyberpunk 2077" / "benchmarkResults",
]


def get_benchmark_results_dir() -> Path:
    for p in _CANDIDATE_BENCHMARK_DIRS:
        if p.exists():
            return p
    return _CANDIDATE_BENCHMARK_DIRS[0]


PRESENTMON_EXE = Path(
    r"C:\Program Files\NVIDIA Corporation\FrameViewSDK\bin\PresentMon_x64.exe"
)

RUNTIME_DLSSNR_DLL = RUNTIME_DIR / "nvngx_dlssnr.dll"
EXPECTED_DLSSNR_SHA256 = {
    "310.9.16.0-nvidia": "2BC19BC09A7B89DD44F73E2AC0108FCC586E2154BDD0830F242F4F040E28789F",
    "310.8-nvidia": "E16BCF15E16E13F527491CDF7845B2FE6521A738D8F7C9C721866A8496E1FC8E",
}
