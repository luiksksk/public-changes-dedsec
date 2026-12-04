---
name: victory-pgo-llvm-build
description: >-
  Build genuine two-stage LLVM Profile-Guided Optimization (PGO) binaries of
  VIctory on Windows while avoiding silent LLVM version mismatches and 0-byte
  or build.rs-only .profraw traps. Use when producing a release or turbo PGO
  victory.exe candidate for promotion.
---

# Genuine Stage 2 LLVM PGO Builds for VIctory (Windows)

Build real gameplay-guided PGO binaries (`>100B` execution counts across
`40k+` functions) and avoid the two silent failure modes that produce "fake PGO"
on Windows.

## Critical Traps to Avoid

1. **Silent LLVM / Toolchain Version Mismatch:**
   - `rust-toolchain.toml` may pin an older `rustc` (e.g., `1.98.1` / LLVM 22)
     while your `llvm-profdata.exe` comes from `+stable` (e.g., `1.100.0` /
     LLVM 23, `.profdata` format v11). Mixing them causes LLVM to silently
     discard the profile with format warnings.
   - **Rule:** Always check `rustc +stable --version --verbose` and locate the
     exact matching `llvm-profdata.exe` inside the SAME sysroot
     (`rustc +stable --print sysroot`). Use the exact same toolchain for Stage 1
     AND Stage 2.
2. **0-Byte `.profraw` on Exit & Truncated `%c` Mode:**
   - `victory.exe` terminates via paths that skip CRT `atexit` profile
     flushing, leaving `0-byte` `.profraw` files even on `--version` — and
     previous `merged.profdata` archives can accidentally contain ONLY
     `build.rs` compile-time profiles!
   - Continuous mode (`%c` in `LLVM_PROFILE_FILE`) without counter relocation
     produces truncated/corrupt profiles on Windows.
   - **Proven Solution:** Add a **temporary** periodic flush thread in
     `apps/victory/src/main.rs` during Stage 1 ONLY, calling LLVM's runtime
     symbol `extern "C" { fn __llvm_profile_write_file() -> i32; }` every
     `20 s` (guarded by `#[cfg(feature = "...")]` or reverted cleanly with
     `git checkout -- apps/victory/src/main.rs` BEFORE Stage 2!).

## Step-by-Step Procedure

See [pgo-commands.md](./references/pgo-commands.md) for exact Windows
PowerShell 5.1 commands.

1. **Verify clean source & matching toolchain:**
   - Confirm `git status` is clean in the VIctory repo before adding the
     temporary Stage 1 flush thread.
   - Confirm `rustc +stable --version --verbose` matches the `llvm-profdata.exe`
     from `rustc +stable --print sysroot`.
2. **Build Stage 1 (Instrumented):**
   - Temporarily add the 20 s `__llvm_profile_write_file()` flush thread in
     `apps/victory/src/main.rs`.
   - Compile into an isolated `CARGO_TARGET_DIR=<lab>/target-pgo` with
     `RUSTFLAGS="-C target-cpu=x86-64-v3 -C profile-generate=<lab>/pgo-data"`
     and `--profile turbo -p victory --jobs 2` (limit `--jobs 2` on 8 GB hosts).
3. **Collect Real Gameplay Profiles Across Both Scenes:**
   - Run Stage 1 on **Open World** (`LLVM_PROFILE_FILE=<lab>/pgo-data/scene-world.profraw`)
     and **Interior / Prison** (`LLVM_PROFILE_FILE=<lab>/pgo-data/scene-prison.profraw`)
     for ~190 s each under the `1024 MiB` memory margin.
   - **Mandatory Verification Gate:** Inspect each `.profraw` size (expect
     `~100 MB` each, NOT `0 B` or `< 1 MB`) and run `llvm-profdata.exe show --topn=15`
     on each file AND the merged `.profdata`:
     - Confirm **tens of thousands of functions** (`~40,000+`) and **billions of
       execution counts** (`>100B+`) with real runtime hot functions at the top
       (`victory_gpu::texture::digest`, `dstorage::is_complete`,
       `shadow::find_buffer`, `dsp::Convolver`, etc.) — **NOT** `build_script_build`!
4. **Revert Temp Flush & Build Stage 2 (Optimized):**
   - **CRITICAL:** Run `git checkout -- apps/victory/src/main.rs` and verify
     `git status` is clean before Stage 2!
   - Merge `.profraw` -> `merged.profdata` via `llvm-profdata.exe merge -o`.
   - Build Stage 2 with:
     `RUSTFLAGS="-C target-cpu=x86-64-v3 -C profile-use=<lab>/pgo-data/merged.profdata -C llvm-args=-pgo-warn-missing-function=false"`
   - **Verification Gate:** Confirm **0 PGO format warnings** across all crates
     (a handful of hash-mismatch notices ONLY on `victory::main` is expected
     from reverting the temporary flush thread).
5. **Stage, Validate, Promote, and Clean Up:**
   - Copy Stage 2 `victory.exe` to a staging directory (`bin-cand/victory.exe`),
     record its `SHA-256`, and run full A/B + visual validation on both scenes
     using the `victory-bench-ab` skill.
   - Promote to production only after both scenes pass, re-verify `SHA-256`,
     and delete temporary `target-pgo`, `pgo-data`, and `bin-cand` directories
     to reclaim gigabytes of disk space.
