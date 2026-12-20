# Fix 55–66 ms of Hidden Input Lag in Cyberpunk 2077 DLSS 5 (OptiScaler INI Fix)

If the Cyberpunk 2077 DLSS 5 Neural Rendering mod (`janblade v0.1.42`) feels sluggish on an RTX 50-series GPU even at 140+ FPS, it's not Neural Rendering alone — **the default `OptiScaler.ini` hijacks NVIDIA Reflex**.

Out of the box, OptiScaler routes low-latency hooks through `f5low` / XeLL spoofing instead of Cyberpunk's native Reflex pipeline. Switching four lines back to native game Reflex cuts hardware PC Latency roughly in half with **zero visual change**.

---

## The 4-Line Fix (`OptiScaler.ini`)

Keep native **DLSS Frame Generation** and **NVIDIA Reflex** enabled in Cyberpunk's in-game menu, and set:

```ini
[FrameGen]
FGInput=nofg
FGOutput=nofg

[XeFG]
LowLatencyOutput=reflex

[Framerate]
LowLatencyInput=game

[Spoofing]
StreamlineSpoofing=false
```

---

## Before vs. After (Same Preset A 100% Visuals)

Measured on an **RTX 5070 Ti 16 GB** (`3440×1440 @ 144 Hz`, Cyberpunk `2.51`, Path Tracing ON, Balanced `Transformer 2`, hardware `MsPCLatency` via NVIDIA FrameView SDK):

| Mode | Default INI Latency | Fixed INI Latency | Improvement |
|---|---:|---:|---:|
| **Frame Gen Off** | 118.3 ms (P95 129) | **52.1 ms** (P95 57) | **−66.2 ms** (2.3× faster) |
| **Dynamic MFG 144** | 127.8 ms (P95 150) | **72.2 ms** (P95 89) | **−55.6 ms** & **+13.8 disp FPS** (140 → 154) |

---

## Best 144 Hz Playable Settings (RTX 5070 Ti)

Once Reflex is fixed, tuning the Neural Rendering cost (`NVFP4` Blackwell kernels + `75%` working scale + `Spatial Compression`) cuts DLSS 5's added GPU frame time by **up to 63.5%** (`+10.7 ms → +3.9 ms` on Preset B 75%).

Three clean setups that stay responsive at 144 Hz:

- **Best overall feel (combat-first):** `RT Psycho + Ray Reconstruction`, DLSS Balanced (`Transformer 2`), Fixed `3×` MFG, `NVFP4 Preset A · 75% · Spatial` → **48.8 real / 146 displayed FPS · 48.0 ms latency** (within `0.1 ms` of vanilla Path Tracing 3×).
- **Path Tracing + lowest latency:** `Path Tracing`, DLSS Performance (`Transformer 2`), Dynamic 144 MFG, `NVIDIA Preset B · 75%` → **48.9 real / 146 displayed FPS · 48.6 ms latency**.
- **Path Tracing + Preset A look:** `Path Tracing`, DLSS Performance (`Transformer 2`), Fixed `3×` MFG, `NVFP4 Preset A · 75% · Spatial` → **45.4 real / 136 displayed FPS · 50.9 ms latency**.

---

## Test Rig & Honest Caveats

- **Stack:** RTX 5070 Ti 16 GB, driver `621.01`, `3440×1440 @ 144 Hz` Borderless, Cyberpunk 2077 `v2.51` (Steam build `27201887`), `janblade v0.1.42`.
- **Single-run data (N=1):** All 34 sweeps in `results.tsv` are single benchmark runs. The 55–66 ms Reflex fix is a clear pipeline difference; sub-2 ms differences between tuning presets are directional until repeated at N=3.
- **No blind image-quality crops yet:** Visual differences between Preset A 100%, NVFP4 75% Spatial, and Preset B 75% are not yet scored with synchronized 1:1 crops.

---

## What's in This Repo

- `preview.html` — Offline dark-mode summary & interactive latency vs. FPS scatter chart.
- `results.tsv` — Raw telemetry for all 34 single-run sweeps (`FvSDK_x64.dll` hardware `MsPCLatency`, CDPR `frames.csv`, `nvidia-smi`).
- `profiles/` — Exact JSON settings + OptiScaler INI overrides for every tested configuration.
- `harness/` — Python benchmark runner, FrameView SDK latency reader, and CDPR `frames.csv` parser.
- `tests/` — Unit tests for the benchmark parser (`python -m pytest tests/ -q`).
