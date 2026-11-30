"""Mede os dez segundos a partir da primeira apresentação bem-sucedida da cena."""
import argparse
import csv
import json
import re
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
from pathlib import Path

COUNTERS = ("bytes_verificados", "bytes_iguais", "bytes_readback_comparados",
            "bytes_readback_diferentes", "bytes_sem_baseline", "bytes_escritos",
            "espera_fence_us", "tabelas_novas", "preparo_planos_us",
            "preparo_descritores_us", "copias_textura", "descartes")


def _format_epoch(epoch):
    return datetime.fromtimestamp(epoch).isoformat(sep=" ", timespec="seconds")


def at(samples, t, series="amostragem"):
    if not samples:
        raise ValueError(f"{series}: nenhuma amostra encontrada")
    times = [x for x, _ in samples]
    i = bisect_right(times, t)
    if i and samples[i - 1][0] == t:
        return samples[i - 1][1]
    if i == 0:
        raise ValueError(
            f"{series}: primeira amostra em {_format_epoch(samples[0][0])} "
            f"é posterior a {_format_epoch(t)}")
    if i == len(samples):
        raise ValueError(
            f"{series}: última amostra em {_format_epoch(samples[-1][0])} "
            f"é anterior a {_format_epoch(t)}")
    a, x = samples[i - 1]
    b, y = samples[i]
    return x + (y - x) * ((t - a) / (b - a))


def _read_csv(folder, name):
    path = folder / name
    if not path.is_file():
        raise ValueError(f"{name}: arquivo não encontrado em {folder}")
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def measure(folder):
    folder = Path(folder)
    presents = []
    console = folder / "console.log"
    if not console.is_file():
        raise ValueError(f"console.log: arquivo não encontrado em {folder}")
    with console.open(encoding="utf8", errors="replace") as log:
        for numero, line in enumerate(log, 1):
            if "upload comparison present" not in line:
                continue
            match = re.search(r"frame=(\d+) counts=\[([\d, ]+)\]", line)
            if match is None:
                raise ValueError(
                    f"console.log:{numero}: apresentação sem frame=... counts=[...]")
            try:
                stamp = datetime.fromisoformat(line.split()[0]).timestamp()
            except (IndexError, ValueError) as exc:
                raise ValueError(f"console.log:{numero}: timestamp inválido") from exc
            counts = [int(v) for v in match[2].split(",") if v.strip()]
            if len(counts) != len(COUNTERS):
                raise ValueError(
                    f"console.log:{numero}: {len(counts)} contadores; esperado {len(COUNTERS)}")
            presents.append((stamp, int(match[1]), counts))
    if not presents:
        raise ValueError("console.log: nenhuma linha 'upload comparison present' encontrada")
    start = presents[0][0]
    end = start + 10
    window = [p for p in presents if start <= p[0] <= end]
    if len(window) < 2:
        raise ValueError(
            f"console.log: apenas {len(window)} apresentação(ões) entre "
            f"{_format_epoch(start)} e {_format_epoch(end)}; são necessárias pelo menos 2")
    if presents[-1][0] < end:
        raise ValueError(
            f"console.log: última apresentação em {_format_epoch(presents[-1][0])}, "
            f"antes do fim da janela em {_format_epoch(end)}")
    last = window[-1]
    delta = [y - x for x, y in zip(window[0][2], last[2], strict=True)]
    cpu = [(float(r["epoch"]), (float(r["user_s"]) + float(r["kernel_s"])) /
            int(r["logical_cpus"])) for r in _read_csv(folder, "cpu-processo.csv")]
    engines = defaultdict(list)
    for row in _read_csv(folder, "motores-gpu.csv"):
        engines[row["motor"]].append((float(row["epoch"]), int(row["tempo_100ns"]) * 1e-7))
    if not cpu:
        raise ValueError("cpu-processo.csv: nenhuma amostra encontrada")
    if not engines:
        raise ValueError("motores-gpu.csv: nenhuma amostra encontrada")

    def busy(group):
        total = 0.0
        for motor, samples in engines.items():
            if motor.endswith("engtype_" + group):
                series = f"motores-gpu.csv (motor={motor})"
                total += at(samples, end, series) - at(samples, start, series)
        return 10 * total

    intervals = len(window) - 1
    return {"primeiro_frame": window[0][1], "ultimo_frame_na_janela": last[1],
            "intervalos_entre_apresentacoes": intervals, "segundos_dos_contadores": last[0] - start,
            "ms_entre_apresentacoes": (last[0] - start) * 1000 / intervals,
            "cpu_total_pct": (at(cpu, end, "cpu-processo.csv") -
                              at(cpu, start, "cpu-processo.csv")) * 10,
            "motor_3d_pct": busy("3D"), "motor_copia_pct": busy("Copy"),
            "contadores": dict(zip(COUNTERS, delta, strict=True))}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pastas", nargs="+", type=Path)
    for folder in cli.parse_args().pastas:
        print(json.dumps({folder.name: measure(folder)}, ensure_ascii=False, indent=2))
