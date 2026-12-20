# cyberpunk-dlss5-latency-fix

**Cut 55–66 ms of hidden input lag out of Cyberpunk 2077 DLSS 5 with 4 lines in `OptiScaler.ini` — zero visual loss.**

If the Cyberpunk 2077 DLSS 5 Neural Rendering mod (`janblade v0.1.42`) feels strangely heavy on an RTX 50-series GPU even at 140+ FPS, it's not Neural Rendering alone. Out of the box, OptiScaler hijacks NVIDIA Reflex through `f5low` / XeLL spoofing. Handing low-latency control back to Cyberpunk's native Reflex pipeline cuts hardware PC Latency roughly in half.

![Cyberpunk 2077 DLSS 5 Latency Fix — Before vs After](assets/hero-latency-fix.svg)

---

## The 4-Line Fix (`OptiScaler.ini`)

Keep **DLSS Frame Generation** and **NVIDIA Reflex** enabled in Cyberpunk's in-game menu, and set these four keys:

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

## Why it happens

![Why Default OptiScaler.ini Adds 55–66 ms of Input Lag](assets/pipeline-fix.svg)

---

## Best 144 Hz Playable Setups (RTX 5070 Ti · 3440×1440)

Once Reflex is fixed, pairing Blackwell `NVFP4` kernels with `75%` working scale and `Spatial Compression` (or NVIDIA `Preset B 75%`) cuts DLSS 5's added GPU frame time by **up to 63.5%** (`+10.7 ms → +3.9 ms`) and brings full DLSS 5 gameplay right next to vanilla Path Tracing 3× latency:

![Optimization Frontier — Hardware PC Latency vs Real FPS](assets/pareto-frontier.svg)

| Setup | Real FPS | Displayed FPS | Mean Latency | P95 Latency |
| --- | ---: | ---: | ---: | ---: |
| **Default INI** · Path Tracing + Preset A 100% (FG Off) | 38.1 | 38.1 | 118.3 ms | 129 ms |
| **Fixed INI** · Path Tracing + Preset A 100% (FG Off) | 37.5 | 37.5 | **52.1 ms** *(−66.2 ms)* | 57 ms |
| **Default INI** · Path Tracing + Preset A 100% (Dyn 144) | 31.4 | 140.2 | 127.8 ms | 150 ms |
| **Fixed INI** · Path Tracing + Preset A 100% (Dyn 144) | 30.8 | **154.0** *(+13.8)* | **72.2 ms** *(−55.6 ms)* | 89 ms |
| **★ Best 144 Hz** · RT Psycho + RR + NVFP4 A 75% Spatial 3× | **48.8** | **146.2** | **48.0 ms** | 59 ms |
| **PT + Preset B** · Path Tracing + Perf + Preset B 75% Dyn 144 | 48.9 | 146.5 | 48.6 ms | 59 ms |
| *Vanilla Reference* · Path Tracing 3× (No DLSS 5) | 50.9 | 152.7 | 47.9 ms | 58 ms |

---

## Test Rig & Honest Caveats

- **Hardware & build:** RTX 5070 Ti 16 GB (driver `621.01`), `3440×1440 @ 144 Hz` Borderless, Cyberpunk 2077 `v2.51` (Steam build `27201887`), `janblade v0.1.42`, measured with NVIDIA FrameView SDK (`FvSDK_x64.dll` hardware `MsPCLatency`) + Cyberpunk `frames.csv`.
- **Single-run sweeps (`N=1`):** All 34 rows in [`results.tsv`](results.tsv) are single benchmark passes. The 55–66 ms Reflex fix is a clear pipeline difference; sub-2 ms gaps between tuning presets are directional until repeated at `N=3`.
- **No blind image-quality crops yet:** Visual trade-offs between Preset A 100%, NVFP4 75% Spatial, and Preset B 75% are not yet scored with synchronized 1:1 crops.

---

## What's in This Repo

- [`preview.html`](preview.html) — Standalone offline dark-mode summary & interactive chart.
- [`results.tsv`](results.tsv) — Full telemetry for all 34 sweeps (`MsPCLatency`, real/displayed FPS, 1% lows, VRAM, power, temps).
- [`profiles/`](profiles/) — Exact JSON game settings + OptiScaler INI overrides for every tested config.
- [`harness/`](harness/) & [`tests/`](tests/) — Python benchmark runner, FrameView SDK latency reader, and parser tests (`python -m pytest tests/ -q`).
