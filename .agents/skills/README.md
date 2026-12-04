# VIctory & RAGE 9 Engineering Skills Pack

Portable, battle-tested AI agent skills distilled from Waves 1–18 of VIctory
compatibility-layer optimization, low-RAM (8 GB) engineering, Stage 2 LLVM PGO,
Ghidra 12 Headless reverse engineering, and FiveM-style `mods/citizen/` VFS
tooling.

## Included Skills

| Skill | Purpose | Included Helpers / References |
|---|---|---|
| [`victory-bench-ab`](./victory-bench-ab/SKILL.md) | Controlled single-variable A/B benchmarks, `1024 MiB` host-RAM safety guard, structured telemetry parsing, and visual acceptance gates across Open World + Interior/Prison scenes. | [`scripts/parse_victory_bench.py`](./victory-bench-ab/scripts/parse_victory_bench.py) |
| [`victory-cpu-frametime-debug`](./victory-cpu-frametime-debug/SKILL.md) | Root-cause profiling of CPU bottlenecks, submission stalls, mid-drive shader compilation spikes, and anti-patterns already rejected via A/B testing. | [`references/cpu-hotspots-map.md`](./victory-cpu-frametime-debug/references/cpu-hotspots-map.md) |
| [`victory-lowmem-uma-tuning`](./victory-lowmem-uma-tuning/SKILL.md) | Two-phase working-set watchdog (`!in_3d` vs `in_3d`), 8 GB commit/residency traps, NVMe `xmem-pages`, and UMA copy-back audits (`XMemAlloc` + `VICTORY_UNIFIED_BACK`). | — |
| [`victory-pgo-llvm-build`](./victory-pgo-llvm-build/SKILL.md) | Genuine two-stage LLVM PGO builds on Windows, avoiding silent LLVM version mismatches and 0-byte / `build.rs`-only `.profraw` traps via temporary periodic flushing. | [`references/pgo-commands.md`](./victory-pgo-llvm-build/references/pgo-commands.md) |
| [`rage9-ghidra-re-hooks`](./rage9-ghidra-re-hooks/SKILL.md) | Fast Python/Capstone + Ghidra 12 Headless (`MAXMEM=3G`, `-noanalysis`, `~11 s`/query) reverse engineering on 8 GB hosts and safe byte-verified HLE runtime hooks. | [`scripts/DecompileRvas.java`](./rage9-ghidra-re-hooks/scripts/DecompileRvas.java), [`references/rage9-hook-patterns.md`](./rage9-ghidra-re-hooks/references/rage9-hook-patterns.md) |
| [`victory-citizen-vfs-mods`](./victory-citizen-vfs-mods/SKILL.md) | Runtime VFS stream discovery, copyright-clean parameterized `mods/citizen/` generators, `play.rs` `KEPT` wiring, and Launcher integration tests. | — |

## How Other Developers Can Use These Skills

These skills follow the open `.agents/skills/<name>/SKILL.md` standard and work
out of the box across major coding agents:

- **Google Antigravity / Codex / Cursor / OpenCode:** Clone this repo or copy
  the `.agents/skills/` folder into your workspace root (or `~/.agents/skills/`
  for global availability).
- **Claude Code:** Copy the skill folders into `.claude/skills/` in your
  project or `~/.claude/skills/` globally.

No proprietary game files, saves, or personal machine paths are included.
