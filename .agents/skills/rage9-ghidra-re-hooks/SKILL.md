---
name: rage9-ghidra-re-hooks
description: >-
  Reverse engineer large Xbox/RAGE 9 PE binaries on low-RAM Windows machines
  using Python/Capstone discovery plus targeted Ghidra 12 Headless C
  decompilation, and turn verified RVAs into safe in-memory HLE runtime hooks
  in VIctory. Use when locating engine globals, viewport/population flags,
  spin-wait loops, VFS entrypoints, or spawner queues.
---

# Low-RAM Ghidra Headless RE & Safe RAGE 9 HLE Hooks

Decompile exact RAGE 9 functions in `~11 s` using `< 3 GiB` RAM (even on an
8 GB RAM Windows host) and ship safe, byte-verified runtime hooks in
`victory-hle` without ever modifying game files on disk.

## Two-Stage Reverse Engineering Workflow

Running full auto-analysis on a `~120 MB` Xbox executable exhausts 8 GB RAM.
Use a fast two-stage pipeline instead:

### Stage 1 — Fast Static Discovery (`< 2 s`, Python + `pefile` / `capstone`)

1. Scan `.rdata` for diagnostic strings, config paths (e.g., `visualsettings`,
   `Subrender`, `AsyncVehicleSpawner`), magic constants (`RSC8`/`PSIN`), or
   known float literals.
2. Locate RIP-relative `LEA` / `MOV` / `CALL` xrefs in `.text` to get candidate
   function RVAs without loading the whole binary into a GUI disassembler.

### Stage 2 — Targeted Ghidra Headless C Decompilation (`~11 s`, `< 3 GiB` RAM)

> **Windows Note:** `rea-agents`'s bundled Ghidra provider reports
> `unsupported_host` on `win32 x64`. Run native **Ghidra 12.1.4+ Headless**
> (`analyzeHeadless.bat`) directly with `MAXMEM=3G` and `-noanalysis`.

1. **One-time project import (no auto-analysis):**
   ```powershell
   $env:MAXMEM = "3G"
   & "<GHIDRA_DIR>\support\analyzeHeadless.bat" "<PROJ_DIR>" "<PROJ_NAME>" `
       -import "<GAME_EXE>" -noanalysis
   ```
2. **Targeted decompilation on demand (~11 s per batch):**
   Run [DecompileRvas.java](./scripts/DecompileRvas.java), which disassembles
   and decompiles ONLY the requested RVAs plus their 1-hop direct callees:
   ```powershell
   $env:MAXMEM = "3G"
   & "<GHIDRA_DIR>\support\analyzeHeadless.bat" "<PROJ_DIR>" "<PROJ_NAME>" `
       -process "<GAME_EXE_BASENAME>" -noanalysis `
       -scriptPath "<PATH_TO_SKILL>\scripts" `
       -postScript DecompileRvas.java "<OUT_C_FILE>" 0x00968480 0x015e0750
   ```
3. Read the generated `.c` output to confirm exact calling conventions, struct
   offsets, memory layouts, locks, and cleanup epilogues before writing any
   hook.

## Safe Runtime Hook Engineering Rules

Consult [rage9-hook-patterns.md](./references/rage9-hook-patterns.md) for
proven RAGE 9 (`1.0.2.1`) patterns (VFS overlay, deterministic config merge,
viewport/population culling, spin-cap, and main-thread spawner enqueue).

1. **Never patch game binaries or `.rpf` files on disk:** Apply all patches
   in-memory inside `victory-hle` after image load.
2. **Strict byte verification (fail-safe no-op):** Before writing a single byte
   or detour at an RVA, assert the exact expected original bytes at that RVA.
   If the bytes do not match (different title or update build), log a warning
   and skip the hook cleanly.
3. **Prefer native engine flags & caps over fragile mid-function detours:**
   Zeroing native engine feature flags (e.g., secondary viewport toggles) or
   clamping existing loop/spawner counters (e.g., `sysLightSemaphore::WaitSlow`
   spin cap) triggers the engine's own teardown paths cleanly.
4. **Hook on the right thread:** Engine pools and async spawners are NOT
   thread-safe from arbitrary VIctory threads. Enqueue work (e.g., from an
   overlay menu) into a lock-free command queue and drain it inside a verified
   main-simulation-thread tick hook (such as `ProcessVehicleSpawnQueue`).
5. **Mirror cleanup epilogues identically:** When calling internal engine
   constructors/enqueue routines, replicate the exact cleanup functions shown
   by Ghidra's decompiled epilogue to prevent leaks or double-frees.
6. **Wire `KEPT` allowlist & TDD unit tests:**
   - Register every new `VICTORY_*` env var in `apps/victory/src/play.rs`
     (`KEPT`) so the runner preserves it.
   - Write `victory-hle` unit tests verifying byte-pattern matching, bounds
     clamping, and parsing (`cargo test -p victory-hle --lib --jobs 2`), then
     validate visually in live gameplay with `victory-bench-ab`.
