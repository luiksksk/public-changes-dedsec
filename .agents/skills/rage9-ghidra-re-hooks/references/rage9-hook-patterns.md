# Verified RAGE 9 Hook Architecture Patterns (Build 1.0.2.1 Reference)

Always verify expected bytes at each RVA before patching in memory so hooks
fail safely on any other title build.

## 1. FiveM-Style VFS Overlay & Read-Only Stream Dumper

| Component | RVA (`1.0.2.1`) | Verified Pattern |
|---|---:|---|
| `rage::fiDevice::GetDevice` | `0x00968480` -> `0x00968490` | 14-byte detour checks an `O(1)` in-memory index of `VICTORY_CITIZEN_DIR`; on hit, returns `fiDeviceLocal` (`[0x0693a270]`) and lets `victory-hle/src/modules/files.rs` redirect virtual prefixes (`common:/`, `commoncrc:/`, `platform:/`, `platformcrc:/`) to host files. On miss, falls through to the original `.rpf` mount stack (`s_Mounts[]`). |
| `rage::fiStream::Open` | `0x01972d70` | Read-only discovery/dump hook (`VICTORY_CITIZEN_LOG=data`, `VICTORY_CITIZEN_DUMP`) captures the exact runtime `.xml`/`.meta`/`.dat` payloads opened by the engine without extracting `.rpf` archives. |
| `CVisualSettings::ParseFile` | `0x015e0750` | Engine's introsort (`0x01b34c50`) on `[0x09aa53c0]` is unstable and does not deduplicate keys; hook merges override `(u32 hash, f32 val)` pairs in-place deterministically before sorting, allowing compact override files instead of copying full originals. |
| `rage::parManager::LoadObject` | `0x01621ae0` | Native engine fallback parses plain-text XML even when the original `.rpf` entry is binary PSO/`RSC8`/`PSIN`, enabling clean plain-text `.xml`/`.meta` mods. |

## 2. Engine CPU Culling, Spin-Wait Capping & Thread Scheduling

| Component | RVA (`1.0.2.1`) | Verified Pattern |
|---|---:|---|
| Secondary viewport flags (`VICTORY_RAGE_CPU_CULL`) | `0x071287f1..f7` + `0x092d7ad9`, `0x0788f864`, `0x099fd3a8` | Zeroing these flags triggers the engine's own clean teardown (`0x001da720`) for secondary/BVH/water viewports left active even under Low settings (`0x021f9650(0)`). |
| Async spawner per-frame caps (Mode `2`) | `0x023626c0` (`+0x80` on Ped/Vehicle/Object spawners) | Clamping `4/5/8 -> 1/1/2` curbs sudden spawn-burst CPU spikes without breaking scripted entities. |
| `rage::sysLightSemaphore::WaitSlow` | `0x00006180` | Clamping the internal busy-spin count (`VICTORY_RAGE_SPIN_CAP=64`) yields sooner to the OS kernel instead of burning 6-core CPU cycles spinning on contended locks. |
| `Subrender` thread count | `0x043c38dc` | Opt-in control (`VICTORY_RAGE_SUBRENDER_THREADS`); leave default unless A/B tested on the target core count. |
| Host thread priorities & affinity | HLE `kernel.rs` | `VICTORY_STARTUP_PRIORITIES=1` + `VICTORY_TITLE_AFFINITY=free` keeps title threads from starving VIctory's critical submit/helper threads on 6C/12T CPUs. |

## 3. Main-Thread Simulation Hook & Async Spawner Pattern

- **Tick entrypoint:** Hook `ProcessVehicleSpawnQueue` (`0x010a48d0`), which runs
  safely on the main simulation thread every tick.
- **Resident-first cataloging:** Inspect `CVehicle::ms_pPool` (`0x0abbe8c8`)
  and `CModelInfo` (`0x076d5c98..5cd4`, `0x000bf810`) to prefer already-resident
  models (zero streaming stutter).
- **Sector-relative world coordinates:** Decode `LOCAL_PLAYER` (`0x0ab56e38`)
  position using 32 m sector tiles (`[ent+0x70..+0x7f]`:
  `lx + i16(sx) * 32.0`, `ly + i16(sy) * 32.0`, `z`).
- **Enqueue & cleanup parity:** Construct `VehicleCreateDesc` (`0x05285ab0` +
  `0x04ab8920`), enqueue via `0x00792150` into `g_AsyncVehicleSpawner`
  (`0x0a922f10`) with zeroed callbacks `[0u64; 4]`, and always run the exact
  decompiled cleanup sequence (`0x052858a0`, `0x05224170`, `0x04d9c130`).
