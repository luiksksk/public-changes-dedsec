"""Unit tests for VIctory Engine Deck (NVIDIA RTX, AMD RDNA2+, AMD RX 580 No-Mesh-Shaders)."""

import os
import tempfile
import unittest
from pathlib import Path

from core import (
    BONITO_PRESETS,
    DEFAULT_BONITO_SKIP_FILE,
    DEFAULT_CACHE_DIR,
    DEFAULT_CITIZEN_DIR,
    DEFAULT_LARP_RT_SKIP_FILE,
    DEFAULT_LARP_SETTINGS_SRC,
    DEFAULT_POTATO_EXE,
    DEFAULT_POTATO_SETTINGS_SRC,
    DEFAULT_RX580_EXE,
    DEFAULT_RX580_FFX_DIR,
    ENGINE_PRESETS,
    LARP_RT_SHADOW_SKIP_HASHES,
    POTATO_PRESETS,
    LauncherConfig,
    PreloadProgress,
    backup_saves,
    build_command,
    build_larp_env,
    build_runtime_env,
    build_victory_env,
    classify_gpu_engine,
    clear_engine_cache,
    detect_drive_is_hdd,
    ensure_seeded_dirs,
    enumerate_dxgi_adapters,
    import_saves,
    inspect_cache_status,
    query_system_ram,
    resolve_fidelityfx_dir,
    resolve_storage_plan,
    should_auto_trim_ram,
    trim_working_set,
)
from deps import get_pe_file_version, inspect_dependencies, is_agility_sdk_current
from updater import LocalVersion, PRESERVE_NAMES, UpdateCheckResult


class EngineDeckTests(unittest.TestCase):
    def test_gpu_classification_covers_nvidia_rdna_and_rx580(self) -> None:
        self.assertEqual(classify_gpu_engine("NVIDIA GeForce RTX 3060"), ("nvidia", True))
        self.assertEqual(classify_gpu_engine("NVIDIA GeForce GTX 1660 SUPER"), ("nvidia", True))
        self.assertEqual(classify_gpu_engine("AMD Radeon RX 7600"), ("amd_rdna", True))
        self.assertEqual(classify_gpu_engine("AMD Radeon RX 9060 XT"), ("amd_rdna", True))
        self.assertEqual(classify_gpu_engine("Intel(R) Arc(TM) B580 Graphics"), ("amd_rdna", True))
        self.assertEqual(classify_gpu_engine("AMD Radeon RX 580 2048SP"), ("amd_rx580", False))
        self.assertEqual(classify_gpu_engine("Radeon RX 570 Series"), ("amd_rx580", False))
        self.assertEqual(classify_gpu_engine("AMD Radeon RX 5700 XT"), ("amd_rx580", False))
        self.assertEqual(classify_gpu_engine("Radeon RX Vega 56"), ("amd_rx580", False))
        self.assertEqual(classify_gpu_engine("NVIDIA GeForce GTX 1070"), ("amd_rx580", False))
        self.assertEqual(classify_gpu_engine("NVIDIA GeForce GTX 970"), ("amd_rx580", False))

    def test_defaults_engine_switching_and_roundtrip(self) -> None:
        cfg = LauncherConfig()
        self.assertEqual(cfg.engine, "nvidia")
        self.assertEqual(cfg.mem_clean_interval_s, 40)
        self.assertEqual(cfg.dlss_preset, "k")

        cfg.set_engine("amd_rx580")
        self.assertEqual(cfg.preset, "rx580_ultra")
        self.assertEqual(cfg.active_exe(), str(DEFAULT_RX580_EXE))
        self.assertNotEqual(cfg.active_cache_dir(), str(DEFAULT_CACHE_DIR))

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "deck.json"
            cfg.save(p)
            loaded = LauncherConfig.load(p)
            self.assertEqual(loaded.engine, "amd_rx580")
            self.assertEqual(loaded.mem_clean_interval_s, 40)

    def test_env_and_commands_for_all_three_engines(self) -> None:
        # 1. NVIDIA RTX v19 PGO
        nv = LauncherConfig(engine="nvidia")
        nv_env = build_victory_env(nv, base_env={"PATH": "C:\\Windows", "VICTORY_OLD": "x"})
        self.assertNotIn("VICTORY_OLD", nv_env)
        self.assertEqual(nv_env["VICTORY_DLSS"], "1")
        self.assertEqual(nv_env["VICTORY_DLSS_PRESET"], "k")
        self.assertEqual(nv_env["VICTORY_PORT_CONSTANTS"], "1")
        self.assertNotIn("VICTORY_RO_BAR", nv_env)
        self.assertEqual(nv_env["VICTORY_WS_TRIM_COOLDOWN_S"], "40")
        self.assertEqual(build_command(nv, "shaders")[1], "shaders")
        self.assertEqual(build_command(nv, "warm")[1], "warm")
        self.assertEqual(build_command(nv, "preload")[1], "preload")

        # 2. AMD RDNA2+ (16 GB RAM: default preset rdna_bonito keeps 40s cooldown + PORT_CONSTANTS=1 + DLSS=0)
        rdna = LauncherConfig()
        rdna.set_engine("amd_rdna")
        rdna_env = build_victory_env(rdna, base_env={}, detected_ram_gib=16.0)
        self.assertEqual(rdna_env["VICTORY_DLSS"], "0")
        self.assertEqual(rdna_env["VICTORY_PORT_CONSTANTS"], "1")
        self.assertEqual(rdna_env["VICTORY_WS_TRIM_COOLDOWN_S"], "40")

        # 3. AMD RX 580 (simo-rx580 v0.2.0: NO legacy GI_STANDIN_SKIP / MESH_POOL_MB=8; uses `shaders` + `warm`!)
        rx = LauncherConfig(rx580_exe=r"C:\nonexistent-simo\victory-rx580.exe")
        rx.set_engine("amd_rx580")
        rx_env = build_victory_env(rx, base_env={})
        self.assertNotIn("VICTORY_GI_STANDIN_SKIP", rx_env)
        self.assertNotIn("VICTORY_MESH_POOL_MB", rx_env)
        self.assertNotIn("VICTORY_FSR", rx_env)
        self.assertEqual(rx_env["VICTORY_MESH_SLOT_MB"], "32")
        self.assertEqual(rx_env["VICTORY_THIN"], "1")
        self.assertEqual(rx_env["VICTORY_TEXTURE_OVERFLOW_L0"], "1")
        self.assertEqual(rx_env["VICTORY_CARD_ROOM_FOR_TARGETS_MB"], "384")
        self.assertEqual(rx_env["VICTORY_TITLE_HIGHEST"], "-1")
        self.assertEqual(rx_env["VICTORY_UPSCALER"], "6")
        self.assertIn("0x1c9bea0=", rx_env["VICTORY_PATCH"])
        self.assertEqual(build_command(rx, "shaders")[1], "shaders")
        self.assertEqual(build_command(rx, "preload")[1], "shaders")
        self.assertEqual(build_command(rx, "warm")[1], "warm")

    def test_rx580_binary_and_amd_signed_fidelityfx_are_staged(self) -> None:
        if not DEFAULT_RX580_EXE.exists():
            self.skipTest("Runtimes locais ainda não compilados neste checkout limpo")
        self.assertTrue((DEFAULT_RX580_EXE.parent / "D3D12" / "D3D12Core.dll").exists())
        self.assertTrue((DEFAULT_RX580_FFX_DIR / "amd_fidelityfx_upscaler_dx12.dll").exists())
        self.assertTrue((DEFAULT_RX580_FFX_DIR / "amd_fidelityfx_loader_dx12.dll").exists())

    def test_preload_parser_and_ram_trim(self) -> None:
        p = PreloadProgress(action="preload")
        p.feed("120 / 500 shaders")
        self.assertEqual((p.count, p.total), (120, 500))
        p.feed("Shaders preloaded in 1.5 min")
        self.assertTrue(p.finished)

        _, total, _, _ = query_system_ram()
        self.assertGreater(total, 1.0)
        res = trim_working_set([os.getpid()])
        self.assertTrue(res.ok)
        if DEFAULT_CACHE_DIR.exists():
            st = inspect_cache_status(str(DEFAULT_CACHE_DIR))
            self.assertTrue(st.is_warm)

    def test_dependencies_and_updater_metadata(self) -> None:
        cfg = LauncherConfig()
        # NVIDIA FSR 3 FrameGen must export VICTORY_FSR_FRAMEGEN=1 + VICTORY_FIDELITYFX_DIR (and NOT DLSS FG)
        cfg.framegen = "fsr"
        nv_fg_env = build_victory_env(cfg, base_env={})
        self.assertEqual(nv_fg_env["VICTORY_FSR_FRAMEGEN"], "1")
        self.assertEqual(nv_fg_env["VICTORY_FRAMEGEN"], "0")
        self.assertIn("VICTORY_FIDELITYFX_DIR", nv_fg_env)

        # Auto 6 GB VRAM budget for RTX 2060 6 GB prevents 0x80000003 OOM crashes
        rtx2060_env = build_victory_env(
            LauncherConfig(engine="nvidia"), base_env={}, detected_vram_gib=6.0, detected_gpu_name="NVIDIA GeForce RTX 2060", detected_cpu_threads=12, detected_ram_gib=16.0
        )
        self.assertEqual(rtx2060_env["VICTORY_CARD_BUFFERS_MB"], "512")
        self.assertEqual(rtx2060_env["VICTORY_CARD_WINDOWS_MB"], "1024")
        self.assertEqual(rtx2060_env["VICTORY_TEXTURE_MAX"], "512")
        self.assertEqual(rtx2060_env["VICTORY_WINDOW_MAX"], "1280x720")
        self.assertEqual(rtx2060_env["VICTORY_ADAPTER"], "NVIDIA GeForce RTX 2060")

        # High-end CPU + 12 GB RTX 5070 + 32 GB RAM + DLSS MFG 4x: full CPU threads, SAFE 12 GB VRAM budget,
        # VICTORY_DYNAMIC_SLOTS=262144 & 76% texture room to prevent 0x887A0005/6 (2289696773) GPU hang!
        rtx5070_cfg = LauncherConfig(
            engine="nvidia", console="series-x", series_x_res="1440", framegen="dlss", framegen_mult=4, fullscreen=True
        )
        rtx5070_env = build_victory_env(
            rtx5070_cfg, base_env={}, detected_vram_gib=12.0, detected_gpu_name="NVIDIA GeForce RTX 5070", detected_cpu_threads=32, detected_ram_gib=32.0
        )
        self.assertEqual(rtx5070_env["VICTORY_ADAPTER"], "NVIDIA GeForce RTX 5070")
        self.assertEqual(rtx5070_env["VICTORY_THIN_THREADS"], "8")
        self.assertEqual(rtx5070_env["VICTORY_WIDE_THREADS"], "6")
        self.assertEqual(rtx5070_env["VICTORY_UNDER_THREADS"], "6")
        self.assertEqual(rtx5070_env["VICTORY_LAND_THREADS"], "4")
        self.assertEqual(rtx5070_env["VICTORY_FAST_CORES"], "1")
        self.assertEqual(rtx5070_env["VICTORY_PLACED_ORDER"], "1")
        self.assertEqual(rtx5070_env["VICTORY_LAND_ASIDE"], "1")
        self.assertEqual(rtx5070_env["VICTORY_FAULT_UNLOCKED"], "1")
        self.assertEqual(rtx5070_env["VICTORY_D3D12_BACKGROUND"], "0")
        self.assertEqual(rtx5070_env["VICTORY_FULLSCREEN"], "1")
        self.assertEqual(rtx5070_env["VICTORY_NATIVE_1440P"], "1")
        self.assertEqual(rtx5070_env["VICTORY_FRAMEGEN_X"], "4")
        self.assertEqual(rtx5070_env["VICTORY_HELPER_PRIORITY"], "1")
        self.assertEqual(rtx5070_env["VICTORY_KEEP_FREED"], "1")
        self.assertEqual(rtx5070_env["VICTORY_WS_TRIM_MB"], "0")
        self.assertEqual(rtx5070_env["VICTORY_DYNAMIC_SLOTS"], "262144")
        self.assertEqual(rtx5070_env["VICTORY_CARD_BUFFERS_MB"], "1536")
        self.assertEqual(rtx5070_env["VICTORY_TEXTURE_MAX"], "1024")
        self.assertEqual(rtx5070_env["VICTORY_TEXTURE_ROOM_PERCENT"], "76")

        # 16 GB+ card (RTX 5080) unlocks full 2048 MB mega VRAM buffers
        rtx5080_env = build_victory_env(
            rtx5070_cfg, base_env={}, detected_vram_gib=16.0, detected_gpu_name="NVIDIA GeForce RTX 5080", detected_cpu_threads=32, detected_ram_gib=32.0
        )
        self.assertEqual(rtx5080_env["VICTORY_CARD_BUFFERS_MB"], "2048")
        self.assertEqual(rtx5080_env["VICTORY_TEXTURE_MAX"], "2048")

        deps = inspect_dependencies(cfg)
        self.assertEqual(len(deps), 6)
        by_key = {d.key: d for d in deps}
        self.assertTrue(by_key["python_pkgs"].installed)
        if Path(cfg.victory_exe).exists():
            self.assertTrue(by_key["d3d12_sdk"].installed)
            self.assertTrue(by_key["runtime_v19"].installed)
            ver = get_pe_file_version(Path(cfg.victory_exe).parent / "D3D12" / "D3D12Core.dll")
            self.assertIsNotNone(ver)
            assert ver is not None
            self.assertGreaterEqual(ver[:3], (1, 620, 0))
        if DEFAULT_RX580_EXE.exists():
            self.assertTrue(by_key["amd_fsr"].installed)
            self.assertTrue(by_key["runtime_rx580"].installed)
        with tempfile.TemporaryDirectory() as td:
            old_dll = Path(td) / "D3D12Core.dll"
            old_dll.write_bytes(b"MZ" + b"\x00" * 500_000)
            self.assertFalse(is_agility_sdk_current(old_dll))

        self.assertIn("launcher-v2-config.json", PRESERVE_NAMES)
        with tempfile.TemporaryDirectory() as td:
            vp = Path(td) / "version.json"
            LocalVersion(version="2.1.0", commit="12345678abcdef").save(vp)
            loaded = LocalVersion.load(vp)
            self.assertEqual(loaded.commit, "12345678abcdef")
        uc = UpdateCheckResult(ok=True, update_available=True, local_commit="aaaa1111", remote_commit="bbbb2222")
        self.assertEqual((uc.short_local, uc.short_remote), ("aaaa1111", "bbbb2222"))

    def test_clean_pc_settings_preservation_cache_clear_and_ffx_consistency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = LauncherConfig(
                engine="amd_rx580",
                victory_exe=str(root / "bin-v19-pgo" / "victory.exe"),
                amd_rdna_exe=str(root / "bin-v19-pgo" / "victory.exe"),
                rx580_exe=str(root / "bin-amd-rx580" / "victory-rx580.exe"),
                data_dir=str(root / "perfil"),
                cache_dir=str(root / "cache-nv"),
                amd_cache_dir=str(root / "cache-amd"),
                rx580_cache_dir=str(root / "cache-rx580"),
            )
            # 1. Seed settings.xml on first run, then verify user edits are preserved on subsequent launches!
            ensure_seeded_dirs(cfg)
            settings = root / "perfil" / "7952987A" / "storage" / "settings" / "settings.xml"
            self.assertTrue(settings.exists())
            settings.write_text("<custom-user-setting/>", encoding="utf-8")
            ensure_seeded_dirs(cfg)
            self.assertEqual(settings.read_text(encoding="utf-8"), "<custom-user-setting/>")

            # 2. clear_engine_cache must work cleanly even if victory.exe hasn't been downloaded yet!
            cfg.engine = "nvidia"
            (root / "cache-nv" / "pipelines").mkdir(parents=True, exist_ok=True)
            (root / "cache-nv" / "pipelines" / "host-pipelines.bin").write_bytes(b"1234")
            clear_engine_cache(cfg)
            self.assertFalse((root / "cache-nv" / "pipelines").exists())

            # 3. backup_saves works without LAB_DIR
            zip_out = backup_saves(cfg.data_dir, backups_root=root / "backups")
            self.assertTrue(zip_out.exists())

            # 4. FidelityFX DLLs staged in rx580/fidelityfx must be seen identically by deps AND all 3 engines
            ffx = root / "bin-amd-rx580" / "fidelityfx"
            ffx.mkdir(parents=True, exist_ok=True)
            fake_pe = b"MZ" + b"\x00" * 16384
            for dll in ("amd_fidelityfx_loader_dx12.dll", "amd_fidelityfx_upscaler_dx12.dll", "amd_fidelityfx_framegeneration_dx12.dll"):
                (ffx / dll).write_bytes(fake_pe)
            self.assertEqual(resolve_fidelityfx_dir(cfg), ffx)
            by_key = {d.key: d for d in inspect_dependencies(cfg)}
            self.assertTrue(by_key["amd_fsr"].installed)
            for eng in ("amd_rx580", "amd_rdna", "nvidia"):
                cfg.set_engine(eng)
                if eng == "nvidia":
                    cfg.framegen = "fsr"
                env = build_victory_env(cfg, base_env={})
                self.assertEqual(env.get("VICTORY_FIDELITYFX_DIR"), str(ffx))

            # 5. Auto-repair if user accidentally saved game_scarlett_master.exe as amd_rdna_exe!
            fake_game_dir = root / "GTA6-Install"
            fake_game_dir.mkdir(parents=True, exist_ok=True)
            fake_game_exe = fake_game_dir / "game_scarlett_master.exe"
            fake_game_exe.write_bytes(b"MZ")
            bad_cfg_path = root / "bad-config.json"
            bad_cfg = LauncherConfig(engine="amd_rdna", game_dir=r"C:\Games\NonExistentGTA6", amd_rdna_exe=str(fake_game_exe))
            bad_cfg.save(bad_cfg_path)
            repaired = LauncherConfig.load(bad_cfg_path)
            self.assertEqual(repaired.game_dir, str(fake_game_dir))
            self.assertNotEqual(Path(repaired.amd_rdna_exe).name.lower(), "game_scarlett_master.exe")

    def test_v21_switches_hydra_stage15_adapter_cache_and_hdd_turbo(self) -> None:
        # 1. Default NVIDIA v21 preset enables stack9 + #3838 + #3850 + v20 CPU hotpath + 11 Hydra stage15 controls
        nv = LauncherConfig(engine="nvidia", hdd_mode="off")
        env = build_victory_env(nv, base_env={}, detected_vram_gib=12.0, detected_cpu_threads=12, detected_ram_gib=24.0)
        for k in (
            "VICTORY_SWEEP_ASIDE",
            "VICTORY_QUEUE_POST",
            "VICTORY_BURY_ASIDE",
            "VICTORY_FENCE_NARROW",
            "VICTORY_LIST_BELOW_SUBMIT",
            "VICTORY_FAST_CORES",
            "VICTORY_PLACED_ORDER",
            "VICTORY_FAULT_UNLOCKED",
            "VICTORY_COPY_BESIDE",
            "VICTORY_STORE_BESIDE",
            "VICTORY_CARD_ALL",
            "VICTORY_UAV_FOLD",
            "VICTORY_WAIT_SHARE",
            "VICTORY_QUIET_WAITS",
            "VICTORY_TABLE_SAME",
            "VICTORY_MAP_ONCE",
            "VICTORY_WC_NO_BACK_PC",
            "VICTORY_CARD_CPU_LAZY",
        ):
            self.assertEqual(env.get(k), "1", f"{k} must be 1 in v21")
        self.assertEqual(env.get("VICTORY_CARD_CPU_FILE"), "0")
        self.assertEqual(env.get("VICTORY_COMPILE_MEMORY"), "0")
        self.assertEqual(env.get("VICTORY_WC_PIECES"), "2")
        self.assertEqual(env.get("VICTORY_UNIFIED_BACK"), "wc,coherent,cpu-only,unknown")
        self.assertNotIn("VICTORY_RO_BAR", env)
        self.assertEqual(env.get("VICTORY_PORT_CONSTANTS"), "1")
        self.assertEqual(env.get("VICTORY_SUBMIT_SPLIT"), "1")
        self.assertEqual(env.get("VICTORY_HEAP_HOOKS"), "1")
        self.assertEqual(env.get("VICTORY_THIN_THREADS"), "3")
        self.assertEqual(env.get("VICTORY_WIDE_THREADS"), "2")
        self.assertEqual(env.get("VICTORY_LAND_THREADS"), "2")
        # 12 GB FG OFF leaves texture room native (~93%) and avoids 3000 MB soft-eviction thrash
        self.assertNotIn("VICTORY_TEXTURE_SOFT_MB", env)
        self.assertNotIn("VICTORY_TEXTURE_ROOM_PERCENT", env)
        self.assertNotIn("VICTORY_UNDER_THREADS", env)
        # All 11 Hydra stage15 RAGE 9 controls active
        self.assertEqual(env.get("VICTORY_LOW_SHADOWS"), "2")
        self.assertEqual(env.get("VICTORY_LOW_VOLUMETRIC"), "1")
        self.assertEqual(env.get("VICTORY_LOD_SCALE"), "0.25")
        self.assertEqual(env.get("VICTORY_SMALL_CULL"), "2.0")
        self.assertEqual(env.get("VICTORY_VEHICLE_LOD_BIAS"), "2.0")
        self.assertEqual(env.get("VICTORY_VOLUMETRIC_QUALITY"), "0")
        self.assertEqual(env.get("VICTORY_TREE_QUALITY"), "0")
        self.assertEqual(env.get("VICTORY_TREE_TESS"), "0")
        self.assertEqual(env.get("VICTORY_GRASS_SHADOWS"), "0")
        self.assertEqual(env.get("VICTORY_SHADOW_EXTRAS"), "0")
        self.assertEqual(env.get("VICTORY_TESS_LOW"), "1")

        # 2. Legacy maxfps alias maps smoothly to BONITO 20+ FPS (real 256px textures + PORT1 + skip-bonito-20fps)
        nv.apply_preset("maxfps")
        self.assertEqual(nv.preset, "bonito")
        env_bonito = build_victory_env(nv, base_env={}, detected_vram_gib=12.0, detected_ram_gib=16.0)
        self.assertEqual(env_bonito.get("VICTORY_DLSS_MODE"), "performance")
        self.assertNotIn("VICTORY_WINDOW_MAX", env_bonito)
        self.assertEqual(env_bonito.get("VICTORY_TEXTURE_MAX"), "256")
        self.assertEqual(env_bonito.get("VICTORY_FLAT_WORLD_TEXTURES"), "0")
        self.assertNotIn("VICTORY_TEXTURE_MIN_LOD", env_bonito)
        self.assertEqual(env_bonito.get("VICTORY_LOD_SCALE"), "0.09")
        self.assertEqual(env_bonito.get("VICTORY_SMALL_CULL"), "24.0")
        self.assertEqual(env_bonito.get("VICTORY_PORT_CONSTANTS"), "1")

        # 3. v22 ORIGINAL preset disables all 11 Hydra RAGE 9 overrides cleanly while keeping unified Onda 22 CPU turbo
        nv.apply_preset("qualidade")
        env_orig = build_victory_env(nv, base_env={})
        for k in (
            "VICTORY_LOW_SHADOWS",
            "VICTORY_LOW_VOLUMETRIC",
            "VICTORY_LOD_SCALE",
            "VICTORY_SMALL_CULL",
            "VICTORY_VEHICLE_LOD_BIAS",
            "VICTORY_VOLUMETRIC_QUALITY",
            "VICTORY_TREE_QUALITY",
            "VICTORY_TREE_TESS",
            "VICTORY_GRASS_SHADOWS",
            "VICTORY_SHADOW_EXTRAS",
            "VICTORY_TESS_LOW",
        ):
            self.assertNotIn(k, env_orig)
        self.assertNotIn("VICTORY_RO_BAR", env_orig)
        self.assertEqual(env_orig.get("VICTORY_PORT_CONSTANTS"), "1")
        self.assertEqual(env_orig.get("VICTORY_DSP_CONVOLVE"), "0")

        # 4. Modo HD Turbo: pure HDD disables writeback DiskCache; Hybrid SSD+HDD routes DiskCache to SSD!
        hdd_cfg = LauncherConfig(engine="nvidia", game_dir=r"E:\GTA6", stream_cache_dir=r"E:\Cache", hdd_mode="auto")
        pure_hdd = resolve_storage_plan(hdd_cfg, game_is_hdd_override=True, cache_is_hdd_override=True, ssd_fallback_override=None)
        # Note: if local PC has an SSD with >=25 GB free, ssd_fallback_override=None still queries find_best_ssd_cache_root;
        # verify both Hybrid SSD+HDD and Pure-HDD env paths explicitly via direct storage_plan injection:
        pure_plan = {
            "game_drive": "E",
            "game_is_hdd": True,
            "hdd_turbo_active": True,
            "hybrid_ssd_cache": False,
            "effective_stream_cache_dir": "",
            "effective_stream_cache_mb": "0",
            "short_badge": "HD (E:) · Turbo (RAM 512K)",
            "label": "HD Mecânico",
            "is_warning": True,
        }
        env_pure_hdd = build_victory_env(hdd_cfg, base_env={}, storage_plan=pure_plan, detected_ram_gib=16.0)
        self.assertEqual(env_pure_hdd["VICTORY_DSTORAGE_HDD"], "1")
        self.assertEqual(env_pure_hdd["VICTORY_DSTORAGE_IO_CONCURRENCY"], "1")
        self.assertEqual(env_pure_hdd["VICTORY_DSTORAGE_ELEVATOR_WINDOW"], "128")
        self.assertEqual(env_pure_hdd["VICTORY_DSTORAGE_SLAB_KB"], "512")
        self.assertEqual(env_pure_hdd["VICTORY_DSTORAGE_SLAB_BUDGET_MB"], "256")
        self.assertEqual(env_pure_hdd["VICTORY_DSTORAGE_CACHE_DIR"], "")
        self.assertEqual(env_pure_hdd["VICTORY_DSTORAGE_CACHE_MB"], "0")
        self.assertEqual(env_pure_hdd["VICTORY_CARD_CPU_FILE"], "0")

        hybrid_plan = resolve_storage_plan(
            LauncherConfig(engine="nvidia", game_dir=r"E:\GTA6", stream_cache_dir=r"C:\VIctoryStreamCache", hdd_mode="auto"),
            game_is_hdd_override=True,
            cache_is_hdd_override=False,
        )
        self.assertTrue(hybrid_plan["hdd_turbo_active"])
        self.assertTrue(hybrid_plan["hybrid_ssd_cache"])
        self.assertEqual(hybrid_plan["effective_stream_cache_dir"], r"C:\VIctoryStreamCache")
        self.assertEqual(hybrid_plan["effective_stream_cache_mb"], "20480")
        self.assertTrue(pure_hdd["hdd_turbo_active"])

        # Drive detector returns None for invalid paths and bool on C:\
        self.assertIsNone(detect_drive_is_hdd("relative/path"))
        self.assertIsInstance(detect_drive_is_hdd(r"C:\Windows"), bool)

        # 5. Adapter-keyed pipeline library layout (v2026.11.30.01 pipelines/adapters/<id>/host-pipelines.bin)
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td)
            ap = cdir / "pipelines" / "adapters" / "hardware-10de-2504"
            ap.mkdir(parents=True, exist_ok=True)
            (ap / "host-pipelines.bin").write_bytes(b"\x00" * (12 * 1024 * 1024))
            st = inspect_cache_status(str(cdir))
            self.assertGreaterEqual(st.host_pipelines_mib, 12.0)
            self.assertTrue(st.is_warm)

    def test_rx580_dxgi_adapter_16gb_ram_and_save_importer(self) -> None:
        # 1. RX 580 MUST export BOTH VICTORY_D3D12_ADAPTER and VICTORY_ADAPTER, disable WARP,
        #    and activate v0.2.4 16 GB RAM / anti-SSD-100% flags (ALLOCATOR_POOL, SKIP_WC_LAND/COMPARE, L0_MAX=2048).
        rx = LauncherConfig(rx580_exe=r"C:\nonexistent-simo\victory-rx580.exe")
        rx.set_engine("amd_rx580")
        rx_env_16 = build_victory_env(
            rx,
            base_env={},
            detected_vram_gib=8.0,
            detected_gpu_name="AMD Radeon RX 580 2048SP",
            detected_ram_gib=16.0,
            detected_dxgi_index=0,
        )
        self.assertEqual(rx_env_16["VICTORY_D3D12_ADAPTER"], "AMD Radeon RX 580 2048SP")
        self.assertEqual(rx_env_16["VICTORY_ADAPTER"], "AMD Radeon RX 580 2048SP")
        self.assertEqual(rx_env_16["VICTORY_WARP"], "0")
        self.assertEqual(rx_env_16["VICTORY_D3D12_WARP"], "0")
        self.assertEqual(rx_env_16["VICTORY_ALLOCATOR_POOL"], "1")
        self.assertEqual(rx_env_16["VICTORY_FREE_RESET"], "1")
        self.assertEqual(rx_env_16["VICTORY_WINDOW_KB"], "512")
        self.assertEqual(rx_env_16["VICTORY_SKIP_WC_LAND"], "1")
        self.assertEqual(rx_env_16["VICTORY_SKIP_WC_COMPARE"], "1")
        self.assertEqual(rx_env_16["VICTORY_L0_MAX_MB"], "2048")
        self.assertEqual(rx_env_16["VICTORY_CARD_CPU_FILE"], "0")

        # On 32 GB RAM PCs, L0_MAX_MB keeps 4096 MiB
        rx_env_32 = build_victory_env(rx, base_env={}, detected_gpu_name="AMD Radeon RX 580 2048SP", detected_ram_gib=32.0)
        self.assertEqual(rx_env_32["VICTORY_L0_MAX_MB"], "4096")

        # DXGI enumerator returns list of hardware adapters (never software WARP)
        adapters = enumerate_dxgi_adapters()
        self.assertIsInstance(adapters, list)

        # 2. Save importer handles ZIPs, folders, loose containers, stale v2 cleanup, backup creation, and settings preservation!
        import zipfile

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir = root / "perfil"
            scid = data_dir / "7952987A" / "saves" / "0009000000000001" / "00000000-0000-0000-0000-00007952987a"
            # Seed an existing old v2 save + custom settings.xml
            (scid / "SARC0015~old" / "v2").mkdir(parents=True, exist_ok=True)
            (scid / "SARC0015~old" / "v2" / "manifest").write_text("old-v2", encoding="utf-8")
            settings_p = data_dir / "7952987A" / "storage" / "settings" / "settings.xml"
            settings_p.parent.mkdir(parents=True, exist_ok=True)
            settings_p.write_text("<keep-my-settings/>", encoding="utf-8")

            # Build a community ZIP with an outer wrapper folder + loose container `SARC0015~new/v1/`
            zpath = root / "save-comunidade.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("SaveGTA6/SARC0015~new/v1/manifest", "new-v1")
                zf.writestr("SaveGTA6/SARC0015~new/v1/0", "payload")
                zf.writestr("SaveGTA6/Player~abc/v1/manifest", "player-v1")

            res = import_saves(zpath, str(data_dir), backups_root=root / "backups")
            self.assertTrue(res["ok"])
            self.assertIsNotNone(res["backup_path"])
            self.assertTrue(Path(res["backup_path"]).exists())
            # Old SARC0015~old/v2 must be cleared so imported v1 is NOT shadowed!
            self.assertFalse((scid / "SARC0015~old").exists())
            self.assertTrue((scid / "SARC0015~new" / "v1" / "manifest").exists())
            self.assertTrue((scid / "Player~abc" / "v1" / "manifest").exists())
            # User settings.xml preserved!
            self.assertEqual(settings_p.read_text(encoding="utf-8"), "<keep-my-settings/>")

    def test_potato_mode_all_engines_xml_backup_and_binary_routing(self) -> None:
        # 1. Every engine exposes 4 presets including its dedicated Potato preset
        for eng, pkey in (("nvidia", "potato"), ("amd_rdna", "rdna_potato"), ("amd_rx580", "rx580_potato")):
            self.assertEqual(len(ENGINE_PRESETS[eng]), 4)
            self.assertIn(pkey, ENGINE_PRESETS[eng])
            self.assertIn(pkey, POTATO_PRESETS)

        # 2. NVIDIA Potato on 8 GB RAM + 12 GB RTX 3060 emits exact verified v22-potato recipe & routes to bin-v22-potato
        nv = LauncherConfig(engine="nvidia")
        nv.apply_preset("potato")
        self.assertTrue(nv.is_potato_preset())
        nv_env = build_victory_env(
            nv,
            base_env={},
            detected_vram_gib=12.0,
            detected_gpu_name="NVIDIA GeForce RTX 3060",
            detected_ram_gib=8.0,
        )
        for k, expected in (
            ("VICTORY_LOW_MEM", "potato"),
            ("VICTORY_NO_SHADOWS", "1"),
            ("VICTORY_POTATO_EXTREME", "1"),
            ("VICTORY_LOD_SCALE", "0.035"),
            ("VICTORY_SMALL_CULL", "48.0"),
            ("VICTORY_VEHICLE_LOD_BIAS", "8.0"),
            ("VICTORY_TEXTURE_MAX", "16"),
            ("VICTORY_TEXTURE_MIN_LOD", "cap"),
            ("VICTORY_MAX_ANISO", "1"),
            ("VICTORY_AMBIENT", "0.6"),
            ("VICTORY_CARD_CPU_FILE", "0"),
            ("VICTORY_CARD_CPU_HEAP", "1"),
            ("VICTORY_WS_TRIM_WATCHDOG", "1"),
            ("VICTORY_WS_TRIM_MB", "3600"),
            ("VICTORY_WS_TRIM_3D_MB", "1400"),
            ("VICTORY_WS_TRIM_COOLDOWN_S", "2"),
            ("VICTORY_COMMIT_GROWTH", "0"),
            ("VICTORY_COMMIT_FLOOR_MB", "1536"),
            ("VICTORY_LEVELS_ON_DEMAND", "0"),
            ("VICTORY_POOL_SMALL", "1"),
            ("VICTORY_SAMPLED_EVICT", "0"),
            ("VICTORY_SLOT_EVICT", "1"),
            ("VICTORY_SWEEP_ASIDE", "1"),
            ("VICTORY_WINDOW_GROW", "0"),
            ("VICTORY_SPARE_BLOCKS", "0"),
            ("VICTORY_DYNAMIC_SLOTS", "65536"),
            ("VICTORY_TEXTURE_SOFT_MB", "768"),
            ("VICTORY_TEXTURE_HASH_EVERY", "64"),
            ("VICTORY_HEAP_RECHECK", "0"),
            ("VICTORY_TEXTURE_CATCHUP", "0"),
            ("VICTORY_TEXTURE_SAME", "0"),
            ("VICTORY_TEXSPK_PASS_MS", "2"),
            ("VICTORY_TEXTURE_STAGE_MS", "2"),
            ("VICTORY_WAIT_RESIDENT", "textures"),
            ("VICTORY_RESIDENCY_HIGH", "1"),
            ("VICTORY_CARD_ALL", "0"),
            ("VICTORY_CARD_BUFFERS_MB", "1536"),
            ("VICTORY_CARD_WINDOWS_MB", "768"),
            ("VICTORY_WINDOWS_BAR_MB", "3584"),
            ("VICTORY_SEND_BAR", "0"),
            ("VICTORY_SEND_SPARE_MB", "96"),
            ("VICTORY_BUFFER_POOL", "1"),
            ("VICTORY_BUFFER_POOL_MB", "48"),
            ("VICTORY_UPLOAD_AHEAD", "1"),
            ("VICTORY_PRELUDE_AHEAD", "1"),
            ("VICTORY_THREADS_BY_CORES", "1"),
            ("VICTORY_SUBMIT_CORE_ALONE", "0"),
            ("VICTORY_SUBMIT_SPLIT", "1"),
            ("VICTORY_LAND_THREADS", "2"),
            ("VICTORY_TEXTURE_ROOM_PERCENT", "70"),
            ("VICTORY_UPLOAD_POOL_MB", "48"),
            ("VICTORY_PIPELINE_WORKERS", "1"),
            ("VICTORY_TRANSLATE_JOBS", "1"),
            ("VICTORY_DSTORAGE_WORKERS", "2"),
            ("VICTORY_DSTORAGE_RAM_CACHE_MB", "32"),
            ("VICTORY_DSTORAGE_SLAB_BUDGET_MB", "64"),
            ("VICTORY_DSP_CONVOLVE", "0"),
            ("VICTORY_DSTORAGE_POLL_WAIT_US", "500"),
            ("VICTORY_LIBRARY_SAVE_S", "300"),
            ("VICTORY_LIBRARY_SAVE_QUIET", "5000"),
            ("VICTORY_KEEP_SHOWN", "1"),
            ("VICTORY_RAGE_SUBRENDER_THREADS", "2"),
            ("VICTORY_SAMPLE_MASK", "0"),
            ("VICTORY_PIPELINE_BOOST", "0"),
            ("VICTORY_GAMEPLAY_ZERO_WAIT", "1"),
            ("VICTORY_SCREEN_WAIT_ONCE", "1"),
            ("VICTORY_SCREEN_EARLY", "0"),
            ("VICTORY_SKIP_BINK", "1"),
            ("VICTORY_LAND_OFFLOAD", "1"),
            ("VICTORY_HEAP_HOOKS", "1"),
            ("VICTORY_ASK_EARLY", "2"),
            ("VICTORY_ASK_FIRST", "0"),
            ("VICTORY_ASK_JOIN_COST", "0"),
            ("VICTORY_TITLE_PRIORITY_MAX", "0"),
            ("VICTORY_WINDOW_MAX", "1280x720"),
        ):
            self.assertEqual(nv_env.get(k), expected, f"NVIDIA Potato {k} mismatch")
        self.assertNotIn("VICTORY_SYNC_PAGES", nv_env)
        self.assertTrue(
            nv_env.get("VICTORY_XMEM_PAGE_FILES", "") == "1"
            or nv_env.get("VICTORY_XMEM_PAGE_FILES", "").endswith("xmem-pages"),
            f"Unexpected VICTORY_XMEM_PAGE_FILES={nv_env.get('VICTORY_XMEM_PAGE_FILES')!r}",
        )
        self.assertNotIn("VICTORY_LOW_SHADOWS", nv_env)
        self.assertIn("skip-optijuegos-v3.txt", nv_env.get("VICTORY_LEAVE_OUT", ""))
        self.assertTrue(DEFAULT_POTATO_SETTINGS_SRC.name == "settings-optijuegos-ultra.xml")
        if DEFAULT_POTATO_EXE.exists():
            self.assertEqual(nv.active_exe(), str(DEFAULT_POTATO_EXE))

        # 3. NVIDIA Potato adapts VRAM caps cleanly for 4-6 GB GPUs (e.g. RTX 2060 6GB / GTX 1650 4GB)
        nv_4gb = build_victory_env(
            nv,
            base_env={},
            detected_vram_gib=4.0,
            detected_gpu_name="NVIDIA GeForce GTX 1650",
            detected_ram_gib=8.0,
        )
        self.assertEqual(nv_4gb["VICTORY_CARD_BUFFERS_MB"], "512")
        self.assertEqual(nv_4gb["VICTORY_CARD_WINDOWS_MB"], "512")
        self.assertEqual(nv_4gb["VICTORY_WINDOWS_BAR_MB"], "512")
        self.assertEqual(nv_4gb["VICTORY_SEND_BAR"], "0")
        self.assertEqual(nv_4gb["VICTORY_SEND_SPARE_MB"], "48")
        self.assertEqual(nv_4gb["VICTORY_BUFFER_POOL_MB"], "24")

        # 4. AMD RDNA2+ Potato enables low-RAM stack + PORT_CONSTANTS=1 + DLSS=0
        rdna = LauncherConfig()
        rdna.set_engine("amd_rdna")
        rdna.apply_preset("rdna_potato")
        rdna_env = build_victory_env(rdna, base_env={}, detected_vram_gib=8.0, detected_gpu_name="AMD Radeon RX 6600", detected_ram_gib=8.0)
        self.assertEqual(rdna_env["VICTORY_DLSS"], "0")
        self.assertEqual(rdna_env["VICTORY_PORT_CONSTANTS"], "1")
        self.assertEqual(rdna_env["VICTORY_LOW_MEM"], "potato")
        self.assertTrue(
            rdna_env["VICTORY_XMEM_PAGE_FILES"] == "1"
            or rdna_env["VICTORY_XMEM_PAGE_FILES"].endswith("xmem-pages")
        )
        self.assertEqual(rdna_env["VICTORY_CARD_BUFFERS_MB"], "1024")
        # Verified Onda 15-17 CPU Turbo & frametime smoothness switches in Potato mode
        for ck in (
            "VICTORY_OFF_LINE",
            "VICTORY_THIN_COALESCE",
            "VICTORY_ROOT_SAME",
            "VICTORY_ROOT_TAILS",
            "VICTORY_SHARED_TABLES",
            "VICTORY_SAME_TABLES",
            "VICTORY_DUE_INDEX",
            "VICTORY_HELPER_PRIORITY",
            "VICTORY_THREADS_BY_CORES",
            "VICTORY_UPLOAD_AHEAD",
            "VICTORY_PRELUDE_AHEAD",
            "VICTORY_BUFFER_POOL",
            "VICTORY_RESIDENCY_HIGH",
        ):
            self.assertEqual(rdna_env[ck], "1", f"{ck} must be enabled in Potato CPU Turbo mode")
        self.assertEqual(rdna_env["VICTORY_SUBMIT_SPLIT"], "1")
        self.assertEqual(rdna_env["VICTORY_SUBMIT_CORE_ALONE"], "0")
        self.assertEqual(rdna_env["VICTORY_HEAP_HOOKS"], "1")
        self.assertEqual(rdna_env["VICTORY_ASK_EARLY"], "2")
        self.assertEqual(rdna_env["VICTORY_ASK_FIRST"], "0")
        self.assertEqual(rdna_env["VICTORY_PROCESS_MEMORY"], "0")
        self.assertEqual(rdna_env["VICTORY_THIN_THREADS"], "3")
        self.assertEqual(rdna_env["VICTORY_WIDE_THREADS"], "2")
        self.assertEqual(rdna_env["VICTORY_LAND_THREADS"], "2")
        self.assertEqual(rdna_env["VICTORY_TEXSPK_PASS_MS"], "2")
        self.assertEqual(rdna_env["VICTORY_TEXTURE_STAGE_MS"], "2")
        self.assertEqual(rdna_env["VICTORY_LIST_POOL_IDLE_S"], "30")
        self.assertEqual(rdna_env["VICTORY_CARD_WINDOWS_IDLE_MS"], "30000")

        # 5. AMD RX 580 / 4 GB MacBook Pro (Radeon Pro 5300M) Potato clamps L0 to 1024 MiB, mip_drop=3, audio off
        self.assertEqual(classify_gpu_engine("AMD Radeon Pro 5300M"), ("amd_rx580", False))
        rx_p = LauncherConfig(rx580_exe=r"C:\nonexistent-simo\victory-rx580.exe")
        rx_p.set_engine("amd_rx580")
        rx_p.apply_preset("rx580_potato")
        rx_p_env = build_victory_env(
            rx_p,
            base_env={},
            detected_vram_gib=4.0,
            detected_gpu_name="AMD Radeon Pro 5300M",
            detected_ram_gib=16.0,
        )
        self.assertEqual(rx_p_env["VICTORY_ADAPTER"], "AMD Radeon Pro 5300M")
        self.assertEqual(rx_p_env["VICTORY_D3D12_ADAPTER"], "AMD Radeon Pro 5300M")
        self.assertEqual(rx_p_env["VICTORY_L0_MAX_MB"], "1024")
        self.assertEqual(rx_p_env["VICTORY_TEXTURE_KEEP"], "1")
        self.assertEqual(rx_p_env["VICTORY_LEVELS_ON_DEMAND"], "1")
        self.assertEqual(rx_p_env["VICTORY_AUDIO"], "off")
        self.assertEqual(rx_p_env["VICTORY_WINDOW_MAX"], "1280x720")

        # 6. Potato XML staging backs up original settings.xml and restores it cleanly upon switching back!
        self.assertTrue(DEFAULT_POTATO_SETTINGS_SRC.exists())
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = LauncherConfig(
                engine="nvidia",
                preset="nitido",
                data_dir=str(root / "perfil"),
                cache_dir=str(root / "cache"),
                victory_exe=str(root / "bin-v21" / "victory.exe"),
                potato_exe=str(root / "bin-v22-potato" / "victory.exe"),
            )
            settings_p = root / "perfil" / "7952987A" / "storage" / "settings" / "settings.xml"
            settings_p.parent.mkdir(parents=True, exist_ok=True)
            settings_p.write_text("<user-original-settings/>", encoding="utf-8")

            # Enter Potato -> original backed up and OptiJuegos XML applied
            cfg.apply_preset("potato")
            notes = ensure_seeded_dirs(cfg)
            self.assertTrue(any("Potato" in n for n in notes))
            bak_p = settings_p.with_name("settings.xml.pre-potato.bak")
            self.assertTrue(bak_p.exists())
            self.assertEqual(bak_p.read_text(encoding="utf-8"), "<user-original-settings/>")
            self.assertNotEqual(settings_p.read_text(encoding="utf-8"), "<user-original-settings/>")

            # Leave Potato -> original settings.xml automatically restored!
            cfg.apply_preset("nitido")
            notes2 = ensure_seeded_dirs(cfg)
            self.assertTrue(any("restaurado" in n for n in notes2))
            self.assertFalse(bak_p.exists())
            self.assertEqual(settings_p.read_text(encoding="utf-8"), "<user-original-settings/>")

    def test_citizen_fps_pack_and_rage_cpu_cull_toggles(self) -> None:
        self.assertTrue((DEFAULT_CITIZEN_DIR / "common" / "data" / "visualsettings.xbs.dat").is_file())

        # Default nitido keeps Citizen FPS Pack and RAGE CPU Cull OFF
        cfg = LauncherConfig(engine="nvidia")
        env_default = build_victory_env(cfg, base_env={}, detected_vram_gib=12.0, detected_ram_gib=16.0)
        self.assertFalse(cfg.citizen_fps_pack)
        self.assertEqual(cfg.rage_cpu_cull, "off")
        self.assertNotIn("VICTORY_CITIZEN_DIR", env_default)
        self.assertNotIn("VICTORY_RAGE_CPU_CULL", env_default)

        # POTATO MAXIMO enables Citizen FPS Pack + RAGE CPU Cull = 2 + Onda 18 CPU/UMA wins automatically
        cfg.apply_preset("potato")
        self.assertTrue(cfg.citizen_fps_pack)
        self.assertEqual(cfg.rage_cpu_cull, "2")
        env_potato = build_victory_env(cfg, base_env={}, detected_vram_gib=12.0, detected_ram_gib=8.0)
        self.assertTrue(env_potato.get("VICTORY_CITIZEN_DIR", "").endswith(str(Path("mods") / "citizen")))
        self.assertEqual(env_potato.get("VICTORY_RAGE_CPU_CULL"), "2")
        self.assertEqual(env_potato.get("VICTORY_STARTUP_PRIORITIES"), "1")
        self.assertEqual(env_potato.get("VICTORY_TITLE_AFFINITY"), "free")
        self.assertEqual(env_potato.get("VICTORY_RAGE_SPIN_CAP"), "64")
        self.assertEqual(env_potato.get("VICTORY_UNIFIED_BACK"), "wc,coherent,unknown")

        # User can cleanly toggle Citizen FPS Pack OFF and CPU Cull to 1 or 3 (Zero Spawn) even inside Potato
        cfg.citizen_fps_pack = False
        cfg.rage_cpu_cull = "3"
        env_custom = build_victory_env(cfg, base_env={}, detected_vram_gib=12.0, detected_ram_gib=8.0)
        self.assertNotIn("VICTORY_CITIZEN_DIR", env_custom)
        self.assertEqual(env_custom.get("VICTORY_RAGE_CPU_CULL"), "3")

        # Switching back to nitido/qualidade cleanly disables both overrides
        cfg.apply_preset("qualidade")
        self.assertFalse(cfg.citizen_fps_pack)
        self.assertEqual(cfg.rage_cpu_cull, "off")

        # Save/load roundtrip + invalid value sanitization
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cfg.json"
            cfg.citizen_fps_pack = True
            cfg.rage_cpu_cull = "99"
            cfg.save(p)
            loaded = LauncherConfig.load(p)
            self.assertTrue(loaded.citizen_fps_pack)
            self.assertEqual(loaded.rage_cpu_cull, "off")

    def test_should_auto_trim_ram_8gb_safety(self) -> None:
        # 8 GB host in Potato mode: healthy 2.5-4.0 GiB free MUST NOT trigger 40s EmptyWorkingSet stutters!
        self.assertFalse(should_auto_trim_ram(used_pct=68, total_gib=7.9, free_gib=2.5, is_potato=True))
        self.assertFalse(should_auto_trim_ram(used_pct=81, total_gib=7.9, free_gib=1.5, is_potato=True))
        # Emergency low RAM (< 1.25 GiB) triggers safety trim even in Potato mode
        self.assertTrue(should_auto_trim_ram(used_pct=85, total_gib=7.9, free_gib=1.15, is_potato=True))
        # 8 GB host in non-Potato mode: does not trigger at 3.0 GiB free (unlike old free_g < 5.0 bug!)
        self.assertFalse(should_auto_trim_ram(used_pct=62, total_gib=7.9, free_gib=3.0, is_potato=False))
        self.assertTrue(should_auto_trim_ram(used_pct=86, total_gib=7.9, free_gib=1.1, is_potato=False))
        # 16+ GB hosts preserve the original 78% / <5.0 GiB rule
        self.assertFalse(should_auto_trim_ram(used_pct=65, total_gib=16.0, free_gib=5.6, is_potato=False))
        self.assertTrue(should_auto_trim_ram(used_pct=72, total_gib=16.0, free_gib=4.4, is_potato=False))
        self.assertTrue(should_auto_trim_ram(used_pct=80, total_gib=24.0, free_gib=5.2, is_potato=False))

    def test_mirror_download_and_sha256_verification(self) -> None:
        import functools
        import hashlib
        import http.server
        import io
        import json
        import threading
        import zipfile
        from core import DEFAULT_MIRROR_URL
        from deps import install_dependency, resolve_mirror_url

        self.assertEqual(LauncherConfig().mirror_url, DEFAULT_MIRROR_URL)
        self.assertTrue(DEFAULT_MIRROR_URL.startswith("https://"))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mirror_dir = root / "mirror"
            (mirror_dir / "runtimes").mkdir(parents=True)
            (mirror_dir / "sdks").mkdir(parents=True)

            # Build tiny valid-format PE payloads (>500 KiB for exes, >4 MiB for D3D12Core.dll)
            exe_v21 = b"MZ" + b"V21" + b"\x00" * 520_000
            exe_v22 = b"MZ" + b"V22" + b"\x00" * 520_000
            exe_larp = b"MZ" + b"LRP" + b"\x00" * 520_000
            exe_rx = b"MZ" + b"RX5" + b"\x00" * 520_000
            d3d_dll = b"MZ" + b"D3D" + b"\x00" * 4_100_000
            ffx_dll = b"MZ" + b"FFX" + b"\x00" * 20_000

            (mirror_dir / "runtimes" / "victory-v21-pgo.exe").write_bytes(exe_v21)
            (mirror_dir / "runtimes" / "victory-v22-potato.exe").write_bytes(exe_v22)
            (mirror_dir / "runtimes" / "larp-8gb-v1.1.6-3422e6e.exe").write_bytes(exe_larp)
            (mirror_dir / "runtimes" / "victory-rx580.exe").write_bytes(exe_rx)

            agility_zip_path = mirror_dir / "sdks" / "agility-sdk-1.620.2.zip"
            with zipfile.ZipFile(agility_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("D3D12/D3D12Core.dll", d3d_dll)

            ffx_zip_path = mirror_dir / "sdks" / "fidelityfx-v2.4.0.zip"
            with zipfile.ZipFile(ffx_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for nm in (
                    "amd_fidelityfx_loader_dx12.dll",
                    "amd_fidelityfx_upscaler_dx12.dll",
                    "amd_fidelityfx_framegeneration_dx12.dll",
                ):
                    zf.writestr(nm, ffx_dll)

            def h_file(p: Path) -> str:
                return hashlib.sha256(p.read_bytes()).hexdigest()

            manifest = {
                "schema": 1,
                "assets": {
                    "victory_v21_pgo": {"path": "runtimes/victory-v21-pgo.exe", "version": "v21-test", "sha256": h_file(mirror_dir / "runtimes" / "victory-v21-pgo.exe")},
                    "victory_v22_potato": {"path": "runtimes/victory-v22-potato.exe", "version": "v22-test", "sha256": h_file(mirror_dir / "runtimes" / "victory-v22-potato.exe")},
                    "larp_8gb": {"path": "runtimes/larp-8gb-v1.1.6-3422e6e.exe", "version": "larp-8gb-test", "sha256": h_file(mirror_dir / "runtimes" / "larp-8gb-v1.1.6-3422e6e.exe")},
                    "victory_rx580": {"path": "runtimes/victory-rx580.exe", "version": "rx-test", "sha256": h_file(mirror_dir / "runtimes" / "victory-rx580.exe")},
                    "agility_sdk": {"path": "sdks/agility-sdk-1.620.2.zip", "version": "1.620.2", "sha256": h_file(agility_zip_path)},
                    "amd_fsr": {"path": "sdks/fidelityfx-v2.4.0.zip", "version": "2.4.0", "sha256": h_file(ffx_zip_path)},
                },
            }
            (mirror_dir / "mirror-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            class QuietHandler(http.server.SimpleHTTPRequestHandler):
                def log_message(self, format: str, *args: object) -> None:
                    pass

            handler = functools.partial(QuietHandler, directory=str(mirror_dir))
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                install_root = root / "install"
                cfg = LauncherConfig(
                    engine="nvidia",
                    preset="potato",
                    victory_exe=str(install_root / "bin-v21-pgo" / "victory.exe"),
                    potato_exe=str(install_root / "bin-v22-potato" / "victory.exe"),
                    larp_exe=str(install_root / "bin-larp-8gb" / "larp.exe"),
                    amd_rdna_exe=str(install_root / "bin-v21-pgo" / "victory.exe"),
                    rx580_exe=str(install_root / "bin-amd-rx580" / "victory-rx580.exe"),
                    mirror_url=f"http://127.0.0.1:{port}/",
                )
                self.assertEqual(resolve_mirror_url(cfg), f"http://127.0.0.1:{port}")

                # 1. Valid downloads with SHA-256 verification pass for runtime_v19 (v21+v22+D3D12), rx580, and amd_fsr
                ok_nv, msg_nv = install_dependency("runtime_v19", cfg)
                self.assertTrue(ok_nv, msg_nv)
                self.assertEqual(Path(cfg.victory_exe).read_bytes(), exe_v21)
                self.assertEqual(Path(cfg.potato_exe).read_bytes(), exe_v22)
                self.assertEqual(Path(cfg.larp_exe).read_bytes(), exe_larp)
                self.assertEqual((Path(cfg.potato_exe).parent / "D3D12" / "D3D12Core.dll").read_bytes(), d3d_dll)
                self.assertEqual((Path(cfg.larp_exe).parent / "D3D12" / "D3D12Core.dll").read_bytes(), d3d_dll)

                ok_rx, msg_rx = install_dependency("runtime_rx580", cfg)
                self.assertTrue(ok_rx, msg_rx)
                self.assertEqual(Path(cfg.rx580_exe).read_bytes(), exe_rx)

                ok_fsr, msg_fsr = install_dependency("amd_fsr", cfg)
                self.assertTrue(ok_fsr, msg_fsr)
                self.assertEqual((Path(cfg.rx580_exe).parent / "fidelityfx" / "amd_fidelityfx_loader_dx12.dll").read_bytes(), ffx_dll)

                # 2. Tampered SHA-256 MUST be rejected and must NOT overwrite the target binary
                bad_rx = mirror_dir / "runtimes" / "victory-rx580.exe"
                bad_rx.write_bytes(b"MZ" + b"BAD" + b"\x00" * 520_000)
                ok_bad, msg_bad = install_dependency("runtime_rx580", cfg)
                self.assertFalse(ok_bad)
                self.assertIn("SHA-256", msg_bad)
                self.assertEqual(Path(cfg.rx580_exe).read_bytes(), exe_rx)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_onda21_v26_controls_and_potato_customization(self) -> None:
        cfg = LauncherConfig(engine="nvidia")
        cfg.apply_preset("potato")
        # User customizes Potato LOD, Small Cull, Zero Spawn, Flat Textures, Priority Cap, Heap Hooks & F4 auto-open
        cfg.rage_lod_scale = "0.06"
        cfg.rage_small_cull = "96.0"
        cfg.rage_vehicle_lod = "4.0"
        cfg.rage_cpu_cull = "3"
        cfg.rage_flat_textures = "on"
        cfg.rage_subrender_threads = "4"
        cfg.shadow_lift = "0.09"
        cfg.f4_modmenu_open = "3d"
        cfg.title_priority_max = "0"
        cfg.heap_hooks = "on"
        cfg.submit_split = "on"
        env = build_victory_env(cfg, base_env={}, detected_vram_gib=12.0, detected_cpu_threads=12, detected_ram_gib=8.0)
        self.assertEqual(env["VICTORY_LOD_SCALE"], "0.06")
        self.assertEqual(env["VICTORY_SMALL_CULL"], "96.0")
        self.assertEqual(env["VICTORY_VEHICLE_LOD_BIAS"], "4.0")
        self.assertEqual(env["VICTORY_RAGE_CPU_CULL"], "3")
        self.assertEqual(env["VICTORY_FLAT_WORLD_TEXTURES"], "1")
        self.assertEqual(env["VICTORY_RAGE_SUBRENDER_THREADS"], "4")
        self.assertEqual(env["VICTORY_SHADOW_LIFT"], "0.09")
        self.assertEqual(env["VICTORY_MODMENU_OPEN"], "3d")
        self.assertEqual(env["VICTORY_TITLE_PRIORITY_MAX"], "0")
        self.assertEqual(env["VICTORY_HEAP_HOOKS"], "1")
        self.assertEqual(env["VICTORY_SUBMIT_SPLIT"], "1")
        # Guard against Prison 0x20030000000 GPU page fault (bisect exp67a..d): ASK_FIRST must stay 0, ASK_EARLY=2!
        self.assertEqual(env["VICTORY_ASK_EARLY"], "2")
        self.assertEqual(env["VICTORY_ASK_FIRST"], "0")
        self.assertEqual(env["VICTORY_ASK_JOIN_COST"], "0")
        # On 6-core (12 threads), SUBMIT_CORE_ALONE stays 0 to prevent core starvation; 16+ threads unlocks it!
        self.assertEqual(env["VICTORY_SUBMIT_CORE_ALONE"], "0")
        env_16t = build_victory_env(cfg, base_env={}, detected_vram_gib=12.0, detected_cpu_threads=16, detected_ram_gib=16.0)
        self.assertEqual(env_16t["VICTORY_SUBMIT_CORE_ALONE"], "1")

        # Save/load roundtrip preserves all new v2.6 fields and sanitizes invalid values
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "v26.json"
            cfg.save(p)
            loaded = LauncherConfig.load(p)
            self.assertEqual(loaded.rage_lod_scale, "0.06")
            self.assertEqual(loaded.rage_cpu_cull, "3")
            self.assertEqual(loaded.heap_hooks, "on")
            self.assertEqual(loaded.submit_split, "on")
            self.assertEqual(loaded.f4_modmenu_open, "3d")

    def test_onda22_bonito_preset_port1_amd_reset_and_unified_binary(self) -> None:
        self.assertTrue(DEFAULT_BONITO_SKIP_FILE.exists())
        self.assertIn("skip-bonito-20fps.txt", DEFAULT_BONITO_SKIP_FILE.name)
        self.assertIn("bonito", BONITO_PRESETS)
        self.assertIn("rdna_bonito", BONITO_PRESETS)

        # 1. NVIDIA BONITO 20+ FPS on 8 GB RAM + RTX 3060 12 GB (real 256px textures, 1080p, PORT1, safe 8 GB RAM)
        nv = LauncherConfig(engine="nvidia")
        nv.apply_preset("bonito")
        self.assertTrue(nv.is_bonito_preset())
        self.assertFalse(nv.is_potato_preset())
        env_8g = build_victory_env(
            nv,
            base_env={},
            detected_vram_gib=12.0,
            detected_gpu_name="NVIDIA GeForce RTX 3060",
            detected_cpu_threads=12,
            detected_ram_gib=8.0,
        )
        for k, expected in (
            ("VICTORY_PORT_CONSTANTS", "1"),
            ("VICTORY_TEXTURE_MAX", "256"),
            ("VICTORY_FLAT_WORLD_TEXTURES", "0"),
            ("VICTORY_MAX_ANISO", "4"),
            ("VICTORY_DLSS_MODE", "performance"),
            ("VICTORY_LOD_SCALE", "0.09"),
            ("VICTORY_SMALL_CULL", "24.0"),
            ("VICTORY_VEHICLE_LOD_BIAS", "5.0"),
            ("VICTORY_AMBIENT", "0.75"),
            ("VICTORY_NO_SHADOWS", "1"),
            ("VICTORY_POTATO_EXTREME", "1"),
            ("VICTORY_RAGE_CPU_CULL", "2"),
            ("VICTORY_LOW_MEM", "potato"),
            ("VICTORY_CARD_WINDOWS_MB", "384"),
            ("VICTORY_WINDOWS_BAR_MB", "3584"),
            ("VICTORY_SEND_SPARE_MB", "64"),
            ("VICTORY_UPLOAD_POOL_MB", "24"),
            ("VICTORY_BUFFER_POOL_MB", "32"),
            ("VICTORY_TEXTURE_STAGE_MS", "1"),
            ("VICTORY_TEXSPK_PASS_MS", "1"),
            ("VICTORY_WS_TRIM_WATCHDOG", "1"),
            ("VICTORY_SUBMIT_SPLIT", "1"),
            ("VICTORY_HEAP_HOOKS", "1"),
            ("VICTORY_ASK_EARLY", "2"),
            ("VICTORY_ASK_FIRST", "0"),
            ("VICTORY_ASK_JOIN_COST", "0"),
        ):
            self.assertEqual(env_8g.get(k), expected, f"BONITO 8GB {k} mismatch")
        self.assertNotIn("VICTORY_TEXTURE_MIN_LOD", env_8g)
        self.assertNotIn("VICTORY_RO_BAR", env_8g)
        self.assertIn("skip-bonito-20fps.txt", env_8g.get("VICTORY_LEAVE_OUT", ""))
        self.assertIn("VICTORY_XMEM_PAGE_FILES", env_8g)

        # 2. AMD RDNA BONITO 20+ on 32 GB RAM (e.g. RX 7600 8 GB + 32 GB RAM): NO 8 GB pagefile/watchdog compromises!
        rdna = LauncherConfig()
        rdna.set_engine("amd_rdna")
        self.assertEqual(rdna.preset, "rdna_bonito")
        env_32g = build_victory_env(
            rdna,
            base_env={},
            detected_vram_gib=8.0,
            detected_gpu_name="AMD Radeon RX 7600",
            detected_cpu_threads=12,
            detected_ram_gib=32.0,
        )
        self.assertEqual(env_32g["VICTORY_DLSS"], "0")
        self.assertEqual(env_32g["VICTORY_PORT_CONSTANTS"], "1")
        self.assertEqual(env_32g["VICTORY_TEXTURE_MAX"], "256")
        self.assertEqual(env_32g["VICTORY_DYNAMIC_SLOTS"], "262144")
        self.assertEqual(env_32g["VICTORY_KEEP_FREED"], "1")
        self.assertEqual(env_32g["VICTORY_WS_TRIM_MB"], "0")
        self.assertNotIn("VICTORY_LOW_MEM", env_32g)
        self.assertNotIn("VICTORY_XMEM_PAGE_FILES", env_32g)
        self.assertNotIn("VICTORY_WS_TRIM_WATCHDOG", env_32g)
        self.assertIn("skip-bonito-20fps.txt", env_32g.get("VICTORY_LEAVE_OUT", ""))

        # 3. Switching AMD RDNA from rdna_potato -> equilibrado resets every stale Potato RAGE 9 field cleanly
        rdna.apply_preset("rdna_potato")
        self.assertEqual(rdna.ambient, "0.6")
        self.assertTrue(rdna.rage_no_shadows)
        rdna.apply_preset("equilibrado")
        self.assertEqual(rdna.ambient, "0.8")
        self.assertFalse(rdna.rage_no_shadows)
        self.assertEqual(rdna.rage_low_shadows, "2")
        self.assertEqual(rdna.rage_lod_scale, "0.25")
        self.assertEqual(rdna.rage_small_cull, "2.0")
        self.assertEqual(rdna.rage_flat_textures, "off")
        self.assertFalse(rdna.citizen_fps_pack)
        self.assertEqual(rdna.rage_cpu_cull, "off")

        # 4. Unified v22 binary routing + BONITO settings.xml backup & restore + custom exe override
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            v21 = root / "bin-v21-pgo" / "victory.exe"
            v22 = root / "bin-v22-potato" / "victory.exe"
            custom = root / "custom-build" / "victory.exe"
            for p in (v21, v22, custom):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"MZ")
            cfg = LauncherConfig(
                engine="nvidia",
                preset="nitido",
                victory_exe=str(v21),
                potato_exe=str(v22),
                data_dir=str(root / "perfil"),
                cache_dir=str(root / "cache"),
            )
            # Even on nitido/bonito/qualidade, active_exe routes to v22 PGO!
            self.assertEqual(cfg.active_exe(), str(v22))
            # Explicit custom non-legacy exe is respected!
            cfg.victory_exe = str(custom)
            self.assertEqual(cfg.active_exe(), str(custom))

            # BONITO backs up & restores settings.xml cleanly
            sp = root / "perfil" / "7952987A" / "storage" / "settings" / "settings.xml"
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text("<orig-bonito-test/>", encoding="utf-8")
            cfg.apply_preset("bonito")
            notes = ensure_seeded_dirs(cfg)
            self.assertTrue(any("Bonito" in n for n in notes))
            self.assertTrue(sp.with_name("settings.xml.pre-potato.bak").exists())
            cfg.apply_preset("nitido")
            ensure_seeded_dirs(cfg)
            self.assertEqual(sp.read_text(encoding="utf-8"), "<orig-bonito-test/>")

            # Legacy maxfps saved in config upgrades seamlessly to bonito on load()
            cfg_p = root / "legacy-v26.json"
            cfg.preset = "maxfps"
            cfg.save(cfg_p)
            reloaded = LauncherConfig.load(cfg_p)
            self.assertEqual(reloaded.preset, "bonito")

    def test_onda23_larp_8gb_bonito_zero_uma_and_fallback(self) -> None:
        self.assertTrue(DEFAULT_LARP_SETTINGS_SRC.exists())
        self.assertTrue(DEFAULT_LARP_RT_SKIP_FILE.exists())

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            v22 = root / "bin-v22-potato" / "victory.exe"
            larp_bin = root / "Larp" / "bin"
            larp_exe = larp_bin / "larp.exe"
            for p in (v22, larp_exe):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"MZ" + b"\x00" * 520_000)
            (larp_bin / "dlss").mkdir(exist_ok=True)
            (larp_bin / "fsr").mkdir(exist_ok=True)
            (larp_bin / "shader-replace").mkdir(exist_ok=True)

            larp_cache = root / "cache-larp"
            blobs_dir = larp_cache / "pipelines" / "blobs-windows-v1-test"
            blobs_dir.mkdir(parents=True, exist_ok=True)
            for i in range(70):
                (blobs_dir / f"blob_{i:03d}").write_bytes(b"b")

            cfg = LauncherConfig(
                engine="nvidia",
                preset="nitido",
                victory_exe=str(v22),
                potato_exe=str(v22),
                larp_exe=str(larp_exe),
                larp_cache_dir=str(larp_cache),
                data_dir=str(root / "perfil"),
                cache_dir=str(root / "cache-nv"),
                game_dir=str(root / "GTA6"),
            )
            # Non-bonito stays on VIctory v22
            self.assertFalse(cfg.uses_larp())
            self.assertEqual(cfg.active_exe(), str(v22))

            # Bonito routes automatically to larp 8 GB Edition with exact GOLD exp83h env & CLI!
            cfg.apply_preset("bonito")
            self.assertTrue(cfg.uses_larp())
            self.assertEqual(cfg.active_exe(), str(larp_exe))
            self.assertEqual(cfg.active_cache_dir(), str(larp_cache))

            cmd = build_command(cfg, "play")
            self.assertEqual(cmd[0], str(larp_exe))
            self.assertIn("--stream-budget", cmd)
            self.assertIn("1850", cmd)
            self.assertIn("--card-budget", cmd)
            self.assertIn("7680", cmd)
            self.assertIn("-skipToIIS", cmd)
            self.assertEqual(build_command(cfg, "preload")[1:3], ["translate", "--pipelines"])

            env = build_runtime_env(cfg, base_env={"VICTORY_OLD": "x", "LARP_OLD": "y"}, detected_vram_gib=12.0, detected_cpu_threads=12, detected_ram_gib=8.0)
            self.assertNotIn("VICTORY_OLD", env)
            self.assertNotIn("LARP_OLD", env)
            self.assertNotIn("LARP_TEXTURE_DETAIL", env)  # Full 100% textures on 12 GB!
            for k, expected in (
                ("LARP_RESOLUTION", "1920x1080"),
                ("LARP_UPSCALER", "dlss"),
                ("LARP_UPSCALER_SCALE", "0.5"),
                ("LARP_FRAME_GENERATION", "off"),
                ("LARP_REFLEX", "off"),
                ("LARP_CPU_TARGET_PCT", "75"),
                ("LARP_LAZY_PIPELINES", "1"),
                ("LARP_NO_HOLD", "1"),
                ("LARP_LAZY_PREWARM_DRAWN", "1"),
                ("LARP_MAX_DRAWN_KEEP", "1024"),
                ("LARP_PIPELINE_WAIT_MS", "8"),
                ("LARP_PRELOAD_THREADS", "2"),
                ("LARP_DSTORAGE_WORKERS", "3"),
                ("LARP_SUBRENDER_WORKERS", "6"),
                ("LARP_WS_TRIM_MB", "1750"),
                ("LARP_HEAP_MB", "64"),
                ("LARP_TILE_HEAPS", "1"),
                ("LARP_TEXHEAP_MB", "32"),
                ("LARP_KEPT_MIPS_MB", "384"),
                ("LARP_MEMORY_ORPHANS", "1"),
                ("LARP_OWNERLESS_VIEWS", "262144"),
                ("LARP_NO_RT", "1"),
                ("LARP_NO_SHADOWS", "1"),
                ("LARP_LOW_VOLUMETRIC", "1"),
                ("LARP_VOLUMETRIC_QUALITY", "0"),
                ("LARP_TESS_LOW", "1"),
                ("LARP_TREE_TESS", "0"),
                ("LARP_LOD_SCALE", "0.09"),
                ("LARP_SMALL_CULL", "32.0"),
                ("LARP_VEHICLE_LOD_BIAS", "6.0"),
                ("LARP_POTATO_EXTREME", "bonito"),
                ("LARP_RAGE_CPU_CULL", "2"),
                ("LARP_RAGE_SPIN_CAP", "32"),
                ("LARP_LEAVE_OUT", LARP_RT_SHADOW_SKIP_HASHES),
            ):
                self.assertEqual(env.get(k), expected, f"larp 8GB {k} mismatch")

            # Optional FSR FrameGen 2x and 6 GB VRAM texture cap work cleanly
            cfg.framegen = "fsr"
            env_fg = build_larp_env(cfg, base_env={}, detected_vram_gib=6.0, detected_cpu_threads=12, detected_ram_gib=8.0)
            self.assertEqual(env_fg["LARP_FRAME_GENERATION"], "2x")
            self.assertEqual(env_fg["LARP_FRAME_GENERATOR"], "fsr")
            self.assertEqual(env_fg["LARP_TEXTURE_DETAIL"], "1")
            self.assertEqual(env_fg["LARP_RESOLUTION"], "1280x720")

            # Fast scandir cache check recognizes larp's blobs-windows-v1-* as warm
            st = inspect_cache_status(str(larp_cache))
            self.assertTrue(st.is_warm)

            # settings.ini backup & restore on Bonito enter/exit
            ini_p = root / "perfil" / "7952987A" / "settings.ini"
            ini_p.parent.mkdir(parents=True, exist_ok=True)
            ini_p.write_text("[picture]\ncustom = 1\n", encoding="utf-8")
            notes = ensure_seeded_dirs(cfg)
            self.assertTrue(any("settings.ini" in n for n in notes))
            self.assertIn("grass_lod = 0.25", ini_p.read_text(encoding="utf-8"))
            self.assertTrue(ini_p.with_name("settings.ini.pre-bonito.bak").exists())
            cfg.apply_preset("nitido")
            ensure_seeded_dirs(cfg)
            self.assertEqual(ini_p.read_text(encoding="utf-8"), "[picture]\ncustom = 1\n")
            self.assertFalse(ini_p.with_name("settings.ini.pre-bonito.bak").exists())

            # Clean fallback to VIctory Wave 4.0 when larp.exe is absent or disabled
            cfg.apply_preset("bonito")
            cfg.use_larp_for_bonito = False
            self.assertFalse(cfg.uses_larp())
            self.assertEqual(cfg.active_exe(), str(v22))
            fb_env = build_runtime_env(cfg, base_env={}, detected_vram_gib=12.0, detected_ram_gib=8.0)
            self.assertIn("VICTORY_PORT_CONSTANTS", fb_env)
            self.assertNotIn("LARP_NO_RT", fb_env)


if __name__ == "__main__":
    unittest.main(verbosity=2)
