"""Unit tests for VIctory Engine Deck (NVIDIA RTX, AMD RDNA2+, AMD RX 580 No-Mesh-Shaders)."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import (
    DEFAULT_CACHE_DIR,
    DEFAULT_RX580_EXE,
    DEFAULT_RX580_FFX_DIR,
    LauncherConfig,
    PreloadProgress,
    backup_saves,
    build_command,
    build_victory_env,
    classify_gpu_engine,
    clear_engine_cache,
    detect_drive_is_hdd,
    ensure_seeded_dirs,
    inspect_cache_status,
    query_system_ram,
    resolve_fidelityfx_dir,
    resolve_storage_plan,
    trim_working_set,
)
from app import WIN_H, WIN_W, calculate_layout_transform
from deps import get_pe_file_version, inspect_dependencies, is_agility_sdk_current
from updater import LocalVersion, PRESERVE_NAMES, UpdateCheckResult


def _fake_runtime_tree(root: Path) -> Path:
    """Creates a hermetic runtime folder with the DLLs the tests expect, so CI
    never depends on binaries present only on the maintainer's machine."""
    bin_dir = root / "bin-v19-pgo"
    streamline = bin_dir / "streamline"
    streamline.mkdir(parents=True, exist_ok=True)
    fake_pe = b"MZ" + b"\x00" * 4096
    for dll in ("sl.interposer.dll", "nvngx_dlss.dll"):
        (streamline / dll).write_bytes(fake_pe)
    ffx = bin_dir / "fidelityfx"
    ffx.mkdir(parents=True, exist_ok=True)
    for dll in (
        "amd_fidelityfx_loader_dx12.dll",
        "amd_fidelityfx_upscaler_dx12.dll",
        "amd_fidelityfx_framegeneration_dx12.dll",
    ):
        (ffx / dll).write_bytes(fake_pe)
    return bin_dir



class EngineDeckTests(unittest.TestCase):
    def test_responsive_window_keeps_aspect_and_centers_content(self) -> None:
        small = calculate_layout_transform(810, 488)
        self.assertAlmostEqual(small.scale, 0.75)
        self.assertAlmostEqual(small.offset_x, 0.0)
        self.assertAlmostEqual(small.offset_y, 0.25)

        wide = calculate_layout_transform(1600, 650)
        self.assertAlmostEqual(wide.scale, 650 / WIN_H)
        self.assertGreater(wide.offset_x, 0.0)
        self.assertEqual(wide.offset_y, 0.0)

        tall = calculate_layout_transform(WIN_W, 900)
        self.assertAlmostEqual(tall.scale, 1.0)
        self.assertEqual(tall.offset_x, 0.0)
        self.assertGreater(tall.offset_y, 0.0)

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

    def test_invalid_config_is_reported_and_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            warnings: list[str] = []

            # 1. Broken JSON is quarantined, never overwritten, and defaults are used.
            corrupt = root / "corrupt.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            cfg = LauncherConfig.load(corrupt, report=warnings.append)
            self.assertEqual(cfg.engine, "nvidia")
            self.assertFalse(corrupt.exists())
            kept = list(root.glob("corrupt.invalid-*.json"))
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0].read_text(encoding="utf-8"), "{not valid json")
            self.assertTrue(any("ilegível" in w for w in warnings))

            # 2. Wrong types / unknown values fall back to defaults without rewriting the file.
            bad = root / "bad.json"
            original = {
                "engine": "does-not-exist",
                "preset": "does-not-exist",
                "fullscreen": "yes",
                "mem_clean_interval_s": "abc",
                "warm_jobs": 999,
                "rx580_output": "640x480",
                "fps_max": 30,
                "unknown_key": True,
            }
            bad.write_text(json.dumps(original), encoding="utf-8")
            warnings.clear()
            cfg = LauncherConfig.load(bad, report=warnings.append)
            self.assertEqual(cfg.engine, "nvidia")
            self.assertFalse(cfg.fullscreen)
            self.assertEqual(cfg.mem_clean_interval_s, 40)
            self.assertEqual(cfg.warm_jobs, 12)
            self.assertEqual(cfg.rx580_output, "1280x720")
            self.assertEqual(cfg.fps_max, "60")
            self.assertEqual(json.loads(bad.read_text(encoding="utf-8")), original)
            self.assertTrue(warnings)
            self.assertTrue(any("unknown_key" in w for w in warnings))

    def test_github_token_never_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "deck.json"
            LauncherConfig(github_token="ghp_secret").save(p)
            raw = json.loads(p.read_text(encoding="utf-8"))
            self.assertNotIn("github_token", raw)

            # A legacy plaintext token is loaded in memory but stripped from the file.
            raw["github_token"] = "ghp_legacy"
            p.write_text(json.dumps(raw), encoding="utf-8")
            warnings: list[str] = []
            loaded = LauncherConfig.load(p, report=warnings.append)
            self.assertEqual(loaded.github_token, "ghp_legacy")
            self.assertNotIn("github_token", json.loads(p.read_text(encoding="utf-8")))
            self.assertTrue(any("token" in w for w in warnings))

            # Environment variables win and are never serialized.
            with mock.patch.dict(os.environ, {"VICTORY_GITHUB_TOKEN": "ghp_env"}):
                loaded_env = LauncherConfig.load(p)
            self.assertEqual(loaded_env.github_token, "ghp_env")
            loaded_env.save(p)
            self.assertNotIn("github_token", json.loads(p.read_text(encoding="utf-8")))

    def test_env_and_commands_for_all_three_engines(self) -> None:
        # 1. NVIDIA RTX v19 PGO (runtime assets staged in a temp dir for hermetic CI)
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        bin_dir = _fake_runtime_tree(Path(td.name))
        nv = LauncherConfig(
            engine="nvidia",
            victory_exe=str(bin_dir / "victory.exe"),
            amd_rdna_exe=str(bin_dir / "victory.exe"),
            rx580_exe=str(bin_dir / "victory-rx580.exe"),
        )
        nv_env = build_victory_env(nv, base_env={"PATH": "C:\\Windows", "VICTORY_OLD": "x"})
        self.assertNotIn("VICTORY_OLD", nv_env)
        self.assertEqual(nv_env["VICTORY_DLSS"], "1")
        self.assertEqual(nv_env["VICTORY_DLSS_PRESET"], "k")
        self.assertEqual(nv_env["VICTORY_PORT_CONSTANTS"], "0")
        self.assertEqual(nv_env["VICTORY_WS_TRIM_COOLDOWN_S"], "40")
        self.assertEqual(build_command(nv, "shaders")[1], "shaders")
        self.assertEqual(build_command(nv, "warm")[1], "warm")
        self.assertEqual(build_command(nv, "preload")[1], "preload")

        # 2. AMD RDNA2+
        rdna = LauncherConfig()
        rdna.set_engine("amd_rdna")
        rdna_env = build_victory_env(rdna, base_env={})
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
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        bin_dir = _fake_runtime_tree(Path(td.name))
        cfg = LauncherConfig(
            engine="nvidia",
            victory_exe=str(bin_dir / "victory.exe"),
            amd_rdna_exe=str(bin_dir / "victory.exe"),
            rx580_exe=str(bin_dir / "victory-rx580.exe"),
        )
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
            state = Path(td) / "install-state.json"
            LocalVersion(version="2.1.0", commit="12345678abcdef").save(vp, state)
            raw = json.loads(vp.read_text(encoding="utf-8"))
            self.assertNotIn("commit", raw)
            self.assertEqual(raw["version"], "2.1.0")
            loaded = LocalVersion.load(vp, state)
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

            # 3. backup_saves works without LAB_DIR and never overwrites a backup made in the same second
            zip_out = backup_saves(cfg.data_dir, backups_root=root / "backups")
            second_zip = backup_saves(cfg.data_dir, backups_root=root / "backups")
            self.assertTrue(zip_out.exists())
            self.assertTrue(second_zip.exists())
            self.assertNotEqual(zip_out, second_zip)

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
        self.assertEqual(env.get("VICTORY_RO_BAR"), "0")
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

        # 2. v21 20 FPS TURBO preset sets DLSS UltraPerformance K + all 11 Hydra controls + aggressive cull
        nv.apply_preset("maxfps")
        env_turbo = build_victory_env(nv, base_env={})
        self.assertEqual(env_turbo.get("VICTORY_DLSS_MODE"), "ultraperformance")
        self.assertEqual(env_turbo.get("VICTORY_LOW_SHADOWS"), "2")
        self.assertEqual(env_turbo.get("VICTORY_SMALL_CULL"), "4.5")
        self.assertEqual(env_turbo.get("VICTORY_TESS_LOW"), "1")

        # 3. v21 ORIGINAL preset disables all 11 Hydra RAGE 9 overrides cleanly
        nv.apply_preset("qualidade")
        nv.ro_bar_rebar = True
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
        self.assertEqual(env_orig.get("VICTORY_RO_BAR"), "1")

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
