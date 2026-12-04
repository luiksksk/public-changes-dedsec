#!/usr/bin/env python3
"""Parse and compare VIctory benchmark run directories cleanly.

Strips ANSI escape codes, extracts structured 1-second `frame times:` windows
(60s: -63..-3, 30s: -33..-3, 20s: -23..-3), parses `victory_gpu::host:` CPU
breakdowns, and reads `manifesto.json` / `metricas-v16.json` / `pagefile-monitor.csv`
when present.

Usage:
    python parse_victory_bench.py <run_dir_1> [run_dir_2 ...]
    python parse_victory_bench.py --markdown <baseline_dir> <candidate_dir>
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
FT_RE = re.compile(
    r"frame times:\s+(\d+)\s+frames,\s+median\s+(\d+\.\d+)\s+ms,\s+"
    r"p95\s+(\d+\.\d+),\s+p99\s+(\d+\.\d+),\s+longest\s+(\d+\.\d+);\s+"
    r"(\d+)\s+over\s+50\s+ms,\s+(\d+)\s+over\s+100\s+ms"
)
HOST_RE = re.compile(
    r"(\d+\.\d+)\s+fps,\s+(\d+\.\d+)\s+ms/frame\s+\("
    r"(\d+\.\d+)\s+preparing:\s+copies\s+(\d+\.\d+)\s+ms\s+(\d+\.\d+)\s+MB,\s+"
    r"textures\s+(\d+\.\d+)\s+ms\s+(\d+\.\d+)\s+MB;\s+"
    r"(\d+\.\d+)\s+on the GPU;\s+"
    r"(\d+\.\d+)\s+copying back\s+(\d+\.\d+)\s+MB\),\s+"
    r"(\d+)\s+draws/frame"
)


def summarize_window(rows: list[dict[str, float]], sl: slice) -> dict[str, Any] | None:
    w = rows[sl]
    if not w:
        return None
    tot_f = int(sum(r["frames"] for r in w))
    if tot_f <= 0:
        return None
    gt50 = int(sum(r["gt50"] for r in w))
    gt100 = int(sum(r["gt100"] for r in w))
    return {
        "secs": len(w),
        "frames": tot_f,
        "fps": tot_f / len(w),
        "med_ms": statistics.median(r["med"] for r in w),
        "p95_ms": statistics.median(r["p95"] for r in w),
        "p99_ms": statistics.median(r["p99"] for r in w),
        "max_ms": max(r["max"] for r in w),
        "gt50": gt50,
        "gt50_pct": 100.0 * gt50 / tot_f,
        "gt100": gt100,
        "gt100_pct": 100.0 * gt100 / tot_f,
    }


def parse_run(run_dir: Path) -> dict[str, Any]:
    log_path = next(
        (run_dir / name for name in ("console.log", "victory.log", "erro.log", "stdout.log") if (run_dir / name).exists()),
        None,
    )
    if log_path is None:
        raise FileNotFoundError(f"No log file found in {run_dir}")

    text = ANSI_RE.sub("", log_path.read_text(encoding="utf-8", errors="ignore"))
    lines = text.splitlines()

    man_path = run_dir / "manifesto.json"
    man = json.loads(man_path.read_text(encoding="utf-8")) if man_path.exists() else {}

    m16_path = run_dir / "metricas-v16.json"
    m16 = json.loads(m16_path.read_text(encoding="utf-8")) if m16_path.exists() else {}

    pf_max = None
    pf_path = run_dir / "pagefile-monitor.csv"
    if pf_path.exists():
        with pf_path.open(encoding="utf-8") as f:
            vals = [
                int(r["pf_cur_mb"])
                for r in csv.DictReader(f)
                if r.get("pf_cur_mb", "").lstrip("-").isdigit() and int(r["pf_cur_mb"]) >= 0
            ]
        if vals:
            pf_max = max(vals)

    ft_rows: list[dict[str, float]] = []
    hosts: list[dict[str, float]] = []
    ws_load_trims = 0
    ws_3d_trims = 0

    for line in lines:
        if "frame times:" in line:
            m = FT_RE.search(line)
            if m:
                ft_rows.append(
                    {
                        "frames": int(m.group(1)),
                        "med": float(m.group(2)),
                        "p95": float(m.group(3)),
                        "p99": float(m.group(4)),
                        "max": float(m.group(5)),
                        "gt50": int(m.group(6)),
                        "gt100": int(m.group(7)),
                    }
                )
        elif "preparing: copies" in line:
            m = HOST_RE.search(line)
            if m:
                hosts.append(
                    {
                        "fps": float(m.group(1)),
                        "ms": float(m.group(2)),
                        "prep": float(m.group(3)),
                        "cpy_ms": float(m.group(4)),
                        "cpy_mb": float(m.group(5)),
                        "tex_ms": float(m.group(6)),
                        "cbk_ms": float(m.group(9)),
                        "draws": int(m.group(11)),
                    }
                )
        elif "trimmed process working set" in line:
            if "in_3d=true" in line:
                ws_3d_trims += 1
            elif "in_3d=false" in line:
                ws_load_trims += 1

    host_last6 = None
    if hosts:
        h6 = hosts[-6:]
        host_last6 = {
            "fps": statistics.mean(h["fps"] for h in h6),
            "prep_ms": statistics.mean(h["prep"] for h in h6),
            "cpy_ms": statistics.mean(h["cpy_ms"] for h in h6),
            "cpy_mb": statistics.mean(h["cpy_mb"] for h in h6),
            "cbk_ms": statistics.mean(h["cbk_ms"] for h in h6),
            "draws": statistics.mean(h["draws"] for h in h6),
        }

    return {
        "name": run_dir.name,
        "sha256": str(man.get("sha256", m16.get("sha256", "")))[:16],
        "commit": str(man.get("source_commit", ""))[:7],
        "seconds": man.get("segundos", m16.get("segundos")),
        "exit_code": man.get("codigo"),
        "mem_stop": man.get("parada_memoria", m16.get("parada_memoria")),
        "ram_min_mib": m16.get("ram_livre_min_mib"),
        "priv_max_mib": m16.get("private_max_mib"),
        "ws_max_mib": m16.get("ws_max_mib"),
        "vram_max_mib": m16.get("vram_max_mib"),
        "pf_max_mib": pf_max,
        "ws_load_trims": ws_load_trims,
        "ws_3d_trims": ws_3d_trims,
        "w60": summarize_window(ft_rows, slice(-63, -3)),
        "w30": summarize_window(ft_rows, slice(-33, -3)),
        "w20": summarize_window(ft_rows, slice(-23, -3)),
        "host_last6": host_last6,
    }


def format_plain(r: dict[str, Any]) -> str:
    out = [
        f"=== {r['name']} (sha={r['sha256']} commit={r['commit']} seg={r['seconds']} code={r['exit_code']} stop={r['mem_stop']}) ===",
        f"  mem: ram_min={r['ram_min_mib']} priv_max={r['priv_max_mib']} ws_max={r['ws_max_mib']} "
        f"vram_max={r['vram_max_mib']} pf_max={r['pf_max_mib']} trims=(load:{r['ws_load_trims']}, 3d:{r['ws_3d_trims']})",
    ]
    for label, key in (("60s(-63..-3)", "w60"), ("30s(-33..-3)", "w30"), ("20s(-23..-3)", "w20")):
        w = r[key]
        if w:
            out.append(
                f"  {label}: {w['fps']:.2f} fps ({w['frames']}f/{w['secs']}s) | "
                f"med {w['med_ms']:.1f}ms | p95 {w['p95_ms']:.1f}ms | p99 {w['p99_ms']:.1f}ms | "
                f"max {w['max_ms']:.1f}ms | >50ms {w['gt50']} ({w['gt50_pct']:.1f}%) | "
                f">100ms {w['gt100']} ({w['gt100_pct']:.1f}%)"
            )
    h = r["host_last6"]
    if h:
        out.append(
            f"  host_last6(~30s): fps={h['fps']:.2f} prep={h['prep_ms']:.1f}ms "
            f"cpy={h['cpy_ms']:.1f}ms/{h['cpy_mb']:.1f}MB cbk={h['cbk_ms']:.1f}ms draws={h['draws']:.0f}"
        )
    return "\n".join(out)


def format_markdown(results: list[dict[str, Any]]) -> str:
    cols = [r["name"] for r in results]
    lines = [
        "| Metric | " + " | ".join(cols) + " |",
        "|---|" + "|".join("---:" for _ in cols) + "|",
    ]

    def row(label: str, fn) -> None:
        lines.append("| " + label + " | " + " | ".join(fn(r) for r in results) + " |")

    row("SHA-256 / Commit", lambda r: f"`{r['sha256'][:8]}` / `{r['commit'] or '-'}`")
    row("60s FPS", lambda r: f"{r['w60']['fps']:.2f}" if r["w60"] else "-")
    row("30s FPS", lambda r: f"{r['w30']['fps']:.2f}" if r["w30"] else "-")
    row("60s Median / p95 / max", lambda r: f"{r['w60']['med_ms']:.1f} / {r['w60']['p95_ms']:.1f} / {r['w60']['max_ms']:.1f} ms" if r["w60"] else "-")
    row("60s >50ms / >100ms", lambda r: f"{r['w60']['gt50_pct']:.1f}% / {r['w60']['gt100_pct']:.1f}%" if r["w60"] else "-")
    row("Host prep / cbk / draws (~30s)", lambda r: f"{r['host_last6']['prep_ms']:.1f} / {r['host_last6']['cbk_ms']:.1f} ms / {r['host_last6']['draws']:.0f}" if r["host_last6"] else "-")
    row("RAM min / Priv max / PF max", lambda r: f"{r['ram_min_mib'] or '-'} / {r['priv_max_mib'] or '-'} / {r['pf_max_mib'] or '-'} MiB")
    row("3D WS Trims / Mem Stop", lambda r: f"{r['ws_3d_trims']} / `{r['mem_stop']}`")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Parse and compare VIctory benchmark runs.")
    ap.add_argument("runs", nargs="+", type=Path, help="Run directories containing console.log")
    ap.add_argument("--markdown", action="store_true", help="Output a Markdown comparison table")
    args = ap.parse_args()

    results = [parse_run(p) for p in args.runs]
    if args.markdown:
        print(format_markdown(results))
    else:
        for r in results:
            print(format_plain(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
