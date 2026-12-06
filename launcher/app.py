"""VIctory Engine Deck — Custom Multi-GPU Carbon/Obsidian Cockpit Launcher.
Supports:
  1. NVIDIA RTX (v19 PGO · Native Mesh Shaders · DLSS 4 Transformer Preset K · HUD F3)
  2. AMD RDNA2+ (RX 6000 / 7000 / 9000 · Native Mesh Shaders · FidelityFX FSR)
  3. AMD RX 580 / Legacy No-Mesh-Shaders (Polaris GCN / Vega / RDNA1 / GTX 10 · Compute+VS Mesh Emulation)
Includes dedicated Shader & Pipeline warming buttons and a 40-second automatic Win32 Working Set memory cleaner."""

from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageTk

from artwork import SIDEBAR_W, render_app_icon, render_deck_backdrop, render_deck_button
from deps import DependencyItem, ensure_rx580_skip_lists, inspect_dependencies, install_dependency, is_agility_sdk_current
from updater import (
    LocalVersion,
    UpdateCheckResult,
    apply_github_update,
    check_github_updates,
)
from core import (
    APP_ROOT,
    BONITO_PRESETS,
    CONFIG_PATH,
    DEFAULT_CITIZEN_DIR,
    ENGINE_META,
    ENGINE_PRESETS,
    LAB_DIR,
    POTATO_PRESETS,
    HardwareProfile,
    LauncherConfig,
    PreloadProgress,
    TrimResult,
    backup_saves,
    build_command,
    build_runtime_env,
    build_victory_env,
    clear_engine_cache,
    detect_hardware_profile,
    ensure_seeded_dirs,
    find_runtime_pids,
    import_saves,
    inspect_cache_status,
    query_commit_limit_gib,
    query_process_ram,
    query_system_ram,
    resolve_citizen_dir,
    resolve_storage_plan,
    should_auto_trim_ram,
    trim_working_set,
)

WIN_W = 1080
WIN_H = 650

C_BG = "#090C12"
C_MODAL = "#0E1420"
C_TEXT = "#F1F5FA"
C_MUTED = "#8FA1BC"
C_DIM = "#64748B"
C_CYAN = "#38BDF8"
C_GREEN = "#10D98E"
C_AMBER = "#F59E0B"
C_RED = "#FF4D5E"


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _enable_dark_titlebar(window: tk.Tk | tk.Toplevel) -> None:
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        val = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def _short_path(path: str, limit: int = 40) -> str:
    if len(path) <= limit:
        return path
    return path[:15] + "..." + path[-(limit - 18):]


class DeckButton:
    """Crisp 2x-supersampled Pillow button rendered directly on the cockpit Canvas."""

    def __init__(
        self,
        canvas: tk.Canvas,
        x: int,
        y: int,
        w: int,
        h: int,
        text: str,
        bg1: Tuple[int, int, int],
        bg2: Tuple[int, int, int],
        command: Callable[[], None],
        radius: int = 9,
        font_size: int = 10,
        subtitle: Optional[str] = None,
        outline: Optional[Tuple[int, int, int, int]] = (50, 66, 94, 230),
        text_color: Tuple[int, int, int] = (242, 246, 252),
        sub_color: Tuple[int, int, int] = (154, 168, 192),
        left_bar: Optional[Tuple[int, int, int]] = None,
        icon: Optional[str] = None,
        align_left: bool = False,
        hover_boost: int = 18,
    ) -> None:
        self.canvas = canvas
        self.w, self.h = w, h
        self.radius = radius
        self.font_size = font_size
        self.align_left = align_left
        self.hover_boost = hover_boost
        self.command = command
        self.enabled = True
        self._hover = False
        self._img_normal: Optional[ImageTk.PhotoImage] = None
        self._img_hover: Optional[ImageTk.PhotoImage] = None
        self._img_disabled: Optional[ImageTk.PhotoImage] = None
        self.tag = f"dbtn_{id(self)}"
        self.item_id = canvas.create_image(x, y, anchor="nw", tags=(self.tag,))
        self.set_style(text, bg1, bg2, subtitle=subtitle, outline=outline, text_color=text_color, sub_color=sub_color, left_bar=left_bar, icon=icon)
        canvas.tag_bind(self.tag, "<Enter>", self._on_enter)
        canvas.tag_bind(self.tag, "<Leave>", self._on_leave)
        canvas.tag_bind(self.tag, "<Button-1>", self._on_click)

    @staticmethod
    def _boost(col: Tuple[int, int, int], d: int) -> Tuple[int, int, int]:
        return tuple(max(0, min(255, c + d)) for c in col)  # type: ignore[return-value]

    def set_style(
        self,
        text: str,
        bg1: Tuple[int, int, int],
        bg2: Tuple[int, int, int],
        subtitle: Optional[str] = None,
        outline: Optional[Tuple[int, int, int, int]] = (50, 66, 94, 230),
        text_color: Tuple[int, int, int] = (242, 246, 252),
        sub_color: Tuple[int, int, int] = (154, 168, 192),
        left_bar: Optional[Tuple[int, int, int]] = None,
        icon: Optional[str] = None,
    ) -> None:
        self._img_normal = ImageTk.PhotoImage(
            render_deck_button(self.w, self.h, text, bg1, bg2, self.radius, self.font_size, subtitle, outline, text_color, sub_color, left_bar, icon, self.align_left)
        )
        self._img_hover = ImageTk.PhotoImage(
            render_deck_button(
                self.w, self.h, text, self._boost(bg1, self.hover_boost), self._boost(bg2, self.hover_boost),
                self.radius, self.font_size, subtitle, (118, 146, 188, 245) if outline else None,
                text_color, (200, 214, 236), left_bar, icon, self.align_left,
            )
        )
        self._img_disabled = ImageTk.PhotoImage(
            render_deck_button(
                self.w, self.h, text, (18, 23, 34), (18, 23, 34),
                self.radius, self.font_size, subtitle, (36, 46, 64, 180),
                (100, 114, 136), (78, 90, 110), None, icon, self.align_left,
            )
        )
        self._refresh()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self._refresh()

    def set_visible(self, visible: bool) -> None:
        self.canvas.itemconfigure(self.item_id, state="normal" if visible else "hidden")

    def _refresh(self) -> None:
        img = self._img_disabled if not self.enabled else (self._img_hover if self._hover else self._img_normal)
        if img is not None:
            self.canvas.itemconfigure(self.item_id, image=img)

    def _on_enter(self, _evt: tk.Event) -> None:
        self._hover = True
        if self.enabled:
            self.canvas.configure(cursor="hand2")
        self._refresh()

    def _on_leave(self, _evt: tk.Event) -> None:
        self._hover = False
        self.canvas.configure(cursor="")
        self._refresh()

    def _on_click(self, _evt: tk.Event) -> None:
        if self.enabled:
            self.command()


class VictoryEngineDeckApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        first_run = not CONFIG_PATH.exists()
        self.cfg = LauncherConfig.load()
        self.hw = detect_hardware_profile()
        if first_run and "--preview" not in sys.argv:
            self.cfg.set_engine(self.hw.recommended_engine)
            self.cfg.save()
        self.cache_status = inspect_cache_status(self.cfg.active_cache_dir(), self.cfg.stream_cache_dir)

        self.game_proc: Optional[subprocess.Popen[str]] = None
        self.game_started_at: float = 0.0
        self.game_log_path: Path = Path(__file__).resolve().parent / "last-game.log"
        self.game_log_fh: Optional[object] = None
        self.job_proc: Optional[subprocess.Popen[str]] = None
        self.job_progress: Optional[PreloadProgress] = None
        self.ui_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()

        self.trim_count = 0
        self.trim_freed_total_gib = 0.0
        self.last_trim_at = time.monotonic()
        self.activity_log: List[str] = []
        self.settings_win: Optional[tk.Toplevel] = None
        self.updates_win: Optional[tk.Toplevel] = None
        self.deps_win: Optional[tk.Toplevel] = None
        self.last_update_check: Optional[UpdateCheckResult] = None
        self._backdrop_cache: Dict[str, ImageTk.PhotoImage] = {}

        self._setup_window()
        self._build_ui()
        self._apply_hw(self.hw)
        self._log("Victory Engine Deck pronto · Multi-GPU (NVIDIA + AMD + RX 580) · Trim 40s.")
        self._refresh_ui()
        threading.Thread(target=self._silent_update_check, daemon=True).start()
        self._pump_ui_queue()
        self._tick()

    def _report_tk_error(self, exc_type, exc_val, exc_tb) -> None:
        tb_text = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
        try:
            err_log = Path(__file__).resolve().parent / "launcher-errors.log"
            with err_log.open("a", encoding="utf-8", errors="replace") as fh:
                fh.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}]\n{tb_text}")
        except OSError:
            pass
        try:
            self._log(f"Erro na interface: {exc_val}")
        except Exception:
            pass

    def _setup_window(self) -> None:
        self.root.report_callback_exception = self._report_tk_error  # type: ignore[assignment]
        self.root.title("VIctory Engine Deck · Multi-GPU (NVIDIA / AMD / RX 580)")
        self.root.configure(bg=C_BG)
        self.root.resizable(False, False)
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        px = max(0, (sw - WIN_W) // 2)
        py = max(0, (sh - WIN_H) // 2 - 20)
        self.root.geometry(f"{WIN_W}x{WIN_H}+{px}+{py}")
        self._icon_photo = ImageTk.PhotoImage(render_app_icon(64, ENGINE_META[self.cfg.engine]["accent"]))  # type: ignore[arg-type]
        self.root.iconphoto(True, self._icon_photo)
        _enable_dark_titlebar(self.root)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _backdrop_for(self, engine: str) -> ImageTk.PhotoImage:
        if engine not in self._backdrop_cache:
            meta = ENGINE_META[engine]
            img = render_deck_backdrop(WIN_W, WIN_H, meta["accent"], meta["accent2"])  # type: ignore[arg-type]
            self._backdrop_cache[engine] = ImageTk.PhotoImage(img)
        return self._backdrop_cache[engine]

    def _build_ui(self) -> None:
        self.canvas = tk.Canvas(self.root, width=WIN_W, height=WIN_H, highlightthickness=0, bd=0, bg=C_BG)
        self.canvas.pack(fill="both", expand=True)

        self.bg_item = self.canvas.create_image(0, 0, anchor="nw", image=self._backdrop_for(self.cfg.engine))

        # ==================== LEFT SIDEBAR RAIL ====================
        self.canvas.create_text(18, 86, anchor="w", text="SELETOR DE PLACA / ENGINE", fill=C_DIM, font=("Segoe UI", 8, "bold"))

        self.engine_buttons: Dict[str, DeckButton] = {}
        ey = 104
        for key in ("nvidia", "amd_rdna", "amd_rx580"):
            meta = ENGINE_META[key]
            self.engine_buttons[key] = DeckButton(
                self.canvas,
                14,
                ey,
                SIDEBAR_W - 28,
                68,
                str(meta["name"]),
                (20, 26, 40),
                (20, 26, 40),
                command=lambda k=key: self._select_engine(k),
                radius=10,
                font_size=10,
                subtitle=str(meta["short"]),
                align_left=True,
            )
            ey += 76

        # Hardware Auto-Detect card contents (y = 342..494)
        self.canvas.create_text(26, 358, anchor="w", text="HARDWARE DETECTADO", fill=C_CYAN, font=("Segoe UI", 8, "bold"))
        self.txt_hw_gpu = self.canvas.create_text(26, 379, anchor="w", text="Detectando GPU...", fill=C_TEXT, font=("Segoe UI", 9, "bold"), width=186)
        self.txt_hw_cpu = self.canvas.create_text(26, 411, anchor="w", text="Detectando CPU...", fill=C_MUTED, font=("Segoe UI", 8), width=186)
        self.txt_hw_mesh = self.canvas.create_text(26, 442, anchor="w", text="Mesh Shaders: verificando...", fill=C_GREEN, font=("Consolas", 8, "bold"), width=186)
        self.txt_hw_disk = self.canvas.create_text(26, 468, anchor="w", text="Disco: verificando...", fill=C_GREEN, font=("Consolas", 8, "bold"), width=186)

        # Sidebar bottom utility buttons (y = 508..624)
        self.btn_side_backup = DeckButton(
            self.canvas, 14, 508, 101, 34, "BACKUP SAVE", (22, 30, 46), (28, 38, 58), self._on_backup_save, radius=8, font_size=8
        )
        self.btn_side_import = DeckButton(
            self.canvas,
            121,
            508,
            101,
            34,
            "IMPORTAR",
            (18, 54, 54),
            (22, 76, 86),
            self._on_import_saves,
            radius=8,
            font_size=8,
            outline=(56, 189, 248, 200),
        )
        self.btn_side_folders = DeckButton(
            self.canvas, 14, 548, SIDEBAR_W - 28, 34, "ABRIR PASTAS", (22, 30, 46), (28, 38, 58), self._on_open_folders, radius=8, font_size=9
        )
        self.btn_side_cfg = DeckButton(
            self.canvas, 14, 588, SIDEBAR_W - 28, 36, "CONFIGURAÇÕES AVANÇADAS", (26, 38, 58), (34, 50, 74), self.open_settings, radius=8, font_size=9
        )

        # ==================== TOP COMMAND STRIP ====================
        self.txt_header_engine = self.canvas.create_text(256, 22, anchor="w", text="", fill=C_TEXT, font=("Segoe UI", 12, "bold"))
        self.txt_header_tech = self.canvas.create_text(256, 43, anchor="w", text="", fill=C_GREEN, font=("Consolas", 8, "bold"))
        self.btn_top_deps = DeckButton(
            self.canvas, 650, 14, 118, 30, "DEPENDÊNCIAS", (22, 32, 48), (30, 44, 66), self.open_dependencies, radius=7, font_size=8
        )
        self.btn_top_updates = DeckButton(
            self.canvas, 774, 14, 118, 30, "ATUALIZAÇÕES", (22, 32, 48), (30, 44, 66), self.open_updates, radius=7, font_size=8
        )
        self.txt_top_ram = self.canvas.create_text(1062, 30, anchor="e", text="RAM -- / -- GiB", fill=C_CYAN, font=("Consolas", 9, "bold"))

        # ==================== ROW 1 LEFT: 2x2 PRESETS & GAME FOLDER ====================
        self.canvas.create_text(272, 89, anchor="w", text="PERFIL DE DESEMPENHO", fill=C_MUTED, font=("Segoe UI", 8, "bold"))
        self.preset_buttons: List[DeckButton] = []
        for idx in range(4):
            col = idx % 2
            row = idx // 2
            bx = 272 + col * 207
            by = 104 + row * 48
            self.preset_buttons.append(
                DeckButton(
                    self.canvas,
                    bx,
                    by,
                    199,
                    42,
                    f"PRESET {idx + 1}",
                    (22, 30, 46),
                    (22, 30, 46),
                    command=lambda i=idx: self._select_preset_index(i),
                    radius=8,
                    font_size=9,
                    subtitle="...",
                    align_left=True,
                )
            )
        self.canvas.create_text(272, 214, anchor="w", text="PASTA DO GTA VI (game_scarlett_master.exe)", fill=C_DIM, font=("Segoe UI", 7, "bold"))
        self.txt_game_dir = self.canvas.create_text(272, 232, anchor="w", text="", fill=C_TEXT, font=("Consolas", 9, "bold"))
        self.btn_change_dir = DeckButton(
            self.canvas, 592, 212, 86, 30, "ALTERAR", (26, 36, 54), (36, 48, 72), self._on_pick_game_dir, radius=7, font_size=8
        )
        self.txt_profile_summary = self.canvas.create_text(272, 255, anchor="w", text="", fill=C_CYAN, font=("Consolas", 8, "bold"))

        # ==================== ROW 1 RIGHT: 40s MEMORY CLEANER & CPU BOOSTS ====================
        self.canvas.create_text(728, 89, anchor="w", text="LIMPEZA AUTOMÁTICA DE MEMÓRIA", fill=C_CYAN, font=("Segoe UI", 8, "bold"))
        self.txt_mem_big = self.canvas.create_text(728, 118, anchor="w", text="-- GiB LIVRES", fill=C_TEXT, font=("Segoe UI", 16, "bold"))
        self.txt_mem_pct = self.canvas.create_text(1042, 120, anchor="e", text="--%", fill=C_MUTED, font=("Consolas", 11, "bold"))
        self.canvas.create_rectangle(728, 141, 1042, 151, fill="#0A0F18", outline="#283852", width=1)
        self.bar_ram = self.canvas.create_rectangle(729, 142, 729, 150, fill=C_CYAN, outline="")
        self.txt_mem_status = self.canvas.create_text(728, 168, anchor="w", text="", fill=C_TEXT, font=("Segoe UI", 8))
        self.txt_mem_stats = self.canvas.create_text(728, 186, anchor="w", text="Limpezas: 0 · Liberado: +0,0 GiB", fill=C_MUTED, font=("Consolas", 8))
        self.txt_cpu_boosts = self.canvas.create_text(728, 206, anchor="w", text="", fill=C_GREEN, font=("Consolas", 8, "bold"))
        self.btn_mem_toggle = DeckButton(
            self.canvas, 728, 228, 150, 30, "AUTO 40s: ATIVO", (16, 86, 78), (22, 118, 102), self._toggle_mem_clean, radius=7, font_size=8
        )
        self.btn_mem_now = DeckButton(
            self.canvas, 888, 228, 154, 30, "LIMPAR AGORA", (28, 38, 58), (40, 54, 80), self._on_trim_now, radius=7, font_size=8
        )

        # ==================== ROW 2: SLIM SHADER & PIPELINE WARMING DOCK ====================
        self.canvas.create_text(274, 301, anchor="w", text="CENTRAL DE AQUECIMENTO — SHADERS E PIPELINES", fill=C_TEXT, font=("Segoe UI", 9, "bold"))
        self.txt_cache_status = self.canvas.create_text(274, 319, anchor="w", text="", fill=C_MUTED, font=("Consolas", 8))
        self.txt_stream_cache = self.canvas.create_text(1042, 301, anchor="e", text="", fill=C_CYAN, font=("Consolas", 8, "bold"))

        self.btn_warm_shaders = DeckButton(
            self.canvas,
            274,
            334,
            246,
            58,
            "AQUECER SHADERS",
            (22, 31, 48),
            (30, 42, 66),
            lambda: self._start_warm_job("shaders"),
            radius=9,
            font_size=10,
            subtitle="Traduz shaders DXIL para o cache",
        )
        self.btn_warm_pipes = DeckButton(
            self.canvas,
            534,
            334,
            246,
            58,
            "AQUECER PIPELINES",
            (22, 31, 48),
            (30, 42, 66),
            lambda: self._start_warm_job("warm"),
            radius=9,
            font_size=10,
            subtitle="Compila PSOs da GPU antes do jogo",
        )
        self.btn_preload_all = DeckButton(
            self.canvas,
            794,
            334,
            248,
            58,
            "PRE-COMPILAR TUDO",
            (16, 114, 92),
            (28, 134, 152),
            lambda: self._start_warm_job("preload"),
            radius=9,
            font_size=10,
            subtitle="Shaders + Pipelines + Biblioteca",
            text_color=(255, 255, 255),
            sub_color=(220, 245, 240),
        )
        self.btn_stop_job = DeckButton(
            self.canvas,
            794,
            334,
            248,
            58,
            "PARAR AQUECIMENTO",
            (164, 34, 48),
            (204, 52, 64),
            self._stop_warm_job,
            radius=9,
            font_size=10,
            subtitle="Interrompe salvando o progresso",
            text_color=(255, 255, 255),
            sub_color=(255, 214, 218),
        )
        self.btn_stop_job.set_visible(False)

        # ==================== ROW 3 LEFT: LIVE TELEMETRY CONSOLE ====================
        self.txt_console_title = self.canvas.create_text(274, 434, anchor="w", text="CONSOLE DE TELEMETRIA AO VIVO", fill=C_MUTED, font=("Segoe UI", 8, "bold"))
        self.txt_console_sub = self.canvas.create_text(672, 434, anchor="e", text="", fill=C_GREEN, font=("Consolas", 8, "bold"))
        self.btn_open_log = DeckButton(
            self.canvas, 682, 423, 74, 22, "VER LOG", (22, 31, 48), (30, 44, 66), self._on_open_game_log, radius=6, font_size=7
        )
        self.canvas.create_rectangle(274, 452, 756, 460, fill="#0A0F18", outline="#283852", width=1)
        self.bar_job = self.canvas.create_rectangle(275, 453, 275, 459, fill=C_GREEN, outline="")

        self.canvas.create_rectangle(274, 470, 756, 616, fill="#0A0E16", outline="#1F2C42", width=1)
        self.txt_log_lines = [
            self.canvas.create_text(284, 485 + i * 22, anchor="w", text="", fill=C_MUTED, font=("Consolas", 8))
            for i in range(6)
        ]

        # ==================== ROW 3 RIGHT: LAUNCH BAY ====================
        self.canvas.create_text(808, 434, anchor="w", text="PAINEL DE LANÇAMENTO", fill=C_MUTED, font=("Segoe UI", 8, "bold"))
        self.dot_status = self.canvas.create_oval(808, 454, 818, 464, fill=C_GREEN, outline="")
        self.txt_status = self.canvas.create_text(826, 459, anchor="w", text="", fill=C_TEXT, font=("Segoe UI", 8, "bold"), width=216)
        self.txt_status_hint = self.canvas.create_text(808, 488, anchor="w", text="", fill=C_MUTED, font=("Segoe UI", 8), width=232)

        self.btn_play = DeckButton(
            self.canvas,
            808,
            550,
            234,
            66,
            "INICIAR JOGO",
            (16, 178, 122),
            (22, 146, 178),
            self._on_play_or_stop,
            radius=11,
            font_size=15,
            outline=(120, 240, 200, 180),
            icon="play",
        )

    # ---- Hardware & Engine Switching ----

    def _detect_hw_async(self) -> None:
        hw = detect_hardware_profile()
        self.ui_queue.put(lambda: self._apply_hw(hw))

    def _apply_hw(self, hw: HardwareProfile) -> None:
        self.hw = hw
        self.canvas.itemconfigure(self.txt_hw_gpu, text=hw.gpu_name)
        self.canvas.itemconfigure(self.txt_hw_cpu, text=hw.cpu_name)
        vram_tag = f" · {hw.vram_gib:.0f}GB" if hw.vram_gib >= 1.0 else ""
        if hw.mesh_native:
            if 0.5 < hw.vram_gib <= 6.5:
                self.canvas.itemconfigure(self.txt_hw_mesh, text=f"Mesh OK{vram_tag} (6GB Seguro)", fill=C_AMBER)
            else:
                self.canvas.itemconfigure(self.txt_hw_mesh, text=f"Mesh Shaders: OK{vram_tag}", fill=C_GREEN)
        else:
            self.canvas.itemconfigure(self.txt_hw_mesh, text=f"Sem Mesh{vram_tag} -> RX 580", fill=C_AMBER)

    def _log(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}"
        if len(line) > 74:
            line = line[:71] + "..."
        self.activity_log.append(line)
        if len(self.activity_log) > 6:
            self.activity_log = self.activity_log[-6:]
        for idx, item_id in enumerate(self.txt_log_lines):
            txt = self.activity_log[idx] if idx < len(self.activity_log) else ""
            col = C_TEXT if idx == len(self.activity_log) - 1 else C_MUTED
            self.canvas.itemconfigure(item_id, text=txt, fill=col)

    def _on_open_game_log(self) -> None:
        if not self.game_log_path.exists():
            messagebox.showinfo("Log do Jogo", "Ainda não há log gravado. Inicie o jogo primeiro para gerar launcher\\last-game.log.")
            return
        try:
            os.startfile(str(self.game_log_path))
        except Exception as exc:
            messagebox.showerror("Erro ao abrir log", str(exc))

    def _select_engine(self, engine: str) -> None:
        if (self.game_proc and self.game_proc.poll() is None) or (self.job_proc and self.job_proc.poll() is None):
            messagebox.showinfo("Processo ativo", "Encerre o jogo ou o aquecimento antes de trocar o modo de GPU.")
            return
        self.cfg.set_engine(engine)
        self.cfg.save()
        self._log(f"Engine alterada para {ENGINE_META[engine]['name']}.")
        self._refresh_ui()

    def _select_preset_index(self, idx: int) -> None:
        keys = list(ENGINE_PRESETS[self.cfg.engine].keys())
        if idx < len(keys):
            key = keys[idx]
            self.cfg.apply_preset(key)
            self.cfg.save()
            self._log(f"Preset selecionado: {ENGINE_PRESETS[self.cfg.engine][key]['label']}.")
            self._refresh_ui()

    def _refresh_ui(self) -> None:
        eng = self.cfg.engine
        meta = ENGINE_META[eng]
        acc: Tuple[int, int, int] = meta["accent"]  # type: ignore[assignment]
        acc2: Tuple[int, int, int] = meta["accent2"]  # type: ignore[assignment]
        hex_col = str(meta["hex"])

        # Switch backdrop & app icon tint dynamically to active GPU vendor
        self.canvas.itemconfigure(self.bg_item, image=self._backdrop_for(eng))
        self.canvas.itemconfigure(self.txt_header_engine, text=str(meta["header"]))
        self.canvas.itemconfigure(self.txt_header_tech, text=str(meta["tech"]), fill=hex_col)

        # Update sidebar engine buttons
        for key, btn in self.engine_buttons.items():
            m = ENGINE_META[key]
            m_acc: Tuple[int, int, int] = m["accent"]  # type: ignore[assignment]
            if key == eng:
                btn.set_style(
                    str(m["name"]),
                    (22, 32, 48),
                    (28, 42, 62),
                    subtitle=str(m["short"]),
                    outline=(*m_acc, 240),
                    text_color=(255, 255, 255),
                    sub_color=m_acc,
                    left_bar=m_acc,
                )
            else:
                btn.set_style(
                    str(m["name"]),
                    (16, 21, 32),
                    (16, 21, 32),
                    subtitle=str(m["short"]),
                    outline=(36, 48, 70, 180),
                    text_color=(180, 192, 212),
                    sub_color=(110, 124, 148),
                    left_bar=None,
                )

        # Update 4 preset tabs for active engine (including BONITO 20+ FPS & Modo Potato)
        presets = ENGINE_PRESETS[eng]
        for idx, (pkey, pdata) in enumerate(presets.items()):
            btn = self.preset_buttons[idx]
            is_potato_btn = pkey in POTATO_PRESETS
            is_bonito_btn = pkey in BONITO_PRESETS
            card_acc = (245, 158, 11) if is_potato_btn else ((56, 224, 184) if is_bonito_btn else acc)
            if self.cfg.preset == pkey:
                btn.set_style(
                    str(pdata["label"]),
                    (48, 34, 18) if is_potato_btn else ((16, 48, 48) if is_bonito_btn else (22, 36, 54)),
                    (66, 46, 22) if is_potato_btn else ((22, 66, 68) if is_bonito_btn else (30, 50, 74)),
                    subtitle=str(pdata["subtitle"]),
                    outline=(*card_acc, 245),
                    text_color=(255, 255, 255),
                    sub_color=card_acc,
                    left_bar=card_acc,
                )
            else:
                btn.set_style(
                    str(pdata["label"]),
                    (24, 21, 16) if is_potato_btn else ((14, 28, 34) if is_bonito_btn else (18, 24, 36)),
                    (24, 21, 16) if is_potato_btn else ((14, 28, 34) if is_bonito_btn else (18, 24, 36)),
                    subtitle=str(pdata["subtitle"]),
                    outline=(140, 96, 30, 195) if is_potato_btn else ((40, 130, 118, 195) if is_bonito_btn else (42, 56, 80, 195)),
                    text_color=(245, 210, 150) if is_potato_btn else ((196, 244, 232) if is_bonito_btn else (196, 208, 226)),
                    sub_color=(180, 140, 82) if is_potato_btn else ((110, 196, 178) if is_bonito_btn else (126, 140, 164)),
                    left_bar=None,
                )

        # Game dir & active profile summary
        self.canvas.itemconfigure(self.txt_game_dir, text=_short_path(self.cfg.game_dir, 40))
        if self.cfg.is_potato_preset():
            if eng == "amd_rx580":
                summary = "MODO POTATO 4GB · 720p · 8GB RAM · L0 1GB · MipDrop 3 · Low Pagefile"
            else:
                cit = " · Citizen" if self.cfg.citizen_fps_pack else ""
                cull = f" · Cull {self.cfg.rage_cpu_cull}" if self.cfg.rage_cpu_cull in ("1", "2", "3") else ""
                shd = " · Sem Sombra" if self.cfg.rage_no_shadows else ""
                summary = f"POTATO v22{shd}{cit}{cull} · PORT1 · LOD {self.cfg.rage_lod_scale}"
        elif self.cfg.is_bonito_preset():
            dlss_short = {"performance": "PERF", "ultraperformance": "ULTRA", "balanced": "BAL", "quality": "QUAL", "dlaa": "DLAA"}.get(self.cfg.dlss_mode, "OFF")
            if self.cfg.uses_larp():
                ups = f"DLSS {dlss_short}" if eng == "nvidia" else f"FSR {dlss_short}"
                fg = " · FSR FG 2x" if self.cfg.framegen == "fsr" else (f" · DLSS FG {min(4, max(2, int(self.cfg.framegen_mult)))}x" if self.cfg.framegen == "dlss" else "")
                summary = f"BONITO 20+ (larp 8GB Zero-UMA) · 1080p · Tex 100% · {ups}{fg} · No-RT"
            else:
                ups = f"DLSS {dlss_short} {self.cfg.dlss_preset.upper()}" if eng == "nvidia" else "Wave64 Nativo"
                summary = f"BONITO 20+ · 1080p · Tex 256px · {ups} · PORT1 · LOD {self.cfg.rage_lod_scale}"
        elif eng == "nvidia":
            dlss_short = {"performance": "PERF", "ultraperformance": "ULTRA", "balanced": "BAL", "quality": "QUAL", "dlaa": "DLAA"}.get(self.cfg.dlss_mode, "OFF")
            if self.cfg.framegen == "dlss":
                fg = f"DLSS FG {self.cfg.framegen_mult}x"
            elif self.cfg.framegen == "fsr":
                fg = "FSR FG 2x"
            else:
                fg = "Sem FG"
            hydra_on = (
                self.cfg.rage_low_shadows != "off"
                or self.cfg.rage_low_volumetric
                or self.cfg.rage_lod_scale != "off"
                or self.cfg.rage_small_cull != "off"
                or self.cfg.rage_foliage_turbo
            )
            hydra_tag = " · Hydra 11x" if (hydra_on and self.cfg.rage_foliage_turbo) else (" · Hydra RAGE 9" if hydra_on else "")
            summary = f"{self.cfg.console.upper()} · DLSS {dlss_short} {self.cfg.dlss_preset.upper()}{hydra_tag} · {fg}"
        elif eng == "amd_rdna":
            safe = "720p 8GB Seguro" if self.cfg.amd_vram_safe else "1080p Padrão"
            fg = "Sem FG" if self.cfg.framegen == "off" else "FSR FG 2x"
            summary = f"{self.cfg.console.upper()} · {safe} · HUD F3 {'ON' if self.cfg.hud_panel else 'OFF'} · {fg}"
        else:
            fsr_short = {"ultra-performance": "ULTRA", "performance": "PERF", "off": "OFF"}.get(self.cfg.rx580_fsr, self.cfg.rx580_fsr.upper())
            summary = f"{self.cfg.console.upper()} · {self.cfg.rx580_output} · THIN=1 + Skip RT · FSR {fsr_short} · MipDrop {self.cfg.rx580_mip_drop}"
        self.canvas.itemconfigure(self.txt_profile_summary, text=summary, fill=hex_col)

        # Active CPU optimizations micro-status in Row 1 Right card
        if eng == "amd_rx580":
            self.canvas.itemconfigure(self.txt_cpu_boosts, text="RX 580: AllocatorPool · Skip WC · F8 Menu", fill=hex_col)
        else:
            boosts = ["PORT1" if self.cfg.port_constants_mode != "off" else "PORT0", "AVX2"]
            if self.cfg.submit_split != "off":
                boosts.append("SplitSubmit")
            if self.cfg.heap_hooks != "off":
                boosts.append("HeapHooks")
            self.canvas.itemconfigure(self.txt_cpu_boosts, text="CPU Onda 22: " + " · ".join(boosts[:4]), fill=hex_col)

        # Storage detection (SSD/NVMe vs Mechanical HDD -> Modo HD Turbo badge)
        storage_plan = resolve_storage_plan(self.cfg)
        self.canvas.itemconfigure(
            self.txt_hw_disk,
            text=str(storage_plan["short_badge"]),
            fill=C_AMBER if bool(storage_plan["is_warning"]) else C_GREEN,
        )

        # Engine-specific cache status
        eff_stream_dir = str(storage_plan["effective_stream_cache_dir"])
        self.cache_status = inspect_cache_status(self.cfg.active_cache_dir(), eff_stream_dir)
        self.canvas.itemconfigure(self.txt_cache_status, text=self.cache_status.summary())
        if bool(storage_plan["hdd_turbo_active"]):
            stream_txt = (
                f"HD TURBO + SSD ({self.cache_status.stream_cache_gib:.1f} GiB)"
                if bool(storage_plan["hybrid_ssd_cache"])
                else "MODO HD TURBO (Slabs 512K)"
            )
            self.canvas.itemconfigure(self.txt_stream_cache, text=stream_txt, fill=C_AMBER)
        else:
            stream_txt = f"NVMe Cache: {self.cache_status.stream_cache_gib:.1f} GiB" if self.cache_status.stream_cache_gib > 0.1 else ""
            self.canvas.itemconfigure(self.txt_stream_cache, text=stream_txt, fill=C_CYAN)

        # Warming button subtitles adapt to RX 580 vs v20
        if eng == "amd_rx580":
            self.btn_warm_shaders.set_style("AQUECER SHADERS", (22, 31, 48), (30, 42, 66), subtitle=f"victory-rx580 shaders --jobs {self.cfg.shader_jobs}")
            self.btn_warm_pipes.set_style("AQUECER PIPELINES", (22, 31, 48), (30, 42, 66), subtitle=f"victory-rx580 warm --jobs {self.cfg.warm_jobs}")
        else:
            self.btn_warm_shaders.set_style("AQUECER SHADERS", (22, 31, 48), (30, 42, 66), subtitle="Traduz todos os shaders DXIL p/ cache")
            self.btn_warm_pipes.set_style("AQUECER PIPELINES", (22, 31, 48), (30, 42, 66), subtitle=f"victory warm --jobs {self.cfg.warm_jobs} (PSOs)")

        if self.cache_status.is_warm:
            # Demote Pre-Compile when cache is already warm so INICIAR JOGO is the single primary hero CTA
            self.btn_preload_all.set_style(
                "PRE-COMPILAR TUDO",
                (22, 31, 48),
                (30, 44, 66),
                subtitle="Cache já aquecido (re-aquecer)",
                outline=(*acc, 180),
                text_color=(226, 236, 248),
                sub_color=acc,
            )
        else:
            dark_acc1 = tuple(int(c * 0.68) for c in acc)
            dark_acc2 = tuple(int(c * 0.68) for c in acc2)
            self.btn_preload_all.set_style(
                "PRE-COMPILAR TUDO",
                dark_acc1,  # type: ignore[arg-type]
                dark_acc2,  # type: ignore[arg-type]
                subtitle="Shaders + Pipelines + Biblioteca",
                outline=(*acc, 240),
                text_color=(255, 255, 255),
                sub_color=(236, 244, 252),
            )

        # Memory cleaner toggle
        if self.cfg.mem_clean_enabled:
            self.btn_mem_toggle.set_style(
                f"AUTO {self.cfg.mem_clean_interval_s}s: ON", (14, 96, 86), (20, 128, 118), outline=(56, 224, 200, 220)
            )
        else:
            self.btn_mem_toggle.set_style(
                "AUTO: OFF", (32, 38, 52), (32, 38, 52), outline=(64, 76, 98, 200), text_color=(160, 174, 196)
            )

        # Process state & launch bay
        game_running = self.game_proc is not None and self.game_proc.poll() is None
        job_running = self.job_proc is not None and self.job_proc.poll() is None
        self.btn_warm_shaders.set_enabled(not game_running and not job_running)
        self.btn_warm_pipes.set_enabled(not game_running and not job_running)
        self.btn_preload_all.set_visible(not job_running)
        self.btn_preload_all.set_enabled(not game_running and not job_running)
        self.btn_stop_job.set_visible(job_running)
        self.btn_change_dir.set_enabled(not game_running and not job_running)

        if game_running:
            self.btn_play.set_style("ENCERRAR JOGO", (176, 36, 52), (212, 54, 62), outline=(255, 130, 140, 220), icon="stop")
            self.btn_play.set_enabled(True)
            self.canvas.itemconfigure(self.dot_status, fill=C_CYAN)
            self.canvas.itemconfigure(self.txt_status, text=f"Jogo em execução (PID {self.game_proc.pid})")
            self.canvas.itemconfigure(self.txt_status_hint, text=f"Mantenha aberto para manter a limpeza automática de {self.cfg.mem_clean_interval_s}s.")
        elif job_running and self.job_progress is not None:
            self.btn_play.set_style("AQUECENDO...", (30, 38, 54), (30, 38, 54))
            self.btn_play.set_enabled(False)
            self.canvas.itemconfigure(self.dot_status, fill=C_AMBER)
            self.canvas.itemconfigure(self.txt_status, text="Aquecimento ativo")
            self.canvas.itemconfigure(self.txt_status_hint, text=self.job_progress.stage)
        else:
            play_c1 = tuple(int(c * 0.78) for c in acc)
            play_c2 = tuple(int(c * 0.78) for c in acc2)
            self.btn_play.set_style("INICIAR JOGO", play_c1, play_c2, outline=(*acc, 240), icon="play")  # type: ignore[arg-type]
            self.btn_play.set_enabled(True)
            exe_path = Path(self.cfg.active_exe())
            exe_ok = exe_path.exists()
            d3d_ok = is_agility_sdk_current(exe_path.parent / "D3D12" / "D3D12Core.dll")
            game_ok = (Path(self.cfg.game_dir) / "game_scarlett_master.exe").exists()
            if not game_ok:
                self.btn_change_dir.set_style(
                    "ALTERAR!", (168, 92, 16), (218, 128, 22), outline=(255, 206, 86, 240), text_color=(255, 255, 255)
                )
            else:
                self.btn_change_dir.set_style("ALTERAR", (26, 36, 54), (36, 48, 72))
            if not exe_ok or not d3d_ok:
                self.btn_top_deps.set_style(
                    "BAIXAR DEPS!", (168, 92, 16), (218, 128, 22), outline=(255, 206, 86, 240), text_color=(255, 255, 255)
                )
            else:
                self.btn_top_deps.set_style(
                    "DEPENDÊNCIAS", (22, 32, 48), (30, 44, 66), outline=(50, 66, 94, 230)
                )
            if not exe_ok:
                self.canvas.itemconfigure(self.dot_status, fill=C_AMBER)
                self.canvas.itemconfigure(self.txt_status, text="Runtime ainda não baixado")
                self.canvas.itemconfigure(self.txt_status_hint, text="Clique em BAIXAR DEPS! ou INICIAR JOGO para baixar em 1 clique.")
            elif not d3d_ok:
                self.canvas.itemconfigure(self.dot_status, fill=C_AMBER)
                self.canvas.itemconfigure(self.txt_status, text="D3D12Core.dll ausente/antigo")
                self.canvas.itemconfigure(self.txt_status_hint, text="Clique em BAIXAR DEPS! para atualizar Agility SDK 1.620.2.")
            elif not game_ok:
                self.canvas.itemconfigure(self.dot_status, fill=C_AMBER)
                self.canvas.itemconfigure(self.txt_status, text="Pasta do jogo inválida")
                self.canvas.itemconfigure(self.txt_status_hint, text="Clique em ALTERAR! e aponte a pasta de game_scarlett_master.exe.")
            elif not self.cache_status.is_warm:
                self.canvas.itemconfigure(self.dot_status, fill=C_AMBER)
                self.canvas.itemconfigure(self.txt_status, text="Cache frio (1–2 FPS se pular)")
                self.canvas.itemconfigure(self.txt_status_hint, text="Clique em PRE-COMPILAR TUDO antes de jogar p/ evitar travamento.")
            else:
                self.canvas.itemconfigure(self.dot_status, fill=C_GREEN)
                self.canvas.itemconfigure(self.txt_status, text="Pronto para iniciar")
                hint = (
                    "Modo RX 580: não exige Mesh Shaders. Cache pré-aquecido!"
                    if eng == "amd_rx580"
                    else (
                        "larp 8 GB Zero-UMA pronto · F9 alterna HUD · F10 abre Menu/Trainer · Watchdog 250ms."
                        if self.cfg.uses_larp()
                        else f"Cache pronto · F3 alterna HUD · Auto-trim a cada {self.cfg.mem_clean_interval_s}s."
                    )
                )
                self.canvas.itemconfigure(self.txt_status_hint, text=hint)

        # Keep bottom telemetry bar immediately synchronized on engine/cache changes (no fake active 100% progress!)
        if not game_running and not job_running:
            st_lbl = "CACHE PRONTO" if self.cache_status.is_warm else "CACHE FRIO"
            self.canvas.itemconfigure(self.txt_console_sub, text=st_lbl, fill=hex_col if self.cache_status.is_warm else C_AMBER)
            self.canvas.coords(self.bar_job, 275, 453, 275 + (480 if self.cache_status.is_warm else 96), 459)
            self.canvas.itemconfigure(self.bar_job, fill="#1B3A33" if self.cache_status.is_warm else C_AMBER)

    # ---- Crash-Proof 100ms UI Queue Pump & 1-Second Telemetry Loop ----

    def _pump_ui_queue(self) -> None:
        try:
            for _ in range(32):
                try:
                    cb = self.ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    cb()
                except Exception as exc:
                    self._report_tk_error(type(exc), exc, exc.__traceback__)
        finally:
            if self.root.winfo_exists():
                self.root.after(100, self._pump_ui_queue)

    def _tick(self) -> None:
        try:
            self._tick_body()
        except Exception as exc:
            self._report_tk_error(type(exc), exc, exc.__traceback__)
        finally:
            if self.root.winfo_exists():
                self.root.after(1000, self._tick)

    def _tick_body(self) -> None:
        if self.game_proc is not None and self.game_proc.poll() is not None:
            rc = self.game_proc.returncode
            self.game_proc = None
            if self.game_log_fh is not None:
                try:
                    self.game_log_fh.close()  # type: ignore[attr-defined]
                except Exception:
                    pass
                self.game_log_fh = None
            u32 = rc & 0xFFFFFFFF if rc is not None else 0
            ran_s = time.monotonic() - self.game_started_at if self.game_started_at > 0 else 999.0
            self._log(f"Jogo encerrado (código {rc}).")
            if rc and rc != 0:
                diag = self._extract_crash_hint()
                if diag:
                    self._log(f"Detalhe: {diag}")
                if u32 == 0xE06D7363:
                    self._log("Dica: 0xE06D7363 = erro DX12/C++. Atualize D3D12Core.dll 1.620.2 em DEPENDÊNCIAS.")
                elif u32 == 0x80000003:
                    self._log("Dica: 0x80000003 = memória virtual/VRAM insuficiente (veja o aviso).")
                elif u32 in (0x887A0005, 0x887A0006, 0x887A0007):
                    self._log("Dica: 0x887A0005/6 = GPU reset/TDR. Tente Relay=1 (Aba 4) ou FG 2x/3x em placas 12 GB.")
                if ran_s < 30.0 or u32 in (0x887A0005, 0x887A0006, 0x887A0007):
                    self._show_crash_dialog(rc, u32, diag)
            self._refresh_ui()

        used_g, total_g, free_g, pct = query_system_ram()
        self.canvas.itemconfigure(self.txt_top_ram, text=f"RAM {used_g:.1f}/{total_g:.1f} GiB")
        self.canvas.itemconfigure(self.txt_mem_big, text=f"{free_g:.1f} GiB LIVRES")
        self.canvas.itemconfigure(self.txt_mem_pct, text=f"{pct}% EM USO")
        ram_w = int(312 * max(0.0, min(1.0, pct / 100.0)))
        ram_col = C_RED if pct >= 88 else (C_AMBER if pct >= 76 else C_CYAN)
        self.canvas.coords(self.bar_ram, 729, 142, 729 + ram_w, 150)
        self.canvas.itemconfigure(self.bar_ram, fill=ram_col)
        self.canvas.itemconfigure(self.txt_mem_stats, text=f"Limpezas: {self.trim_count} · Liberado: +{self.trim_freed_total_gib:.1f} GiB")

        game_running = self.game_proc is not None and self.game_proc.poll() is None
        job_running = self.job_proc is not None and self.job_proc.poll() is None
        interval = max(10, int(self.cfg.mem_clean_interval_s))
        elapsed = time.monotonic() - self.last_trim_at
        remaining = max(0, int(round(interval - elapsed)))

        if self.cfg.mem_clean_enabled:
            if game_running:
                is_potato = self.cfg.is_potato_preset() or self.cfg.is_bonito_preset()
                ram_under_pressure = should_auto_trim_ram(pct, total_g, free_g, is_potato=is_potato)
                if ram_under_pressure:
                    self.canvas.itemconfigure(self.txt_mem_status, text=f"Ativa ({interval}s) · Próxima limpeza em {remaining}s")
                    if elapsed >= interval:
                        self.last_trim_at = time.monotonic()
                        pid = self.game_proc.pid if self.game_proc else None
                        threading.Thread(target=self._run_trim_async, args=([pid] if pid else None, True), daemon=True).start()
                else:
                    self.last_trim_at = time.monotonic()
                    if total_g <= 10.5 and is_potato:
                        self.canvas.itemconfigure(self.txt_mem_status, text=f"Em espera ({free_g:.1f} GiB livres · emergência < 1.3 GiB)")
                    elif total_g <= 10.5:
                        self.canvas.itemconfigure(self.txt_mem_status, text=f"Em espera ({free_g:.1f} GiB livres · limpa acima de 85%)")
                    else:
                        self.canvas.itemconfigure(self.txt_mem_status, text=f"Em espera ({free_g:.1f} GiB livres · limpa acima de 78%)")
            else:
                self.last_trim_at = time.monotonic()
                self.canvas.itemconfigure(self.txt_mem_status, text=f"Armada · limpa a cada {interval}s sob uso de RAM")
        else:
            self.canvas.itemconfigure(self.txt_mem_status, text="Desligada — clique em AUTO para ativar")

        hex_col = str(ENGINE_META[self.cfg.engine]["hex"])
        if job_running and self.job_progress is not None:
            p = self.job_progress
            self.canvas.itemconfigure(self.txt_console_title, text="AQUECIMENTO DE SHADERS / PIPELINES")
            if p.total > 0:
                pct_j = int(round((p.fraction or 0.0) * 100))
                self.canvas.itemconfigure(self.txt_console_sub, text=f"{p.stage} · {p.count}/{p.total} ({pct_j}%)", fill=C_AMBER)
                self.canvas.coords(self.bar_job, 275, 453, 275 + int(480 * (p.fraction or 0.0)), 459)
            else:
                pulse = (int(time.monotonic() * 4) % 10) / 10.0
                self.canvas.itemconfigure(self.txt_console_sub, text=f"{p.stage} · {p.count} ({p.elapsed_s}s)", fill=C_AMBER)
                sx = 275 + int(340 * pulse)
                self.canvas.coords(self.bar_job, sx, 453, sx + 140, 459)
            self.canvas.itemconfigure(self.bar_job, fill=C_AMBER)
        elif game_running and self.game_proc is not None:
            self.canvas.itemconfigure(self.txt_console_title, text="TELEMETRIA DO PROCESSO DO JOGO")
            pram = query_process_ram(self.game_proc.pid)
            sub = f"WS {pram[0]:.1f}G · CMT {pram[1]:.1f}G · Trim {remaining}s" if pram else f"PID {self.game_proc.pid} ativo"
            self.canvas.itemconfigure(self.txt_console_sub, text=sub, fill=hex_col)
            frac = 1.0 - (remaining / max(1, interval)) if self.cfg.mem_clean_enabled else 0.0
            self.canvas.coords(self.bar_job, 275, 453, 275 + int(480 * max(0.0, min(1.0, frac))), 459)
            self.canvas.itemconfigure(self.bar_job, fill=hex_col)
        else:
            self.canvas.itemconfigure(self.txt_console_title, text="CONSOLE DE TELEMETRIA AO VIVO")
            st_lbl = "CACHE PRONTO" if self.cache_status.is_warm else "CACHE FRIO"
            self.canvas.itemconfigure(self.txt_console_sub, text=st_lbl, fill=hex_col if self.cache_status.is_warm else C_AMBER)
            self.canvas.coords(self.bar_job, 275, 453, 275 + (480 if self.cache_status.is_warm else 96), 459)
            self.canvas.itemconfigure(self.bar_job, fill="#1B3A33" if self.cache_status.is_warm else C_AMBER)

    def _extract_crash_hint(self) -> str:
        """Reads the most useful diagnostic line from `last-game.log` after a non-zero exit."""
        try:
            if not self.game_log_path.exists():
                return ""
            lines = [ln.strip() for ln in self.game_log_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            for ln in reversed(lines[-40:]):
                low = ln.lower()
                if any(tok in low for tok in ("title said:", "error:", "unhandled exception", "refused", "failed", "panic", "os error")):
                    return ln
            return lines[-1] if lines else ""
        except Exception:
            return ""

    def _show_crash_dialog(self, rc: int, u32: int, diag: str) -> None:
        """Shows an actionable diagnosis popup when the game crashes within 30s of startup."""
        commit_tot, commit_avail = query_commit_limit_gib()
        tail_txt = ""
        try:
            if self.game_log_path.exists():
                lines = [ln.strip() for ln in self.game_log_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
                tail_txt = "\n".join(lines[-5:])
        except Exception:
            pass

        if u32 == 0x80000003:
            cause = (
                f"Código {rc} (0x80000003 — Falha de alocação de memória virtual / VRAM).\n\n"
                f"• Memória virtual (Commit) do Windows: {commit_avail:.1f} GiB livres de {commit_tot:.1f} GiB.\n"
                "  O GTA VI precisa de pelo menos 24–32 GB de Memória Virtual (RAM + Arquivo de Paginação).\n"
                "  Se estiver baixo, aumente o Arquivo de Paginação do Windows e feche navegador/Discord.\n"
                f"• GPU detectada: {self.hw.gpu_name}" + (f" ({self.hw.vram_gib:.0f} GB VRAM)" if self.hw.vram_gib else "") + ".\n"
                "  Em placas de 6 GB (ex: RTX 2060), use '6 GB Seguro (720p)' em Configurações Avançadas e baixe o DLSS em DEPENDÊNCIAS."
            )
        elif u32 == 0xE06D7363:
            cause = (
                f"Código {rc} (0xE06D7363 — Exceção C++ / Direct3D 12).\n\n"
                "• Abra DEPENDÊNCIAS e atualize o Direct3D 12 Agility SDK para 1.620.2.\n"
                "• Se estiver em GPU sem Mesh Shaders (RX 580 / GTX 10), use o modo AMD RX 580 · SEM MESH."
            )
        elif u32 in (0x887A0005, 0x887A0006, 0x887A0007):
            cause = (
                f"Código {rc} (0x{u32:08X} — DXGI_ERROR_DEVICE_REMOVED / GPU perdida no relay).\n\n"
                "• O launcher v2.5.0 já aplica a correção contra o travamento RTX 40/50 (shader 4fb416369fc50b6e + VICTORY_DYNAMIC_SLOTS=262144).\n"
                "• Se o erro voltar durante gameplay (especialmente com DLSS MFG 4x–6x em placa de 12 GB como RTX 5070):\n"
                "  1) Em CONFIGURAÇÕES → Aba 4 (MOTOR), mude 'Relay (Velocidade)' de 2 para 1.\n"
                "  2) Em CONFIGURAÇÕES → Aba 1 (IMAGEM), teste DLSS FG 2x ou 3x (ou 'VRAM para Texturas' em 70%)."
            )
        else:
            cause = (
                f"O jogo encerrou logo ao abrir (código {rc} / 0x{u32:08X}).\n\n"
                "• Confira o detalhe abaixo ou abra launcher\\last-game.log para ver a causa completa."
            )
            if self.cfg.engine == "amd_rx580":
                cause += (
                    "\n• RX 580 + 16 GB RAM: abra DEPENDÊNCIAS e clique em REINSTALAR em 'Runtime AMD RX 580' "
                    "(para baixar a v0.2.4 que reduz 3–4 GB de RAM/SSD) e deixe o Arquivo de Paginação do Windows em 24–32 GB."
                )

        body = cause
        if diag:
            body += f"\n\nErro detectado:\n{diag}"
        elif tail_txt:
            body += f"\n\nÚltimas linhas do log:\n{tail_txt}"
        body += f"\n\nLog completo: {self.game_log_path}"
        messagebox.showerror("O jogo fechou ao iniciar", body)

    # ---- Actions ----

    def _on_play_or_stop(self) -> None:
        if self.game_proc is not None and self.game_proc.poll() is None:
            if messagebox.askyesno("Encerrar Jogo", "Deseja encerrar o processo do jogo em execução?"):
                try:
                    self.game_proc.terminate()
                except Exception:
                    pass
            return

        if self.job_proc is not None and self.job_proc.poll() is None:
            messagebox.showinfo("Aquecimento ativo", "Aguarde ou pare o aquecimento antes de abrir o jogo.")
            return

        exe = self.cfg.active_exe()
        if not Path(exe).exists():
            rt_key = "runtime_rx580" if self.cfg.engine == "amd_rx580" else "runtime_v19"
            if messagebox.askyesno(
                "Runtime ainda não baixado",
                f"O executável {Path(exe).name} ainda não foi baixado neste PC.\n\n"
                "Deseja abrir o Gerenciador de Dependências e baixar a versão oficial automaticamente agora?",
            ):
                self.open_dependencies(auto_install_keys=[rt_key, "d3d12_sdk"])
            return
        if not is_agility_sdk_current(Path(exe).parent / "D3D12" / "D3D12Core.dll"):
            if messagebox.askyesno(
                "Agility SDK (D3D12Core.dll) ausente ou desatualizado",
                "É necessário o Direct3D 12 Agility SDK 1.620.2 (D3D12Core.dll) para evitar o erro 3765269347 na abertura.\n\n"
                "Deseja baixar a versão 1.620.2 automaticamente agora?",
            ):
                self.open_dependencies(auto_install_keys=["d3d12_sdk"])
            return
        if not (Path(self.cfg.game_dir) / "game_scarlett_master.exe").exists():
            if messagebox.askyesno(
                "Pasta do GTA VI não configurada",
                f"game_scarlett_master.exe não encontrado em:\n{self.cfg.game_dir}\n\n"
                "Deseja escolher a pasta onde o seu GTA VI está extraído agora?",
            ):
                self._on_pick_game_dir()
            return
        if find_runtime_pids():
            messagebox.showwarning("Instância já aberta", "Já existe um processo do VIctory em execução. Feche-o primeiro.")
            return

        for note in ensure_seeded_dirs(self.cfg):
            self._log(note)

        if self.cfg.engine == "amd_rx580":
            skip_p = ensure_rx580_skip_lists(self.cfg)
            if skip_p is not None:
                self._log("Listas anti-travamento RX 580 (killfx/RT) aplicadas.")

        # Warn if shader/pipeline cache is completely cold (prevents 1–2 FPS live shader compilation / black 3D on RX 580!)
        self.cache_status = inspect_cache_status(self.cfg.active_cache_dir(), self.cfg.stream_cache_dir)
        if not self.cache_status.is_warm:
            cold_detail = (
                "Na AMD RX 580, abrir o jogo sem pré-traduzir os shaders faz as cutscenes e o mundo 3D "
                "ficarem com TELA PRETA (mostrando apenas telas 2D como Rockstar Presents, créditos e Prólogo)."
                if self.cfg.engine == "amd_rx580"
                else "Abrir o jogo sem pré-compilar faz o FPS ficar em 1–2 FPS (mesmo em i9 + RTX 5070) "
                "enquanto compila milhares de shaders durante o jogo."
            )
            ans = messagebox.askyesnocancel(
                "Cache de Shaders Frio (aviso importante)",
                f"O cache de shaders e pipelines desta GPU ainda está VAZIO!\n\n{cold_detail}\n\n"
                "• SIM: rodar PRÉ-COMPILAR TUDO agora (recomendado)\n"
                "• NÃO: abrir o jogo mesmo assim\n"
                "• CANCELAR: voltar ao launcher",
            )
            if ans is None:
                return
            if ans is True:
                self._start_warm_job("preload")
                return

        # Warn on 16 GB RAM PCs with small Windows Pagefile (< 32 GiB total commit) — prevents SSD 100% + sudden crash!
        _, total_ram_g, _, _ = query_system_ram()
        commit_tot_g, _ = query_commit_limit_gib()
        if 1.0 < total_ram_g <= 18.0 and 1.0 < commit_tot_g < 32.0:
            proceed_pf = messagebox.askyesno(
                "Memória Virtual (Pagefile) baixa para 16 GB RAM",
                f"Seu PC tem {total_ram_g:.1f} GiB de RAM e {commit_tot_g:.1f} GiB de Memória Virtual total (RAM + Pagefile).\n\n"
                "O GTA VI chega a usar 16–22 GB de memória; com Pagefile baixo, o SSD pode bater 100% e o jogo fecha sozinho.\n"
                "Recomendado: aumentar o Arquivo de Paginação do Windows (mín. 24 GB / máx. 32 GB) e fechar navegador/Discord.\n"
                + (
                    "Na RX 580, atualize também o Runtime AMD RX 580 (v0.2.4+) em DEPENDÊNCIAS para economizar ~3,5 GB de RAM.\n\n"
                    if self.cfg.engine == "amd_rx580"
                    else "\n"
                )
                + "Deseja iniciar o jogo mesmo assim agora?",
            )
            if not proceed_pf:
                return

        env = build_runtime_env(
            self.cfg,
            detected_vram_gib=self.hw.vram_gib,
            detected_gpu_name=self.hw.gpu_name,
            detected_dxgi_index=self.hw.dxgi_index,
        )
        argv = build_command(self.cfg, "play")
        try:
            self.game_log_fh = self.game_log_path.open("w", encoding="utf-8", errors="replace")
            self.game_proc = subprocess.Popen(
                argv,
                cwd=str(Path(exe).parent),
                env=env,
                stdout=self.game_log_fh,  # type: ignore[arg-type]
                stderr=subprocess.STDOUT,
            )
            self.game_started_at = time.monotonic()
            self.last_trim_at = time.monotonic()
            rt_tag = "larp 8 GB" if self.cfg.uses_larp() else ENGINE_META[self.cfg.engine]["name"]
            self._log(f"Iniciado [{rt_tag}] PID {self.game_proc.pid} · Auto-trim {self.cfg.mem_clean_interval_s}s.")
            self._refresh_ui()
        except Exception as exc:
            if self.game_log_fh is not None:
                try:
                    self.game_log_fh.close()  # type: ignore[attr-defined]
                except Exception:
                    pass
                self.game_log_fh = None
            messagebox.showerror("Erro ao iniciar", f"Falha ao abrir {Path(exe).name}:\n{exc}")

    def _start_warm_job(self, action: str) -> None:
        if self.game_proc is not None and self.game_proc.poll() is None:
            messagebox.showwarning("Jogo aberto", "Feche o jogo antes de aquecer shaders/pipelines.")
            return
        if self.job_proc is not None and self.job_proc.poll() is None:
            return
        exe = self.cfg.active_exe()
        if not Path(exe).exists():
            rt_key = "runtime_rx580" if self.cfg.engine == "amd_rx580" else "runtime_v19"
            if messagebox.askyesno(
                "Runtime ainda não baixado",
                f"O executável {Path(exe).name} ainda não foi baixado neste PC.\n\n"
                "Deseja baixar automaticamente agora pelo Gerenciador de Dependências?",
            ):
                self.open_dependencies(auto_install_keys=[rt_key, "d3d12_sdk"])
            return
        if action in ("shaders", "preload") or self.cfg.engine == "amd_rx580":
            if not (Path(self.cfg.game_dir) / "game_scarlett_master.exe").exists():
                if messagebox.askyesno(
                    "Pasta do jogo não configurada",
                    f"game_scarlett_master.exe não encontrado em:\n{self.cfg.game_dir}\n\n"
                    "Deseja escolher a pasta do seu GTA VI agora?",
                ):
                    self._on_pick_game_dir()
                return

        for note in ensure_seeded_dirs(self.cfg):
            self._log(note)

        labels = {"shaders": "Aquecendo Shaders...", "warm": "Aquecendo Pipelines...", "preload": "Pré-compilando Shaders + Pipelines..."}
        self.job_progress = PreloadProgress(action=action, stage=labels.get(action, "Processando..."))
        env = build_runtime_env(
            self.cfg,
            detected_vram_gib=self.hw.vram_gib,
            detected_gpu_name=self.hw.gpu_name,
            detected_dxgi_index=self.hw.dxgi_index,
        )
        argv = build_command(self.cfg, action)
        self._log(f"[{ENGINE_META[self.cfg.engine]['name']}] Executando: {Path(exe).name} {' '.join(argv[1:3])}")

        def worker() -> None:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=str(Path(exe).parent),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creationflags,
                )
                self.job_proc = proc
                self.ui_queue.put(self._refresh_ui)
                assert proc.stdout is not None
                for line in proc.stdout:
                    clean = line.strip()
                    if not clean:
                        continue
                    if self.job_progress is not None:
                        self.job_progress.feed(clean)
                    if "Agility SDK" not in clean:
                        self.ui_queue.put(lambda ln=clean: self._log(ln))
                rc = proc.wait()

                def finish() -> None:
                    self.job_proc = None
                    if self.job_progress and self.job_progress.error:
                        self._log(f"Erro: {self.job_progress.error}")
                    elif rc == 0:
                        self._log(f"Concluído: {action} finalizado com sucesso!")
                    else:
                        self._log(f"Processo {action} parado (código {rc}).")
                    self.job_progress = None
                    self._refresh_ui()

                self.ui_queue.put(finish)
            except Exception as exc:
                self.ui_queue.put(lambda e=exc: self._on_job_err(str(e)))

        threading.Thread(target=worker, daemon=True).start()
        self._refresh_ui()

    def _on_job_err(self, msg: str) -> None:
        self.job_proc = None
        self.job_progress = None
        self._log(f"Falha no aquecimento: {msg}")
        self._refresh_ui()

    def _stop_warm_job(self) -> None:
        if self.job_proc is not None and self.job_proc.poll() is None:
            try:
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.run(
                    ["taskkill", "/PID", str(self.job_proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                    timeout=5,
                )
            except Exception:
                try:
                    self.job_proc.terminate()
                except Exception:
                    pass
            self._log("Aquecimento interrompido (o que foi feito ficou salvo no cache).")

    def _toggle_mem_clean(self) -> None:
        self.cfg.mem_clean_enabled = not self.cfg.mem_clean_enabled
        self.cfg.save()
        self.last_trim_at = time.monotonic()
        self._log(f"Limpeza automática {'ativada (' + str(self.cfg.mem_clean_interval_s) + 's)' if self.cfg.mem_clean_enabled else 'desligada'}.")
        self._refresh_ui()

    def _on_trim_now(self) -> None:
        self.last_trim_at = time.monotonic()
        pid = self.game_proc.pid if (self.game_proc and self.game_proc.poll() is None) else None
        threading.Thread(target=self._run_trim_async, args=([pid] if pid else None, False), daemon=True).start()

    def _run_trim_async(self, pids: Optional[List[int]], automatic: bool) -> None:
        res = trim_working_set(pids)
        self.ui_queue.put(lambda: self._on_trim_done(res, automatic))

    def _on_trim_done(self, res: TrimResult, automatic: bool) -> None:
        tag = f"Auto {self.cfg.mem_clean_interval_s}s" if automatic else "Trim Manual"
        if res.ok:
            self.trim_count += 1
            self.trim_freed_total_gib += res.gained_gib
            self._log(f"{tag}: RAM livre {res.free_before_gib:.1f} -> {res.free_after_gib:.1f} GiB (+{res.gained_gib:.1f} GiB)")
        else:
            self._log(f"{tag}: Working Set verificado (RAM livre {res.free_after_gib:.1f} GiB).")

    def _on_pick_game_dir(self) -> None:
        init_dir = self.cfg.game_dir if Path(self.cfg.game_dir).exists() else str(Path.home())
        chosen = filedialog.askdirectory(title="Selecione a pasta do GTA VI (com game_scarlett_master.exe)", initialdir=init_dir)
        if not chosen:
            return
        p = Path(chosen)
        if not (p / "game_scarlett_master.exe").exists():
            # Check one level deeper in case user picked the parent directory
            nested = next((d for d in p.iterdir() if d.is_dir() and (d / "game_scarlett_master.exe").exists()), None)
            if nested is not None:
                p = nested
            else:
                messagebox.showwarning(
                    "Arquivo não encontrado",
                    f"game_scarlett_master.exe não foi encontrado em:\n{p}\n\n"
                    "O caminho foi salvo mesmo assim, mas selecione a pasta exata onde o jogo está extraído.",
                )
        self.cfg.game_dir = str(p)
        self.cfg.save()
        self._log(f"Pasta do jogo: {_short_path(str(p), 36)}")
        self._refresh_ui()

    def _on_backup_save(self) -> None:
        try:
            dst = backup_saves(self.cfg.data_dir)
            self._log(f"Backup criado: {dst.name}")
            messagebox.showinfo("Backup de Saves", f"Backup salvo em:\n{dst}")
        except Exception as exc:
            messagebox.showerror("Erro no Backup", str(exc))

    def _on_import_saves(self) -> None:
        if self.game_proc is not None and self.game_proc.poll() is None:
            messagebox.showwarning("Jogo aberto", "Feche o jogo antes de importar saves para evitar corrupção.")
            return
        menu = tk.Menu(self.root, tearoff=0, bg=C_MODAL, fg=C_TEXT, activebackground="#1E304C", activeforeground="#FFFFFF")
        menu.add_command(label="Importar de arquivo .ZIP...", command=self._import_saves_from_zip)
        menu.add_command(label="Importar de pasta do save...", command=self._import_saves_from_folder)
        menu.tk_popup(self.root.winfo_rootx() + 125, self.root.winfo_rooty() + 505)

    def _import_saves_from_zip(self) -> None:
        chosen = filedialog.askopenfilename(
            title="Selecione o arquivo .ZIP com os saves do GTA VI",
            filetypes=[("Arquivo ZIP de Save", "*.zip"), ("Todos os arquivos", "*.*")],
        )
        if chosen:
            self._run_import_saves(chosen)

    def _import_saves_from_folder(self) -> None:
        chosen = filedialog.askdirectory(title="Selecione a pasta do save (7952987A, saves, XUID ou SARC0000~...)")
        if chosen:
            self._run_import_saves(chosen)

    def _run_import_saves(self, source_path: str) -> None:
        try:
            res = import_saves(source_path, self.cfg.data_dir)
            slots = ", ".join(res["containers"]) if res["containers"] else "perfil"  # type: ignore[arg-type]
            backup_p = res.get("backup_path")
            self._log(f"Saves importados ({res['files_copied']} arq · {slots}).")
            msg = (
                f"Saves importados com sucesso!\n\n"
                f"• Formato detectado: {res['format_detected']}\n"
                f"• Containers instalados: {slots}\n"
                f"• Arquivos copiados: {res['files_copied']}\n"
                f"• Pasta destino: {res['dest_dir']}"
            )
            if backup_p:
                msg += f"\n\nBackup automático dos seus saves antigos criado em:\n{backup_p}"
            messagebox.showinfo("Saves Importados", msg)
        except Exception as exc:
            self._log(f"Erro ao importar saves: {exc}")
            messagebox.showerror("Erro ao importar saves", str(exc))

    def _open_folder_safe(self, path: str, create_if_missing: bool = False) -> None:
        p = Path(path)
        if create_if_missing:
            try:
                p.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                messagebox.showerror("Erro ao criar pasta", f"Não foi possível criar:\n{p}\n\n{exc}")
                return
        if not p.exists():
            messagebox.showinfo("Pasta não encontrada", f"A pasta ainda não existe:\n{p}")
            return
        os.startfile(str(p))

    def _on_open_folders(self) -> None:
        menu = tk.Menu(self.root, tearoff=0, bg=C_MODAL, fg=C_TEXT, activebackground="#1E304C", activeforeground="#FFFFFF")
        base_dir = str(LAB_DIR if LAB_DIR.exists() else APP_ROOT)
        menu.add_command(label="Pasta do Launcher (atalhos e binários)", command=lambda: self._open_folder_safe(base_dir))
        menu.add_command(label="Pasta do Jogo (GTA VI)", command=lambda: self._open_folder_safe(self.cfg.game_dir))
        menu.add_command(label=f"Pasta do Cache ({ENGINE_META[self.cfg.engine]['name']})", command=lambda: self._open_folder_safe(self.cfg.active_cache_dir(), create_if_missing=True))
        menu.add_command(label="Pasta de Saves (perfil)", command=lambda: self._open_folder_safe(self.cfg.data_dir, create_if_missing=True))
        citizen_p = str(resolve_citizen_dir(self.cfg) or DEFAULT_CITIZEN_DIR)
        menu.add_command(label="Pasta de Mods (mods/citizen)", command=lambda: self._open_folder_safe(citizen_p, create_if_missing=True))
        menu.tk_popup(self.root.winfo_rootx() + 240, self.root.winfo_rooty() + 545)

    # ---- 5-Tab Scrollable Modern Control Center (v2.6 · Pill Toggles + Card Rows) ----

    def open_settings(self, initial_tab: str = "image") -> None:
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return

        eng = self.cfg.engine
        meta = ENGINE_META[eng]
        hex_acc = str(meta["hex"])

        win = tk.Toplevel(self.root)
        self.settings_win = win
        win.title(f"Configurações Avançadas · {meta['name']}")
        win.configure(bg=C_MODAL)
        win.resizable(False, False)
        mw, mh = 780, 640
        px = self.root.winfo_x() + (WIN_W - mw) // 2
        py = max(12, self.root.winfo_y() + (WIN_H - mh) // 2)
        win.geometry(f"{mw}x{mh}+{max(0, px)}+{py}")
        win.transient(self.root)
        win.grab_set()
        _enable_dark_titlebar(win)

        style = ttk.Style(win)
        style.theme_use("clam")
        style.configure(
            "Deck.TCombobox",
            fieldbackground="#162135",
            background="#1E2D45",
            foreground=C_TEXT,
            darkcolor="#162135",
            lightcolor="#1E2D45",
            bordercolor="#314668",
            arrowcolor=hex_acc,
            padding=4,
        )
        style.map(
            "Deck.TCombobox",
            fieldbackground=[("readonly", "#162135"), ("active", "#1D2C45")],
            foreground=[("readonly", C_TEXT), ("active", "#FFFFFF")],
            selectbackground=[("readonly", "#162135")],
            selectforeground=[("readonly", C_TEXT)],
            background=[("active", "#293E5E")],
        )
        style.configure(
            "Deck.Vertical.TScrollbar",
            gripcount=0,
            background="#263650",
            darkcolor="#162033",
            lightcolor="#162033",
            troughcolor="#0C111C",
            bordercolor="#0C111C",
            arrowcolor="#7A90B0",
            width=10,
        )
        win.option_add("*TCombobox*Listbox.background", "#162135")
        win.option_add("*TCombobox*Listbox.foreground", C_TEXT)
        win.option_add("*TCombobox*Listbox.selectBackground", "#27476E")

        outer = tk.Frame(win, bg=C_MODAL, highlightbackground=hex_acc, highlightthickness=1, padx=20, pady=14)
        outer.pack(fill="both", expand=True, padx=10, pady=10)

        # Header
        hdr_row = tk.Frame(outer, bg=C_MODAL)
        hdr_row.pack(fill="x", pady=(0, 8))
        tk.Label(hdr_row, text=f"CENTRAL DE CONFIGURAÇÕES — {str(meta['name']).upper()}", bg=C_MODAL, fg=hex_acc, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(
            hdr_row,
            text=f"{meta['tech']}  ·  Cache: {Path(self.cfg.active_cache_dir()).name}",
            bg=C_MODAL,
            fg=C_MUTED,
            font=("Consolas", 8),
        ).pack(anchor="w", pady=(2, 0))

        # Friendly value maps (preserving ALL granular Potato + Hydra + Onda 21 values!)
        vram_lbl = {"auto": "Automático", "6gb": "6 GB Seguro (720p)", "8gb": "8 GB Seguro", "12gb": "12 GB+ Padrão"}
        res_lbl = {"1440": "2560x1440", "1080to1440": "1080p para 1440p", "4k": "3840x2160 (4K)"}
        fps_lbl = {"0": "Sem limite", "30": "30 FPS", "60": "60 FPS", "120": "120 FPS"}
        tex_room_lbl = {"auto": "Automático", "70": "70%", "80": "80%", "86": "86%", "90": "90%", "92": "92%"}
        leave_lbl = {"perf": "Máximo FPS (RT morto + Calor)", "basic": "Básico (Calor + Desfrag)", "off": "Rodar tudo (mais lento)"}
        port_lbl = {"auto": "Automático", "on": "Ligado (1)", "off": "Desligado (0)"}
        shadow_lbl = {"2": "1024px (Leve)", "1": "1280px (Médio)", "off": "Original"}
        lod_lbl = {
            "0.01": "0.01 · 60m (Ultra Potato)",
            "0.035": "0.035 · 83m (Potato Pro)",
            "0.06": "0.06 · 107m (Estrada)",
            "0.09": "0.09 · 135m (Bonito 20+)",
            "0.15": "0.15 · 193m (Médio-Curto)",
            "0.25": "0.25 · 288m (Turbo)",
            "0.35": "0.35 · 383m (Equilibrado)",
            "0.5": "0.50 · 525m (Leve)",
            "off": "Original (Stock)",
        }
        cull_lbl = {
            "96.0": "96.0 (Ultra Driving)",
            "48.0": "48.0 (Potato Pro)",
            "24.0": "24.0 (Bonito 20+)",
            "16.0": "16.0 (Alto)",
            "4.5": "4.5 (Agressivo)",
            "2.0": "2.0 (Moderado)",
            "1.0": "1.0 (Mínimo)",
            "off": "Original",
        }
        veh_lbl = {
            "8.0": "8.0 (Low-Poly Máx FPS)",
            "5.0": "5.0 (Bonito 20+)",
            "4.0": "4.0 (Alto)",
            "2.0": "2.0 (Turbo)",
            "1.0": "1.0 (Leve)",
            "off": "Original",
        }
        flat_lbl = {"auto": "Automático (On no Potato)", "on": "Ligado (1x1 Chão Liso)", "off": "Desligado (Normal)"}
        subr_lbl = {"auto": "Automático", "2": "2 Threads (6-Core Ideal)", "4": "4 Threads (8+ Cores)"}
        cpu_cull_lbl = {
            "off": "Desligado (Original)",
            "1": "Viewports OFF (1)",
            "2": "Low Pop 1/1/2 (2 · +FPS)",
            "3": "Zero Spawn 0/0/0 (3 · Máx FPS)",
        }
        lift_lbl = {
            "0": "0% (Desligado)",
            "0.03": "10% (Sutil)",
            "0.06": "20% (Leve)",
            "0.09": "30% (Médio)",
            "0.15": "50% (Alto)",
            "0.21": "70% (Forte)",
            "0.3": "100% (Máximo)",
        }
        f4_lbl = {"off": "Manual (Tecla F4)", "3d": "Abrir auto ao entrar no 3D", "1": "Abrir auto no boot"}
        prio_lbl = {"0": "Normal (Onda 21 · +FPS)", "1": "Above Normal (1)", "off": "Desligado (Stock)"}
        tri_lbl = {"auto": "Automático (Padrão)", "on": "Forçado Ligado (1)", "off": "Forçado Desligado (0)"}
        hdd_lbl = {"auto": "Automático (HD/SSD)", "on": "Forçado ON (Slabs 512K)", "off": "Desligado (SSD)"}

        def _fg_to_label(fg: str, mult: int) -> str:
            if fg == "fsr":
                return "FSR 3 (2x)"
            if fg == "dlss":
                return f"DLSS {max(2, min(6, mult))}x"
            return "Desligada"

        def _active_exe_attr() -> str:
            if eng == "amd_rx580":
                return "rx580_exe"
            if eng == "amd_rdna":
                return "amd_rdna_exe"
            return "victory_exe"

        sv: Dict[str, tk.StringVar] = {
            "dlss_mode": tk.StringVar(value=self.cfg.dlss_mode),
            "dlss_preset": tk.StringVar(value=self.cfg.dlss_preset),
            "fg_choice": tk.StringVar(value=_fg_to_label(self.cfg.framegen, self.cfg.framegen_mult)),
            "vram_mode": tk.StringVar(value=vram_lbl.get(self.cfg.vram_mode, "Automático")),
            "console": tk.StringVar(value=self.cfg.console),
            "series_x_res": tk.StringVar(value=res_lbl.get(self.cfg.series_x_res, "2560x1440")),
            "fps_max": tk.StringVar(value=fps_lbl.get(self.cfg.fps_max, "60 FPS")),
            "texture_room_pct": tk.StringVar(value=tex_room_lbl.get(self.cfg.texture_room_pct, "Automático")),
            "mem_interval": tk.StringVar(value=f"{self.cfg.mem_clean_interval_s}s" if self.cfg.mem_clean_enabled else "Desligada"),
            "warm_jobs": tk.StringVar(value=str(self.cfg.warm_jobs)),
            "f4_modmenu_open": tk.StringVar(value=f4_lbl.get(self.cfg.f4_modmenu_open, "Manual (Tecla F4)")),
            # RAGE 9 & Potato
            "rage_low_shadows": tk.StringVar(value=shadow_lbl.get(self.cfg.rage_low_shadows, "1024px (Leve)")),
            "rage_lod_scale": tk.StringVar(value=lod_lbl.get(self.cfg.rage_lod_scale, "0.25 · 288m (Turbo)")),
            "rage_small_cull": tk.StringVar(value=cull_lbl.get(self.cfg.rage_small_cull, "2.0 (Moderado)")),
            "rage_vehicle_lod": tk.StringVar(value=veh_lbl.get(self.cfg.rage_vehicle_lod, "2.0 (Turbo)")),
            "rage_flat_textures": tk.StringVar(value=flat_lbl.get(self.cfg.rage_flat_textures, "Automático (On no Potato)")),
            "rage_subrender_threads": tk.StringVar(value=subr_lbl.get(self.cfg.rage_subrender_threads, "Automático")),
            "rage_cpu_cull": tk.StringVar(value=cpu_cull_lbl.get(self.cfg.rage_cpu_cull, "Desligado (Original)")),
            # Light & effects
            "ambient": tk.StringVar(value="Desligada" if self.cfg.ambient == "off" else self.cfg.ambient),
            "ambient_air": tk.StringVar(value="Sem limite" if self.cfg.ambient_air == "off" else self.cfg.ambient_air),
            "shadow_lift": tk.StringVar(value=lift_lbl.get(self.cfg.shadow_lift, "0% (Desligado)")),
            "leave_out_mode": tk.StringVar(value=leave_lbl.get(self.cfg.leave_out_mode, "Máximo FPS (RT morto + Calor)")),
            # Engine & CPU
            "hdd_mode": tk.StringVar(value=hdd_lbl.get(self.cfg.hdd_mode, "Automático (HD/SSD)")),
            "title_priority_max": tk.StringVar(value=prio_lbl.get(self.cfg.title_priority_max, "Normal (Onda 21 · +FPS)")),
            "heap_hooks": tk.StringVar(value=tri_lbl.get(self.cfg.heap_hooks, "Automático (Padrão)")),
            "submit_split": tk.StringVar(value=tri_lbl.get(self.cfg.submit_split, "Automático (Padrão)")),
            "relay_stage": tk.StringVar(value=self.cfg.relay_stage),
            "card_steps_stage": tk.StringVar(value=self.cfg.card_steps_stage),
            "indirect_batch_stage": tk.StringVar(value=self.cfg.indirect_batch_stage),
            "port_constants_mode": tk.StringVar(value=port_lbl.get(self.cfg.port_constants_mode, "Automático")),
            # RX 580
            "rx580_fsr": tk.StringVar(value=self.cfg.rx580_fsr),
            "rx580_output": tk.StringVar(value=self.cfg.rx580_output),
            "rx580_mip_drop": tk.StringVar(value=str(self.cfg.rx580_mip_drop)),
            "custom_exe": tk.StringVar(value=getattr(self.cfg, _active_exe_attr())),
        }
        bv: Dict[str, tk.BooleanVar] = {
            "fullscreen": tk.BooleanVar(value=self.cfg.fullscreen),
            "fps_line": tk.BooleanVar(value=self.cfg.fps_line),
            "hud_panel": tk.BooleanVar(value=self.cfg.hud_panel),
            "shader_banner": tk.BooleanVar(value=self.cfg.shader_banner),
            "mouse_capture": tk.BooleanVar(value=self.cfg.mouse_capture),
            "ime_english": tk.BooleanVar(value=self.cfg.ime_english),
            "rage_no_shadows": tk.BooleanVar(value=self.cfg.rage_no_shadows),
            "rage_low_volumetric": tk.BooleanVar(value=self.cfg.rage_low_volumetric),
            "rage_foliage_turbo": tk.BooleanVar(value=self.cfg.rage_foliage_turbo),
            "citizen_fps_pack": tk.BooleanVar(value=self.cfg.citizen_fps_pack),
            "ambient_specular": tk.BooleanVar(value=self.cfg.ambient_specular),
            "early_depth": tk.BooleanVar(value=self.cfg.early_depth),
            "water_light": tk.BooleanVar(value=self.cfg.water_light),
            "bvh_builder": tk.BooleanVar(value=self.cfg.bvh_builder),
            "fast_cores": tk.BooleanVar(value=self.cfg.fast_cores),
            "placed_order": tk.BooleanVar(value=self.cfg.placed_order),
            "send_turbo_pack": tk.BooleanVar(value=self.cfg.send_turbo_pack),
            "wc_no_back": tk.BooleanVar(value=self.cfg.wc_no_back),
            "soft_views": tk.BooleanVar(value=self.cfg.soft_views),
            "d3d12_background": tk.BooleanVar(value=self.cfg.d3d12_background),
            "amd_vram_safe": tk.BooleanVar(value=self.cfg.amd_vram_safe),
            "rx580_audio_off": tk.BooleanVar(value=self.cfg.rx580_audio_off),
            "rx580_force_fallback": tk.BooleanVar(value=self.cfg.rx580_force_fallback),
            "rx580_quality_cut": tk.BooleanVar(value=self.cfg.rx580_quality_cut),
            "rx580_sun_shadow": tk.BooleanVar(value=self.cfg.rx580_sun_shadow),
        }

        # Row tuple formats:
        #   ("section", "TITLE")
        #   ("choice", title, hint, sv_key, options)
        #   ("toggle", title, hint, bv_key, on_text, off_text)
        if eng == "nvidia":
            tab_image = [
                ("section", "UPSCALING & QUADROS (NVIDIA RTX)"),
                ("choice", "DLSS (Upscaling)", "UltraPerformance ou Performance + Preset K garantem melhor fluidez.", "dlss_mode", ["performance", "ultraperformance", "balanced", "quality", "dlaa", "off"]),
                ("choice", "Modelo DLSS", "K = Transformer v1 (nítido e leve em RTX 20/30/40/50).", "dlss_preset", ["k", "j", "m", "l", "e", "auto"]),
                ("choice", "Geração de Quadros", "FSR 3 (2x) usa ~0.3-0.6 núcleo em CPU 6-core (Desligada = maior FPS nativo). DLSS FG em RTX 40/50.", "fg_choice", ["Desligada", "FSR 3 (2x)", "DLSS 2x", "DLSS 3x", "DLSS 4x", "DLSS 5x", "DLSS 6x"]),
                ("choice", "Limite de FPS", "Sem limite libera FPS máximo; 30/60 reduz calor e uso de CPU.", "fps_max", ["Sem limite", "120 FPS", "60 FPS", "30 FPS"]),
                ("section", "ORÇAMENTO DE VRAM & CONSOLE"),
                ("choice", "Orçamento de VRAM", "Auto aplica 6 GB Seguro na RTX 2060 e 12 GB+ na RTX 3060/5070.", "vram_mode", list(vram_lbl.values())),
                ("choice", "VRAM para Texturas", "Automático usa ~93% sem FG ou 80% com Frame Gen ligado.", "texture_room_pct", list(tex_room_lbl.values())),
                ("choice", "Perfil do Console", "Series S é muito mais leve na CPU em 6–8 núcleos.", "console", ["series-s", "series-x"]),
                ("choice", "Resolução Series X", "Válido apenas quando o Perfil do Console está em Series X.", "series_x_res", list(res_lbl.values())),
            ]
        elif eng == "amd_rdna":
            tab_image = [
                ("section", "IMAGEM & VRAM (AMD RDNA2+)"),
                ("toggle", "Modo VRAM Segura (8 GB)", "Reduz buffers/resolução p/ 720p em RX 6600 / RX 7600 8 GB.", "amd_vram_safe", "8GB SEGURO", "12GB+ PADRÃO"),
                ("choice", "Geração de Quadros (FSR 3)", "FSR 3 dobra o FPS exibido em placas AMD RDNA2/3/4.", "fg_choice", ["Desligada", "FSR 3 (2x)"]),
                ("choice", "VRAM para Texturas", "Automático usa 86% (ou 80% com Frame Gen ligado).", "texture_room_pct", list(tex_room_lbl.values())),
                ("choice", "Perfil do Console", "Series S recomendado para maior FPS em 6–8 núcleos.", "console", ["series-s", "series-x"]),
                ("choice", "Resolução Series X", "Válido apenas no perfil Series X.", "series_x_res", list(res_lbl.values())),
                ("choice", "Limite de FPS", "Sem limite libera FPS máximo; 30/60 estabiliza frametime.", "fps_max", ["Sem limite", "120 FPS", "60 FPS", "30 FPS"]),
            ]
        else:
            tab_image = [
                ("section", "AMD RX 580 / POLARIS / GTX 10 (SEM MESH SHADERS)"),
                ("choice", "Resolução RX 580", "1280x720 é o mais estável em 8 GB VRAM.", "rx580_output", ["1280x720", "1600x900", "1920x1080"]),
                ("toggle", "Otimizações RX 580 (Anti-Trava)", "Patches de LOD/água/árvores do run_rx580.ps1 (+FPS, evita travar).", "rx580_quality_cut", "ATIVADO", "ORIGINAL"),
                ("toggle", "Sombras do Sol (RX 580)", "Desligadas economizam muita GPU e VRAM na RX 580 8 GB.", "rx580_sun_shadow", "LIGADAS", "DESLIGADAS"),
                ("choice", "AMD FidelityFX FSR", "Recomendado ultra-performance ou performance na RX 580.", "rx580_fsr", ["ultra-performance", "performance", "off"]),
                ("choice", "Texture Mip Drop", "2 ou 3 economiza bastante VRAM em 4–8 GB (0 = full).", "rx580_mip_drop", ["3", "2", "1", "0"]),
                ("toggle", "Desligar Áudio (+FPS)", "Desligar áudio alivia CPU durante carregamento e gameplay.", "rx580_audio_off", "SEM ÁUDIO", "COM ÁUDIO"),
                ("toggle", "Emulação Mesh (Compute+VS)", "Força emulação de Mesh Shaders para Polaris/Vega/RDNA1/GTX 10.", "rx580_force_fallback", "FORÇADO", "AUTOMÁTICO"),
                ("choice", "Perfil do Console", "Series S obrigatório para caber em 8 GB VRAM.", "console", ["series-s", "series-x"]),
            ]

        tab_rage = [
            ("section", "SOMBRAS, GEOMETRIA & RENDER DISTANCE (RAGE 9)"),
            ("toggle", "Desligar Todas as Sombras (NO_SHADOWS)", "Corta passes de sombra do sol/mundo p/ ganho imediato de CPU e GPU.", "rage_no_shadows", "SEM SOMBRAS", "COM SOMBRAS"),
            ("choice", "Atlas de Sombras (se ligadas)", "Reduz resolução do atlas de sombras quando NO_SHADOWS está desligado.", "rage_low_shadows", list(shadow_lbl.values())),
            ("choice", "Distância de Render (LOD Scale)", "Controla quão longe ruas/prédios aparecem. 0.035=83m, 0.06=107m, 0.25=288m.", "rage_lod_scale", list(lod_lbl.values())),
            ("choice", "Descarte de Objetos (Small Cull)", "Esconde arbustos e props pequenos. 48.0=Potato, 96.0=Ultra Driving.", "rage_small_cull", list(cull_lbl.values())),
            ("choice", "LOD de Veículos (Traffic Bias)", "8.0 = carros low-poly p/ máximo FPS dirigindo; 0 = original.", "rage_vehicle_lod", list(veh_lbl.values())),
            ("section", "POTATO, TEXTURAS LISAS & CPU DO JOGO"),
            ("choice", "Texturas Lisas 1x1 (Chão/Paredes)", "Força mip 1x1 cor lisa no mundo/terreno mantendo HUD/minimapa nítidos.", "rage_flat_textures", list(flat_lbl.values())),
            ("toggle", "Citizen FPS Pack (mods/citizen)", "VFS estilo FiveM: 60+ chaves visualsettings leves sem alterar os .rpf.", "citizen_fps_pack", "LIGADO", "DESLIGADO"),
            ("choice", "RAGE 9 CPU Cull & População", "Desliga viewports f1..f7 e limita ou zera spawns (0/0/0) p/ aliviar CPU.", "rage_cpu_cull", list(cpu_cull_lbl.values())),
            ("choice", "RAGE 9 SubRender Threads", "2 threads é o ponto ótimo em CPUs 6-core (Ryzen 5 5600GT / i5).", "rage_subrender_threads", list(subr_lbl.values())),
            ("toggle", "Vegetação & Tesselação Turbo", "6 patches Hydra: árvores, grama, volumetria, tesselação e sombras extras.", "rage_foliage_turbo", "TURBO", "ORIGINAL"),
            ("toggle", "Nuvens / Névoa Volumétrica Leve", "Reduz malha volumétrica para 128px na engine (+FPS e -VRAM).", "rage_low_volumetric", "128PX LEVE", "ORIGINAL"),
        ]

        tab_light = [
            ("section", "ILUMINAÇÃO & PÓS-PROCESSAMENTO"),
            ("choice", "Estimativa de Luz (Ambient)", "Iluminação indireta sem o ray tracing pesado do jogo (0.75 = Bonito, 0.6 = Potato).", "ambient", ["0.8", "0.75", "1.0", "0.6", "0.5", "Desligada"]),
            ("choice", "Clarear Sombras (Shadow Lift)", "Levanta áreas escuras antes do composite (útil sem sombras/RT).", "shadow_lift", list(lift_lbl.values())),
            ("toggle", "Estimativa de Reflexos (Specular)", "Reflexos aproximados (desligado evita distorção em carros).", "ambient_specular", "LIGADO", "DESLIGADO"),
            ("choice", "Limite da Névoa (Ambient Air)", "Controla a intensidade máxima da névoa atmosférica.", "ambient_air", ["1.5", "1.0", "2.0", "Sem limite"]),
            ("section", "PASSES DE SHADERS & DEPTH"),
            ("choice", "Pular Passes Pesados (Leave Out)", "Pula RT morto, calor e pós-processamento pesado (Skip v3 no Potato).", "leave_out_mode", list(leave_lbl.values())),
            ("toggle", "Profundidade Antecipada (Early Depth)", "Descarta pixels ocultos antes do pixel shader (+FPS).", "early_depth", "LIGADO", "DESLIGADO"),
            ("toggle", "Luz na Água (Water Light)", "Ligada pode deixar a água verde com blocos escuros.", "water_light", "LIGADA", "DESLIGADA"),
            ("toggle", "Ray Tracing (BVH Builder)", "Experimental: muito pesado na CPU/GPU.", "bvh_builder", "LIGADO", "DESLIGADO"),
        ]

        tab_screen = [
            ("section", "JANELA, OVERLAYS & MOD MENU F4 PRO"),
            ("toggle", "Tela Cheia Sem Borda", "Inicia o jogo direto em tela cheia sem bordas.", "fullscreen", "TELA CHEIA", "JANELA"),
            ("toggle", "FPS no Topo da Tela", "Barra compacta de FPS nativo no topo.", "fps_line", "LIGADO", "DESLIGADO"),
            ("toggle", "Painel Completo (F3)", "Telemetria de frametime, GPU, VRAM, CPU e RAM (F2 = Advisor).", "hud_panel", "LIGADO", "DESLIGADO"),
            ("toggle", "Banner de Shaders (Smart)", "Aviso no topo apenas em rajadas >=8 shaders ou espera >=2s.", "shader_banner", "LIGADO", "DESLIGADO"),
            ("choice", "Mod Menu F4 Pro (Abertura)", "Manual (pressione F4 no jogo) ou abrir automaticamente ao entrar no 3D.", "f4_modmenu_open", list(f4_lbl.values())),
            ("section", "CONTROLES, MEMÓRIA & COMPILAÇÃO"),
            ("toggle", "Capturar o Mouse na Janela", "Trava o cursor na janela ao jogar de mouse e teclado.", "mouse_capture", "LIGADO", "DESLIGADO"),
            ("toggle", "Forçar Teclado Inglês (IME)", "Evita conflitos de acentuação ABNT2 no input do jogo.", "ime_english", "LIGADO", "DESLIGADO"),
            ("choice", "Limpeza Automática de RAM", "EmptyWorkingSet sob pressão de RAM (seguro em 8 GB Potato).", "mem_interval", ["40s", "20s", "30s", "60s", "Desligada"]),
            ("choice", "Processos no Aquecimento (Warm)", "4 para 8–24 GB RAM; 6–8 para 32 GB+ RAM.", "warm_jobs", ["2", "4", "6", "8"]),
        ]

        tab_engine = [
            ("section", "OTIMIZAÇÕES DE CPU (ONDA 22 · PORT1 · DARNER / RX580)"),
            ("choice", "Constantes no Lugar (PORT1)", "Automático: 1 em NVIDIA RTX e AMD RDNA (185 MiB in-place, -65% PCIe, SUB -6 ms).", "port_constants_mode", list(port_lbl.values())),
            ("choice", "Limite de Prioridade RAGE 9", "Evita que 10 threads do jogo sufoquem a thread de submissão (Onda 21).", "title_priority_max", list(prio_lbl.values())),
            ("choice", "Heap Hooks (Zero-Scan Descritores)", "Intercepta escritas de heap no jogo (reduz CPU de espelhamento).", "heap_hooks", list(tri_lbl.values())),
            ("choice", "Submit Split (Submissão Paralela)", "Divide preparação/submissão D3D12 (prep -28%, +FPS; isola núcleo só em 8+ cores).", "submit_split", list(tri_lbl.values())),
            ("toggle", "Núcleos Rápidos (P-Cores)", "FAST_CORES=1 evita agendar o emulador em E-cores lentos.", "fast_cores", "LIGADO", "DESLIGADO"),
            ("toggle", "Pacote Turbo v22 (CPU + Stack9)", "SWEEP/BURY/QUEUE + CARD_ALL + UAV_FOLD + MAP_ONCE + AVX2 SIMD.", "send_turbo_pack", "LIGADO", "DESLIGADO"),
            ("section", "ARMAZENAMENTO, SUBMISSÃO & GPU"),
            ("choice", "Modo HD Mecânico (150 MB/s)", "Slabs 512 KB + C-SCAN 128 + Cache SSD Híbrido para HDs.", "hdd_mode", list(hdd_lbl.values())),
            ("toggle", "Ordem Otimizada (Placed Order)", "Melhora o ordenamento de recursos na GPU.", "placed_order", "LIGADO", "DESLIGADO"),
            ("choice", "Relay (Velocidade de Envio)", "2 = máximo paralelismo; 1 = mais conservador em TDR.", "relay_stage", ["2", "1", "0"]),
            ("choice", "Passos na Placa (Card Steps)", "2 = modo rápido na GPU; 0 = fallback.", "card_steps_stage", ["2", "1", "0"]),
            ("choice", "Lote de Indiretos (Indirect Batch)", "Agrupa clamps indiretos reduzindo chamadas de CPU.", "indirect_batch_stage", ["2", "1", "0"]),
            ("toggle", "Pular Cópias Grandes (WC No-Back)", "Mantém escritas grandes write-combined direto na GPU.", "wc_no_back", "LIGADO", "DESLIGADO"),
            ("toggle", "Views Leves (Soft Views)", "Reduz engasgos em cortes rápidos de câmera.", "soft_views", "LIGADO", "DESLIGADO"),
            ("toggle", "Compilação D3D12 em 2º Plano", "Desligada (0) evita picos de 12 threads do driver NVIDIA.", "d3d12_background", "LIGADA", "DESLIGADA"),
        ]

        # Tab bar + pinned footer + scrollable content host
        tab_bar = tk.Frame(outer, bg=C_MODAL)
        tab_bar.pack(fill="x", pady=(0, 8))
        footer = tk.Frame(outer, bg=C_MODAL)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        content_host = tk.Frame(outer, bg="#0B101A", highlightbackground="#23334E", highlightthickness=1)
        content_host.pack(fill="both", expand=True)

        tabs_meta = [
            ("image", "1. IMAGEM", tab_image),
            ("rage", "2. RAGE 9 & POTATO", tab_rage),
            ("light", "3. LUZ & EFEITOS", tab_light),
            ("screen", "4. TELA, HUD & F4", tab_screen),
            ("engine", "5. MOTOR & CPU", tab_engine),
        ]
        tab_buttons: Dict[str, tk.Button] = {}
        tab_frames: Dict[str, tk.Frame] = {}
        tab_canvases: Dict[str, tk.Canvas] = {}
        toggle_updaters: List[Callable[[], None]] = []
        lbl_custom_exe: Optional[tk.Label] = None
        active_tab_ref = {"key": "image"}

        def _make_pill_toggle(parent: tk.Frame, var: tk.BooleanVar, on_txt: str, off_txt: str) -> tk.Button:
            btn = tk.Button(
                parent,
                relief="flat",
                padx=12,
                pady=4,
                width=14,
                font=("Segoe UI", 8, "bold"),
                cursor="hand2",
                bd=0,
            )

            def sync() -> None:
                if var.get():
                    btn.configure(
                        text=f"●  {on_txt}",
                        bg="#135A46",
                        fg="#E6FFF6",
                        activebackground="#19735A",
                        activeforeground="#FFFFFF",
                    )
                else:
                    btn.configure(
                        text=f"○  {off_txt}",
                        bg="#1A2436",
                        fg="#8FA1BC",
                        activebackground="#24334C",
                        activeforeground="#FFFFFF",
                    )

            def flip() -> None:
                var.set(not var.get())
                sync()

            btn.configure(command=flip)
            sync()
            toggle_updaters.append(sync)
            return btn

        for tkey, _tlabel, trows in tabs_meta:
            holder = tk.Frame(content_host, bg="#0B101A")
            cv = tk.Canvas(holder, bg="#0B101A", highlightthickness=0, bd=0)
            sb = ttk.Scrollbar(holder, orient="vertical", command=cv.yview, style="Deck.Vertical.TScrollbar")
            inner = tk.Frame(cv, bg="#0B101A", padx=12, pady=10)
            win_id = cv.create_window((0, 0), window=inner, anchor="nw")
            cv.configure(yscrollcommand=sb.set)
            cv.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")

            inner.bind("<Configure>", lambda _e, c=cv: c.configure(scrollregion=c.bbox("all")))
            cv.bind("<Configure>", lambda e, c=cv, wid=win_id: c.itemconfigure(wid, width=e.width))

            for spec in trows:
                kind = spec[0]
                if kind == "section":
                    sec_f = tk.Frame(inner, bg="#0B101A")
                    sec_f.pack(fill="x", pady=(8, 4))
                    tk.Label(sec_f, text=str(spec[1]), bg="#0B101A", fg=hex_acc, font=("Segoe UI", 8, "bold")).pack(side="left")
                    tk.Frame(sec_f, bg="#22324C", height=1).pack(side="left", fill="x", expand=True, padx=(10, 0), pady=6)
                    continue

                card = tk.Frame(inner, bg="#131B2A", highlightbackground="#22324C", highlightthickness=1, padx=12, pady=7)
                card.pack(fill="x", pady=3)
                left = tk.Frame(card, bg="#131B2A")
                left.pack(side="left", fill="x", expand=True, padx=(0, 10))
                tk.Label(left, text=str(spec[1]), bg="#131B2A", fg=C_TEXT, font=("Segoe UI", 9, "bold")).pack(anchor="w")
                tk.Label(left, text=str(spec[2]), bg="#131B2A", fg=C_MUTED, font=("Segoe UI", 7), wraplength=440, justify="left").pack(anchor="w", pady=(1, 0))

                if kind == "choice":
                    vkey = str(spec[3])
                    options = list(spec[4])
                    ttk.Combobox(card, textvariable=sv[vkey], values=options, state="readonly", width=27, style="Deck.TCombobox").pack(side="right")
                else:
                    vkey = str(spec[3])
                    on_txt, off_txt = str(spec[4]), str(spec[5])
                    _make_pill_toggle(card, bv[vkey], on_txt, off_txt).pack(side="right")

            if tkey == "engine":
                bf = tk.Frame(inner, bg="#131B2A", highlightbackground="#293A56", highlightthickness=1, padx=12, pady=8)
                bf.pack(fill="x", pady=(8, 4))
                tk.Label(
                    bf,
                    text="EXECUTÁVEL DO MOTOR CUSTOMIZADO (victory.exe / victory-rx580.exe — NÃO escolha game_scarlett_master.exe)",
                    bg="#131B2A",
                    fg=C_CYAN,
                    font=("Segoe UI", 7, "bold"),
                ).pack(anchor="w")
                lbl_custom_exe = tk.Label(bf, text=_short_path(sv["custom_exe"].get(), 64), bg="#131B2A", fg=C_TEXT, font=("Consolas", 8))
                lbl_custom_exe.pack(side="left", pady=(4, 0))

                def pick_custom_exe() -> None:
                    p = filedialog.askopenfilename(title="Escolher motor (victory.exe / victory-rx580.exe)", filetypes=[("Executável", "*.exe")], parent=win)
                    if not p:
                        return
                    if Path(p).name.lower() == "game_scarlett_master.exe":
                        self.cfg.game_dir = str(Path(p).parent)
                        self.cfg.save()
                        self._log(f"Pasta do jogo configurada automaticamente: {_short_path(self.cfg.game_dir, 36)}")
                        self._refresh_ui()
                        messagebox.showinfo(
                            "Pasta do jogo configurada!",
                            f"Você escolheu game_scarlett_master.exe (executável do jogo).\n\n"
                            f"A pasta do GTA VI foi configurada para:\n{self.cfg.game_dir}\n\n"
                            "O motor continuou apontando para o emulador.",
                            parent=win,
                        )
                        return
                    sv["custom_exe"].set(p)
                    if lbl_custom_exe is not None:
                        lbl_custom_exe.configure(text=_short_path(p, 64))

                tk.Button(
                    bf, text="TROCAR MOTOR", bg="#24334C", fg=C_TEXT, relief="flat", padx=10, pady=4, font=("Segoe UI", 8, "bold"), cursor="hand2", command=pick_custom_exe
                ).pack(side="right", pady=(4, 0))

            tab_frames[tkey] = holder
            tab_canvases[tkey] = cv

        def _on_mousewheel(evt: tk.Event) -> None:
            cv = tab_canvases.get(active_tab_ref["key"])
            if cv is not None and cv.winfo_exists():
                cv.yview_scroll(int(-1 * (evt.delta / 120)), "units")

        win.bind("<MouseWheel>", _on_mousewheel)

        def select_tab(active_key: str) -> None:
            active_tab_ref["key"] = active_key
            for k, f in tab_frames.items():
                f.pack_forget()
            tab_frames[active_key].pack(fill="both", expand=True)
            tab_canvases[active_key].yview_moveto(0.0)
            for k, b in tab_buttons.items():
                if k == active_key:
                    b.configure(bg=hex_acc, fg="#081018")
                else:
                    b.configure(bg="#162033", fg=C_TEXT)

        for tkey, tlabel, _ in tabs_meta:
            b = tk.Button(
                tab_bar,
                text=tlabel,
                bg="#162033",
                fg=C_TEXT,
                activebackground="#243552",
                activeforeground="#FFFFFF",
                relief="flat",
                padx=11,
                pady=6,
                font=("Segoe UI", 8, "bold"),
                cursor="hand2",
                command=lambda k=tkey: select_tab(k),
            )
            b.pack(side="left", padx=(0, 6))
            tab_buttons[tkey] = b

        select_tab(initial_tab if initial_tab in tab_frames else "image")

        def restore_defaults() -> None:
            fresh = LauncherConfig(engine=eng)
            fresh.set_engine(eng)
            sv["dlss_mode"].set(fresh.dlss_mode)
            sv["dlss_preset"].set(fresh.dlss_preset)
            sv["fg_choice"].set(_fg_to_label(fresh.framegen, fresh.framegen_mult))
            sv["vram_mode"].set("Automático")
            sv["console"].set(fresh.console)
            sv["series_x_res"].set(res_lbl[fresh.series_x_res])
            sv["fps_max"].set(fps_lbl[fresh.fps_max])
            sv["texture_room_pct"].set("Automático")
            sv["mem_interval"].set("40s")
            sv["warm_jobs"].set("4")
            sv["f4_modmenu_open"].set(f4_lbl[fresh.f4_modmenu_open])
            sv["rage_low_shadows"].set(shadow_lbl[fresh.rage_low_shadows])
            sv["rage_lod_scale"].set(lod_lbl[fresh.rage_lod_scale])
            sv["rage_small_cull"].set(cull_lbl[fresh.rage_small_cull])
            sv["rage_vehicle_lod"].set(veh_lbl[fresh.rage_vehicle_lod])
            sv["rage_flat_textures"].set(flat_lbl[fresh.rage_flat_textures])
            sv["rage_subrender_threads"].set(subr_lbl[fresh.rage_subrender_threads])
            sv["rage_cpu_cull"].set(cpu_cull_lbl[fresh.rage_cpu_cull])
            sv["ambient"].set(fresh.ambient)
            sv["ambient_air"].set(fresh.ambient_air)
            sv["shadow_lift"].set(lift_lbl[fresh.shadow_lift])
            sv["leave_out_mode"].set(leave_lbl[fresh.leave_out_mode])
            sv["hdd_mode"].set(hdd_lbl[fresh.hdd_mode])
            sv["title_priority_max"].set(prio_lbl[fresh.title_priority_max])
            sv["heap_hooks"].set(tri_lbl[fresh.heap_hooks])
            sv["submit_split"].set(tri_lbl[fresh.submit_split])
            sv["relay_stage"].set(fresh.relay_stage)
            sv["card_steps_stage"].set(fresh.card_steps_stage)
            sv["indirect_batch_stage"].set(fresh.indirect_batch_stage)
            sv["port_constants_mode"].set("Automático")
            sv["rx580_fsr"].set(fresh.rx580_fsr)
            sv["rx580_output"].set(fresh.rx580_output)
            sv["rx580_mip_drop"].set(str(fresh.rx580_mip_drop))
            sv["custom_exe"].set(getattr(fresh, _active_exe_attr()))
            for k in bv:
                bv[k].set(bool(getattr(fresh, k)))
            for fn in toggle_updaters:
                fn()
            if lbl_custom_exe is not None:
                lbl_custom_exe.configure(text=_short_path(sv["custom_exe"].get(), 64))

        def do_clear_cache() -> None:
            if not messagebox.askyesno("Limpar Cache", f"Limpar shaders/pipelines de [{meta['name']}]? Seus saves ficam intactos.", parent=win):
                return
            try:
                clear_engine_cache(self.cfg)
                self._log(f"Cache de [{meta['name']}] limpo.")
                self._refresh_ui()
                messagebox.showinfo("Cache Limpo", "Cache limpo com sucesso.", parent=win)
            except Exception as exc:
                messagebox.showerror("Erro", str(exc), parent=win)

        def save_and_close() -> None:
            def _rev(d: Dict[str, str], val: str, default: str) -> str:
                return {label: key for key, label in d.items()}.get(val, default)

            self.cfg.dlss_mode = sv["dlss_mode"].get()
            self.cfg.dlss_preset = sv["dlss_preset"].get()
            fg_str = sv["fg_choice"].get()
            if fg_str.startswith("FSR"):
                self.cfg.framegen = "fsr"
                self.cfg.framegen_mult = 2
            elif fg_str.startswith("DLSS "):
                self.cfg.framegen = "dlss"
                try:
                    self.cfg.framegen_mult = max(2, min(6, int(fg_str.split()[1].rstrip("x"))))
                except Exception:
                    self.cfg.framegen_mult = 2
            else:
                self.cfg.framegen = "off"

            self.cfg.vram_mode = _rev(vram_lbl, sv["vram_mode"].get(), "auto")
            self.cfg.console = sv["console"].get()
            self.cfg.series_x_res = _rev(res_lbl, sv["series_x_res"].get(), "1440")
            self.cfg.fps_max = _rev(fps_lbl, sv["fps_max"].get(), "60")
            self.cfg.texture_room_pct = _rev(tex_room_lbl, sv["texture_room_pct"].get(), "auto")
            self.cfg.f4_modmenu_open = _rev(f4_lbl, sv["f4_modmenu_open"].get(), "off")

            self.cfg.rage_low_shadows = _rev(shadow_lbl, sv["rage_low_shadows"].get(), "2")
            self.cfg.rage_lod_scale = _rev(lod_lbl, sv["rage_lod_scale"].get(), "0.25")
            self.cfg.rage_small_cull = _rev(cull_lbl, sv["rage_small_cull"].get(), "2.0")
            self.cfg.rage_vehicle_lod = _rev(veh_lbl, sv["rage_vehicle_lod"].get(), "2.0")
            self.cfg.rage_flat_textures = _rev(flat_lbl, sv["rage_flat_textures"].get(), "auto")
            self.cfg.rage_subrender_threads = _rev(subr_lbl, sv["rage_subrender_threads"].get(), "auto")
            self.cfg.rage_cpu_cull = _rev(cpu_cull_lbl, sv["rage_cpu_cull"].get(), "off")

            amb_val = sv["ambient"].get()
            self.cfg.ambient = "off" if amb_val == "Desligada" else amb_val
            air_val = sv["ambient_air"].get()
            self.cfg.ambient_air = "off" if air_val == "Sem limite" else air_val
            self.cfg.shadow_lift = _rev(lift_lbl, sv["shadow_lift"].get(), "0")
            self.cfg.leave_out_mode = _rev(leave_lbl, sv["leave_out_mode"].get(), "perf")

            self.cfg.hdd_mode = _rev(hdd_lbl, sv["hdd_mode"].get(), "auto")
            self.cfg.title_priority_max = _rev(prio_lbl, sv["title_priority_max"].get(), "0")
            self.cfg.heap_hooks = _rev(tri_lbl, sv["heap_hooks"].get(), "auto")
            self.cfg.submit_split = _rev(tri_lbl, sv["submit_split"].get(), "auto")
            self.cfg.relay_stage = sv["relay_stage"].get()
            self.cfg.card_steps_stage = sv["card_steps_stage"].get()
            self.cfg.indirect_batch_stage = sv["indirect_batch_stage"].get()
            self.cfg.port_constants_mode = _rev(port_lbl, sv["port_constants_mode"].get(), "auto")

            self.cfg.rx580_fsr = sv["rx580_fsr"].get()
            self.cfg.rx580_output = sv["rx580_output"].get()
            self.cfg.rx580_mip_drop = int(sv["rx580_mip_drop"].get())
            setattr(self.cfg, _active_exe_attr(), sv["custom_exe"].get())

            for k, bvar in bv.items():
                setattr(self.cfg, k, bool(bvar.get()))

            mi = sv["mem_interval"].get()
            if mi == "Desligada":
                self.cfg.mem_clean_enabled = False
            else:
                self.cfg.mem_clean_enabled = True
                self.cfg.mem_clean_interval_s = int(mi.rstrip("s"))
            self.cfg.warm_jobs = int(sv["warm_jobs"].get())
            self.cfg.save()
            self._log(f"Configurações [{meta['name']}] salvas.")
            self._refresh_ui()
            win.destroy()

        tk.Button(
            footer, text="RESTAURAR PADRÃO", bg="#1C273B", fg=C_TEXT, activebackground="#2A3B58", activeforeground="#FFFFFF",
            relief="flat", padx=12, pady=7, font=("Segoe UI", 8, "bold"), cursor="hand2", command=restore_defaults
        ).pack(side="left")
        tk.Button(
            footer, text="LIMPAR CACHE SHADERS", bg="#3D1924", fg="#FFB4BE", activebackground="#5C2234", activeforeground="#FFFFFF",
            relief="flat", padx=12, pady=7, font=("Segoe UI", 8, "bold"), cursor="hand2", command=do_clear_cache
        ).pack(side="left", padx=8)
        tk.Button(
            footer, text="SALVAR E FECHAR", bg=hex_acc, fg="#081018", activebackground="#FFFFFF", activeforeground="#081018",
            relief="flat", padx=18, pady=7, font=("Segoe UI", 9, "bold"), cursor="hand2", command=save_and_close
        ).pack(side="right")

    # ---- Background GitHub Update Check ----

    def _silent_update_check(self) -> None:
        res = check_github_updates(self.cfg.github_repo, self.cfg.github_branch, self.cfg.github_token)

        def apply() -> None:
            self.last_update_check = res
            if res.ok and res.update_available:
                self.btn_top_updates.set_style(
                    "ATUALIZAR!", (168, 92, 16), (218, 128, 22), outline=(255, 206, 86, 240), text_color=(255, 255, 255)
                )
                self._log(f"Atualização disponível no GitHub ({res.short_remote}): {res.remote_message[:36]}")
            elif res.ok:
                self.btn_top_updates.set_style(
                    "ATUALIZAÇÕES", (22, 32, 48), (30, 44, 66), outline=(50, 66, 94, 230)
                )

        self.ui_queue.put(apply)

    def _restart_launcher(self) -> None:
        if (self.game_proc and self.game_proc.poll() is None) or (self.job_proc and self.job_proc.poll() is None):
            messagebox.showwarning("Processo ativo", "Encerre o jogo ou o aquecimento antes de reiniciar o launcher.")
            return
        try:
            py_exe = Path(sys.executable)
            pyw_exe = py_exe.parent / "pythonw.exe"
            runner = str(pyw_exe if pyw_exe.exists() else py_exe)
            subprocess.Popen([runner, str(Path(__file__).resolve())], cwd=str(Path(__file__).resolve().parent))
            self.root.destroy()
        except Exception as exc:
            messagebox.showerror("Erro ao reiniciar", str(exc))

    # ---- GitHub Auto-Updater Modal ----

    def open_updates(self) -> None:
        if self.updates_win is not None and self.updates_win.winfo_exists():
            self.updates_win.lift()
            return

        hex_acc = str(ENGINE_META[self.cfg.engine]["hex"])
        win = tk.Toplevel(self.root)
        self.updates_win = win
        win.title("Atualizações via GitHub · VIctory Engine Deck")
        win.configure(bg=C_MODAL)
        win.resizable(False, False)
        mw, mh = 660, 485
        px = self.root.winfo_x() + (WIN_W - mw) // 2
        py = max(12, self.root.winfo_y() + (WIN_H - mh) // 2)
        win.geometry(f"{mw}x{mh}+{max(0, px)}+{py}")
        win.transient(self.root)
        win.grab_set()
        _enable_dark_titlebar(win)

        outer = tk.Frame(win, bg=C_MODAL, highlightbackground=hex_acc, highlightthickness=1, padx=22, pady=16)
        outer.pack(fill="both", expand=True, padx=10, pady=10)

        tk.Label(outer, text="ATUALIZAÇÕES PELO GITHUB", bg=C_MODAL, fg=hex_acc, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text=f"Repositório: github.com/{self.cfg.github_repo} (branch {self.cfg.github_branch})",
            bg=C_MODAL,
            fg=C_MUTED,
            font=("Consolas", 8),
        ).pack(anchor="w", pady=(2, 12))

        local = LocalVersion.load()
        info_card = tk.Frame(outer, bg="#131B2A", highlightbackground="#293A56", highlightthickness=1, padx=14, pady=12)
        info_card.pack(fill="x")

        lbl_local = tk.Label(
            info_card,
            text=f"Versão instalada: v{local.version}  ·  Commit: {local.commit[:8] if local.commit else 'local'}",
            bg="#131B2A",
            fg=C_TEXT,
            font=("Consolas", 9, "bold"),
        )
        lbl_local.pack(anchor="w")
        lbl_remote = tk.Label(info_card, text="Último no GitHub: clique em VERIFICAR AGORA", bg="#131B2A", fg=C_CYAN, font=("Consolas", 9))
        lbl_remote.pack(anchor="w", pady=(4, 0))
        lbl_msg = tk.Label(info_card, text="", bg="#131B2A", fg=C_MUTED, font=("Segoe UI", 8), wraplength=530, justify="left")
        lbl_msg.pack(anchor="w", pady=(4, 0))
        lbl_status = tk.Label(info_card, text="", bg="#131B2A", fg=C_GREEN, font=("Segoe UI", 9, "bold"), wraplength=530, justify="left")
        lbl_status.pack(anchor="w", pady=(6, 0))

        # Optional GitHub Token (for private repos before turning public)
        tok_row = tk.Frame(outer, bg=C_MODAL)
        tok_row.pack(fill="x", pady=(10, 6))
        tk.Label(tok_row, text="Token GitHub (opcional, só se o repo estiver privado):", bg=C_MODAL, fg=C_MUTED, font=("Segoe UI", 8)).pack(side="left")
        tok_var = tk.StringVar(value=self.cfg.github_token)
        tk.Entry(tok_row, textvariable=tok_var, show="*", width=26, bg="#162033", fg=C_TEXT, insertbackground=C_TEXT, relief="flat", font=("Consolas", 8)).pack(side="right")

        log_box = tk.Text(outer, height=6, bg="#0A0E16", fg=C_MUTED, font=("Consolas", 8), relief="flat", highlightthickness=1, highlightbackground="#23324A", state="disabled")
        log_box.pack(fill="both", expand=True, pady=(6, 12))

        def append_log(line: str) -> None:
            if not win.winfo_exists():
                return
            log_box.configure(state="normal")
            log_box.insert("end", f"[{time.strftime('%H:%M:%S')}] {line}\n")
            log_box.see("end")
            log_box.configure(state="disabled")

        state_holder: Dict[str, Optional[UpdateCheckResult]] = {"res": self.last_update_check}

        def render_check(res: Optional[UpdateCheckResult]) -> None:
            if not win.winfo_exists() or res is None:
                return
            state_holder["res"] = res
            lbl_local.configure(text=f"Versão instalada: v{res.local_version}  ·  Commit: {res.short_local}")
            if not res.ok:
                lbl_remote.configure(text="Último no GitHub: indisponível", fg=C_AMBER)
                lbl_msg.configure(text="")
                lbl_status.configure(text=res.error, fg=C_AMBER)
                return
            rel_txt = f"  ·  Release {res.release_tag}" if res.release_tag else ""
            lbl_remote.configure(text=f"Último no GitHub: {res.short_remote} ({res.remote_date or 'via Git'}){rel_txt}", fg=C_CYAN)
            lbl_msg.configure(text=f"Commit: {res.remote_message}" + (f" — {res.remote_author}" if res.remote_author else ""))
            if res.update_available:
                lbl_status.configure(text="Nova atualização disponível! Clique em ATUALIZAR AGORA.", fg=C_AMBER)
            else:
                lbl_status.configure(text="Tudo atualizado! Você já está no último commit do GitHub.", fg=C_GREEN)

        render_check(self.last_update_check)

        footer = tk.Frame(outer, bg=C_MODAL)
        footer.pack(fill="x")

        btn_check = tk.Button(footer, text="VERIFICAR AGORA", bg="#1C273B", fg=C_TEXT, relief="flat", padx=14, pady=7, font=("Segoe UI", 8, "bold"), cursor="hand2")
        btn_update = tk.Button(footer, text="ATUALIZAR PELO GITHUB", bg=hex_acc, fg="#081018", relief="flat", padx=16, pady=7, font=("Segoe UI", 9, "bold"), cursor="hand2")
        btn_restart = tk.Button(footer, text="REINICIAR LAUNCHER", bg="#264C3B", fg="#FFFFFF", relief="flat", padx=14, pady=7, font=("Segoe UI", 8, "bold"), cursor="hand2", command=self._restart_launcher)

        def do_check() -> None:
            try:
                self.cfg.github_token = tok_var.get().strip()
                self.cfg.save()
            except OSError:
                pass
            btn_check.configure(state="disabled", text="VERIFICANDO...")
            btn_update.configure(state="disabled")
            lbl_status.configure(text="Consultando GitHub... aguarde...", fg=C_CYAN)
            append_log(f"Consultando github.com/{self.cfg.github_repo}...")

            def work() -> None:
                try:
                    res = check_github_updates(self.cfg.github_repo, self.cfg.github_branch, self.cfg.github_token)
                except Exception as exc:
                    res = UpdateCheckResult(ok=False, error=f"Erro ao verificar: {exc}")

                def done() -> None:
                    self.last_update_check = res
                    if win.winfo_exists():
                        btn_check.configure(state="normal", text="VERIFICAR AGORA")
                        btn_update.configure(state="normal")
                        render_check(res)
                        append_log("Verificação concluída." if res.ok else res.error)

                self.ui_queue.put(done)

            threading.Thread(target=work, daemon=True).start()

        def do_update() -> None:
            try:
                self.cfg.github_token = tok_var.get().strip()
                self.cfg.save()
            except OSError:
                pass
            btn_check.configure(state="disabled")
            btn_update.configure(state="disabled", text="ATUALIZANDO...")
            lbl_status.configure(text="Baixando e aplicando atualização do GitHub... aguarde...", fg=C_AMBER)
            remote_sha = state_holder["res"].remote_commit if state_holder["res"] else ""
            append_log("Iniciando download e atualização (seus saves e configs serão preservados)...")

            def work() -> None:
                try:
                    ok, msg = apply_github_update(
                        self.cfg.github_repo,
                        self.cfg.github_branch,
                        remote_commit=remote_sha,
                        token=self.cfg.github_token,
                        on_log=lambda m: self.ui_queue.put(lambda t=m: append_log(t)),
                    )
                except Exception as exc:
                    ok, msg = False, f"Erro inesperado ao atualizar: {exc}"

                def done() -> None:
                    if win.winfo_exists():
                        btn_check.configure(state="normal")
                        btn_update.configure(state="normal", text="ATUALIZAR PELO GITHUB")
                        append_log(msg)
                        lbl_status.configure(text=msg, fg=C_GREEN if ok else C_RED)
                        if ok:
                            new_lv = LocalVersion.load()
                            lbl_local.configure(text=f"Versão instalada: v{new_lv.version}  ·  Commit: {new_lv.commit[:8] if new_lv.commit else 'atualizado'}")
                            self.btn_top_updates.set_style(
                                "ATUALIZAÇÕES", (22, 32, 48), (30, 44, 66), outline=(50, 66, 94, 230)
                            )
                            if not btn_restart.winfo_ismapped():
                                btn_restart.pack(side="right", padx=(0, 8))
                            self._log("Launcher atualizado pelo GitHub! Reinicie para aplicar.")
                            if messagebox.askyesno(
                                "Atualização concluída!",
                                f"{msg}\n\nDeseja reiniciar o launcher agora para carregar a nova versão?",
                                parent=win,
                            ):
                                self._restart_launcher()
                        else:
                            messagebox.showerror("Falha ao atualizar", msg, parent=win)

                self.ui_queue.put(done)

            threading.Thread(target=work, daemon=True).start()

        btn_check.configure(command=do_check)
        btn_update.configure(command=do_update)
        btn_check.pack(side="left")
        btn_update.pack(side="right")

    # ---- Dependencies Manager Modal ----

    def open_dependencies(self, auto_install_keys: Optional[List[str]] = None) -> None:
        if self.deps_win is not None and self.deps_win.winfo_exists():
            self.deps_win.lift()
            return

        hex_acc = str(ENGINE_META[self.cfg.engine]["hex"])
        win = tk.Toplevel(self.root)
        self.deps_win = win
        win.title("Gerenciador de Dependências · VIctory Engine Deck")
        win.configure(bg=C_MODAL)
        win.resizable(False, False)
        mw, mh = 680, 668
        px = self.root.winfo_x() + (WIN_W - mw) // 2
        py = max(12, self.root.winfo_y() + (WIN_H - mh) // 2)
        win.geometry(f"{mw}x{mh}+{max(0, px)}+{py}")
        win.transient(self.root)
        win.grab_set()
        _enable_dark_titlebar(win)

        outer = tk.Frame(win, bg=C_MODAL, highlightbackground=hex_acc, highlightthickness=1, padx=22, pady=15)
        outer.pack(fill="both", expand=True, padx=10, pady=10)

        tk.Label(outer, text="BAIXAR E VERIFICAR DEPENDÊNCIAS", bg=C_MODAL, fg=hex_acc, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="Baixa os runtimes oficiais (v21/v22 / RX 580) e SDKs (Direct3D 12, NVIDIA DLSS, AMD FidelityFX) em 1 clique.",
            bg=C_MODAL,
            fg=C_MUTED,
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(2, 8))

        mirror_row = tk.Frame(outer, bg="#131B2A", highlightbackground="#25344E", highlightthickness=1, padx=10, pady=6)
        mirror_row.pack(fill="x", pady=(0, 8))
        tk.Label(
            mirror_row,
            text="Mirror URL (R2 / B2 / VPS):",
            bg="#131B2A",
            fg=C_TEXT,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 8))
        mirror_var = tk.StringVar(value=getattr(self.cfg, "mirror_url", ""))
        mirror_entry = tk.Entry(
            mirror_row,
            textvariable=mirror_var,
            bg="#0A0E16",
            fg=C_TEXT,
            insertbackground=C_TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground="#25344E",
            font=("Consolas", 8),
        )
        mirror_entry.pack(side="left", fill="x", expand=True, padx=(0, 8), ipady=3)

        def save_mirror_url(silent: bool = False) -> None:
            self.cfg.mirror_url = mirror_var.get().strip().rstrip("/")
            self.cfg.save()
            if not silent:
                append_log(
                    f"Mirror URL salvo: {self.cfg.mirror_url}"
                    if self.cfg.mirror_url
                    else "Mirror URL limpo (usando fontes oficiais)."
                )

        tk.Button(
            mirror_row,
            text="SALVAR",
            bg="#1D2A40",
            fg=C_TEXT,
            activebackground="#2E466A",
            activeforeground="#FFFFFF",
            relief="flat",
            padx=10,
            pady=3,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
            command=save_mirror_url,
        ).pack(side="right")

        list_frame = tk.Frame(outer, bg=C_MODAL)
        list_frame.pack(fill="x")

        log_box = tk.Text(outer, height=4, bg="#0A0E16", fg=C_MUTED, font=("Consolas", 8), relief="flat", highlightthickness=1, highlightbackground="#23324A", state="disabled")
        log_box.pack(fill="both", expand=True, pady=(8, 10))

        def append_log(line: str) -> None:
            if not win.winfo_exists():
                return
            log_box.configure(state="normal")
            log_box.insert("end", f"[{time.strftime('%H:%M:%S')}] {line}\n")
            log_box.see("end")
            log_box.configure(state="disabled")

        busy = {"flag": False}
        footer = tk.Frame(outer, bg=C_MODAL)
        btn_recheck = tk.Button(footer, text="REVERIFICAR", bg="#1C273B", fg=C_TEXT, relief="flat", padx=12, pady=7, font=("Segoe UI", 8, "bold"), cursor="hand2")
        btn_all = tk.Button(footer, text="BAIXAR TUDO FALTANDO", bg=hex_acc, fg="#081018", relief="flat", padx=16, pady=7, font=("Segoe UI", 9, "bold"), cursor="hand2")

        def sync_footer() -> None:
            if not win.winfo_exists():
                return
            st = "disabled" if busy["flag"] else "normal"
            btn_recheck.configure(state=st)
            btn_all.configure(state=st)

        def render_list() -> None:
            if not win.winfo_exists():
                return
            for ch in list_frame.winfo_children():
                ch.destroy()
            items = inspect_dependencies(self.cfg)
            for item in items:
                row = tk.Frame(list_frame, bg="#131B2A", highlightbackground="#25344E", highlightthickness=1, padx=12, pady=7)
                row.pack(fill="x", pady=3)
                left = tk.Frame(row, bg="#131B2A")
                left.pack(side="left", fill="x", expand=True)
                badge_txt = "OK" if item.installed else ("OPCIONAL" if item.optional else "FALTANDO")
                badge_col = C_GREEN if item.installed else (C_CYAN if item.optional else C_AMBER)
                hdr = tk.Frame(left, bg="#131B2A")
                hdr.pack(anchor="w")
                tk.Label(hdr, text=f"[{badge_txt}]", bg="#131B2A", fg=badge_col, font=("Consolas", 8, "bold")).pack(side="left", padx=(0, 6))
                tk.Label(hdr, text=item.name, bg="#131B2A", fg=C_TEXT, font=("Segoe UI", 9, "bold")).pack(side="left")
                tk.Label(left, text=f"{item.detail} — {item.description}", bg="#131B2A", fg=C_MUTED, font=("Segoe UI", 7)).pack(anchor="w", pady=(1, 0))

                btn_txt = "REINSTALAR" if item.installed else "BAIXAR"
                btn_bg = "#1D2A40" if item.installed else "#1F5D4A"
                btn = tk.Button(
                    row,
                    text=btn_txt,
                    bg=btn_bg,
                    fg=C_TEXT,
                    activebackground="#2E466A",
                    activeforeground="#FFFFFF",
                    relief="flat",
                    padx=12,
                    pady=4,
                    font=("Segoe UI", 8, "bold"),
                    cursor="hand2",
                    state="disabled" if busy["flag"] else "normal",
                    command=lambda k=item.key, n=item.name: run_install([k], n),
                )
                btn.pack(side="right", padx=(8, 0))
            sync_footer()

        def run_install(keys: List[str], label: str, skip_if_ok: bool = False) -> None:
            if busy["flag"]:
                return
            save_mirror_url(silent=True)
            busy["flag"] = True
            render_list()
            append_log(f"Iniciando: {label}...")

            def work() -> None:
                try:
                    for k in keys:
                        if skip_if_ok:
                            cur = {it.key: it for it in inspect_dependencies(self.cfg)}
                            if k in cur and cur[k].installed:
                                continue
                        ok, msg = install_dependency(k, self.cfg, on_log=lambda m: self.ui_queue.put(lambda t=m: append_log(t)))
                        self.ui_queue.put(lambda m=msg: append_log(m))
                        self.ui_queue.put(lambda m=msg: self._log(m))
                except Exception as exc:
                    err = f"Erro inesperado na instalação: {exc}"
                    self.ui_queue.put(lambda m=err: append_log(m))
                    self.ui_queue.put(lambda m=err: self._log(m))

                def done() -> None:
                    busy["flag"] = False
                    render_list()
                    self._refresh_ui()

                self.ui_queue.put(done)

            threading.Thread(target=work, daemon=True).start()

        def install_all_missing() -> None:
            # Ordered so runtimes download BEFORE d3d12_sdk / get-dlss, and already-satisfied items are skipped!
            by_key = {it.key: it for it in inspect_dependencies(self.cfg)}
            active_rt = "runtime_rx580" if self.cfg.engine == "amd_rx580" else "runtime_v19"
            plan = ["python_pkgs", active_rt, "d3d12_sdk", "amd_fsr"]
            if self.cfg.engine == "nvidia":
                plan.append("nvidia_dlss")
            missing = [k for k in plan if k in by_key and not by_key[k].installed]
            if not missing:
                append_log(f"Todas as dependências do modo [{ENGINE_META[self.cfg.engine]['name']}] já estão instaladas!")
                return
            run_install(missing, f"Baixando {len(missing)} dependência(s) do modo {ENGINE_META[self.cfg.engine]['name']}", skip_if_ok=True)

        btn_recheck.configure(command=render_list)
        btn_all.configure(command=install_all_missing)
        btn_recheck.pack(side="left")
        btn_all.pack(side="right")
        footer.pack(fill="x")

        render_list()
        if auto_install_keys:
            run_install(auto_install_keys, "Baixando runtime e dependências obrigatórias", skip_if_ok=True)
        else:
            append_log("Verificação concluída. Clique em BAIXAR em qualquer item ou em BAIXAR TUDO FALTANDO.")

    def _on_close(self) -> None:
        if self.job_proc is not None and self.job_proc.poll() is None:
            if not messagebox.askyesno("Parar Aquecimento", "O aquecimento está rodando. Deseja parar e sair?"):
                return
            self._stop_warm_job()
        if self.game_proc is not None and self.game_proc.poll() is None:
            if not messagebox.askyesno(
                "Jogo em Execução",
                f"Fechar o launcher pausará a limpeza automática de {self.cfg.mem_clean_interval_s}s (o jogo continua aberto). Fechar mesmo assim?",
            ):
                return
        self.root.destroy()


def _capture_window_png(win: tk.Tk | tk.Toplevel, out_path: Path) -> None:
    import win32gui
    import win32ui

    win.update_idletasks()
    win.update()
    hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
    rect = win32gui.GetWindowRect(hwnd)
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    hwnd_dc = win32gui.GetWindowDC(hwnd)
    mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
    save_dc = mfc_dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfc_dc, w, h)
    save_dc.SelectObject(bmp)
    try:
        ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 2)
        info = bmp.GetInfo()
        bits = bmp.GetBitmapBits(True)
        img = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]), bits, "raw", "BGRX", 0, 1)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path)
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        save_dc.DeleteDC()
        mfc_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)


def main() -> None:
    _enable_dpi_awareness()
    root = tk.Tk()
    app = VictoryEngineDeckApp(root)

    if len(sys.argv) >= 3 and sys.argv[1] == "--preview":
        out_dir = Path(sys.argv[2])

        def step1() -> None:
            app._select_engine("nvidia")
            app._select_preset_index(3)  # Show Potato highlight in 2x2 grid
            root.after(200, step2)

        def step2() -> None:
            _capture_window_png(root, out_dir / "deck-nvidia-potato.png")
            app._select_preset_index(0)
            root.after(200, step2b)

        def step2b() -> None:
            _capture_window_png(root, out_dir / "deck-nvidia.png")
            app._select_engine("amd_rx580")
            root.after(200, step3)

        def step3() -> None:
            _capture_window_png(root, out_dir / "deck-rx580.png")
            app.open_settings(initial_tab="image")
            root.after(250, step4)

        def step4() -> None:
            if app.settings_win is not None:
                _capture_window_png(app.settings_win, out_dir / "deck-config-rx580.png")
                app.settings_win.destroy()
            app._select_engine("nvidia")
            app._select_preset_index(3)
            app.open_settings(initial_tab="rage")
            root.after(250, step4b)

        def step4b() -> None:
            if app.settings_win is not None:
                _capture_window_png(app.settings_win, out_dir / "deck-config-rage.png")
                app.settings_win.destroy()
            app.open_settings(initial_tab="engine")
            root.after(250, step4c)

        def step4c() -> None:
            if app.settings_win is not None:
                _capture_window_png(app.settings_win, out_dir / "deck-config-motor.png")
                app.settings_win.destroy()
            app.open_settings(initial_tab="screen")
            root.after(250, step4d)

        def step4d() -> None:
            if app.settings_win is not None:
                _capture_window_png(app.settings_win, out_dir / "deck-config-tela.png")
                app.settings_win.destroy()
            app.open_dependencies()
            root.after(250, step6)

        def step6() -> None:
            if app.deps_win is not None:
                _capture_window_png(app.deps_win, out_dir / "deck-deps.png")
                app.deps_win.destroy()
            root.after(150, root.destroy)

        root.after(450, step1)

    root.mainloop()


if __name__ == "__main__":
    main()
