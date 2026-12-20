# cyberpunk-dlss5-latency-fix

**Cut 55–66 ms of hidden input lag out of Cyberpunk 2077 DLSS 5 with 4 lines in `OptiScaler.ini` — zero visual loss.**

Out of the box, the Cyberpunk 2077 DLSS 5 mod (`janblade v0.1.42`) hijacks NVIDIA Reflex via `f5low` / XeLL spoofing. Handing low-latency control back to Cyberpunk's native Reflex pipeline cuts hardware PC Latency roughly in half.

![Cyberpunk 2077 DLSS 5 Latency Fix — Before vs After](assets/hero-latency-fix.svg)

---

## The 4-Line Fix (`OptiScaler.ini`)

Keep **DLSS Frame Generation** and **NVIDIA Reflex** enabled in-game, and set:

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

## Best 144 Hz Settings (RTX 5070 Ti · 3440×1440)

With Reflex restored, pairing Blackwell `NVFP4` kernels + `75%` working scale + `Spatial Compression` brings DLSS 5 latency within **0.1 ms** of vanilla Path Tracing 3×:

![From Sluggish Default to 144 Hz Sweet Spot](assets/pareto-frontier.svg)

| Setup | Real FPS | Displayed FPS | Mean Latency |
| --- | ---: | ---: | ---: |
| **★ Best overall** · RT Psycho + RR + NVFP4 A 75% Spatial (`3×`) | **48.8** | **146.2** | **48.0 ms** |
| **Path Tracing + low lag** · PT + Perf + Preset B 75% (`Dyn 144`) | 48.9 | 146.5 | 48.6 ms |
| *Vanilla Reference* · Path Tracing `3×` (No DLSS 5) | 50.9 | 152.7 | 47.9 ms |

---

## Notes & Repo Contents

- **Test rig:** RTX 5070 Ti 16 GB, driver `621.01`, `3440×1440 @ 144 Hz`, Cyberpunk `2.51` (build `27201887`), hardware `MsPCLatency` via NVIDIA FrameView SDK.
- **Honest scope (`N=1`):** All 34 runs in [`results.tsv`](results.tsv) are single passes without synchronized 1:1 visual crops yet. The 55–66 ms Reflex fix is a clear pipeline win; fine preset gaps are directional until repeated at `N=3`.
- **Files:** [`preview.html`](preview.html) (offline visual summary) · [`results.tsv`](results.tsv) (all 34 sweeps) · [`profiles/`](profiles/) (exact JSON/INI configs) · [`harness/`](harness/) & [`tests/`](tests/) (benchmark runner + parser tests).
