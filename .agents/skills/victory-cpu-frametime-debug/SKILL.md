---
name: victory-cpu-frametime-debug
description: >-
  Diagnose and fix CPU bottlenecks, submission thread stalls, and frametime
  spikes in VIctory without guessing. Use when investigating low FPS, red
  sawtooth frametime graphs, 1% low drops, high CPU usage, or shader/list
  translation overhead on PC CPUs (especially 6C/12T).
---

# VIctory CPU & Frametime Spike Debugging

Identify the exact subsystem causing CPU saturation or frametime spikes before
editing code, and avoid repeating optimizations already proven to regress.

## Step 1 — Isolate the Bottleneck (Never Guess)

1. Run a **diagnostic probe** (separate from final A/B benchmarks) with
   targeted telemetry:
   - `VICTORY_SPIKE_LOG=1` + `VICTORY_SUBMISSION_TIMING=1` for per-stage
     submission, `THIN`, `TEXPASS`, and `REFRESH` stalls.
   - `VICTORY_UNIFIED_STATS=1` to inspect GPU->CPU copy-back volume by memory
     class (`wc`, `coherent`, `unknown`, `cpu-only`).
2. Read the final steady-state telemetry block in `console.log` for five core
   numbers:
   - **GPU busy % vs CPU submit:** `the card's clock per frame: nothing of ours queued X ms`
     — if the card is `< 75%` busy, the game is CPU-bound; reducing GPU load
     will increase CPU load further (toward `VICTORY_FPS_MAX`) rather than make
     the CPU idle.
   - **Single-thread bottleneck (`victory-async-submit`):** `preparing per frame`
     (`asking the write watch`, `lists' steps` / `refreshes`, `copies in the card's memory`,
     `sending the lists`, `after the sending`).
   - **Multi-thread command translation (`VICTORY_THIN`):** `list calls translated ... in X ms (all threads)`.
   - **Mid-gameplay shader/PSO compilation:** `shader translated ... ms=` (watch
     for `-mask` pixel variants taking `100–800+ ms`) and `host pipeline library saved bytes=...`
     (periodic ~200 MB `Serialize()` stalls).
   - **Page faults & trims:** `pf_delta=` on `[SPIKE:*]` lines and `trimmed process working set ... in_3d=true`.
3. Cross-check against the empirically measured Top-20 CPU hotspot map in
   [cpu-hotspots-map.md](./references/cpu-hotspots-map.md) (backed by Stage 2
   LLVM PGO profile counts across `339.4B` gameplay executions).

## Step 2 — Check Known Root Causes First

Before writing new Rust code, verify these already-solved high-impact traps:

| Symptom | Root Cause | Proven Fix |
|---|---|---|
| Metronomic `300–375 ms` `[SPIKE:REFRESH]` every few seconds | `VICTORY_XMEM_PAGE_FILES=1` placing sparse files on a SATA SSD | Route `VICTORY_XMEM_PAGE_FILES=<nvme_dir>` onto an NVMe drive (`33×` spike reduction) |
| `[SPIKE:TEXPASS]` totaling `40+ s/min` across 3 threads | Concurrent speculative `heap_textures` passes convoying on locks | Single-flight guard + `VICTORY_HEAP_RECHECK=0`, `TEXTURE_CATCHUP=0`, `TEXTURE_SAME=0`, `TEXSPK_PASS_MS=2`, `TEXTURE_STAGE_MS=2` |
| Periodic freeze every `~40 s` on 8 GB hosts | Launcher RAM trimmer checking `free_g < 5.0` (always true on 8 GB) | Gate auto-trim strictly to emergency thresholds (`< 1.25 GiB` in Potato) |
| `VICTORY_WAIT_RESIDENT` stalls up to `530 ms` | Synchronous residency waits on buffers + tiny staging pools | `VICTORY_WAIT_RESIDENT=textures`, `RESIDENCY_HIGH=1`, `SEND_BAR=0`, `SEND_SPARE_MB=96`, `BUFFER_POOL=1` (`48 MiB`) |
| `COMPILING SHADERS` banner spiking CPU while driving | Unseen world/vehicle/bridge RDNA2 shaders (`-mask` variants up to `820 ms`) + `210 MB` library saves | Warm cache on representative scenes; keep `VICTORY_D3D12_BACKGROUND=0` on `<= 6` cores so driver doesn't spawn 12 extra compiler threads |
| High CPU spinning in RAGE 9 locks | `sysLightSemaphore::WaitSlow` busy-spinning across 6 cores | `VICTORY_RAGE_SPIN_CAP=64`, `VICTORY_STARTUP_PRIORITIES=1`, `VICTORY_TITLE_AFFINITY=free` |

## Step 3 — Do NOT Repeat Rejected Hypotheses

These ideas look good on paper and were empirically **rejected** via controlled
A/B tests on 6C/12T + RTX 3060:

- **Over-threading workers on 6C/12T:** `THIN_THREADS=6` or `LAND_THREADS=6`
  saturates physical cores via SMT contention (`+37 ms` CPU in `land::merge`,
  `340–440 ms` thin stalls). Keep the proven 6C/12T sweet spot:
  `THIN_THREADS=4`, `WIDE_THREADS=4`, `LAND_THREADS=3`, `PIPELINE_WORKERS=2`,
  `DSTORAGE_WORKERS=4`.
- **`VICTORY_SUBMIT_FRAMES=2`:** Regressed `waiting for flights` by `+10–11 ms`
  and hurt p50 FPS. Keep `1`.
- **`VICTORY_HEAP_HOOKS=1` (`exp49`):** Regressed frametime on the measured
  stack; rejected.
- **Promoting unaligned `raw_twins` to `shadow::exact`:** Multiplied
  `shared_buffer` creation `10×` (`1.4k -> 13.8k`), exhausted RAM, and broke
  intra-submission UAV->SRV coherence (dark visual corruption on characters).
- **Starting `begin_sync_heaps()` before `card_steps`:** Added `+4.4 ms` of
  6-core contention.
- **Leaving `VICTORY_PROCESS_MEMORY=1` on in gameplay:** Costs `~550 ms` every
  5 seconds polling process memory stats. Always set `0` for real play and
  final benchmarks.

## Step 4 — Implement, Test, and Verify Cleanly

1. Write a focused unit test covering the exact bug or hotpath invariant first
   (TDD), keeping the diff minimal.
2. Check `apps/victory/src/play.rs` (`KEPT` allowlist) whenever introducing a
   new `VICTORY_*` environment variable so the launcher/runner forwards it.
3. Strip all diagnostic flags and verify with the `victory-bench-ab` skill in
   both Open World and Interior/Prison scenes.
