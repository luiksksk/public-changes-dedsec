"""Testes das mensagens de erro de medir-uploads.py."""
import importlib.util
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("medir-uploads.py")
SPEC = importlib.util.spec_from_file_location("medir_uploads", MODULE_PATH)
MEDIR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MEDIR)

COUNTS = ", ".join(str(i) for i in range(len(MEDIR.COUNTERS)))
BASE = datetime.fromisoformat("2026-01-01T00:00:00").timestamp()


def present(seconds, frame):
    stamp = datetime.fromtimestamp(BASE + seconds).isoformat(timespec="milliseconds")
    return f"{stamp} upload comparison present frame={frame} counts=[{COUNTS}]"


def cpu_row(seconds, user_s=1.0):
    return f"{BASE + seconds},{user_s},0.5,8\n"


def gpu_row(seconds, motor="00000000-0000-0000-0000-000000000000-engtype_3D"):
    return f"{motor},{BASE + seconds},1000000\n"


class MedirUploadsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)

    def write(self, name, text):
        (self.folder / name).write_text(text, encoding="utf-8")

    def assert_error(self, fragment):
        with self.assertRaises(ValueError) as ctx:
            MEDIR.measure(self.folder)
        self.assertIn(fragment, str(ctx.exception))
        return str(ctx.exception)

    def prepare(self, console, cpu, gpu):
        self.write("console.log", console)
        self.write("cpu-processo.csv", "epoch,user_s,kernel_s,logical_cpus\n" + cpu)
        self.write("motores-gpu.csv", "motor,epoch,tempo_100ns\n" + gpu)

    def test_empty_console_log_is_named(self):
        self.prepare("", cpu_row(0) + cpu_row(10), gpu_row(0) + gpu_row(10))
        self.assert_error("console.log")

    def test_present_without_counts_reports_line(self):
        self.prepare(
            "2026-01-01T00:00:00.000 upload comparison present frame=1\n",
            cpu_row(0) + cpu_row(10), gpu_row(0) + gpu_row(10))
        message = self.assert_error("console.log:1")
        self.assertIn("counts", message)

    def test_single_presentation_reports_window(self):
        self.prepare(present(0, 1) + "\n", cpu_row(0) + cpu_row(10), gpu_row(0) + gpu_row(10))
        message = self.assert_error("console.log")
        self.assertIn("pelo menos 2", message)

    def test_last_presentation_before_window_end_is_reported(self):
        console = "\n".join((present(0, 1), present(5, 2))) + "\n"
        self.prepare(console, cpu_row(0) + cpu_row(10), gpu_row(0) + gpu_row(10))
        message = self.assert_error("console.log")
        self.assertIn("fim da janela", message)

    def test_cpu_series_ending_early_is_named(self):
        console = "\n".join((present(0, 1), present(5, 2), present(10, 3))) + "\n"
        self.prepare(console, cpu_row(0) + cpu_row(5), gpu_row(0) + gpu_row(10))
        self.assert_error("cpu-processo.csv")

    def test_gpu_series_ending_early_is_named(self):
        console = "\n".join((present(0, 1), present(5, 2), present(10, 3))) + "\n"
        self.prepare(console, cpu_row(0) + cpu_row(10), gpu_row(0) + gpu_row(5))
        message = self.assert_error("motores-gpu.csv")
        self.assertIn("engtype_3D", message)

    def test_valid_measurement_matches_expected_window(self):
        console = "\n".join((present(0, 1), present(5, 2), present(10, 3))) + "\n"
        self.prepare(console, cpu_row(0, 1.0) + cpu_row(10, 2.0), gpu_row(0) + gpu_row(10))
        result = MEDIR.measure(self.folder)
        self.assertEqual(result["intervalos_entre_apresentacoes"], 2)
        self.assertEqual(result["primeiro_frame"], 1)
        self.assertEqual(result["ultimo_frame_na_janela"], 3)
        self.assertAlmostEqual(result["cpu_total_pct"], 1.25)


if __name__ == "__main__":
    unittest.main()
