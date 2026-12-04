---
name: victory-citizen-vfs-mods
description: >-
  Discover runtime data files, build copyright-clean parameterized FiveM-style
  mods/citizen/ optimization packs, and integrate new environment toggles into
  the VIctory Launcher without committing proprietary game assets. Use when
  authoring VFS data mods, weather/density/water tuning packs, or Launcher UI
  presets.
---

# FiveM-Style `mods/citizen/` VFS Mods & Launcher Packaging

Create and distribute clean, reproducible RAGE 9 data optimization packs
without modifying original `.rpf` archives or committing copyrighted game files
to Git.

## 1. Runtime Discovery (Read-Only, Zero `.rpf` Extraction)

1. Run a short diagnostic boot (`~75 s`) with `VICTORY_CITIZEN_LOG=data` (and
   optionally `VICTORY_CITIZEN_DUMP=<temp_dir>` + `VICTORY_CITIZEN_DUMP_FILTER=...`)
   to record exact virtual paths opened via `rage::fiStream::Open` (`common:/`,
   `commoncrc:/`, `platform:/`, `platformcrc:/`) and dump plain-text `.xml` /
   `.meta` / `.dat` files into a temporary local directory outside Git.
2. Inspect which files actually affect frame cost:
   - `common/data/visualsettings.xbs.dat` (override only the specific verified
     `key value` pairs via deterministic in-place merge; avoid touching
     `imposter.trees.*` keys that cause visual tree artifacts).
   - Weather timecycles (`w_*.xml`), density scoring (`densityscoringconfigs.meta`),
     and water tuning (`watertune.xml`, `water_tessellation.xml`) — RAGE 9's
     `parManager::LoadObject` natively parses plain-text XML fallbacks even
     when `.rpf` stores binary PSO.

## 2. Copyright-Clean Git Hygiene (Mandatory)

- **NEVER commit original or modified proprietary `.xml`, `.meta`, `.rpf`, or
  full `.dat` game files to a public repository.**
- Instead, commit ONLY:
  1. A **parameterized generator script** (e.g., `mods/citizen/build_pack_v2.py`)
     that transforms a user's own locally dumped files into an optimized live
     `mods/citizen/` directory.
  2. Compact original override key lists (e.g., `visualsettings.xbs.dat`
     containing only your own tuned key/value pairs) and a `README.md`.
  3. Strict allowlist rules in `.gitignore` so locally generated `.xml`/`.meta`
     files inside `mods/citizen/` remain untracked and `git status` stays clean.

## 3. Syncing New Flags Across VIctory & Launcher

Every new optimization toggle must be wired in **three** places so users
actually receive it at runtime:

1. **VIctory runner allowlist (`apps/victory/src/play.rs`):** Add every new
   `VICTORY_*` variable name to `KEPT` and run `play::tests` so sub-process
   env filtering does not strip it.
2. **Launcher env builder (`launcher/core.py` + `launcher/test_launcher.py`):**
   - Wire the toggle or preset defaults inside `build_victory_env()` (e.g.,
     under `is_potato_preset()`).
   - **Path resolution check:** Verify where `DEFAULT_CITIZEN_DIR` resolves
     when launching from EVERY entry script (both the public repo launcher and
     any lab copy). If the user launches from the public repo folder, ensure
     their live generated pack exists there (git-ignored) or points to the
     populated `mods/citizen` directory!
3. **Sync & Verify Before Shipping:**
   - Run `python -m py_compile launcher/core.py launcher/app.py launcher/test_launcher.py`
   - Run `python -m unittest discover -s launcher -v` (confirm all tests pass)
   - Perform a dry-run check against the actual saved `launcher-v2-config.json`:
     ```powershell
     python -c "import sys; sys.path.insert(0, 'launcher'); import core; cfg = core.LauncherConfig.load(); env = core.build_victory_env(cfg); print(cfg.preset, cfg.potato_exe, env.get('VICTORY_CITIZEN_DIR'))"
     ```
   - Confirm `git status -sb` is completely clean and A/B test the live pack
     with `victory-bench-ab` (checking `OVERRIDE HIT` in `console.log`,
     `draws/frame` reduction, and visual cleanliness).
