"""CLI entrypoint for the Cyberpunk 2077 DLSS 5 optimization harness."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .config import apply_optiscaler_ini_overrides, apply_user_settings_overrides, get_option_snapshot
from .cyberpunk_parser import parse_benchmark_dir
from .deploy import deploy_dlss5, is_deployed, restore_stock
from .ledger import load_results
from .live_ab import LiveABController, NR_PROFILE_TEMPLATES, prepare_live_session
from .paths import (
    CP2077_EXE,
    EXPECTED_DLSSNR_SHA256,
    PRESENTMON_EXE,
    PROFILES_DIR,
    RUNTIME_DLSSNR_DLL,
    get_benchmark_results_dir,
)
from .runner import run_benchmark, snapshot_stock_state
from .steam import read_steam_state


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def cmd_inspect(_args: argparse.Namespace) -> int:
    steam = read_steam_state()
    dlssnr_present = RUNTIME_DLSSNR_DLL.exists()
    dlssnr_hash = _sha256(RUNTIME_DLSSNR_DLL) if dlssnr_present else None
    dlssnr_match = [k for k, v in EXPECTED_DLSSNR_SHA256.items() if v == dlssnr_hash]

    report = {
        "steam": {
            "build_id": steam.build_id,
            "target_build_id": steam.target_build_id,
            "state_flags": steam.state_flags,
            "is_updating": steam.is_updating,
            "download_pct": round(steam.download_pct, 2),
            "stage_pct": round(steam.stage_pct, 2),
        },
        "cp2077_exe_exists": CP2077_EXE.exists(),
        "presentmon_exists": PRESENTMON_EXE.exists(),
        "benchmark_results_dir": str(get_benchmark_results_dir()),
        "dlssnr_runtime": {
            "path": str(RUNTIME_DLSSNR_DLL),
            "exists": dlssnr_present,
            "sha256": dlssnr_hash,
            "matched_known_build": dlssnr_match,
        },
        "current_user_settings": get_option_snapshot(),
    }
    print(json.dumps(report, indent=2))
    return 0


def cmd_import_history(_args: argparse.Namespace) -> int:
    bench_root = get_benchmark_results_dir()
    dirs = sorted(p for p in bench_root.iterdir() if p.is_dir() and p.name.startswith("benchmark_"))
    if not dirs:
        print(f"No benchmark_* folders found in {bench_root}")
        return 1
    for d in dirs:
        m = parse_benchmark_dir(d)
        print(
            f"{d.name} | v{m.game_version} | {m.resolution} | dur={m.duration_s:.3f}s | "
            f"real={m.real_avg_fps:.2f} FPS ({m.real_frame_count} frames, 1%={m.real_p1_low_fps:.2f}) | "
            f"reported={m.reported_avg_fps:.2f} FPS ({m.reported_frame_count} frames) | "
            f"MFG hist={m.mfg_ratio_histogram}"
        )
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    dest = snapshot_stock_state(tag=args.tag)
    print(f"Saved snapshot to {dest}")
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    m = deploy_dlss5(stack=args.stack, proxy_name=args.proxy, include_wilsjo2_nvfp4=not args.no_nvfp4)
    print(json.dumps(m, indent=2))
    return 0


def cmd_restore(_args: argparse.Namespace) -> int:
    r = restore_stock()
    print(json.dumps(r, indent=2))
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    """Persistently apply a profile (UserSettings.json + OptiScaler.ini) for live in-game inspection."""
    profile_path = Path(args.profile)
    if not profile_path.exists():
        profile_path = PROFILES_DIR / f"{args.profile}.json"
    if not profile_path.exists():
        print(f"Profile not found: {args.profile}", file=sys.stderr)
        return 2
    spec = json.loads(profile_path.read_text(encoding="utf-8"))
    if spec.get("optiscaler") and not is_deployed():
        deploy_dlss5(stack="janblade", proxy_name="dxgi.dll", include_wilsjo2_nvfp4=True)
    us = apply_user_settings_overrides(spec.get("user_settings", {}))
    ini = apply_optiscaler_ini_overrides(spec.get("optiscaler", {})) if spec.get("optiscaler") else {}
    print(f"Applied profile '{spec.get('name', profile_path.stem)}' for live gameplay:")
    print(f"  Description: {spec.get('description', '')}")
    print(f"  UserSettings updated: {list(us.keys())}")
    print(f"  OptiScaler sections updated: {list(ini.keys())}")
    return 0


def cmd_live_ab(args: argparse.Namespace) -> int:
    if not args.no_prepare:
        info = prepare_live_session(
            nr_profile=args.nr_profile,
            dlss_mode=args.dlss,
            start_nr_enabled=not args.start_off,
        )
        print("Prepared live session:", json.dumps(info, indent=2))
    label = f"DLSS 5 · {args.nr_profile}"
    ctrl = LiveABController(active_profile_label=label, enable_toast=not args.no_toast)
    ctrl.run_forever()
    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    profile_path = Path(args.profile)
    if not profile_path.exists():
        profile_path = PROFILES_DIR / f"{args.profile}.json"
    if not profile_path.exists():
        print(f"Profile not found: {args.profile}", file=sys.stderr)
        return 2

    spec = json.loads(profile_path.read_text(encoding="utf-8"))
    profile_name = spec.get("name", profile_path.stem)
    category = spec.get("category", "stock_dlss45")
    us_overrides = spec.get("user_settings", {})
    ini_overrides = spec.get("optiscaler", {})

    for i in range(1, args.repeat + 1):
        print(f"[{i}/{args.repeat}] Running profile={profile_name} campaign={args.campaign} parsec={args.parsec} ...")
        res = run_benchmark(
            profile_name=profile_name,
            campaign=args.campaign,
            category=category,
            user_settings_overrides=us_overrides,
            optiscaler_overrides=ini_overrides,
            use_parsec=args.parsec,
            parsec_hz=args.parsec_hz,
            timeout_s=args.timeout,
            allow_updating=args.allow_updating,
            notes=args.notes,
        )
        cp = res.get("cyberpunk") or {}
        fv = res.get("fvsdk") or {}
        gpu = res.get("gpu") or {}
        print(
            f"  -> status={res['status']} | real={cp.get('real_avg_fps', float('nan')):.2f} FPS "
            f"(1%={cp.get('real_p1_low_fps', float('nan')):.2f}) | "
            f"reported={cp.get('reported_avg_fps', float('nan')):.2f} | "
            f"FvSDK disp={fv.get('displayed_avg_fps', float('nan')):.2f} (1%={fv.get('p1_low_fps', float('nan')):.2f}) | "
            f"PCL={fv.get('pc_latency_mean_ms', float('nan')):.2f}ms (p95={fv.get('pc_latency_p95_ms', float('nan')):.2f}ms) | "
            f"VRAM={gpu.get('vram_peak_mb', float('nan')):.0f}MB | "
            f"PWR={gpu.get('power_avg_w', float('nan')):.0f}W"
        )
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    rows = load_results(campaign=args.campaign)
    if not rows:
        print("No results logged yet.")
        return 0
    header = f"{'run_id':<36} {'profile':<18} {'status':<6} {'realFPS':>7} {'r1%':>6} {'repFPS':>7} {'fvFPS':>7} {'PCLms':>7} {'vramMB':>7}"
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['run_id']:<36} {r['profile']:<18} {r['status']:<6} "
            f"{r['real_fps']:>7} {r['real_p1_fps']:>6} {r['reported_fps']:>7} "
            f"{r.get('fv_displayed_fps', ''):>7} {r.get('fv_pcl_mean_ms', ''):>7} {r['vram_peak_mb']:>7}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m harness")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("inspect", help="Inspect Steam update status, runtime DLL, and UserSettings")
    sub.add_parser("import-history", help="Parse existing OneDrive benchmarkResults history")

    p_snap = sub.add_parser("snapshot", help="Snapshot current UserSettings and bin/x64 manifest")
    p_snap.add_argument("--tag", default="latest")

    p_dep = sub.add_parser("deploy", help="Deploy OptiScaler DLSS 5 + verified nvngx_dlssnr.dll")
    p_dep.add_argument("--stack", choices=["janblade", "wilsjo2"], default="janblade")
    p_dep.add_argument("--proxy", default="dxgi.dll")
    p_dep.add_argument("--no-nvfp4", action="store_true")

    sub.add_parser("restore", help="Remove deployed OptiScaler DLSS 5 files and restore stock bin/x64")

    p_apply = sub.add_parser("apply", help="Persistently apply a profile for live in-game visual testing")
    p_apply.add_argument("profile", help="Profile name in profiles/ or path to JSON")

    p_live = sub.add_parser("live-ab", help="Prepare shared settings + NRProfiles and run live F6/F7/F8/F10/F11 switcher")
    p_live.add_argument("--nr-profile", choices=list(NR_PROFILE_TEMPLATES.keys()), default="03 Combat Best - NVFP4 A75 Spatial")
    p_live.add_argument("--dlss", choices=["Quality", "Balanced", "Performance"], default="Balanced")
    p_live.add_argument("--start-off", action="store_true", help="Start with DLSS-NR disabled")
    p_live.add_argument("--no-prepare", action="store_true", help="Skip rewriting UserSettings/OptiScaler.ini")
    p_live.add_argument("--no-toast", action="store_true", help="Disable on-screen HUD toast")

    p_bench = sub.add_parser("benchmark", help="Run unattended Cyberpunk 2077 benchmark")
    p_bench.add_argument("--profile", required=True, help="Profile name in profiles/ or path to JSON")
    p_bench.add_argument("--campaign", default="stock")
    p_bench.add_argument("--repeat", type=int, default=1)
    p_bench.add_argument("--parsec", action="store_true", help="Route Cyberpunk onto a temporary Parsec 3440x1440 virtual display")
    p_bench.add_argument("--parsec-hz", type=int, default=144, help="Refresh rate for Parsec virtual display")
    p_bench.add_argument("--timeout", type=float, default=240.0)
    p_bench.add_argument("--allow-updating", action="store_true")
    p_bench.add_argument("--notes", default="")

    p_cmp = sub.add_parser("compare", help="Print comparison table from results.tsv")
    p_cmp.add_argument("--campaign", default=None)

    args = parser.parse_args(argv)
    return {
        "inspect": cmd_inspect,
        "import-history": cmd_import_history,
        "snapshot": cmd_snapshot,
        "deploy": cmd_deploy,
        "restore": cmd_restore,
        "apply": cmd_apply,
        "live-ab": cmd_live_ab,
        "benchmark": cmd_benchmark,
        "compare": cmd_compare,
    }[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
