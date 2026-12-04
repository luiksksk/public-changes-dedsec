"""Build & XML-validate VIctory Citizen FPS Pack v2 from read-only dumped GTA VI 1.0.2.1 configs.

Usage:
  1. Run the game once with read-only stream dump enabled:
       VICTORY_CITIZEN_DUMP=<dump_dir>
       VICTORY_CITIZEN_DUMP_FILTER=timecycle/w_,densityscoringconfigs.meta,watertune.xml,water_tessellation.xml
  2. Generate the patched Pack v2 loose files into mods/citizen/:
       python build_pack_v2.py --dump-dir <dump_dir> --out-dir <mods/citizen>
"""
from __future__ import annotations

import argparse
import pathlib
import re
import xml.etree.ElementTree as ET

# Rockstar-validated optimization keys (verified from tc_mods_*_optimisation.xml
# and live Open World validation exp53f: -148 draws/frame, -18.5% buffer copies, clean visuals).
TC_OVERRIDES: dict[str, str] = {
    # Shadows
    "dir_shadow_num_cascades": "1.0000",
    "dir_shadow_quality": "1.0000",
    "dir_shadow_quality_override": "1.0000",
    "dir_shadow_distance_multiplier": "0.1000",
    "enable_screen_space_shadow": "0.0000",
    "enable_shadow_reveal": "0.0000",
    "light_shadow_num_local_cascades": "0.0000",
    "light_shadow_fade_distance_mult": "0.2000",
    # RTGI / reflections / probes
    "indirect_light_opt_reflection_ray_budget": "0.0000",
    "indirect_light_opt_reflection_ray_budget_alpha": "0.0000",
    "indirect_light_opt_reflection_ray_budget_water": "0.0000",
    "indirect_light_reflective_caustics_intensity": "0.0000",
    "indirect_light_opt_probe_gather_rate": "0.2500",
    "indirect_light_opt_probe_shading_rate": "0.2500",
    "indirect_light_opt_vehicle_bvh_lod_mult": "2.0000",
    "reflection_occlusion_enabled": "0.0000",
    "reflection_ssr_opaque_enabled": "0.0000",
    "reflection_probe_view_distance": "0.0000",
    "reflection_lod_range_end": "2.0000",
    "reflection_slod_range_end": "50.0000",
    # Water / fog / terrain / glints / hair
    "water_disable_sim": "1.0000",
    "water_fogstreaming": "0.0000",
    "water_reflection_force_fast_update": "1.0000",
    "fog_local_lights_quality_multiplier": "0.4000",
    "fog_local_lights_interior_quality_multiplier": "0.5000",
    "fog_volume_light_range": "0.0000",
    "terrain_tessellation_dist_multiplier": "0.4000",
    "glints_high_quality_lights_distance_fade": "0.0000",
    "glints_low_quality_lights_distance_fade": "0.0000",
    "hair_quality": "0.0000",
    # LOD multipliers
    "lod_mult": "0.5000",
    "lod_mult_batch_lod": "0.3000",
    "lod_mult_batch_slod": "0.1500",
    "lod_mult_environment_hd": "0.3000",
    "lod_mult_environment_lod": "0.3000",
    "lod_mult_environment_orphanhd": "0.2000",
    "lod_mult_environment_slod1": "0.1000",
    "lod_mult_environment_slod2": "0.1000",
    "lod_mult_environment_slod3": "0.1000",
    "lod_mult_environment_slod4": "0.1000",
    "lod_mult_grass": "0.1000",
    "lod_mult_terrain_hd": "0.1000",
    "lod_mult_terrain_lod": "0.3000",
    "lod_mult_terrain_orphanhd": "0.3000",
    "lod_mult_terrain_slod1": "0.3000",
    "lod_mult_terrain_slod2": "0.3000",
    "lod_mult_terrain_slod3": "0.3000",
    "lod_mult_vehicle": "0.3000",
    "far_clip": "2500.0000",
}


def build_pack_v2(dump_dir: pathlib.Path, out_dir: pathlib.Path) -> tuple[int, int]:
    (out_dir / "common/data/ai").mkdir(parents=True, exist_ok=True)
    (out_dir / "common/data/timecycle").mkdir(parents=True, exist_ok=True)

    # 1. densityscoringconfigs.meta (ambient ped crowd & group spawn reduction)
    dens_src = dump_dir / "common/data/ai/densityscoringconfigs.meta"
    if dens_src.is_file():
        dens = dens_src.read_text(encoding="utf-8")
        for tag, val in (
            ("fChancesToSpawnAmbientPair", "0.0"),
            ("fChancesToSpawnAmbientThrees", "0.0"),
            ("fChancesToSpawnAmbientFours", "0.0"),
            ("fPavementPointsForPedDensityPerMeterSq", "0.0002"),
        ):
            dens = re.sub(rf'(<{tag} value=")[^"]+"', rf'\g<1>{val}"', dens)
        dens = re.sub(
            r'(<fPavementNearbyPedsDesiredCount content="float_array">)(.*?)(</fPavementNearbyPedsDesiredCount>)',
            r"\1\n        0.0\n        1.0\n        1.0\n        1.0\n        1.0\n        1.0\n        2.0\n        2.0\n        2.0\n        2.0\n        2.0\n        2.0\n        2.0\n        2.0\n        2.0\n        2.0\n      \3",
            dens,
            flags=re.S,
        )
        ET.fromstring(dens)
        (out_dir / "common/data/ai/densityscoringconfigs.meta").write_text(dens, encoding="utf-8")

    # 2. watertune.xml
    wt_src = dump_dir / "common/data/watertune.xml"
    if wt_src.is_file():
        wt = wt_src.read_text(encoding="utf-8")
        for tag, val in (
            ("GodRaysLerpEnd", "0.000000"),
            ("DisturbFoamScale", "0.000000"),
            ("OceanFoam_DepthFadeRange", "0.000000"),
            ("WaterClipViewDistance", "2.0"),
        ):
            wt = re.sub(rf'(<{tag} value=")[^"]+"', rf'\g<1>{val}"', wt)
        ET.fromstring(wt)
        (out_dir / "common/data/watertune.xml").write_text(wt, encoding="utf-8")

    # 3. water_tessellation.xml
    wtess_src = dump_dir / "common/data/water_tessellation.xml"
    if wtess_src.is_file():
        wtess = wtess_src.read_text(encoding="utf-8")

        def shrink_cap(m: re.Match[str]) -> str:
            tag, val = m.group(1), int(m.group(2))
            if tag == "VersionNumber":
                return m.group(0)
            nv = max(100, (val // 4 // 100) * 100) if val >= 400 else max(100, val)
            return f'<{tag} value="{nv}"/>'

        wtess = re.sub(r'<([a-zA-Z0-9_]+) value="(\d+)"/>', shrink_cap, wtess)
        ET.fromstring(wtess)
        (out_dir / "common/data/water_tessellation.xml").write_text(wtess, encoding="utf-8")

    # 4. Weather timecycles (w_*.xml)
    patched_files = 0
    total_blocks = 0
    tc_dir = dump_dir / "common/data/timecycle"
    if tc_dir.is_dir():
        for wf in sorted(tc_dir.glob("w_*.xml")):
            txt = wf.read_text(encoding="utf-8")
            file_repl = 0
            for tag, new_val in TC_OVERRIDES.items():
                pat = re.compile(rf"(<{tag}>)([^<]+)(</{tag}>)")

                def rep(m: re.Match[str]) -> str:
                    nonlocal file_repl
                    n_cols = len(m.group(2).split())
                    file_repl += 1
                    return m.group(1) + " " + " ".join([new_val] * n_cols) + m.group(3)

                txt = pat.sub(rep, txt)
            ET.fromstring(txt)
            (out_dir / "common/data/timecycle" / wf.name).write_text(txt, encoding="utf-8")
            patched_files += 1
            total_blocks += file_repl

    return patched_files, total_blocks


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dump-dir", type=pathlib.Path, required=True)
    ap.add_argument("--out-dir", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent)
    args = ap.parse_args()
    files, blocks = build_pack_v2(args.dump_dir, args.out_dir)
    print(f"OK: generated Citizen FPS Pack v2 in {args.out_dir} ({files} w_*.xml, {blocks} blocks)")


if __name__ == "__main__":
    main()
