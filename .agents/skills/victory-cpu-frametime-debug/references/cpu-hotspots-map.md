# Empirically Measured CPU Hotspots Map (VIctory + RAGE 9 on 6C/12T + 8 GB RAM)

Grounded in Stage 2 LLVM 23 PGO profile counts (`41,606` functions, `339.4B`
counts across Open World + Prison gameplay) and `exp55a` / `exp55b` telemetry.

## 1. Hottest Functions in Stage 2 PGO Profile (`339.4B` total counts)

| Rank | Function / Subsystem | PGO Counts | Why It Burns CPU Even in "Potato" Mode | Next-Wave Optimization Target |
|---:|---|---:|---|---|
| 1 | `victory_gpu::texture::digest` (`texture.rs`) | `4.59B` | 128-bit 64B-chunk hash over streamed/UI/world textures (`~54k` textures / `2.2 GB` in 3 min) | Fast-skip / sampled hashing or dirty-page gating when unchanged |
| 2 | `victory_hle::dstorage::is_complete` (`dstorage.rs`) | `4.12B` | Title tight-polls `is_complete()` with `VICTORY_DSTORAGE_POLL_WAIT_US=0` + `Sleep(1)` | Test small `VICTORY_DSTORAGE_POLL_WAIT_US` (e.g., `250–500 µs`) with condvar wake |
| 3 | `victory_gpu::shadow::find_buffer` (`shadow.rs`) | `3.76B` | `O(log N)` lookup on every GPU VA in list translation, refreshes, and descriptors | Front-end lock-free / thread-local LRU or radix cache before `BTreeMap` |
| 4 | `victory_hle::dsp::Convolver::process` (`dsp/convolve.rs`) | `3.34B` | Emulates Xbox hardware spatial audio (multi-partition FFT + IFFT + Opus) 100% on CPU | Opt-in dry/bypass or reduced partition count (`VICTORY_DSP_CONVOLVE=0` / capped parts) |
| 5 | `BTreeMap<shadow::Entry>` traversal (`shadow.rs`) | `3.33B` | Pointer-chasing across thousands of shadow buffer entries, thrashing L1/L2 cache | Flat sorted/interval cache or page-indexed direct table |

## 2. Per-Frame Subsystem Telemetry Breakdown (`exp55a`, Open World, `~16.8 FPS`)

- **`VICTORY_THIN` (4 worker threads):** `18,827–19,436` D3D12X list calls in
  `169.5` lists / `175.4` pieces = **`193.4–194.2 ms` aggregate CPU/frame** (~3.2 cores).
- **`victory-async-submit` (1 thread — FPS ceiling):** **`40.5–45.8 ms/frame`**
  across `36.0` submissions:
  - `lists' steps`: `23.0 ms` (`10.1 ms` in `38` flushes of `7,277` refreshes —
    `6,640` copy nothing! — plus `5.3 ms` copies/fills)
  - `copies in the card's memory`: `9.3 ms` (`55` hash passes + `184` compare passes)
  - `asking the write watch`: `4.9 ms` (`GetWriteWatch` / `VirtualProtect` Ring 0)
  - `after the sending`: `3.4 ms` (flight bookkeeping + resetting `169.5` lists)
  - `sending the lists`: `2.6 ms`
- **Mid-drive shader/PSO compilation:** `1,905` AMD RDNA2 -> DXIL translations
  (`10,258 ms` total; single `-mask` pixel shaders up to **`820 ms`**) + NVIDIA
  `CreateGraphicsPipelineState` (`41–53 ms/PSO`) + **`210 MB`**
  `ID3D12PipelineLibrary::Serialize()` saved **4× in 3 minutes**.
- **Descriptor heap mirroring (`descriptor.rs`):** `988.1` dirty 4 KiB pages/frame
  (`~3.95 MB/frame`) + `~23,865` view-slot writes/frame + `VICTORY_KEEP_SHOWN=checked`
  byte comparisons.
- **UMA `land` (3 threads) + buffer copies:** `56.5 MB/frame` (`15.2 ms`) copies,
  `5.4 ms` `copying back`, `74` landed pieces / `335` 4 KiB pages compared in
  32-byte blocks.
- **`ExecuteIndirect` validation:** `1,935` indirect executions/frame (`0` joined
  because title calls interleave them).
- **Native RAGE 9 simulation + thread contention:** Xbox Series S 8C/16T engine
  (`~30` title threads: physics, traffic AI, animation, scripts, streaming,
  recording `170` lists) plus `~30` VIctory worker/helper threads competing on
  6 physical cores, amplified by 8 GB host page faults (`13.7 GiB` commit in
  `7.9 GiB` physical RAM, `pf_delta` spikes) and uncapped `VICTORY_FPS_MAX=60`
  driving CPU to 100% whenever GPU is `< 60%` busy.
