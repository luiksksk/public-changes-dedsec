"""VIctory Engine Deck — Custom Multi-GPU Carbon/Obsidian Cockpit Launcher.
Supports:
  1. NVIDIA RTX (v20 PGO · Native Mesh Shaders · DLSS 4 Transformer Preset K · HUD F3)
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
import tkinter.font as tkfont
import traceback
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Tuple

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
    CONFIG_PATH,
    ENGINE_META,
    ENGINE_PRESETS,
    LAB_DIR,
    HardwareProfile,
    LauncherConfig,
    PreloadProgress,
    TrimResult,
    backup_saves,
    build_command,
    build_victory_env,
    clear_engine_cache,
    detect_hardware_profile,
    ensure_seeded_dirs,
    find_runtime_pids,
    inspect_cache_status,
    query_commit_limit_gib,
    query_process_ram,
    query_system_ram,
    resolve_storage_plan,
    trim_working_set,
)

WIN_W = 1080
WIN_H = 650
MIN_WIN_W = 810
MIN_WIN_H = 488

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


@dataclass(frozen=True)
class LayoutTransform:
    """Escala uniforme e centralização do cockpit dentro da área redimensionada."""

    scale: float
    offset_x: float
    offset_y: float

    def point(self, x: float, y: float) -> Tuple[float, float]:
        return (self.offset_x + x * self.scale, self.offset_y + y * self.scale)


def calculate_layout_transform(width: int, height: int) -> LayoutTransform:
    """Mantém a proporção 1080x650 e usa letterbox em vez de cortar ou distorcer a interface."""
    usable_w = max(1, int(width))
    usable_h = max(1, int(height))
    scale = min(usable_w / WIN_W, usable_h / WIN_H)
    return LayoutTransform(
        scale=scale,
        offset_x=(usable_w - WIN_W * scale) / 2.0,
        offset_y=(usable_h - WIN_H * scale) / 2.0,
    )


class ResponsiveCanvas(tk.Canvas):
    """Canvas que registra fontes/larguras de texto para acompanhar a escala da janela."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.deck_buttons: List[Any] = []
        self._text_fonts: Dict[int, Dict[str, Any]] = {}
        self._text_widths: Dict[int, int] = {}

    def register_button(self, button: Any) -> None:
        self.deck_buttons.append(button)

    def create_text(self, *args: Any, **kwargs: Any) -> int:
        item = super().create_text(*args, **kwargs)
        options = dict(kwargs)
        if args and isinstance(args[0], dict):
            options.update(args[0])
        if "font" in options:
            try:
                font = tkfont.Font(root=self, font=options["font"])
                actual = font.actual()
                self._text_fonts[item] = {
                    "family": actual["family"],
                    "size": int(actual["size"]),
                    "weight": actual["weight"],
                    "slant": actual["slant"],
                    "underline": bool(actual["underline"]),
                    "overstrike": bool(actual["overstrike"]),
                    "font": font,
                }
            except Exception:
                pass
        if "width" in options:
            try:
                self._text_widths[item] = max(1, int(options["width"]))
            except (TypeError, ValueError):
                pass
        return item

    def set_text_scale(self, scale: float) -> None:
        for item, meta in self._text_fonts.items():
            try:
                size = int(meta["size"])
                sign = -1 if size < 0 else 1
                meta["font"].configure(size=sign * max(1, round(abs(size) * scale)))
                self.itemconfigure(item, font=meta["font"])
            except (tk.TclError, ValueError):
                continue
        for item, width in self._text_widths.items():
            try:
                self.itemconfigure(item, width=max(1, round(width * scale)))
            except tk.TclError:
                continue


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
        self.scale = 1.0
        self._img_normal: Optional[ImageTk.PhotoImage] = None
        self._img_hover: Optional[ImageTk.PhotoImage] = None
        self._img_disabled: Optional[ImageTk.PhotoImage] = None
        self._style: Optional[Dict[str, Any]] = None
        self._render_key: Optional[Tuple[int, int]] = None
        self.tag = f"dbtn_{id(self)}"
        self.item_id = canvas.create_image(x, y, anchor="nw", tags=(self.tag,))
        register = getattr(canvas, "register_button", None)
        if callable(register):
            register(self)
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
        self._style = {
            "text": text, "bg1": bg1, "bg2": bg2, "subtitle": subtitle,
            "outline": outline, "text_color": text_color, "sub_color": sub_color,
            "left_bar": left_bar, "icon": icon,
        }
        self._render_images(force=True)

    def set_scale(self, scale: float) -> None:
        if abs(self.scale - scale) < 0.0001:
            return
        self.scale = scale
        self._render_images()

    def _render_images(self, force: bool = False) -> None:
        if self._style is None:
            return
        size = (max(1, round(self.w * self.scale)), max(1, round(self.h * self.scale)))
        if not force and size == self._render_key:
            return
        self._render_key = size
        # O estado normal é sempre necessário; hover e desabilitado são gerados
        # sob demanda para o redimensionamento não renderizar 3x cada botão.
        self._img_normal = ImageTk.PhotoImage(self._make_variant("normal"))
        self._img_hover = None
        self._img_disabled = None
        self._refresh()

    def _make_variant(self, kind: str) -> Image.Image:
        assert self._style is not None and self._render_key is not None
        st = self._style
        size = self._render_key
        radius = max(1, round(self.radius * self.scale))
        font_size = max(5, round(self.font_size * self.scale))
        if kind == "hover":
            bg1 = self._boost(st["bg1"], self.hover_boost)
            bg2 = self._boost(st["bg2"], self.hover_boost)
            sub_color = (200, 214, 236)
            outline = (118, 146, 188, 245) if st["outline"] else None
            left_bar = st["left_bar"]
        elif kind == "disabled":
            bg1 = bg2 = (18, 23, 34)
            sub_color = (78, 90, 110)
            outline = (36, 46, 64, 180)
            left_bar = None
        else:
            bg1, bg2 = st["bg1"], st["bg2"]
            sub_color = st["sub_color"]
            outline = st["outline"]
            left_bar = st["left_bar"]
        # Renderiza no tamanho final da janela; nada é ampliado depois.
        return render_deck_button(
            size[0], size[1], st["text"], bg1, bg2, radius, font_size,
            st["subtitle"], outline, st["text_color"], sub_color, left_bar,
            st["icon"], self.align_left, ui_scale=self.scale,
        )

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self._refresh()

    def set_visible(self, visible: bool) -> None:
        self.canvas.itemconfigure(self.item_id, state="normal" if visible else "hidden")

    def _refresh(self) -> None:
        if not self.enabled:
            if self._img_disabled is None:
                self._img_disabled = ImageTk.PhotoImage(self._make_variant("disabled"))
            img = self._img_disabled
        elif self._hover:
            if self._img_hover is None:
                self._img_hover = ImageTk.PhotoImage(self._make_variant("hover"))
            img = self._img_hover
        else:
            img = self._img_normal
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
        self.config_warnings: List[str] = []
        self.cfg = LauncherConfig.load(report=self.config_warnings.append)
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
        self._backdrop_cache: Dict[Tuple[str, int, int], ImageTk.PhotoImage] = {}
        self._layout_scale = 1.0
        self._layout_offset_x = 0.0
        self._layout_offset_y = 0.0
        self._resize_after: Optional[str] = None

        self._setup_window()
        self._build_ui()
        self._apply_hw(self.hw)
        self._log("Victory Engine Deck pronto · Multi-GPU (NVIDIA + AMD + RX 580) · Trim 40s.")
        if self.config_warnings:
            for warning in self.config_warnings:
                self._log(warning)
            self.root.after(120, self._show_config_warnings)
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

    def _show_config_warnings(self) -> None:
        if not self.config_warnings:
            return
        messagebox.showwarning(
            "Configuração inválida",
            "\n\n".join(self.config_warnings)
            + "\n\nO arquivo original foi preservado. Abra e salve as configurações para gravar os valores padrão.",
            parent=self.root,
        )

    def _setup_window(self) -> None:
        self.root.report_callback_exception = self._report_tk_error  # type: ignore[assignment]
        self.root.title("VIctory Engine Deck · Multi-GPU (NVIDIA / AMD / RX 580)")
        self.root.configure(bg=C_BG)
        self.root.resizable(True, True)
        self.root.minsize(MIN_WIN_W, MIN_WIN_H)
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        win_w = min(WIN_W, max(MIN_WIN_W, sw - 64))
        win_h = min(WIN_H, max(MIN_WIN_H, sh - 96))
        px = max(0, (sw - win_w) // 2)
        py = max(0, (sh - win_h) // 2 - 20)
        self.root.geometry(f"{win_w}x{win_h}+{px}+{py}")
        self._icon_photo = ImageTk.PhotoImage(render_app_icon(64, ENGINE_META[self.cfg.engine]["accent"]))  # type: ignore[arg-type]
        self.root.iconphoto(True, self._icon_photo)
        _enable_dark_titlebar(self.root)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _backdrop_for(self, engine: str, scale: Optional[float] = None) -> ImageTk.PhotoImage:
        current_scale = self._layout_scale if scale is None else scale
        target = (max(1, round(WIN_W * current_scale)), max(1, round(WIN_H * current_scale)))
        key = (engine, target[0], target[1])
        if key not in self._backdrop_cache:
            meta = ENGINE_META[engine]
            # Renderiza direto na resolução da janela para não ampliar o fundo 1080x650.
            img = render_deck_backdrop(target[0], target[1], meta["accent"], meta["accent2"])  # type: ignore[arg-type]
            if len(self._backdrop_cache) >= 8:
                self._backdrop_cache.clear()
            self._backdrop_cache[key] = ImageTk.PhotoImage(img)
        return self._backdrop_cache[key]

    def _build_ui(self) -> None:
        self.canvas = ResponsiveCanvas(self.root, width=WIN_W, height=WIN_H, highlightthickness=0, bd=0, bg=C_BG)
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

        # Hardware Auto-Detect card contents (y = 344..492)
        self.canvas.create_text(26, 360, anchor="w", text="HARDWARE DETECTADO", fill=C_CYAN, font=("Segoe UI", 8, "bold"))
        self.txt_hw_gpu = self.canvas.create_text(26, 381, anchor="w", text="Detectando GPU...", fill=C_TEXT, font=("Segoe UI", 9, "bold"), width=186)
        self.txt_hw_cpu = self.canvas.create_text(26, 413, anchor="w", text="Detectando CPU...", fill=C_MUTED, font=("Segoe UI", 8), width=186)
        self.txt_hw_mesh = self.canvas.create_text(26, 444, anchor="w", text="Mesh Shaders: verificando...", fill=C_GREEN, font=("Consolas", 8, "bold"), width=186)
        self.txt_hw_disk = self.canvas.create_text(26, 469, anchor="w", text="Disco: verificando...", fill=C_GREEN, font=("Consolas", 8, "bold"), width=186)

        # Sidebar bottom utility buttons (y = 508..630)
        self.btn_side_backup = DeckButton(
            self.canvas, 14, 508, SIDEBAR_W - 28, 34, "BACKUP DOS SAVES (.ZIP)", (22, 30, 46), (28, 38, 58), self._on_backup_save, radius=8, font_size=9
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

        # ==================== ROW 1 LEFT: PROFILE & GAME FOLDER ====================
        self.canvas.create_text(274, 94, anchor="w", text="PERFIL DE DESEMPENHO E PASTA DO JOGO", fill=C_MUTED, font=("Segoe UI", 8, "bold"))
        self.preset_buttons: List[DeckButton] = []
        for idx in range(3):
            bx = 274 + idx * 136
            self.preset_buttons.append(
                DeckButton(
                    self.canvas,
                    bx,
                    110,
                    130,
                    48,
                    f"PRESET {idx + 1}",
                    (22, 30, 46),
                    (22, 30, 46),
                    command=lambda i=idx: self._select_preset_index(i),
                    radius=8,
                    font_size=9,
                    subtitle="...",
                )
            )
        self.canvas.create_text(274, 174, anchor="w", text="PASTA DO GTA VI (game_scarlett_master.exe)", fill=C_DIM, font=("Segoe UI", 7, "bold"))
        self.txt_game_dir = self.canvas.create_text(274, 193, anchor="w", text="", fill=C_TEXT, font=("Consolas", 9, "bold"))
        self.btn_change_dir = DeckButton(
            self.canvas, 592, 174, 86, 30, "ALTERAR", (26, 36, 54), (36, 48, 72), self._on_pick_game_dir, radius=7, font_size=8
        )
        self.txt_profile_summary = self.canvas.create_text(274, 224, anchor="w", text="", fill=C_CYAN, font=("Consolas", 8, "bold"))

        # ==================== ROW 1 RIGHT: 40s MEMORY CLEANER ====================
        self.canvas.create_text(728, 94, anchor="w", text="LIMPEZA AUTOMÁTICA DE MEMÓRIA", fill=C_CYAN, font=("Segoe UI", 8, "bold"))
        self.txt_mem_big = self.canvas.create_text(728, 122, anchor="w", text="-- GiB LIVRES", fill=C_TEXT, font=("Segoe UI", 16, "bold"))
        self.txt_mem_pct = self.canvas.create_text(1042, 124, anchor="e", text="--%", fill=C_MUTED, font=("Consolas", 11, "bold"))
        self.canvas.create_rectangle(728, 144, 1042, 154, fill="#0A0F18", outline="#283852", width=1)
        self.bar_ram = self.canvas.create_rectangle(729, 145, 729, 153, fill=C_CYAN, outline="")
        self.txt_mem_status = self.canvas.create_text(728, 170, anchor="w", text="", fill=C_TEXT, font=("Segoe UI", 8))
        self.txt_mem_stats = self.canvas.create_text(728, 187, anchor="w", text="Limpezas: 0 · Liberado: +0,0 GiB", fill=C_MUTED, font=("Consolas", 8))
        self.btn_mem_toggle = DeckButton(
            self.canvas, 728, 202, 148, 30, "AUTO 40s: ATIVO", (16, 86, 78), (22, 118, 102), self._toggle_mem_clean, radius=7, font_size=8
        )
        self.btn_mem_now = DeckButton(
            self.canvas, 886, 202, 156, 30, "LIMPAR AGORA", (28, 38, 58), (40, 54, 80), self._on_trim_now, radius=7, font_size=8
        )

        # ==================== ROW 2: SHADER & PIPELINE WARMING DOCK ====================
        self.canvas.create_text(274, 280, anchor="w", text="CENTRAL DE AQUECIMENTO — SHADERS E PIPELINES", fill=C_TEXT, font=("Segoe UI", 9, "bold"))
        self.txt_cache_status = self.canvas.create_text(274, 300, anchor="w", text="", fill=C_MUTED, font=("Consolas", 8))
        self.txt_stream_cache = self.canvas.create_text(1042, 280, anchor="e", text="", fill=C_CYAN, font=("Consolas", 8, "bold"))

        self.btn_warm_shaders = DeckButton(
            self.canvas,
            274,
            320,
            246,
            82,
            "AQUECER SHADERS",
            (22, 31, 48),
            (30, 42, 66),
            lambda: self._start_warm_job("shaders"),
            radius=10,
            font_size=11,
            subtitle="Traduz shaders DXIL para o cache",
        )
        self.btn_warm_pipes = DeckButton(
            self.canvas,
            534,
            320,
            246,
            82,
            "AQUECER PIPELINES",
            (22, 31, 48),
            (30, 42, 66),
            lambda: self._start_warm_job("warm"),
            radius=10,
            font_size=11,
            subtitle="Compila PSOs da GPU antes do jogo",
        )
        self.btn_preload_all = DeckButton(
            self.canvas,
            794,
            320,
            248,
            82,
            "PRE-COMPILAR TUDO",
            (16, 114, 92),
            (28, 134, 152),
            lambda: self._start_warm_job("preload"),
            radius=10,
            font_size=11,
            subtitle="Shaders + Pipelines + Biblioteca",
            text_color=(255, 255, 255),
            sub_color=(220, 245, 240),
        )
        self.btn_stop_job = DeckButton(
            self.canvas,
            794,
            320,
            248,
            82,
            "PARAR AQUECIMENTO",
            (164, 34, 48),
            (204, 52, 64),
            self._stop_warm_job,
            radius=10,
            font_size=11,
            subtitle="Interrompe salvando o progresso",
            text_color=(255, 255, 255),
            sub_color=(255, 214, 218),
        )
        self.btn_stop_job.set_visible(False)

        # ==================== ROW 3 LEFT: LIVE TELEMETRY CONSOLE ====================
        self.txt_console_title = self.canvas.create_text(274, 456, anchor="w", text="CONSOLE DE TELEMETRIA AO VIVO", fill=C_MUTED, font=("Segoe UI", 8, "bold"))
        self.txt_console_sub = self.canvas.create_text(756, 456, anchor="e", text="", fill=C_GREEN, font=("Consolas", 8, "bold"))
        self.canvas.create_rectangle(274, 472, 756, 482, fill="#0A0F18", outline="#283852", width=1)
        self.bar_job = self.canvas.create_rectangle(275, 473, 275, 481, fill=C_GREEN, outline="")

        self.canvas.create_rectangle(274, 492, 756, 612, fill="#0A0E16", outline="#1F2C42", width=1)
        self.txt_log_lines = [
            self.canvas.create_text(284, 506 + i * 21, anchor="w", text="", fill=C_MUTED, font=("Consolas", 8))
            for i in range(5)
        ]

        # ==================== ROW 3 RIGHT: LAUNCH BAY ====================
        self.canvas.create_text(808, 456, anchor="w", text="PAINEL DE LANÇAMENTO", fill=C_MUTED, font=("Segoe UI", 8, "bold"))
        self.dot_status = self.canvas.create_oval(808, 478, 818, 488, fill=C_GREEN, outline="")
        self.txt_status = self.canvas.create_text(826, 483, anchor="w", text="", fill=C_TEXT, font=("Segoe UI", 8, "bold"), width=216)
        self.txt_status_hint = self.canvas.create_text(808, 514, anchor="w", text="", fill=C_MUTED, font=("Segoe UI", 8), width=232)

        self.btn_play = DeckButton(
            self.canvas,
            808,
            546,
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
        self.canvas.set_text_scale(1.0)
        self.canvas.bind("<Configure>", self._on_canvas_resize)

    # ---- Responsive layout (uniform scale + debounce) ----

    def _on_canvas_resize(self, event: tk.Event) -> None:
        width = max(1, int(getattr(event, "width", 1)))
        height = max(1, int(getattr(event, "height", 1)))
        # Minimizar pode reportar 1x1; não encolhe o cockpit até o próximo restauro.
        if width < 200 or height < 150:
            return
        self._pending_canvas_size = (width, height)
        if self._resize_after is not None:
            try:
                self.root.after_cancel(self._resize_after)
            except tk.TclError:
                pass
        self._resize_after = self.root.after(60, self._apply_pending_layout)

    def _apply_pending_layout(self) -> None:
        self._resize_after = None
        size = getattr(self, "_pending_canvas_size", None)
        if size:
            self._apply_layout(size[0], size[1])

    def _apply_layout(self, width: int, height: int) -> None:
        transform = calculate_layout_transform(width, height)
        if (
            abs(transform.scale - self._layout_scale) < 0.0001
            and abs(transform.offset_x - self._layout_offset_x) < 0.5
            and abs(transform.offset_y - self._layout_offset_y) < 0.5
        ):
            return
        ratio = transform.scale / self._layout_scale if self._layout_scale > 0 else 1.0
        if abs(ratio - 1.0) > 0.0001:
            self.canvas.scale("all", self._layout_offset_x, self._layout_offset_y, ratio, ratio)
        self.canvas.move("all", transform.offset_x - self._layout_offset_x, transform.offset_y - self._layout_offset_y)
        self._layout_scale = transform.scale
        self._layout_offset_x = transform.offset_x
        self._layout_offset_y = transform.offset_y
        for button in self.canvas.deck_buttons:
            button.set_scale(self._layout_scale)
        self.canvas.set_text_scale(self._layout_scale)
        self.canvas.itemconfigure(self.bg_item, image=self._backdrop_for(self.cfg.engine))

    def _design_coords(self, *coords: float) -> Tuple[float, ...]:
        transform = LayoutTransform(self._layout_scale, self._layout_offset_x, self._layout_offset_y)
        mapped: List[float] = []
        for index in range(0, len(coords) - 1, 2):
            x, y = transform.point(coords[index], coords[index + 1])
            mapped.extend((x, y))
        return tuple(mapped)

    def _design_point(self, x: float, y: float) -> Tuple[int, int]:
        transform = LayoutTransform(self._layout_scale, self._layout_offset_x, self._layout_offset_y)
        px, py = transform.point(x, y)
        return (round(px), round(py))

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
        if len(self.activity_log) > 5:
            self.activity_log = self.activity_log[-5:]
        for idx, item_id in enumerate(self.txt_log_lines):
            txt = self.activity_log[idx] if idx < len(self.activity_log) else ""
            col = C_TEXT if idx == len(self.activity_log) - 1 else C_MUTED
            self.canvas.itemconfigure(item_id, text=txt, fill=col)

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

        # Update 3 preset tabs for active engine
        presets = ENGINE_PRESETS[eng]
        for idx, (pkey, pdata) in enumerate(presets.items()):
            btn = self.preset_buttons[idx]
            if self.cfg.preset == pkey:
                btn.set_style(
                    str(pdata["label"]),
                    (24, 38, 56),
                    (30, 50, 72),
                    subtitle=str(pdata["subtitle"]),
                    outline=(*acc, 240),
                    text_color=(255, 255, 255),
                    sub_color=acc,
                )
            else:
                btn.set_style(
                    str(pdata["label"]),
                    (18, 24, 36),
                    (18, 24, 36),
                    subtitle=str(pdata["subtitle"]),
                    outline=(42, 56, 80, 190),
                    text_color=(192, 204, 222),
                    sub_color=(122, 136, 160),
                )

        # Game dir & active profile summary
        self.canvas.itemconfigure(self.txt_game_dir, text=_short_path(self.cfg.game_dir, 40))
        if eng == "nvidia":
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
                    else f"Cache pronto · F3 alterna HUD · Auto-trim a cada {self.cfg.mem_clean_interval_s}s."
                )
                self.canvas.itemconfigure(self.txt_status_hint, text=hint)

        # Keep bottom telemetry bar immediately synchronized on engine/cache changes
        if not game_running and not job_running:
            st_lbl = "CACHE PRÉ-AQUECIDO" if self.cache_status.is_warm else "CACHE AGUARDANDO AQUECIMENTO"
            self.canvas.itemconfigure(self.txt_console_sub, text=st_lbl, fill=hex_col if self.cache_status.is_warm else C_AMBER)
            self.canvas.coords(self.bar_job, *self._design_coords(275, 473, 275 + (480 if self.cache_status.is_warm else 110), 481))
            self.canvas.itemconfigure(self.bar_job, fill=hex_col if self.cache_status.is_warm else C_AMBER)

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
        self.canvas.coords(self.bar_ram, *self._design_coords(729, 145, 729 + ram_w, 153))
        self.canvas.itemconfigure(self.bar_ram, fill=ram_col)
        self.canvas.itemconfigure(self.txt_mem_stats, text=f"Limpezas: {self.trim_count} · Liberado: +{self.trim_freed_total_gib:.1f} GiB")

        game_running = self.game_proc is not None and self.game_proc.poll() is None
        job_running = self.job_proc is not None and self.job_proc.poll() is None
        interval = max(10, int(self.cfg.mem_clean_interval_s))
        elapsed = time.monotonic() - self.last_trim_at
        remaining = max(0, int(round(interval - elapsed)))

        if self.cfg.mem_clean_enabled:
            if game_running:
                ram_under_pressure = pct >= 78 or free_g < 5.0
                if ram_under_pressure:
                    self.canvas.itemconfigure(self.txt_mem_status, text=f"Ativa ({interval}s) · Próxima limpeza em {remaining}s")
                    if elapsed >= interval:
                        self.last_trim_at = time.monotonic()
                        pid = self.game_proc.pid if self.game_proc else None
                        threading.Thread(target=self._run_trim_async, args=([pid] if pid else None, True), daemon=True).start()
                else:
                    self.last_trim_at = time.monotonic()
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
                self.canvas.coords(self.bar_job, *self._design_coords(275, 473, 275 + int(480 * (p.fraction or 0.0)), 481))
            else:
                pulse = (int(time.monotonic() * 4) % 10) / 10.0
                self.canvas.itemconfigure(self.txt_console_sub, text=f"{p.stage} · {p.count} ({p.elapsed_s}s)", fill=C_AMBER)
                sx = 275 + int(340 * pulse)
                self.canvas.coords(self.bar_job, *self._design_coords(sx, 473, sx + 140, 481))
            self.canvas.itemconfigure(self.bar_job, fill=C_AMBER)
        elif game_running and self.game_proc is not None:
            self.canvas.itemconfigure(self.txt_console_title, text="TELEMETRIA DO PROCESSO DO JOGO")
            pram = query_process_ram(self.game_proc.pid)
            sub = f"WS {pram[0]:.1f} GiB · CMT {pram[1]:.1f} GiB · Trim em {remaining}s" if pram else f"PID {self.game_proc.pid} ativo"
            self.canvas.itemconfigure(self.txt_console_sub, text=sub, fill=hex_col)
            frac = 1.0 - (remaining / max(1, interval)) if self.cfg.mem_clean_enabled else 0.0
            self.canvas.coords(self.bar_job, *self._design_coords(275, 473, 275 + int(480 * max(0.0, min(1.0, frac))), 481))
            self.canvas.itemconfigure(self.bar_job, fill=hex_col)
        else:
            self.canvas.itemconfigure(self.txt_console_title, text="CONSOLE DE TELEMETRIA AO VIVO")
            st_lbl = "CACHE PRÉ-AQUECIDO" if self.cache_status.is_warm else "CACHE AGUARDANDO AQUECIMENTO"
            self.canvas.itemconfigure(self.txt_console_sub, text=st_lbl, fill=hex_col if self.cache_status.is_warm else C_AMBER)
            self.canvas.coords(self.bar_job, *self._design_coords(275, 473, 275 + (480 if self.cache_status.is_warm else 110), 481))
            self.canvas.itemconfigure(self.bar_job, fill=hex_col if self.cache_status.is_warm else C_AMBER)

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
                f"• O launcher v{LocalVersion.load().version} já aplica a correção contra o travamento RTX 40/50 (shader 4fb416369fc50b6e + VICTORY_DYNAMIC_SLOTS=262144).\n"
                "• Se o erro voltar durante gameplay (especialmente com DLSS MFG 4x–6x em placa de 12 GB como RTX 5070):\n"
                "  1) Em CONFIGURAÇÕES → Aba 4 (MOTOR), mude 'Relay (Velocidade)' de 2 para 1.\n"
                "  2) Em CONFIGURAÇÕES → Aba 1 (IMAGEM), teste DLSS FG 2x ou 3x (ou 'VRAM para Texturas' em 70%)."
            )
        else:
            cause = (
                f"O jogo encerrou logo ao abrir (código {rc} / 0x{u32:08X}).\n\n"
                "• Confira o detalhe abaixo ou abra launcher\\last-game.log para ver a causa completa."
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

        env = build_victory_env(self.cfg, detected_vram_gib=self.hw.vram_gib, detected_gpu_name=self.hw.gpu_name)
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
            self._log(f"Iniciado [{ENGINE_META[self.cfg.engine]['name']}] PID {self.game_proc.pid} · Auto-trim {self.cfg.mem_clean_interval_s}s.")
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
        env = build_victory_env(self.cfg, detected_vram_gib=self.hw.vram_gib, detected_gpu_name=self.hw.gpu_name)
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
        popup_x, popup_y = self._design_point(240, 588)
        menu.tk_popup(self.root.winfo_rootx() + popup_x, self.root.winfo_rooty() + popup_y)

    def _center_modal(self, width: int, height: int, min_y: int = 8) -> str:
        """Centraliza modais na janela atual, mesmo depois de o usuário redimensioná-la."""
        root_w = max(1, self.root.winfo_width())
        root_h = max(1, self.root.winfo_height())
        px = self.root.winfo_x() + (root_w - width) // 2
        py = max(min_y, self.root.winfo_y() + (root_h - height) // 2)
        return f"{width}x{height}+{max(0, px)}+{py}"

    # ---- 4-Tab Engine-Aware Settings Modal (AconteseNvidia-inspired simple controls) ----

    def open_settings(self, initial_tab: str = "image") -> None:
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return

        eng = self.cfg.engine
        meta = ENGINE_META[eng]
        hex_acc = str(meta["hex"])

        win = tk.Toplevel(self.root)
        self.settings_win = win
        win.title(f"Configurações · {meta['name']}")
        win.configure(bg=C_MODAL)
        win.resizable(False, False)
        win.geometry(self._center_modal(720, 742))
        win.transient(self.root)
        win.grab_set()
        _enable_dark_titlebar(win)

        style = ttk.Style(win)
        style.theme_use("clam")
        style.configure(
            "Deck.TCombobox",
            fieldbackground="#162033",
            background="#1E2D45",
            foreground=C_TEXT,
            darkcolor="#162033",
            lightcolor="#1E2D45",
            bordercolor="#314668",
            arrowcolor=hex_acc,
            padding=4,
        )
        style.map(
            "Deck.TCombobox",
            fieldbackground=[("readonly", "#162033"), ("active", "#1C2A42")],
            foreground=[("readonly", C_TEXT), ("active", "#FFFFFF")],
            selectbackground=[("readonly", "#162033")],
            selectforeground=[("readonly", C_TEXT)],
            background=[("active", "#293E5E")],
        )
        win.option_add("*TCombobox*Listbox.background", "#162033")
        win.option_add("*TCombobox*Listbox.foreground", C_TEXT)
        win.option_add("*TCombobox*Listbox.selectBackground", "#27476E")

        outer = tk.Frame(win, bg=C_MODAL, highlightbackground=hex_acc, highlightthickness=1, padx=20, pady=14)
        outer.pack(fill="both", expand=True, padx=10, pady=10)

        tk.Label(outer, text=f"CONFIGURAÇÕES — {str(meta['name']).upper()}", bg=C_MODAL, fg=hex_acc, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text=f"Modo atual: {meta['tech']} · Cache isolado em {Path(self.cfg.active_cache_dir()).name}",
            bg=C_MODAL,
            fg=C_MUTED,
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(2, 10))

        # Friendly label maps
        vram_lbl = {"auto": "Automático", "6gb": "6 GB Seguro (720p)", "8gb": "8 GB Seguro", "12gb": "12 GB+ Padrão"}
        res_lbl = {"1440": "2560x1440", "1080to1440": "1080p para 1440p", "4k": "3840x2160 (4K)"}
        fps_lbl = {"0": "Sem limite", "30": "30 (do jogo)", "60": "60", "120": "120"}
        tex_room_lbl = {"auto": "Automático", "70": "70%", "80": "80%", "86": "86%", "90": "90%", "92": "92%"}
        leave_lbl = {"perf": "Máximo FPS (RT morto + Calor)", "basic": "Básico (Calor + Desfrag)", "off": "Rodar tudo (mais lento)"}
        port_lbl = {"auto": "Automático", "on": "Ligado (1)", "off": "Desligado (0)"}
        shadow_lbl = {"2": "1024px (Máx FPS)", "1": "1280px (Leve)", "off": "Original"}
        cull_lbl = {"4.5": "Agressivo (4.5 · +FPS)", "2.0": "Moderado (2.0)", "off": "Original"}
        hdd_lbl = {
            "auto": "Automático (HD/SSD)",
            "on": "Forçado ON (Slabs 512K)",
            "off": "Desligado (SSD)",
        }

        def _lod_to_label(lod: str, veh: str) -> str:
            if lod == "0.25":
                return "Turbo (0.25 + Carros)"
            if lod == "0.35":
                return "Equilibrado (0.35)"
            if lod == "0.5":
                return "Leve (0.50)"
            return "Original" if veh == "off" else "Leve (0.50)"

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

        v: Dict[str, tk.StringVar] = {
            "dlss_mode": tk.StringVar(value=self.cfg.dlss_mode),
            "dlss_preset": tk.StringVar(value=self.cfg.dlss_preset),
            "fg_choice": tk.StringVar(value=_fg_to_label(self.cfg.framegen, self.cfg.framegen_mult)),
            "vram_mode": tk.StringVar(value=vram_lbl.get(self.cfg.vram_mode, "Automático")),
            "console": tk.StringVar(value=self.cfg.console),
            "series_x_res": tk.StringVar(value=res_lbl.get(self.cfg.series_x_res, "2560x1440")),
            "fps_max": tk.StringVar(value=fps_lbl.get(self.cfg.fps_max, "60")),
            "texture_room_pct": tk.StringVar(value=tex_room_lbl.get(self.cfg.texture_room_pct, "Automático")),
            # Screen & input
            "fullscreen": tk.StringVar(value="Ligada" if self.cfg.fullscreen else "Desligada"),
            "fps_line": tk.StringVar(value="Ligado" if self.cfg.fps_line else "Desligado"),
            "hud_panel": tk.StringVar(value="Ligado" if self.cfg.hud_panel else "Desligado"),
            "shader_banner": tk.StringVar(value="Ligado" if self.cfg.shader_banner else "Desligado"),
            "mouse_capture": tk.StringVar(value="Ligado" if self.cfg.mouse_capture else "Desligado"),
            "ime_english": tk.StringVar(value="Ligado" if self.cfg.ime_english else "Desligado"),
            "mem_interval": tk.StringVar(value=f"{self.cfg.mem_clean_interval_s}s" if self.cfg.mem_clean_enabled else "Desligada"),
            "warm_jobs": tk.StringVar(value=str(self.cfg.warm_jobs)),
            # Lighting & effects + Hydra stage15 RAGE 9 quality controls (v21)
            "rage_low_shadows": tk.StringVar(value=shadow_lbl.get(self.cfg.rage_low_shadows, "1024px (Máx FPS)")),
            "rage_low_volumetric": tk.StringVar(value="128px Leve (+FPS)" if self.cfg.rage_low_volumetric else "Original"),
            "rage_lod_combo": tk.StringVar(value=_lod_to_label(self.cfg.rage_lod_scale, self.cfg.rage_vehicle_lod)),
            "rage_small_cull": tk.StringVar(value=cull_lbl.get(self.cfg.rage_small_cull, "Moderado (2.0)")),
            "rage_foliage_turbo": tk.StringVar(value="Turbo (+FPS · 6 patches)" if self.cfg.rage_foliage_turbo else "Original"),
            "ambient": tk.StringVar(value="Desligada" if self.cfg.ambient == "off" else self.cfg.ambient),
            "ambient_specular": tk.StringVar(value="Ligado" if self.cfg.ambient_specular else "Desligado"),
            "ambient_air": tk.StringVar(value="Sem limite" if self.cfg.ambient_air == "off" else self.cfg.ambient_air),
            "leave_out_mode": tk.StringVar(value=leave_lbl.get(self.cfg.leave_out_mode, "Máximo FPS (RT morto + Calor)")),
            "early_depth": tk.StringVar(value="Ligado" if self.cfg.early_depth else "Desligado"),
            "water_light": tk.StringVar(value="Ligada" if self.cfg.water_light else "Desligada"),
            "bvh_builder": tk.StringVar(value="Ligado (lento)" if self.cfg.bvh_builder else "Desligado"),
            # Engine, HDD Turbo & CPU
            "hdd_mode": tk.StringVar(value=hdd_lbl.get(self.cfg.hdd_mode, "Automático (HD/SSD)")),
            "fast_cores": tk.StringVar(value="Ligado" if self.cfg.fast_cores else "Desligado"),
            "placed_order": tk.StringVar(value="Ligado" if self.cfg.placed_order else "Desligado"),
            "send_turbo_pack": tk.StringVar(value="Ligado" if self.cfg.send_turbo_pack else "Desligado"),
            "relay_stage": tk.StringVar(value=self.cfg.relay_stage),
            "card_steps_stage": tk.StringVar(value=self.cfg.card_steps_stage),
            "indirect_batch_stage": tk.StringVar(value=self.cfg.indirect_batch_stage),
            "wc_no_back": tk.StringVar(value="Ligado" if self.cfg.wc_no_back else "Desligado"),
            "soft_views": tk.StringVar(value="Ligado" if self.cfg.soft_views else "Desligado"),
            "d3d12_background": tk.StringVar(value="Ligada" if self.cfg.d3d12_background else "Desligada"),
            "port_constants_mode": tk.StringVar(value=port_lbl.get(self.cfg.port_constants_mode, "Automático")),
            "ro_bar_rebar": tk.StringVar(value="Ligado (RTX 40/50)" if self.cfg.ro_bar_rebar else "Desligado (RTX 20/30)"),
            # AMD RDNA2+ & RX 580
            "amd_vram_safe": tk.StringVar(value="Ligado (8GB)" if self.cfg.amd_vram_safe else "Desligado (12GB+)"),
            "rx580_fsr": tk.StringVar(value=self.cfg.rx580_fsr),
            "rx580_output": tk.StringVar(value=self.cfg.rx580_output),
            "rx580_mip_drop": tk.StringVar(value=str(self.cfg.rx580_mip_drop)),
            "rx580_audio_off": tk.StringVar(value="Desligado (+FPS)" if self.cfg.rx580_audio_off else "Ligado"),
            "rx580_force_fallback": tk.StringVar(value="Forçado (Sem Mesh)" if self.cfg.rx580_force_fallback else "Automático"),
            "rx580_quality_cut": tk.StringVar(value="Ativado (+FPS / Anti-Trava)" if self.cfg.rx580_quality_cut else "Desligado (Original)"),
            "rx580_sun_shadow": tk.StringVar(value="Ligadas" if self.cfg.rx580_sun_shadow else "Desligadas (+FPS)"),
            "custom_exe": tk.StringVar(value=getattr(self.cfg, _active_exe_attr())),
        }

        # Tab definitions
        if eng == "nvidia":
            tab_image = [
                ("DLSS (Upscaling)", "Performance + Preset K entrega 1080p nítido com folga.", "dlss_mode", ["performance", "ultraperformance", "balanced", "quality", "dlaa", "off"]),
                ("Modelo DLSS", "K = Transformer v1 (nítido e leve em RTX 20/30/40/50).", "dlss_preset", ["k", "j", "m", "l", "e", "auto"]),
                ("Geração de Quadros", "FSR 3 (2x) em RTX 20/30; DLSS 2x (RTX 40) até 6x (RTX 50).", "fg_choice", ["Desligada", "FSR 3 (2x)", "DLSS 2x", "DLSS 3x", "DLSS 4x", "DLSS 5x", "DLSS 6x"]),
                ("Orçamento de VRAM", "Auto aplica 6 GB Seguro na RTX 2060 e 12 GB+ na RTX 3060/5070.", "vram_mode", ["Automático", "6 GB Seguro (720p)", "8 GB Seguro", "12 GB+ Padrão"]),
                ("VRAM para Texturas", "Automático usa 86% (ou 80% com Frame Gen ligado).", "texture_room_pct", ["Automático", "70%", "80%", "86%", "90%", "92%"]),
                ("Perfil do Console", "Series S é mais leve e rápido; Series X tem mais detalhes.", "console", ["series-s", "series-x"]),
                ("Resolução Series X", "Válido apenas quando o Perfil do Console está em Series X.", "series_x_res", ["2560x1440", "1080p para 1440p", "3840x2160 (4K)"]),
                ("Limite de FPS", "Sem limite libera FPS máximo; 60/120 estabiliza frametime.", "fps_max", ["Sem limite", "120", "60", "30 (do jogo)"]),
            ]
        elif eng == "amd_rdna":
            tab_image = [
                ("Modo VRAM Segura (8 GB)", "Reduz buffers/resolução para RX 6600 / RX 7600 8 GB.", "amd_vram_safe", ["Desligado (12GB+)", "Ligado (8GB)"]),
                ("Geração de Quadros (FSR 3)", "FSR 3 dobra o FPS exibido em placas AMD RDNA2/3/4.", "fg_choice", ["Desligada", "FSR 3 (2x)"]),
                ("VRAM para Texturas", "Automático usa 86% (ou 80% com Frame Gen ligado).", "texture_room_pct", ["Automático", "70%", "80%", "86%", "90%", "92%"]),
                ("Perfil do Console", "Series S recomendado para maior FPS em 6–8 núcleos.", "console", ["series-s", "series-x"]),
                ("Resolução Series X", "Válido apenas no perfil Series X.", "series_x_res", ["2560x1440", "1080p para 1440p", "3840x2160 (4K)"]),
                ("Limite de FPS", "Sem limite libera FPS máximo; 60/120 evita picos no menu.", "fps_max", ["Sem limite", "120", "60", "30 (do jogo)"]),
            ]
        else:
            tab_image = [
                ("Resolução RX 580", "1280x720 é o mais estável em 8 GB VRAM.", "rx580_output", ["1280x720", "1600x900", "1920x1080"]),
                ("Otimizações RX 580 (Anti-Trava)", "Patches de LOD/água/árvores do run_rx580.ps1 (+FPS, evita travar).", "rx580_quality_cut", ["Ativado (+FPS / Anti-Trava)", "Desligado (Original)"]),
                ("Sombras do Sol (RX 580)", "Desligadas economizam muita GPU e VRAM na RX 580 8 GB.", "rx580_sun_shadow", ["Desligadas (+FPS)", "Ligadas"]),
                ("AMD FidelityFX FSR", "Recomendado ultra-performance ou performance na RX 580.", "rx580_fsr", ["ultra-performance", "performance", "off"]),
                ("Texture Mip Drop", "2 economiza bastante VRAM em 8 GB (0 = full).", "rx580_mip_drop", ["2", "1", "0", "3"]),
                ("Áudio no Modo RX 580", "Desligar áudio alivia CPU durante carregamento e gameplay.", "rx580_audio_off", ["Desligado (+FPS)", "Ligado"]),
                ("Emulação Mesh (Sem Mesh)", "Força Compute+VS para Polaris/Vega/RDNA1/GTX 10.", "rx580_force_fallback", ["Forçado (Sem Mesh)", "Automático"]),
                ("Perfil do Console", "Series S obrigatório para caber em 8 GB VRAM.", "console", ["series-s", "series-x"]),
            ]

        tab_screen = [
            ("Tela Cheia (Sem Borda)", "Inicia o jogo direto em tela cheia sem bordas.", "fullscreen", ["Desligada", "Ligada"]),
            ("FPS no Topo", "Barra compacta de FPS no topo da tela.", "fps_line", ["Ligado", "Desligado"]),
            ("Painel Completo (F3)", "Telemetria completa: frametime, GPU, VRAM, CPU por núcleo e RAM.", "hud_panel", ["Ligado", "Desligado"]),
            ("Banner de Shaders", "Aviso automático no topo central durante compilação de shaders.", "shader_banner", ["Ligado", "Desligado"]),
            ("Capturar o Mouse", "Trava o cursor na janela do jogo ao usar mouse/teclado.", "mouse_capture", ["Desligado", "Ligado"]),
            ("Teclado em Inglês (IME)", "Evita conflitos de acentuação ABNT2 no input do jogo.", "ime_english", ["Desligado", "Ligado"]),
            ("Limpeza Automática de RAM", "Executa EmptyWorkingSet quando o uso de RAM passa de 78%.", "mem_interval", ["40s", "20s", "30s", "60s", "Desligada"]),
            ("Processos no Warm", "4 processos para 16–24 GB RAM; 6–8 para 32 GB+ RAM.", "warm_jobs", ["2", "4", "6", "8"]),
        ]

        tab_light = [
            ("Sombras RAGE 9 (Hydra)", "Reduz atlas de sombra na engine (+FPS, visual limpo na v21).", "rage_low_shadows", ["1024px (Máx FPS)", "1280px (Leve)", "Original"]),
            ("Nuvens / Névoa RAGE 9", "Reduz malha volumétrica para 128px na engine (+FPS e -VRAM).", "rage_low_volumetric", ["128px Leve (+FPS)", "Original"]),
            ("Escala LOD + Veículos", "Ajusta LOD de cenário e carros na engine (+15–22% FPS na v21).", "rage_lod_combo", ["Turbo (0.25 + Carros)", "Equilibrado (0.35)", "Leve (0.50)", "Original"]),
            ("Descarte de Objetos (Cull)", "Moderado (2.0) preserva missões; Agressivo (4.5) dá mais FPS.", "rage_small_cull", ["Agressivo (4.5 · +FPS)", "Moderado (2.0)", "Original"]),
            ("Vegetação / Tesselação RAGE 9", "6 patches Hydra: árvores, grama, volumetria, tesselação e sombras extras.", "rage_foliage_turbo", ["Turbo (+FPS · 6 patches)", "Original"]),
            ("Estimativa de Luz (Ambient)", "Iluminação indireta sem o ray tracing pesado do jogo.", "ambient", ["0.8", "1.0", "0.6", "0.5", "Desligada"]),
            ("Estimativa de Reflexos", "Reflexos aproximados (pode alterar cores em alguns carros).", "ambient_specular", ["Desligado", "Ligado"]),
            ("Limite da Névoa (Air)", "Controla a intensidade máxima da névoa atmosférica.", "ambient_air", ["1.5", "1.0", "2.0", "Sem limite"]),
            ("Pular Passes Pesados", "Deixa fora distorção de calor, desfragmentação e RT morto (+FPS).", "leave_out_mode", ["Máximo FPS (RT morto + Calor)", "Básico (Calor + Desfrag)", "Rodar tudo (mais lento)"]),
            ("Profundidade Antecipada", "Early Depth Test mantém descarte rápido de pixels ocultos.", "early_depth", ["Ligado", "Desligado"]),
            ("Luz na Água", "Ligada pode deixar a água verde com blocos escuros.", "water_light", ["Desligada", "Ligada"]),
            ("Ray Tracing (BVH Builder)", "Experimental: muito pesado e pode causar falhas visuais.", "bvh_builder", ["Desligado", "Ligado (lento)"]),
        ]

        tab_engine = [
            ("Modo HD Mecânico (150 MB/s)", "Slabs 512 KB + C-SCAN 128 + 1 I/O + Cache SSD Híbrido (evita travar em HD).", "hdd_mode", ["Automático (HD/SSD)", "Forçado ON (Slabs 512K)", "Desligado (SSD)"]),
            ("Núcleos Rápidos (P-Cores)", "FAST_CORES=1 evita que o jogo rode nos E-cores lentos (i5/i7/i9).", "fast_cores", ["Ligado", "Desligado"]),
            ("Ordem Otimizada (Placed)", "PLACED_ORDER=1 melhora o ordenamento de recursos na GPU.", "placed_order", ["Ligado", "Desligado"]),
            ("Pacote Turbo v21 (CPU + Stack9)", "SWEEP/BURY/QUEUE + CARD_ALL + UAV_FOLD + WAIT_SHARE + MAP_ONCE + UNIFIED_BACK.", "send_turbo_pack", ["Ligado", "Desligado"]),
            ("Relay (Velocidade)", "2 = máximo paralelismo de cópia/envio; 1 = mais conservador.", "relay_stage", ["2", "1", "0"]),
            ("Passos na Placa (Card Steps)", "2 = modo rápido na GPU; 0 = fallback se houver esticamento.", "card_steps_stage", ["2", "1", "0"]),
            ("Lote de Indiretos", "Agrupa clamps indiretos reduzindo chamadas de CPU.", "indirect_batch_stage", ["2", "1", "0"]),
            ("Pular Cópias Grandes (WC)", "Mantém escritas grandes write-combined direto na GPU.", "wc_no_back", ["Ligado", "Desligado"]),
            ("Views Leves (Soft Views)", "Views leves evitam travadas nos cortes de câmera.", "soft_views", ["Ligado", "Desligado"]),
            ("Compilação D3D12 em 2º Plano", "Desligada (0) evita engasgos durante gameplay.", "d3d12_background", ["Desligada", "Ligada"]),
            ("Constantes no Lugar", "Automático: 0 em RTX Ampere, 1 em AMD RDNA.", "port_constants_mode", ["Automático", "Ligado (1)", "Desligado (0)"]),
            ("ReBAR RO (PCIe 4/5)", "VICTORY_RO_BAR=1 para RTX 40/50 com ReBAR; desligado em RTX 20/30.", "ro_bar_rebar", ["Desligado (RTX 20/30)", "Ligado (RTX 40/50)"]),
        ]

        # Tab bar + pinned footer + flexible tab content host
        tab_bar = tk.Frame(outer, bg=C_MODAL)
        tab_bar.pack(fill="x", pady=(0, 8))
        footer = tk.Frame(outer, bg=C_MODAL)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        content_host = tk.Frame(outer, bg=C_MODAL)
        content_host.pack(fill="both", expand=True)

        tabs_meta = [
            ("image", "1. IMAGEM", tab_image),
            ("screen", "2. TELA E CONTROLES", tab_screen),
            ("light", "3. LUZ E EFEITOS", tab_light),
            ("engine", "4. MOTOR", tab_engine),
        ]
        tab_buttons: Dict[str, tk.Button] = {}
        tab_frames: Dict[str, tk.Frame] = {}

        lbl_custom_exe: Optional[tk.Label] = None

        for tkey, tlabel, trows in tabs_meta:
            tf = tk.Frame(content_host, bg=C_MODAL)
            tab_frames[tkey] = tf
            row_pady = 1 if len(trows) >= 9 else 3
            for title, hint, vkey, options in trows:
                r = tk.Frame(tf, bg=C_MODAL)
                r.pack(fill="x", pady=row_pady)
                left = tk.Frame(r, bg=C_MODAL)
                left.pack(side="left", fill="x", expand=True)
                tk.Label(left, text=title, bg=C_MODAL, fg=C_TEXT, font=("Segoe UI", 9, "bold")).pack(anchor="w")
                tk.Label(left, text=hint, bg=C_MODAL, fg=C_MUTED, font=("Segoe UI", 7)).pack(anchor="w")
                ttk.Combobox(r, textvariable=v[vkey], values=options, state="readonly", width=29, style="Deck.TCombobox").pack(side="right", padx=(10, 0))

            if tkey == "engine":
                bf = tk.Frame(tf, bg="#131B2A", highlightbackground="#293A56", highlightthickness=1, padx=10, pady=5)
                bf.pack(fill="x", pady=(6, 0))
                tk.Label(
                    bf,
                    text="MOTOR CUSTOMIZADO OPCIONAL (ex: victory.exe, AconteseNvidia ou RAZDA4A_XEN — NÃO escolha game_scarlett_master.exe)",
                    bg="#131B2A",
                    fg=C_MUTED,
                    font=("Segoe UI", 7, "bold"),
                ).pack(anchor="w")
                lbl_custom_exe = tk.Label(bf, text=_short_path(v["custom_exe"].get(), 62), bg="#131B2A", fg=C_TEXT, font=("Consolas", 8))
                lbl_custom_exe.pack(side="left", pady=(2, 0))

                def pick_custom_exe() -> None:
                    p = filedialog.askopenfilename(title="Escolher motor (victory.exe / victory-rx580.exe / RAZDA4A_XEN.exe)", filetypes=[("Executável", "*.exe")], parent=win)
                    if not p:
                        return
                    if Path(p).name.lower() == "game_scarlett_master.exe":
                        self.cfg.game_dir = str(Path(p).parent)
                        self.cfg.save()
                        self._log(f"Pasta do jogo configurada automaticamente: {_short_path(self.cfg.game_dir, 36)}")
                        self._refresh_ui()
                        messagebox.showinfo(
                            "Pasta do jogo configurada!",
                            f"Você escolheu game_scarlett_master.exe (o executável do jogo).\n\n"
                            f"A pasta do GTA VI foi configurada automaticamente para:\n{self.cfg.game_dir}\n\n"
                            "O motor continuou apontando para o emulador.",
                            parent=win,
                        )
                        return
                    v["custom_exe"].set(p)
                    if lbl_custom_exe is not None:
                        lbl_custom_exe.configure(text=_short_path(p, 62))

                tk.Button(
                    bf, text="TROCAR MOTOR", bg="#24334C", fg=C_TEXT, relief="flat", padx=10, pady=3, font=("Segoe UI", 8, "bold"), cursor="hand2", command=pick_custom_exe
                ).pack(side="right")

        def select_tab(active_key: str) -> None:
            for k, f in tab_frames.items():
                f.pack_forget()
            tab_frames[active_key].pack(fill="both", expand=True)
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
                padx=12,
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
            v["dlss_mode"].set(fresh.dlss_mode)
            v["dlss_preset"].set(fresh.dlss_preset)
            v["fg_choice"].set(_fg_to_label(fresh.framegen, fresh.framegen_mult))
            v["vram_mode"].set("Automático")
            v["console"].set(fresh.console)
            v["series_x_res"].set(res_lbl[fresh.series_x_res])
            v["fps_max"].set(fps_lbl[fresh.fps_max])
            v["texture_room_pct"].set("Automático")
            v["fullscreen"].set("Desligada")
            v["fps_line"].set("Ligado")
            v["hud_panel"].set("Ligado")
            v["shader_banner"].set("Ligado")
            v["mouse_capture"].set("Desligado")
            v["ime_english"].set("Desligado")
            v["mem_interval"].set("40s")
            v["warm_jobs"].set("4")
            v["rage_low_shadows"].set(shadow_lbl[fresh.rage_low_shadows])
            v["rage_low_volumetric"].set("128px Leve (+FPS)" if fresh.rage_low_volumetric else "Original")
            v["rage_lod_combo"].set(_lod_to_label(fresh.rage_lod_scale, fresh.rage_vehicle_lod))
            v["rage_small_cull"].set(cull_lbl[fresh.rage_small_cull])
            v["rage_foliage_turbo"].set("Turbo (+FPS · 6 patches)" if fresh.rage_foliage_turbo else "Original")
            v["ambient"].set(fresh.ambient)
            v["ambient_specular"].set("Desligado")
            v["ambient_air"].set(fresh.ambient_air)
            v["leave_out_mode"].set(leave_lbl[fresh.leave_out_mode])
            v["early_depth"].set("Ligado")
            v["water_light"].set("Desligada")
            v["bvh_builder"].set("Desligado")
            v["hdd_mode"].set(hdd_lbl[fresh.hdd_mode])
            v["fast_cores"].set("Ligado")
            v["placed_order"].set("Ligado")
            v["send_turbo_pack"].set("Ligado")
            v["relay_stage"].set("2")
            v["card_steps_stage"].set("2")
            v["indirect_batch_stage"].set("2")
            v["wc_no_back"].set("Ligado")
            v["soft_views"].set("Ligado")
            v["d3d12_background"].set("Desligada")
            v["port_constants_mode"].set("Automático")
            v["ro_bar_rebar"].set("Desligado (RTX 20/30)")
            v["amd_vram_safe"].set("Desligado (12GB+)")
            v["rx580_fsr"].set(fresh.rx580_fsr)
            v["rx580_output"].set(fresh.rx580_output)
            v["rx580_mip_drop"].set(str(fresh.rx580_mip_drop))
            v["rx580_audio_off"].set("Desligado (+FPS)")
            v["rx580_force_fallback"].set("Forçado (Sem Mesh)")
            v["rx580_quality_cut"].set("Ativado (+FPS / Anti-Trava)")
            v["rx580_sun_shadow"].set("Desligadas (+FPS)")
            v["custom_exe"].set(getattr(fresh, _active_exe_attr()))
            if lbl_custom_exe is not None:
                lbl_custom_exe.configure(text=_short_path(v["custom_exe"].get(), 62))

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
            vram_rev = {val: k for k, val in vram_lbl.items()}
            res_rev = {val: k for k, val in res_lbl.items()}
            fps_rev = {val: k for k, val in fps_lbl.items()}
            tex_rev = {val: k for k, val in tex_room_lbl.items()}
            leave_rev = {val: k for k, val in leave_lbl.items()}
            port_rev = {val: k for k, val in port_lbl.items()}
            shadow_rev = {val: k for k, val in shadow_lbl.items()}
            cull_rev = {val: k for k, val in cull_lbl.items()}
            hdd_rev = {val: k for k, val in hdd_lbl.items()}

            self.cfg.dlss_mode = v["dlss_mode"].get()
            self.cfg.dlss_preset = v["dlss_preset"].get()
            fg_str = v["fg_choice"].get()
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

            self.cfg.vram_mode = vram_rev.get(v["vram_mode"].get(), "auto")
            self.cfg.console = v["console"].get()
            self.cfg.series_x_res = res_rev.get(v["series_x_res"].get(), "1440")
            self.cfg.fps_max = fps_rev.get(v["fps_max"].get(), "60")
            self.cfg.texture_room_pct = tex_rev.get(v["texture_room_pct"].get(), "auto")

            self.cfg.fullscreen = v["fullscreen"].get() == "Ligada"
            self.cfg.fps_line = v["fps_line"].get() == "Ligado"
            self.cfg.hud_panel = v["hud_panel"].get() == "Ligado"
            self.cfg.shader_banner = v["shader_banner"].get() == "Ligado"
            self.cfg.mouse_capture = v["mouse_capture"].get() == "Ligado"
            self.cfg.ime_english = v["ime_english"].get() == "Ligado"

            self.cfg.rage_low_shadows = shadow_rev.get(v["rage_low_shadows"].get(), "2")
            self.cfg.rage_low_volumetric = v["rage_low_volumetric"].get().startswith("128px")
            lod_choice = v["rage_lod_combo"].get()
            if lod_choice.startswith("Turbo"):
                self.cfg.rage_lod_scale = "0.25"
                self.cfg.rage_vehicle_lod = "2.0"
            elif lod_choice.startswith("Equilibrado"):
                self.cfg.rage_lod_scale = "0.35"
                self.cfg.rage_vehicle_lod = "1.0"
            elif lod_choice.startswith("Leve"):
                self.cfg.rage_lod_scale = "0.5"
                self.cfg.rage_vehicle_lod = "1.0"
            else:
                self.cfg.rage_lod_scale = "off"
                self.cfg.rage_vehicle_lod = "off"
            self.cfg.rage_small_cull = cull_rev.get(v["rage_small_cull"].get(), "2.0")
            self.cfg.rage_foliage_turbo = v["rage_foliage_turbo"].get().startswith("Turbo")

            amb_val = v["ambient"].get()
            self.cfg.ambient = "off" if amb_val == "Desligada" else amb_val
            self.cfg.ambient_specular = v["ambient_specular"].get() == "Ligado"
            air_val = v["ambient_air"].get()
            self.cfg.ambient_air = "off" if air_val == "Sem limite" else air_val
            self.cfg.leave_out_mode = leave_rev.get(v["leave_out_mode"].get(), "perf")
            self.cfg.early_depth = v["early_depth"].get() == "Ligado"
            self.cfg.water_light = v["water_light"].get() == "Ligada"
            self.cfg.bvh_builder = v["bvh_builder"].get().startswith("Ligado")

            self.cfg.hdd_mode = hdd_rev.get(v["hdd_mode"].get(), "auto")
            self.cfg.fast_cores = v["fast_cores"].get() == "Ligado"
            self.cfg.placed_order = v["placed_order"].get() == "Ligado"
            self.cfg.send_turbo_pack = v["send_turbo_pack"].get() == "Ligado"
            self.cfg.relay_stage = v["relay_stage"].get()
            self.cfg.card_steps_stage = v["card_steps_stage"].get()
            self.cfg.indirect_batch_stage = v["indirect_batch_stage"].get()
            self.cfg.wc_no_back = v["wc_no_back"].get() == "Ligado"
            self.cfg.soft_views = v["soft_views"].get() == "Ligado"
            self.cfg.d3d12_background = v["d3d12_background"].get() == "Ligada"
            self.cfg.port_constants_mode = port_rev.get(v["port_constants_mode"].get(), "auto")
            self.cfg.ro_bar_rebar = v["ro_bar_rebar"].get().startswith("Ligado")

            self.cfg.amd_vram_safe = v["amd_vram_safe"].get().startswith("Ligado")
            self.cfg.rx580_fsr = v["rx580_fsr"].get()
            self.cfg.rx580_output = v["rx580_output"].get()
            self.cfg.rx580_mip_drop = int(v["rx580_mip_drop"].get())
            self.cfg.rx580_audio_off = v["rx580_audio_off"].get().startswith("Desligado")
            self.cfg.rx580_force_fallback = v["rx580_force_fallback"].get().startswith("Forçado")
            self.cfg.rx580_quality_cut = v["rx580_quality_cut"].get().startswith("Ativado")
            self.cfg.rx580_sun_shadow = v["rx580_sun_shadow"].get() == "Ligadas"
            setattr(self.cfg, _active_exe_attr(), v["custom_exe"].get())

            mi = v["mem_interval"].get()
            if mi == "Desligada":
                self.cfg.mem_clean_enabled = False
            else:
                self.cfg.mem_clean_enabled = True
                self.cfg.mem_clean_interval_s = int(mi.rstrip("s"))
            self.cfg.warm_jobs = int(v["warm_jobs"].get())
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
        win.geometry(self._center_modal(660, 485, min_y=12))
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
        tk.Label(tok_row, text="Token GitHub (opcional; use VICTORY_GITHUB_TOKEN para persistir):", bg=C_MODAL, fg=C_MUTED, font=("Segoe UI", 8)).pack(side="left")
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
        win.geometry(self._center_modal(680, 622, min_y=12))
        win.transient(self.root)
        win.grab_set()
        _enable_dark_titlebar(win)

        outer = tk.Frame(win, bg=C_MODAL, highlightbackground=hex_acc, highlightthickness=1, padx=22, pady=15)
        outer.pack(fill="both", expand=True, padx=10, pady=10)

        tk.Label(outer, text="BAIXAR E VERIFICAR DEPENDÊNCIAS", bg=C_MODAL, fg=hex_acc, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="Baixa os runtimes oficiais (v21 / RX 580) e SDKs (Direct3D 12, NVIDIA DLSS, AMD FidelityFX) em 1 clique.",
            bg=C_MODAL,
            fg=C_MUTED,
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(2, 10))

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
            root.after(200, step2)

        def step2() -> None:
            _capture_window_png(root, out_dir / "deck-nvidia.png")
            app._select_engine("amd_rx580")
            root.after(200, step3)

        def step3() -> None:
            _capture_window_png(root, out_dir / "deck-rx580.png")
            app.open_settings()
            root.after(250, step4)

        def step4() -> None:
            if app.settings_win is not None:
                _capture_window_png(app.settings_win, out_dir / "deck-config-rx580.png")
                app.settings_win.destroy()
            app._select_engine("nvidia")
            app.open_settings(initial_tab="engine")
            root.after(250, step4b)

        def step4b() -> None:
            if app.settings_win is not None:
                _capture_window_png(app.settings_win, out_dir / "deck-config-motor.png")
                app.settings_win.destroy()
            app.open_settings(initial_tab="light")
            root.after(250, step4c)

        def step4c() -> None:
            if app.settings_win is not None:
                _capture_window_png(app.settings_win, out_dir / "deck-config-luz.png")
                app.settings_win.destroy()
            app.open_updates()
            root.after(250, step5)

        def step5() -> None:
            if app.updates_win is not None:
                _capture_window_png(app.updates_win, out_dir / "deck-updates.png")
                app.updates_win.destroy()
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
