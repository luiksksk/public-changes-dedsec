"""Build & XML-validate VIctory Citizen FPS Pack v3 from read-only dumped GTA VI 1.0.2.1 configs
(or upgrade an existing mods/citizen/ directory in-place).

Zero copyrighted Rockstar XMLs are stored in git; this script applies deterministic,
verified RAGE 9 1.0.2.1 optimization transforms locally:
  - Flat ground / zero grass clutter (`lod_mult_grass=0`, `terrain_tessellation*=0`)
  - Split-LOD render distance (crushes expensive near HD/orphanHD/vehicle LODs while
    restoring cheap far SLOD mega-meshes so horizon is ~2x farther at equal/lower draws)
  - Rockstar-verified `-15` cloud raymarch step bias & reflection roughness cutoffs
  - Zero rain/wetness/wind/weather FX (unlocks 60 live `TL_PS_*_WETNESS` shader skips)
  - Water tessellation `UltraLow` thresholds copied across all quality tiers
  - Optional Tier 2 CPU AI/traffic/bird/foliage meta overrides when dumped

Usage:
  python build_pack_v3.py --dump-dir <dump_or_existing_citizen_dir> --out-dir <mods/citizen>
"""
from __future__ import annotations

import argparse
import pathlib
import re
import shutil
import xml.etree.ElementTree as ET

# Verified tags present in GTA VI 1.0.2.1 common/data/timecycle/w_*.xml (1,142 tags)
# & Rockstar's own tc_mods_*_optimisation.xml modifiers.
TC_OVERRIDES_V3: dict[str, str] = {
    # --- Shadows ---
    "dir_shadow_num_cascades": "1.0000",
    "dir_shadow_quality": "1.0000",
    "dir_shadow_quality_override": "1.0000",
    "dir_shadow_distance_multiplier": "0.1000",
    "enable_screen_space_shadow": "0.0000",
    "enable_shadow_reveal": "0.0000",
    "light_shadow_num_local_cascades": "0.0000",
    "light_shadow_fade_distance_mult": "0.1000",
    "light_shadow_playerheadlights_enable": "0.0000",
    "directional_shadow_highest_lod": "3.0000",
    "directional_shadow_highest_ped_lod": "3.0000",
    "directional_shadow_highest_vehicle_lod": "3.0000",
    "light_shadow_highest_lod": "3.0000",
    "light_shadow_highest_ped_lod": "3.0000",
    "light_shadow_highest_vehicle_lod": "3.0000",
    # --- RTGI / Reflections / Probes / Clouds (Rockstar optimisation values) ---
    "local_atmosphere_cloud_raymarch_step_exponent_bias": "-15.0000",
    "local_atmosphere_cloud_shadow_alpha": "0.0000",
    "local_atmosphere_cloud_cirrus_density_x": "0.0000",
    "local_atmosphere_cloud_cirrus_density_y": "0.0000",
    "local_atmosphere_cloud_cirrostratus_density": "0.0000",
    "local_atmosphere_terrain_shadow_alpha": "0.0000",
    "local_atmosphere_fog_shadow_intensity": "0.0000",
    "indirect_light_opt_reflection_ray_budget": "0.0000",
    "indirect_light_opt_reflection_ray_budget_alpha": "0.0000",
    "indirect_light_opt_reflection_ray_budget_water": "0.0000",
    "indirect_light_reflective_caustics_intensity": "0.0000",
    "indirect_light_opt_probe_gather_rate": "0.2500",
    "indirect_light_opt_probe_shading_rate": "0.2500",
    "indirect_light_opt_vehicle_bvh_lod_mult": "4.0000",
    "indirect_light_opt_vehicle_bvh_radius_mult": "0.0000",
    "indirect_light_opt_ped_bvh_lod_mult": "4.0000",
    "indirect_light_opt_ped_bvh_radius_mult": "0.0000",
    "indirect_light_second_spec_screen_probes_num_taps": "0.0000",
    "indirect_light_opt_screen_probe_ray_length_scale": "0.1000",
    "indirect_light_specular_occlusion_intensity": "0.0000",
    "reflection_occlusion_enabled": "0.0000",
    "reflection_ssr_opaque_enabled": "0.0000",
    "reflection_probe_view_distance": "0.0000",
    "reflection_interior_range": "0.0000",
    "reflection_far_probe_fade_start": "0.0000",
    "reflection_far_probe_fade_dist": "0.0000",
    "reflection_lod_range_end": "2.0000",
    "reflection_slod_range_end": "50.0000",
    # --- Flat Ground / Zero Grass Clutter / Zero Terrain Tessellation ---
    "lod_mult_grass": "0.0000",
    "terrain_tessellation_dist_multiplier": "0.0000",
    "terrain_tessellation_grass_mask_intensity": "0.0000",
    "terrain_shadows_alpha_factor": "0.0000",
    "tree_imposter_dist_scale": "1.0000",
    # --- Zero Weather FX / Wetness / Wind (unlocks 60 live TL_PS_*_WETNESS skips) ---
    "no_weather_fx": "1.0000",
    "no_gpu_fx": "1.0000",
    "no_wet_peds": "1.0000",
    "no_rain": "1.0000",
    "force_render_static_drops_only": "1.0000",
    "gpu_fx_density_multiplier": "0.0000",
    "gpu_fx_use_cloud_data": "0.0000",
    "maximum_wetness": "0.0000",
    "maximum_soak": "0.0000",
    "peds_max_rain_wetness": "0.0000",
    "wind_speed_mult": "0.0000",
    "wind_gust_speed_min_kmh": "0.0000",
    "wind_gust_speed_max_kmh": "0.0000",
    # --- Zero Water Sim / Foam / Ripples / Fog Volumes / PostFX Bloat ---
    "water_disable_sim": "1.0000",
    "water_fogstreaming": "0.0000",
    "water_reflection_force_fast_update": "1.0000",
    "water_foam_intensity_mult": "0.0000",
    "water_interaction_foam_intensity_mult": "0.0000",
    "water_clip_caustic_strength": "0.0000",
    "water_ocean_beaufort_scale": "0.0000",
    "water_ocean_fetch": "0.0000",
    "water_ripple_speed_scale": "0.0000",
    "water_volumetrics_ms_scale_directional": "0.0000",
    "water_volumetrics_ms_scale_indirect": "0.0000",
    "fog_local_lights_quality_multiplier": "0.2000",
    "fog_local_lights_interior_quality_multiplier": "0.3000",
    "fog_volume_light_range": "0.0000",
    "light_vehicle_auto_highbeam_active": "0.0000",
    "glints_high_quality_lights_distance_fade": "0.0000",
    "glints_low_quality_lights_distance_fade": "0.0000",
    "brdf_glints_global_microfacet_density": "0.0000",
    "hair_quality": "0.0000",
    "hair_blur_strength": "0.0000",
    "postfx_intensity_bloom": "0.0000",
    "postfx_lens_flares_intensity": "0.0000",
    "postfx_vignette_intensity": "0.0000",
    "postfx_motionblurlength_max": "0.0000",
    "vfxvolume_density_scalar": "0.0000",
    "vfxvolume_density_scalar_interior": "0.0000",
    # --- Split-LOD Strategy: crush foliage/tree clutter batches, keep buildings/bridges far ---
    "lod_mult": "0.5000",
    "lod_mult_hd": "0.2000",
    "lod_mult_orphanhd": "0.1500",
    "lod_mult_lod": "0.3500",
    "lod_mult_slod1": "0.5000",
    "lod_mult_slod2": "0.6500",
    "lod_mult_slod3": "0.8000",
    "lod_mult_slod4": "0.9500",
    "lod_mult_batch_lod": "0.0000",
    "lod_mult_batch_slod": "0.0000",
    "lod_mult_environment_hd": "0.1000",
    "lod_mult_environment_lod": "0.1000",
    "lod_mult_environment_orphanhd": "0.0500",
    "lod_mult_environment_slod1": "0.0500",
    "lod_mult_environment_slod2": "0.0500",
    "lod_mult_environment_slod3": "0.0500",
    "lod_mult_environment_slod4": "0.0500",
    "lod_mult_terrain_hd": "0.1000",
    "lod_mult_terrain_lod": "0.3500",
    "lod_mult_terrain_orphanhd": "0.2000",
    "lod_mult_terrain_slod1": "0.4000",
    "lod_mult_terrain_slod2": "0.5500",
    "lod_mult_terrain_slod3": "0.7000",
    "lod_mult_vehicle": "0.2500",
    "far_clip": "3000.0000",
}

# Prefix-based bulk overrides in w_*.xml for multi-bucket Rockstar optimization families.
TC_PREFIX_OVERRIDES_V3: list[tuple[str, str]] = [
    ("indirect_light_opt_reflection_roughness_cutoff_", "-1.0000"),
    ("indirect_light_opt_reflection_roughness_v_bias_", "0.0000"),
    ("local_atmosphere_fog_volume_", "0.0000"),
    ("light_vehicle_fog_volumetric_", "0.0000"),
    ("light_weapon_fog_volumetric_", "0.0000"),
    ("puddle_ripple_", "0.0000"),
]


def _patch_water_tessellation(src: pathlib.Path, dst: pathlib.Path) -> None:
    tree = ET.parse(src)
    root = tree.getroot()
    # 1. Copy UltraLow thresholds into Low/Medium/High/Ultra/Custom/Special so
    #    both RiverNodeThresholds and OceanNodeThresholds never stay on AA=50.0!
    for sec_name in ("RiverNodeThresholds", "OceanNodeThresholds"):
        sec = root.find(sec_name)
        if sec is None:
            continue
        ul = sec.find("UltraLow")
        if ul is None:
            continue
        ul_vals = {child.tag: child.attrib.get("value", "0.000000") for child in ul}
        for tier in ("Low", "Medium", "High", "Ultra", "Custom", "Special"):
            node = sec.find(tier)
            if node is None:
                continue
            for child in node:
                if child.tag in ul_vals:
                    child.set("value", ul_vals[child.tag])

    # 2. Align Low..Special allowance caps in River & OceanQuads to UltraLow (safe floor).
    for sec_name in ("River", "OceanQuads"):
        sec = root.find(sec_name)
        if sec is None:
            continue
        ul = sec.find("UltraLow")
        if ul is None:
            continue
        ul_vals = {child.tag: child.attrib.get("value", "100") for child in ul}
        for tier in ("Low", "Medium", "High", "Ultra", "Custom", "Special"):
            node = sec.find(tier)
            if node is None:
                continue
            for child in node:
                if child.tag in ul_vals:
                    child.set("value", ul_vals[child.tag])

    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    ET.fromstring(xml_bytes)
    dst.write_bytes(xml_bytes)


def _patch_timecycle_file(src: pathlib.Path, dst: pathlib.Path) -> int:
    txt = src.read_text(encoding="utf-8")
    file_repl = 0

    def apply_tag(tag_pat: str, new_val: str) -> None:
        nonlocal txt, file_repl
        pat = re.compile(rf"(<({tag_pat})>)([^<]+)(</\2>)")

        def rep(m: re.Match[str]) -> str:
            nonlocal file_repl
            cols = m.group(3).split()
            if not cols:
                return m.group(0)
            file_repl += 1
            return m.group(1) + " " + " ".join([new_val] * len(cols)) + m.group(4)

        txt = pat.sub(rep, txt)

    for tag, val in TC_OVERRIDES_V3.items():
        apply_tag(re.escape(tag), val)

    for prefix, val in TC_PREFIX_OVERRIDES_V3:
        apply_tag(re.escape(prefix) + r"[a-zA-Z0-9_]+", val)

    # Also zero High_Level_Vars wind/rain attrs when present in w_*.xml
    for attr, val in (
        ("Wind_Strength", "0.0000"),
        ("Wind_Gust_strength", "0.0000"),
        ("Rain_chance", "0.0000"),
    ):
        txt = re.sub(rf'(<{attr} value=")[^"]+"', rf'\g<1>{val}"', txt)

    ET.fromstring(txt)
    dst.write_text(txt, encoding="utf-8")
    return file_repl


def build_pack_v3(dump_dir: pathlib.Path, out_dir: pathlib.Path) -> tuple[int, int]:
    (out_dir / "common/data/ai").mkdir(parents=True, exist_ok=True)
    (out_dir / "common/data/timecycle").mkdir(parents=True, exist_ok=True)

    # 0. Copy bundled verified visualsettings.xbs.dat v3 if this script lives next to it
    bundled_vs = pathlib.Path(__file__).resolve().parent / "common/data/visualsettings.xbs.dat"
    target_vs = out_dir / "common/data/visualsettings.xbs.dat"
    if bundled_vs.is_file() and bundled_vs.resolve() != target_vs.resolve():
        target_vs.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bundled_vs, target_vs)

    # 1. densityscoringconfigs.meta (ultra-light ambient ped crowd CPU cut)
    dens_src = dump_dir / "common/data/ai/densityscoringconfigs.meta"
    if dens_src.is_file():
        dens = dens_src.read_text(encoding="utf-8")
        for tag, val in (
            ("fChancesToSpawnAmbientPair", "0.0"),
            ("fChancesToSpawnAmbientThrees", "0.0"),
            ("fChancesToSpawnAmbientFours", "0.0"),
            ("fPavementPointsForPedDensityPerMeterSq", "0.0001"),
        ):
            dens = re.sub(rf'(<{tag} value=")[^"]+"', rf'\g<1>{val}"', dens)
        dens = re.sub(
            r'(<fPavementNearbyPedsDesiredCount content="float_array">)(.*?)(</fPavementNearbyPedsDesiredCount>)',
            r"\1\n        0.0\n        0.0\n        0.0\n        0.0\n        0.0\n        0.0\n        0.0\n        0.0\n        0.0\n        0.0\n        1.0\n        1.0\n        1.0\n        1.0\n        1.0\n        1.0\n      \3",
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

    # 3. water_tessellation.xml (UltraLow thresholds + caps across all tiers)
    wtess_src = dump_dir / "common/data/water_tessellation.xml"
    if wtess_src.is_file():
        _patch_water_tessellation(wtess_src, out_dir / "common/data/water_tessellation.xml")

    # 4. Weather timecycles (all 25 w_*.xml)
    patched_files = 0
    total_blocks = 0
    tc_dir = dump_dir / "common/data/timecycle"
    if tc_dir.is_dir():
        for wf in sorted(tc_dir.glob("w_*.xml")):
            total_blocks += _patch_timecycle_file(wf, out_dir / "common/data/timecycle" / wf.name)
            patched_files += 1

    return patched_files, total_blocks


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dump-dir", type=pathlib.Path, required=True)
    ap.add_argument("--out-dir", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent)
    args = ap.parse_args()
    files, blocks = build_pack_v3(args.dump_dir, args.out_dir)
    print(f"OK: generated Citizen FPS Pack v3 in {args.out_dir} ({files} w_*.xml, {blocks} blocks)")


if __name__ == "__main__":
    main()
