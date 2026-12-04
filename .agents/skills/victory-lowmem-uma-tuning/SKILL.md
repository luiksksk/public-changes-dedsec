---
name: victory-lowmem-uma-tuning
description: >-
  Configure and debug 8 GB physical RAM survivability, working-set watchdog
  trimming, pagefile/commit pressure, small-texture heaps, and Unified Memory
  Architecture (UMA) copy-back reduction in VIctory. Use when fixing OOM stops,
  loading-screen RAM dips, shared-VRAM spill, or GPU-to-CPU copy-back overhead.
---

# VIctory Low-RAM (8 GB) & UMA Copy-Back Tuning

Keep a ~14 GiB-commit console title stable on an 8 GB physical RAM host with
zero 3D working-set trim stutters while cutting redundant GPU-to-CPU copy-back.

## 1. Two-Phase Working-Set Watchdog (`victory-gpu/src/resource.rs`)

Loading bursts on 8 GB hosts allocate gigabytes in seconds before 3D begins,
whereas steady 3D gameplay must NEVER be trimmed aggressively (trimming in 3D
causes severe page-fault stutters).

- **Phase A — Loading (`!in_3d`) or Critical 3D Emergency (`free < 1250 MiB`):**
  - Use fast trim cadence (`<= 450 ms`, watchdog thread at
    `THREAD_PRIORITY_ABOVE_NORMAL` with `250 ms` sleep).
  - **Critical lock ordering:** Always invoke `empty_working_set()` **BEFORE**
    acquiring pool mutexes (`free_all_spares`), otherwise a blocked submit/pool
    lock starves the watchdog and lets free RAM fall below the `1024 MiB` floor.
- **Phase B — Normal 3D Gameplay (`in_3d && free >= 1250 MiB`):**
  - Enforce a long cooldown (`>= 30 s`) and set `VICTORY_WS_TRIM_3D_MB=1400`
    (with `VICTORY_WS_TRIM_MB=3600`, `VICTORY_WS_TRIM_COOLDOWN_S=2`,
    `VICTORY_WS_TRIM_WATCHDOG=1`). Target: **`0` trims in 3D**.

## 2. Avoid 8 GB Host Traps

- **Residency permanent-pressure trap (`residency.rs`):** On hosts with
  `<= 10 GiB` physical RAM, standard `2.5 GiB` free thresholds keep memory
  pressure permanently tripped. Use scaled thresholds (`<= 1280 MiB` RAM /
  `<= 1536 MiB` commit to enter; `>= 1920 / 2304 MiB` to clear).
- **Launcher auto-trim bug:** Never hardcode `free_gb < 5.0` for periodic
  `EmptyWorkingSet` — on 8 GB RAM that triggers every interval forever. Gate
  external trims to strict emergency levels (`< 1.25 GiB` in Potato).
- **NVMe sparse page files (`xmem.rs`):** Pass an explicit NVMe directory to
  `VICTORY_XMEM_PAGE_FILES=<nvme_dir>` (created with `FILE_FLAG_DELETE_ON_CLOSE`
  so zero bytes remain after exit). Never place `xmem-pages` on a SATA SSD.
- **Shift spill from Shared RAM to Dedicated VRAM:** On 12 GB GPUs, raise
  `VICTORY_WINDOWS_BAR_MB=3584` (with `VICTORY_CARD_CPU_FILE=0`,
  `VICTORY_CARD_CPU_HEAP=1`) so buffers stay in dedicated VRAM instead of
  spilling into `shared VRAM` (host RAM).
- **Small-texture heaps & mip caps:** Enable `VICTORY_POOL_SMALL=1` (`8/16 MiB`
  small-texture blocks) and `VICTORY_TEXTURE_MAX=16` +
  `VICTORY_TEXTURE_MIN_LOD=cap` (cutting past `first_tail_mip` down to `4 KiB`
  for ultra-low-RAM modes).
- **Note on unit tests on 8 GB hosts:** `victory-gpu::pool::tests` has 3
  pre-existing unit tests that assume `tiny_host_ram() == false` (expecting 64
  spares instead of 0). Do not hide or alter those assertions silently; report
  them explicitly when running on 8 GB hosts.

## 3. UMA Copy-Back Audit & Reduction (`xmem.rs` + `VICTORY_UNIFIED_BACK`)

Console titles assume Unified Memory (CPU and GPU share physical RAM). On PC,
VIctory must copy GPU-written memory back to CPU mirrors unless the memory's
cache/protection class proves it is safe to skip or alias.

1. **Measure first with `VICTORY_UNIFIED_STATS=1`:**
   - Run a short diagnostic capture (never a final benchmark) and inspect the
     per-class copy-back breakdown (`wc`, `coherent`, `unknown`, `cpu-only`)
     and the exact address ranges dominating MB/frame.
2. **Audit `XMemAllocDefault::virtual_alloc` (`victory-hle/src/modules/xmem.rs`):**
   - Passing hardcoded `PAGE_READWRITE` erases console memory attributes and
     forces huge regions (e.g., `157 MiB` of `mem_type=1` write-combined and
     `1.7 MiB` of `mem_type=3` coherent) into conservative copy-back.
   - Map **only verified** memory types via a tested helper
     `xmem_attr_protect(attributes: u64) -> u32`:
     - `mem_type == 1` (WC) -> `PAGE_READWRITE | PAGE_WRITECOMBINE | PAGE_GRAPHICS_READWRITE` (`0x2404`)
     - `mem_type == 3` (coherent) -> `PAGE_READWRITE | PAGE_GRAPHICS_READWRITE | PAGE_GRAPHICS_COHERENT` (`0x22004`)
     - All unverified types (e.g., `7`, `9`, `10`) -> conservative `PAGE_READWRITE` fallback.
3. **Eliminate placeholder `cpu-only` misclassifications:**
   - Large GPU placeholder pools (e.g., `0x500000000`, `16 GiB`) can retain
     initial protection `0x801` and generate `230–256 MB/frame` (`~87%` of all
     copy-back) classified as `cpu-only`.
   - Test `VICTORY_UNIFIED_BACK=wc,coherent,unknown` (keeping
     `VICTORY_UNIFIED_ALIAS=1`) via A/B benchmark and **verify visually** in
     both Open World and Prison scenes that lighting, skinning, particles, and
     UI show zero corruption.

## Verification Checklist

- Confirm `parada_memoria == None`, `ram_livre_min_mib >= 1500` on Open World
  and Prison, `ws_3d_trims == 0`, and lower `pf_cur_max` / `private_max_mib`.
- Confirm `copying back` ms/frame drops in `victory_gpu::host:` telemetry
  (remove `VICTORY_UNIFIED_STATS` before measuring).
- Confirm unit tests for `xmem_attr_protect` and `effective_ws_trim_cooldown_ms`
  pass before building the candidate binary.
