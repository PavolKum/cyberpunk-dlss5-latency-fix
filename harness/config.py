"""Transactional UserSettings.json and OptiScaler.ini patcher with guaranteed restore."""
from __future__ import annotations

import configparser
import contextlib
import json
import shutil
from pathlib import Path
from typing import Any, Iterator

from .paths import CP2077_BIN_DIR, USER_SETTINGS_JSON


def read_user_settings(path: Path = USER_SETTINGS_JSON) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def get_option_snapshot(path: Path = USER_SETTINGS_JSON) -> dict[str, Any]:
    """Return a concise dict of key graphics/DLSS/RT/display settings from UserSettings.json."""
    keys = {
        "Resolution",
        "WindowMode",
        "VSync",
        "ReflexMode",
        "ResolutionScaling",
        "DLSS_BackendPreset",
        "DLSS",
        "DLSS_D",
        "DynamicResolutionScaling",
        "FrameGeneration",
        "DLSSFrameGen",
        "DLSS_MultiFrameGeneration",
        "DLSS_DynamicMultiFrameGeneration_TargetFPS",
        "RayTracing",
        "RayTracedPathTracing",
        "RayTracedLighting",
        "TextureQuality",
    }
    data = read_user_settings(path)
    out: dict[str, Any] = {}
    for grp in data.get("data", []):
        for opt in grp.get("options", []):
            name = opt.get("name")
            if name in keys:
                if "index" in opt:
                    out[name] = {"value": opt.get("value"), "index": opt.get("index")}
                else:
                    out[name] = opt.get("value")
    return out


def apply_user_settings_overrides(
    overrides: dict[str, Any],
    path: Path = USER_SETTINGS_JSON,
) -> dict[str, Any]:
    """Patch UserSettings.json in-place.

    Each override entry maps option `name` -> either:
      - primitive value (bool/int/float/str): for static string_list with `values`, index is auto-resolved
      - dict `{"value": ..., "index": ...}`: required for dynamic string_list options (is_dynamic=true)
    """
    if not overrides:
        return {}
    doc = read_user_settings(path)
    applied: dict[str, Any] = {}
    remaining = set(overrides.keys())

    for grp in doc.get("data", []):
        for opt in grp.get("options", []):
            name = opt.get("name")
            if name not in remaining:
                continue
            spec = overrides[name]
            opt_type = opt.get("type")
            if opt_type in ("string_list", "int_list"):
                if isinstance(spec, dict):
                    opt["value"] = int(spec["value"]) if opt_type == "int_list" else spec["value"]
                    if "index" in spec:
                        opt["index"] = int(spec["index"])
                else:
                    values = opt.get("values")
                    if values and spec in values:
                        opt["value"] = spec
                        opt["index"] = values.index(spec)
                    elif opt.get("is_dynamic"):
                        raise ValueError(
                            f"Dynamic {opt_type} option {name!r} requires explicit {{'value': ..., 'index': ...}}"
                        )
                    else:
                        raise ValueError(f"Invalid value {spec!r} for {name!r}; allowed={values}")
            else:
                opt["value"] = spec
            applied[name] = {"value": opt.get("value"), "index": opt.get("index")} if "index" in opt else opt.get("value")
            remaining.remove(name)

    if remaining:
        raise KeyError(f"Unknown UserSettings.json option(s): {sorted(remaining)}")

    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=4), encoding="utf-8")
    tmp.replace(path)
    return applied


def apply_optiscaler_ini_overrides(
    overrides: dict[str, dict[str, Any]],
    ini_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Patch OptiScaler.ini sections/keys preserving case."""
    if not overrides:
        return {}
    target = ini_path or (CP2077_BIN_DIR / "OptiScaler.ini")
    if not target.exists():
        raise FileNotFoundError(f"OptiScaler.ini not found at {target}")

    cp = configparser.RawConfigParser()
    cp.optionxform = str  # preserve exact key casing
    cp.read(target, encoding="utf-8")
    for section, kv in overrides.items():
        if not cp.has_section(section):
            cp.add_section(section)
        for k, v in kv.items():
            cp.set(section, k, str(v))
    with target.open("w", encoding="utf-8") as fh:
        cp.write(fh, space_around_delimiters=False)
    return overrides


@contextlib.contextmanager
def transactional_config(
    user_settings_overrides: dict[str, Any] | None = None,
    optiscaler_overrides: dict[str, dict[str, Any]] | None = None,
    user_settings_path: Path = USER_SETTINGS_JSON,
    optiscaler_ini_path: Path | None = None,
) -> Iterator[dict[str, Any]]:
    """Backup UserSettings.json (and OptiScaler.ini if used), apply overrides, and always restore."""
    us_backup = user_settings_path.with_suffix(".json.harness_bak")
    ini_target = optiscaler_ini_path or (CP2077_BIN_DIR / "OptiScaler.ini")
    ini_backup = ini_target.with_suffix(".ini.harness_bak")

    shutil.copy2(user_settings_path, us_backup)
    backed_up_ini = False
    if optiscaler_overrides and ini_target.exists():
        shutil.copy2(ini_target, ini_backup)
        backed_up_ini = True

    try:
        applied_us = apply_user_settings_overrides(user_settings_overrides or {}, user_settings_path)
        applied_ini = apply_optiscaler_ini_overrides(optiscaler_overrides or {}, ini_target) if optiscaler_overrides else {}
        yield {"user_settings": applied_us, "optiscaler": applied_ini}
    finally:
        if us_backup.exists():
            shutil.copy2(us_backup, user_settings_path)
            us_backup.unlink(missing_ok=True)
        if backed_up_ini and ini_backup.exists():
            shutil.copy2(ini_backup, ini_target)
            ini_backup.unlink(missing_ok=True)
