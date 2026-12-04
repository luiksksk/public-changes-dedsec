---
name: victory-bench-ab
description: >-
  Run reproducible, hardware-safe A/B benchmarks and visual acceptance checks on
  VIctory compatibility-layer builds. Use when testing performance, frametime,
  RAM/VRAM/pagefile impact, or promoting a candidate victory.exe binary.
---

# VIctory Controlled A/B Benchmarking & Visual Acceptance

Run single-variable A/B tests on real GPU hardware without corrupting reference
binaries, original saves, or host memory stability (including 8 GB RAM machines).

## Non-Negotiable Safety Guardrails

1. **Preserve references untouched:** Never modify the original game directory,
   original saves, or the promoted reference `victory.exe`. Always stage new
   builds into a separate candidate directory (e.g., `bin-cand/victory.exe`) and
   promote only after both metric and visual gates pass.
2. **One GPU instance at a time:** Confirm zero `victory.exe` processes are
   running before starting a run. Do not run Cargo builds, Ghidra, or heavy I/O
   in parallel with a benchmark.
3. **Host memory safety floor:** Enforce a free-RAM watchdog margin of at least
   `1024 MiB` (`--margem-memoria-mib 1024` or equivalent monitor) and check
   starting free RAM + `Win32_PageFileUsage` before launching. On 8 GB hosts,
   pause if another app leaves `< 2.5 GiB` free before boot.
4. **Isolate profile & warm shader cache per run:** Clone the staged save
   profile and seed shader cache into a fresh per-run directory so shader
   compilations or save writes never bleed across A/B runs. Clean temporary
   per-run cache copies after archiving logs.
5. **No diagnostic flags in final numbers:** Profiling toggles such as
   `VICTORY_PROCESS_MEMORY=1`, `VICTORY_CARD_METER=1`, `VICTORY_SPIKE_LOG=1`,
   `VICTORY_SUBMISSION_TIMING=1`, `VICTORY_UNIFIED_STATS=1`, or
   `VICTORY_CITIZEN_LOG=data` distort CPU frametimes. Use them only for
   diagnosis; strip them completely before recording final A/B benchmarks.

## A/B Procedure

1. **Record provenance:** Capture `git rev-parse HEAD`, `git status --short`,
   candidate binary `SHA-256`, exact `VICTORY_*` environment dictionary, scene
   name, duration (typically `190–200 s` to cover boot + 3D steady state), and
   starting free RAM / commit / pagefile into a per-run `manifesto.json`.
2. **Change one hypothesis at a time:** Clone the baseline run's `VICTORY_*`
   env verbatim and override only the single flag or binary under test.
3. **Run fixed-duration scenes:** Use deterministic key scripts (boot menus +
   standardized movement bursts) across **two distinct scenes** before final
   promotion:
   - **Open World** (streaming, vehicle/world LOD, high draw variance)
   - **Interior / Prison** (cutscene-to-gameplay transition, characters, hair,
     window alpha/mesh, tight framing)
4. **Parse structured metrics:** Run [parse_victory_bench.py](./scripts/parse_victory_bench.py)
   against the baseline and candidate run folders:
   ```powershell
   python .agents/skills/victory-bench-ab/scripts/parse_victory_bench.py <baseline_dir> <candidate_dir>
   ```
   > Never scrape raw floats blindly from `frame times:` lines — each line
   > summarizes 1 second (`N frames, median X ms, p95 Y, p99 Z, longest W; A over 50 ms, B over 100 ms`).
   > Always parse structured fields across fixed steady-state windows (`60s: -63..-3`
   > and `30s: -33..-3`, excluding shutdown frames) and strip ANSI escape codes
   > before matching `victory_gpu::host:` lines.
5. **Inspect visual captures:** *"A diagnostic color, a compiled shader, and a
   presented frame answer different questions."* Open the last 3 gameplay
   captures (`pw-*.jpg` / `frame-*.png`) and verify:
   - Clean geometry (no stretched/exploding vertices or missing meshes)
   - Clean lighting/reflections (no magenta/neon glitter spikes or black 3D)
   - Readable HUD/prompts, `DROP 0`, and smooth frametime graph
   - Matches the same camera/scene phase as the baseline

## Promotion & Acceptance Gate

Promote a candidate binary ONLY when ALL of the following hold on both scenes
with zero diagnostic flags:

- `codigo == 0` and `parada_memoria == None` (never hit the `1024 MiB` floor)
- `0` working-set trims during steady 3D (`in_3d=true`)
- FPS (`60s` and `30s`), median, `p95`, `>100 ms` spike rate, or RAM/pagefile
  measurably improved (or neutral where expected for a bugfix) without regressing
  the other scene
- Visual inspection of captured gameplay frames passes with zero artifacts
- Candidate `SHA-256` matches the promoted binary after copy, and the reference
  binary `SHA-256` remains unchanged
