"""Parse Steam's appmanifest_1091500.acf to check build ID and update state."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .paths import STEAM_MANIFEST

_KV_RE = re.compile(r'^\s*"([^"]+)"\s+"([^"]*)"\s*$')


@dataclass(frozen=True)
class SteamAppState:
    appid: str
    name: str
    state_flags: int
    build_id: str
    target_build_id: str
    bytes_to_download: int
    bytes_downloaded: int
    bytes_to_stage: int
    bytes_staged: int

    @property
    def is_updating(self) -> bool:
        # Steam StateFlags == 4 means FullyInstalled with no pending update/staging/download.
        if self.state_flags != 4:
            return True
        if self.target_build_id and self.target_build_id != "0" and self.target_build_id != self.build_id:
            return True
        if self.bytes_to_download > 0 and self.bytes_downloaded < self.bytes_to_download:
            return True
        if self.bytes_to_stage > 0 and self.bytes_staged < self.bytes_to_stage:
            return True
        return False

    @property
    def download_pct(self) -> float:
        if self.bytes_to_download <= 0:
            return 100.0
        return 100.0 * self.bytes_downloaded / self.bytes_to_download

    @property
    def stage_pct(self) -> float:
        if self.bytes_to_stage <= 0:
            return 100.0
        return 100.0 * self.bytes_staged / self.bytes_to_stage


def read_steam_state(manifest_path: Path = STEAM_MANIFEST) -> SteamAppState:
    """Parse top-level keys of a Steam VDF/ACF appmanifest."""
    text = manifest_path.read_text(encoding="utf-8", errors="replace")
    top: dict[str, str] = {}
    depth = 0
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "{":
            depth += 1
            continue
        if stripped == "}":
            depth -= 1
            continue
        if depth == 1:
            m = _KV_RE.match(line)
            if m:
                top[m.group(1)] = m.group(2)

    return SteamAppState(
        appid=top.get("appid", ""),
        name=top.get("name", ""),
        state_flags=int(top.get("StateFlags", "0") or 0),
        build_id=top.get("buildid", ""),
        target_build_id=top.get("TargetBuildID", ""),
        bytes_to_download=int(top.get("BytesToDownload", "0") or 0),
        bytes_downloaded=int(top.get("BytesDownloaded", "0") or 0),
        bytes_to_stage=int(top.get("BytesToStage", "0") or 0),
        bytes_staged=int(top.get("BytesStaged", "0") or 0),
    )
