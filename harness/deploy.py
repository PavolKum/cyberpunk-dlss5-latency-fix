"""Manifest-tracked reversible deployer for OptiScaler DLSS 5 (janblade + wilsjo2 nvfp4) + nvngx_dlssnr.dll."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any

from .paths import (
    BACKUPS_DIR,
    CP2077_BIN_DIR,
    EXPECTED_DLSSNR_SHA256,
    REPO_ROOT,
    RUNTIME_DLSSNR_DLL,
)

VENDOR_JANBLADE = REPO_ROOT / "vendor" / "janblade_v0.1.42"
VENDOR_WILSJO2 = REPO_ROOT / "vendor" / "wilsjo2_v0.10.3.3"
DEPLOY_MANIFEST = BACKUPS_DIR / "deployed_manifest.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def is_deployed() -> bool:
    return DEPLOY_MANIFEST.exists()


def deploy_dlss5(
    stack: str = "janblade",
    proxy_name: str = "dxgi.dll",
    include_wilsjo2_nvfp4: bool = True,
) -> dict[str, Any]:
    """Deploy OptiScaler DLSS-NR + verified nvngx_dlssnr.dll into Cyberpunk bin/x64.

    Records every created file/dir into backups/deployed_manifest.json so restore_stock()
    can remove them cleanly without touching any stock Cyberpunk file.
    """
    if is_deployed():
        restore_stock()

    if not RUNTIME_DLSSNR_DLL.exists():
        raise FileNotFoundError(f"Missing verified runtime: {RUNTIME_DLSSNR_DLL}")
    dll_hash = _sha256(RUNTIME_DLSSNR_DLL)
    if dll_hash not in EXPECTED_DLSSNR_SHA256.values():
        raise ValueError(f"Unexpected nvngx_dlssnr.dll SHA-256: {dll_hash}")

    src_root = VENDOR_JANBLADE if stack == "janblade" else VENDOR_WILSJO2
    if not src_root.exists():
        raise FileNotFoundError(f"Vendor stack not found: {src_root}")

    # Record existing entries in bin/x64 so we never clobber stock files
    pre_existing = {p.name.lower() for p in CP2077_BIN_DIR.iterdir()}
    created_files: list[str] = []
    created_dirs: list[str] = []

    def _copy_file(src: Path, dst: Path) -> None:
        if dst.name.lower() in pre_existing and dst.parent == CP2077_BIN_DIR:
            raise RuntimeError(f"Refusing to overwrite pre-existing stock file: {dst}")
        shutil.copy2(src, dst)
        created_files.append(str(dst))

    # 1. Proxy DLL (OptiScaler.dll -> dxgi.dll)
    _copy_file(src_root / "OptiScaler.dll", CP2077_BIN_DIR / proxy_name)

    # 2. OptiScaler.ini
    _copy_file(src_root / "OptiScaler.ini", CP2077_BIN_DIR / "OptiScaler.ini")

    # 3. nvngx.dll_dlssnr.dll (janblade forwarder helper if present)
    fwd = src_root / "nvngx.dll_dlssnr.dll"
    if fwd.exists():
        _copy_file(fwd, CP2077_BIN_DIR / "nvngx.dll_dlssnr.dll")

    # 4. Verified NVIDIA-signed nvngx_dlssnr.dll
    _copy_file(RUNTIME_DLSSNR_DLL, CP2077_BIN_DIR / "nvngx_dlssnr.dll")

    # 5. OptiScaler/ asset folder
    src_opti_dir = src_root / "OptiScaler"
    dst_opti_dir = CP2077_BIN_DIR / "OptiScaler"
    if "optiscaler" in pre_existing:
        raise RuntimeError(f"Refusing to overwrite pre-existing directory: {dst_opti_dir}")
    shutil.copytree(src_opti_dir, dst_opti_dir)
    created_dirs.append(str(dst_opti_dir))

    # 6. Copy wilsjo2's OptiScaler/nvfp4 folder into janblade's OptiScaler/nvfp4 so NVFP4/FP8/INT8 engine sets work!
    if stack == "janblade" and include_wilsjo2_nvfp4:
        wilsjo2_nvfp4 = VENDOR_WILSJO2 / "OptiScaler" / "nvfp4"
        if wilsjo2_nvfp4.exists():
            shutil.copytree(wilsjo2_nvfp4, dst_opti_dir / "nvfp4", dirs_exist_ok=True)

    # Enable logging to OptiScaler.log so we can strictly verify NR initialization & execution
    manifest = {
        "stack": stack,
        "proxy_name": proxy_name,
        "include_wilsjo2_nvfp4": include_wilsjo2_nvfp4,
        "dlssnr_sha256": dll_hash,
        "created_files": created_files,
        "created_dirs": created_dirs,
        "cleanup_globs": ["OptiScaler.log*", "OptiScaler_*.log", "*.optiscaler_bak"],
    }
    DEPLOY_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    DEPLOY_MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def restore_stock() -> dict[str, Any]:
    """Remove all files and folders added by deploy_dlss5()."""
    if not DEPLOY_MANIFEST.exists():
        return {"restored": False, "reason": "No deployed_manifest.json found"}

    manifest = json.loads(DEPLOY_MANIFEST.read_text(encoding="utf-8"))
    removed: list[str] = []

    for f in manifest.get("created_files", []):
        p = Path(f)
        if p.exists():
            p.unlink()
            removed.append(str(p))

    for d in manifest.get("created_dirs", []):
        p = Path(d)
        if p.exists():
            shutil.rmtree(p)
            removed.append(str(p))

    for pat in manifest.get("cleanup_globs", []):
        for p in CP2077_BIN_DIR.glob(pat):
            if p.is_file():
                p.unlink(missing_ok=True)
                removed.append(str(p))

    DEPLOY_MANIFEST.unlink(missing_ok=True)
    return {"restored": True, "removed_count": len(removed), "removed": removed}


def parse_optiscaler_log(log_path: Path | None = None) -> dict[str, Any]:
    """Parse OptiScaler.log for DLSS-NR initialization, backend, working res, errors, and kernel profile."""
    target = log_path or (CP2077_BIN_DIR / "OptiScaler.log")
    if not target.exists():
        return {"exists": False, "nr_active": False}

    text = target.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    nr_lines = [l for l in lines if re.search(r"DlssNr|DLSSNR|DLSS-NR|dlssnr|NVFP4|KernelSet|FrameStats|KernelProfile|WorkingScale|Preset", l, re.I)]
    err_lines = [l for l in lines if re.search(r"\b(error|failed|exception|crash|fallback)\b", l, re.I) and "DlssNr" in l]
    frame_stats = [l for l in lines if "FrameStats" in l or "lum" in l.lower() and "nr" in l.lower()]
    kernel_prof = [l for l in lines if "KernelProfile" in l or re.search(r"ms\s*\(.*kernel", l, re.I)]

    nr_initialized = any(
        re.search(r"(DLSS.?NR.*init|created.*dlssnr|NVFP4.*ready|NR.*feature.*created|FrameStats|WorkingScale)", l, re.I)
        for l in nr_lines
    )

    return {
        "exists": True,
        "log_bytes": target.stat().st_size,
        "total_lines": len(lines),
        "nr_line_count": len(nr_lines),
        "nr_error_count": len(err_lines),
        "nr_initialized": nr_initialized,
        "sample_nr_lines": nr_lines[:35],
        "tail_nr_lines": nr_lines[-25:],
        "sample_errors": err_lines[:15],
        "frame_stats_count": len(frame_stats),
        "kernel_profile_lines": kernel_prof[-20:],
    }
