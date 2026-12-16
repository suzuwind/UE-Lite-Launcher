"""Dark-jade glassmorphism Tkinter GUI for UE Light Launcher."""

from __future__ import annotations

import ctypes
import datetime
import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional, Tuple

from engine_matcher import EngineMatch, apply_engine_association, match_engine_for_project
from fast_preview import FastPreviewWindow
from launcher_config import (
    DEFAULT_CONFIG_PATH,
    LauncherConfig,
    discover_default_scan_roots,
    load_config,
    save_config,
)
from ue_optimizer import (
    apply_shader_thread_limit,
    clean_ddc_directory,
    compute_shader_thread_plan,
    format_bytes,
    get_ddc_stats,
    get_memory_status,
    get_version_ddc_tag,
    prepare_versioned_ddc_env,
    purge_ddc_trash,
    restore_ddc_backup,
    validate_ddc_clean_target,
)
from ue_runner import (
    HOTKEY_PRESETS,
    LaunchOptions,
    MonitorInfo,
    MouseReleaseHotkeyListener,
    build_launch_command,
    format_command_preview,
    get_monitors,
    launch_ue_process,
    parse_hotkey_spec,
    parse_resolution,
    release_mouse_from_foreground_ue,
    trim_process_memory,
)
from ue_scanner import (
    UEEngine,
    UEProject,
    inspect_engine_dir,
    normalize_path,
    parse_uproject,
    register_engine_in_hkcu,
    scan_engines,
    scan_projects,
)


# Warm Rose-Blush & Burgundy-Wine Palette (图一主体配色)
COLORS = {
    "bg_root": "#F9EFF2",           # 柔雾浅粉白底色
    "bg_panel": "#FDFBFC",          # 暖白磨砂面板
    "bg_sidebar": "#FDFBFC",        # 左侧纯洁暖白栏
    "bg_card": "#FFFFFF",           # 纯白卡片
    "bg_card_hover": "#FCF5F7",     # 悬停淡樱粉
    "bg_card_selected": "#FBEBEF",  # 选中态浅玫瑰高亮
    "bg_input": "#FFFFFF",          # 干净白底输入框
    "glass_highlight": "#FFFFFF",   # 顶部白色高光边
    "glass_shadow": "#EFE0E5",      # 柔和浅粉投影
    "border": "#EBD8DE",            # 浅玫瑰细边框
    "border_active": "#8C1D3A",     # 选中态酒红边框
    "text_primary": "#1F181B",      # 深炭主文字
    "text_secondary": "#5E4D53",    # 暖灰紫次级文字
    "text_muted": "#8C7880",        # 柔灰紫辅助文字
    "accent": "#8C1D3A",            # 主按钮：酒红勃艮第
    "accent_hover": "#70152D",      # 按钮悬停：深酒红
    "accent_text": "#FFFFFF",       # 主按钮反白文字
    "accent_soft": "#FCECF0",       # 浅粉激活胶囊底色
    "emerald": "#1D6F57",           # 柔和薄荷绿（官方/精确匹配/全屏预览）
    "emerald_bg": "#E0F2EC",
    "cyan": "#9D2446",              # 玫瑰红（智能识别/UE 5.x）
    "cyan_bg": "#FCEBEF",
    "amber": "#B45309",             # 暖琥珀（UE 4.x / 跨版本警告）
    "amber_bg": "#FEF3C7",
    "purple": "#4B5563",            # 冷灰蓝（蓝图/GUID标签）
    "purple_bg": "#EEF2F7",
    "danger": "#B91C1C",
    "danger_bg": "#FEE2E2",
}

FONT_FAMILY = "Microsoft YaHei UI"
MONO_FONT = "Consolas"

RESOLUTION_PRESETS = [
    "1280x720 (默认)",
    "1600x900",
    "1920x1080",
    "2560x1440",
    "3840x2160",
    "桌面分辨率",
    "自定义",
]

ADAPTATION_POLICIES = [
    ("smart_compatible", "智能兼容优先 (推荐)"),
    ("latest_first", "最新引擎优先"),
    ("exact_only", "仅精确匹配"),
]


def _get_resource_path(rel_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel_path


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _apply_windows_glass_frame(window: tk.Misc) -> None:
    """Apply Windows 11 warm-blush light titlebar tint without layered alpha memory overhead."""
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        dwmapi = ctypes.windll.dwmapi
        dark_mode = ctypes.c_int(0)
        corner_round = ctypes.c_int(2)
        caption_color = ctypes.c_int(0x00FCFBFD)  # COLORREF 0x00BBGGRR for #FDFBFC
        border_color = ctypes.c_int(0x00DED8EB)   # COLORREF 0x00BBGGRR for #EBD8DE
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode))
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner_round), ctypes.sizeof(corner_round))
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_color), ctypes.sizeof(border_color))
    except Exception:
        pass


def _version_badge_colors(version_label: str) -> Tuple[str, str]:
    low = version_label.lower()
    if "5.8" in low or "5.7" in low or "5.6" in low:
        return COLORS["emerald"], COLORS["emerald_bg"]
    if "5.4" in low or "5.5" in low or "5." in low:
        return COLORS["cyan"], COLORS["cyan_bg"]
    if "4." in low:
        return COLORS["amber"], COLORS["amber_bg"]
    return COLORS["purple"], COLORS["purple_bg"]


def _match_badge_colors(match: EngineMatch) -> Tuple[str, str]:
    if match.confidence == "exact":
        return COLORS["emerald"], COLORS["emerald_bg"]
    if match.confidence == "manual":
        return COLORS["purple"], COLORS["purple_bg"]
    if match.confidence == "adapted":
        return COLORS["cyan"], COLORS["cyan_bg"]
    if match.confidence == "warning":
        return COLORS["amber"], COLORS["amber_bg"]
    return COLORS["danger"], COLORS["danger_bg"]


class UELauncherApp:
    """Main desktop GUI controller for UE Light Launcher."""

    def __init__(self, root: tk.Tk, config_path: Path = DEFAULT_CONFIG_PATH) -> None:
        self.root = root
        self.config_path = config_path
        self.cfg: LauncherConfig = load_config(config_path)

        self.engines: List[UEEngine] = []
        self.projects: List[UEProject] = []
        self.matches: Dict[str, EngineMatch] = {}
        self.monitors: List[MonitorInfo] = get_monitors()

        self.selected_project_key: Optional[str] = None
        self.active_version_filter: str = "ALL"
        self.is_scanning: bool = False
        self._thumb_cache: Dict[str, tk.PhotoImage] = {}
        self._card_refs: Dict[str, Tuple[tk.Frame, List[tk.Widget]]] = {}
        self._trim_after_id: Optional[str] = None
        self._toast_frame: Optional[tk.Frame] = None
        self._toast_after_id: Optional[str] = None

        # Tk Variables
        self.search_var = tk.StringVar()
        self.group_by_var = tk.BooleanVar(value=self.cfg.group_by_version)
        self.version_axis_var = tk.StringVar(value=self.cfg.version_axis)
        self.window_mode_var = tk.StringVar(value=self.cfg.window_mode)
        self.resolution_var = tk.StringVar(value=self._initial_res_label())
        self.custom_w_var = tk.StringVar(value=str(self.cfg.custom_width))
        self.custom_h_var = tk.StringVar(value=str(self.cfg.custom_height))
        self.monitor_var = tk.StringVar()
        self.mouse_free_var = tk.BooleanVar(value=self.cfg.mouse_free)
        self.mouse_release_key_var = tk.StringVar(value=self.cfg.mouse_release_key or "F8")
        self._mouse_hotkey_listener = MouseReleaseHotkeyListener(self._on_global_mouse_release_hotkey)
        self.extra_args_var = tk.StringVar(value=self.cfg.extra_args)
        self.override_engine_var = tk.StringVar(value="自动适配 (推荐)")
        self.policy_var = tk.StringVar(value=self.cfg.adaptation_policy)
        self.preview_mode_var = tk.StringVar(value=self.cfg.preview_mode)
        self.minimize_on_launch_var = tk.BooleanVar(value=self.cfg.minimize_on_launch)
        self.sidebar_filter_var = tk.StringVar(value=self.cfg.sidebar_filter)
        self.memory_protection_var = tk.BooleanVar(value=self.cfg.memory_protection)
        self.shared_ddc_var = tk.StringVar(value=self._format_ddc_label())
        self.status_var = tk.StringVar(value="准备就绪，正在扫描本地 UE 引擎与项目...")

        self._configure_window()
        self._configure_styles()
        self._build_layout()
        self._bind_events()

        self.root.after(40, lambda: _apply_windows_glass_frame(self.root))
        self.root.after(80, self.start_scan)
        self.root.after(140, lambda: self._register_mouse_hotkey(show_toast_on_err=False))

    def _format_mouse_top_label(self) -> str:
        key = (self.cfg.mouse_release_key or "F8").strip()
        return f"点击锁画面 ({key}呼出)"

    def _format_ddc_label(self) -> str:
        raw = self.cfg.shared_ddc_dir.strip()
        if not raw:
            return "共享 DDC: 未设置 (点击选择)"
        return f"共享 DDC: {raw}"

    def _initial_res_label(self) -> str:
        if self.cfg.resolution == "1280x720":
            return "1280x720 (默认)"
        if self.cfg.resolution in RESOLUTION_PRESETS:
            return self.cfg.resolution
        return "1280x720 (默认)"

    def _configure_window(self) -> None:
        self.root.title("Lite Launcher")
        self.root.configure(bg=COLORS["bg_root"])
        icon_path = _get_resource_path("assets/app_icon.ico")
        if icon_path.is_file():
            try:
                self.root.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass
        width, height = 1320, 810
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x = max(20, (screen_w - width) // 2)
        y = max(20, (screen_h - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(1060, 660)

    def _configure_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "Glass.TCombobox",
            fieldbackground=COLORS["bg_input"],
            background=COLORS["accent_soft"],
            foreground=COLORS["text_primary"],
            arrowcolor=COLORS["emerald"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["glass_highlight"],
            darkcolor=COLORS["bg_root"],
            padding=4,
        )
        style.map(
            "Glass.TCombobox",
            fieldbackground=[("readonly", COLORS["bg_input"])],
            foreground=[("readonly", COLORS["text_primary"])],
            selectbackground=[("readonly", COLORS["accent_soft"])],
            selectforeground=[("readonly", COLORS["text_primary"])],
        )
        style.configure(
            "Vertical.TScrollbar",
            background=COLORS["accent_soft"],
            troughcolor=COLORS["bg_root"],
            bordercolor=COLORS["bg_root"],
            arrowcolor=COLORS["emerald"],
        )

    def _build_layout(self) -> None:
        # Top glass highlight line
        tk.Frame(self.root, bg=COLORS["glass_highlight"], height=1).pack(fill="x", side="top")

        # 1. Top Header Bar (Title, Search, Scan, Settings)
        header = tk.Frame(self.root, bg=COLORS["bg_panel"], height=54, padx=14, pady=8)
        header.pack(fill="x", side="top")
        header.pack_propagate(False)

        title_box = tk.Frame(header, bg=COLORS["bg_panel"])
        title_box.pack(side="left")

        header_icon_path = _get_resource_path("assets/header_icon.png")
        self._header_logo_ref: Optional[tk.PhotoImage] = None
        if header_icon_path.is_file():
            try:
                self._header_logo_ref = tk.PhotoImage(file=str(header_icon_path))
            except tk.TclError:
                self._header_logo_ref = None

        if self._header_logo_ref is not None:
            tk.Label(
                title_box,
                image=self._header_logo_ref,
                bg=COLORS["bg_panel"],
            ).pack(side="left", padx=(0, 8))
        else:
            tk.Label(
                title_box,
                text="UE",
                font=(FONT_FAMILY, 10, "bold"),
                fg=COLORS["accent_text"],
                bg=COLORS["accent"],
                padx=7,
                pady=2,
            ).pack(side="left", padx=(0, 8))

        tk.Label(
            title_box,
            text="Lite Launcher",
            font=(FONT_FAMILY, 14, "bold"),
            fg=COLORS["text_primary"],
            bg=COLORS["bg_panel"],
        ).pack(side="left")

        self.stats_badge = tk.Label(
            title_box,
            text="扫描中...",
            font=(FONT_FAMILY, 8, "bold"),
            fg=COLORS["emerald"],
            bg=COLORS["emerald_bg"],
            padx=9,
            pady=2,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        self.stats_badge.pack(side="left", padx=(10, 0))

        right_header = tk.Frame(header, bg=COLORS["bg_panel"])
        right_header.pack(side="right")

        search_wrap = tk.Frame(
            right_header,
            bg=COLORS["bg_input"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        search_wrap.pack(side="left", padx=(0, 8))
        tk.Label(
            search_wrap,
            text="🔍",
            font=(FONT_FAMILY, 9),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_input"],
            padx=6,
        ).pack(side="left")
        self.search_entry = tk.Entry(
            search_wrap,
            textvariable=self.search_var,
            font=(FONT_FAMILY, 9),
            fg=COLORS["text_primary"],
            bg=COLORS["bg_input"],
            insertbackground=COLORS["emerald"],
            relief="flat",
            width=22,
        )
        self.search_entry.pack(side="left", ipady=3, padx=(0, 6))

        self.scan_btn = self._make_btn(
            right_header, "⟳ 重新扫描", self.start_scan, bg=COLORS["accent_soft"], fg=COLORS["emerald"], bold=True
        )
        self.scan_btn.pack(side="left", padx=3)

        self._make_btn(
            right_header, "📁 添加目录", self._add_scan_folder_quick, bg=COLORS["bg_card"], fg=COLORS["text_primary"]
        ).pack(side="left", padx=3)

        self._make_btn(
            right_header, "⚙ 引擎与目录设置", self._open_settings_dialog, bg=COLORS["bg_card"], fg=COLORS["text_primary"]
        ).pack(side="left", padx=(3, 0))

        tk.Frame(self.root, bg=COLORS["border"], height=1).pack(fill="x")

        # 1.5 Top Optimization & Shared DDC Lightweight Strip (内存保护开关 + 共享 DDC 目录快捷选择器)
        opt_strip = tk.Frame(self.root, bg=COLORS["bg_panel"], padx=14, pady=4)
        opt_strip.pack(fill="x")

        self.mem_prot_btn = tk.Button(
            opt_strip,
            text="",
            command=self._toggle_memory_protection,
            font=(FONT_FAMILY, 8, "bold"),
            relief="flat",
            bd=0,
            highlightthickness=1,
            padx=9,
            pady=2,
            cursor="hand2",
        )
        self.mem_prot_btn.pack(side="left", padx=(0, 8))

        self.mem_info_lbl = tk.Label(
            opt_strip,
            text="",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_panel"],
        )
        self.mem_info_lbl.pack(side="left", padx=(0, 12))

        tk.Frame(opt_strip, bg=COLORS["border"], width=1, height=18).pack(side="left", padx=(0, 10))

        self.ddc_pick_btn = tk.Button(
            opt_strip,
            textvariable=self.shared_ddc_var,
            command=self._pick_shared_ddc_dir,
            font=(FONT_FAMILY, 8),
            bg=COLORS["bg_card"],
            fg=COLORS["text_secondary"],
            activebackground=COLORS["bg_card_selected"],
            activeforeground=COLORS["text_primary"],
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=9,
            pady=2,
            cursor="hand2",
        )
        self.ddc_pick_btn.pack(side="left", padx=(0, 4))

        self.ddc_clear_btn = tk.Button(
            opt_strip,
            text="清空",
            command=self._clear_shared_ddc_dir,
            font=(FONT_FAMILY, 8),
            bg=COLORS["bg_card"],
            fg=COLORS["text_muted"],
            activebackground=COLORS["accent_soft"],
            activeforeground=COLORS["text_primary"],
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=7,
            pady=2,
            cursor="hand2",
        )
        self.ddc_clear_btn.pack(side="left")

        self._refresh_top_optimizer_bar()

        tk.Frame(self.root, bg=COLORS["border"], height=1).pack(fill="x")

        # 2. TOP FUNCTION BAR (功能键调整到上方！包含免引擎快速预览、启动编辑器、引擎预览、全屏预览与窗口选择)
        top_actions = tk.Frame(self.root, bg=COLORS["bg_card"], padx=14, pady=8)
        top_actions.pack(fill="x")

        # Left side of top bar: Primary Action Buttons
        primary_btns = tk.Frame(top_actions, bg=COLORS["bg_card"])
        primary_btns.pack(side="left")

        self.top_fast_preview_btn = self._make_btn(
            primary_btns,
            "⚡ 窗口快速预览 (免引擎)",
            lambda: self._open_fast_preview(force_fullscreen=False),
            bg=COLORS["accent"],
            fg=COLORS["accent_text"],
            font_size=9,
            bold=True,
            pady=5,
        )
        self.top_fast_preview_btn.pack(side="left", padx=(0, 5))

        self.top_fullscreen_btn = self._make_btn(
            primary_btns,
            "⛶ 全屏预览",
            self._handle_fullscreen_preview_action,
            bg=COLORS["emerald_bg"],
            fg=COLORS["emerald"],
            font_size=9,
            bold=True,
            pady=5,
        )
        self.top_fullscreen_btn.pack(side="left", padx=(0, 5))

        self.top_editor_btn = self._make_btn(
            primary_btns,
            "▶ 启动编辑器",
            lambda: self._launch_selected(target="editor", force_fullscreen=False),
            bg=COLORS["accent_soft"],
            fg=COLORS["text_primary"],
            font_size=9,
            bold=True,
            pady=5,
        )
        self.top_editor_btn.pack(side="left", padx=(0, 5))

        self.top_game_btn = self._make_btn(
            primary_btns,
            "🎮 引擎预览 (-game)",
            lambda: self._launch_selected(target="game", force_fullscreen=False),
            bg=COLORS["bg_panel"],
            fg=COLORS["text_secondary"],
            font_size=9,
            pady=5,
        )
        self.top_game_btn.pack(side="left", padx=(0, 10))

        # Vertical separator in top bar
        tk.Frame(top_actions, bg=COLORS["border"], width=1, height=26).pack(side="left", padx=(0, 10))

        # Right/Center of top bar: Window mode, Resolution, Monitor, Mouse Free
        win_controls = tk.Frame(top_actions, bg=COLORS["bg_card"])
        win_controls.pack(side="left", fill="x", expand=True)

        tk.Label(
            win_controls,
            text="窗口:",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_card"],
        ).pack(side="left", padx=(0, 4))

        self.mode_buttons: Dict[str, tk.Button] = {}
        for mode_key, label in (
            ("windowed", "窗口模式"),
            ("borderless", "无边框"),
            ("fullscreen", "全屏"),
        ):
            b = self._make_pill_btn(win_controls, label, lambda mk=mode_key: self._set_window_mode(mk))
            b.pack(side="left", padx=2)
            self.mode_buttons[mode_key] = b

        self.res_combo = ttk.Combobox(
            win_controls,
            textvariable=self.resolution_var,
            values=RESOLUTION_PRESETS,
            state="readonly",
            style="Glass.TCombobox",
            font=(FONT_FAMILY, 8),
            width=14,
        )
        self.res_combo.pack(side="left", padx=(8, 4))
        self.res_combo.bind("<<ComboboxSelected>>", self._on_window_option_changed)

        self.custom_res_frame = tk.Frame(win_controls, bg=COLORS["bg_card"])
        custom_w_entry = tk.Entry(
            self.custom_res_frame,
            textvariable=self.custom_w_var,
            width=5,
            font=(MONO_FONT, 8),
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            insertbackground=COLORS["emerald"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        custom_w_entry.pack(side="left")
        custom_w_entry.bind("<KeyRelease>", self._on_window_option_changed)
        custom_w_entry.bind("<FocusOut>", self._on_window_option_changed)
        tk.Label(self.custom_res_frame, text="×", fg=COLORS["text_muted"], bg=COLORS["bg_card"]).pack(side="left", padx=1)
        custom_h_entry = tk.Entry(
            self.custom_res_frame,
            textvariable=self.custom_h_var,
            width=5,
            font=(MONO_FONT, 8),
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            insertbackground=COLORS["emerald"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        custom_h_entry.pack(side="left")
        custom_h_entry.bind("<KeyRelease>", self._on_window_option_changed)
        custom_h_entry.bind("<FocusOut>", self._on_window_option_changed)

        mon_labels = [m.label for m in self.monitors]
        safe_idx = min(max(0, self.cfg.monitor_index), len(mon_labels) - 1)
        self.monitor_var.set(mon_labels[safe_idx])
        self.mon_combo = ttk.Combobox(
            win_controls,
            textvariable=self.monitor_var,
            values=mon_labels,
            state="readonly",
            style="Glass.TCombobox",
            font=(FONT_FAMILY, 8),
            width=18,
        )
        self.mon_combo.pack(side="left", padx=4)
        self.mon_combo.bind("<<ComboboxSelected>>", self._on_window_option_changed)

        self.mouse_top_chk = tk.Checkbutton(
            win_controls,
            text=self._format_mouse_top_label(),
            variable=self.mouse_free_var,
            command=self._on_window_option_changed,
            font=(FONT_FAMILY, 8, "bold"),
            fg=COLORS["emerald"],
            bg=COLORS["bg_card"],
            selectcolor=COLORS["bg_input"],
            activebackground=COLORS["bg_card"],
            activeforeground=COLORS["emerald"],
            cursor="hand2",
        )
        self.mouse_top_chk.pack(side="right")

        tk.Frame(self.root, bg=COLORS["border"], height=1).pack(fill="x")

        # 3. Version Distinction Filter Bar
        filter_bar = tk.Frame(self.root, bg=COLORS["bg_panel"], padx=14, pady=6)
        filter_bar.pack(fill="x")

        self.version_tabs_frame = tk.Frame(filter_bar, bg=COLORS["bg_panel"])
        self.version_tabs_frame.pack(side="left", fill="x", expand=True)

        view_controls = tk.Frame(filter_bar, bg=COLORS["bg_panel"])
        view_controls.pack(side="right")

        tk.Label(
            view_controls,
            text="版本区分:",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_panel"],
        ).pack(side="left", padx=(0, 4))

        self.axis_orig_btn = self._make_pill_btn(
            view_controls, "项目原版本", lambda: self._set_version_axis("original")
        )
        self.axis_orig_btn.pack(side="left", padx=2)
        self.axis_adapt_btn = self._make_pill_btn(
            view_controls, "适配引擎", lambda: self._set_version_axis("adapted")
        )
        self.axis_adapt_btn.pack(side="left", padx=(2, 8))

        self.group_chk = tk.Checkbutton(
            view_controls,
            text="按版本分组",
            variable=self.group_by_var,
            command=self._on_view_option_changed,
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_primary"],
            bg=COLORS["bg_panel"],
            selectcolor=COLORS["bg_input"],
            activebackground=COLORS["bg_panel"],
            activeforeground=COLORS["text_primary"],
            cursor="hand2",
        )
        self.group_chk.pack(side="left")

        tk.Frame(self.root, bg=COLORS["border"], height=1).pack(fill="x")

        # 4. Three-Column Main Content: Left Launcher Sidebar | Center Project Grid | Right Inspector
        body = tk.Frame(self.root, bg=COLORS["bg_root"])
        body.pack(fill="both", expand=True)

        # LEFT: Standalone Launcher Sidebar (左边单独启动器选项)
        self.left_sidebar = tk.Frame(body, bg=COLORS["bg_sidebar"], width=228, padx=12, pady=12)
        self.left_sidebar.pack(side="left", fill="y")
        self.left_sidebar.pack_propagate(False)
        self._build_left_sidebar()

        tk.Frame(body, bg=COLORS["border"], width=1).pack(side="left", fill="y")

        # CENTER: Scrollable Project Cards
        center_container = tk.Frame(body, bg=COLORS["bg_root"])
        center_container.pack(side="left", fill="both", expand=True)

        self.canvas = tk.Canvas(
            center_container,
            bg=COLORS["bg_root"],
            highlightthickness=0,
            bd=0,
        )
        scrollbar = ttk.Scrollbar(
            center_container, orient="vertical", command=self.canvas.yview, style="Vertical.TScrollbar"
        )
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.cards_frame = tk.Frame(self.canvas, bg=COLORS["bg_root"], padx=14, pady=10)
        self.canvas_window = self.canvas.create_window((0, 0), window=self.cards_frame, anchor="nw")

        tk.Frame(body, bg=COLORS["border"], width=1).pack(side="left", fill="y")

        # RIGHT: Project Details & Engine Adaptation Inspector
        self.inspector = tk.Frame(body, bg=COLORS["bg_panel"], width=330, padx=14, pady=12)
        self.inspector.pack(side="right", fill="y")
        self.inspector.pack_propagate(False)
        self._build_inspector()

        # 5. Bottom Status Bar
        tk.Frame(self.root, bg=COLORS["border"], height=1).pack(fill="x", side="bottom")
        status_bar = tk.Frame(self.root, bg=COLORS["bg_panel"], height=26, padx=14)
        status_bar.pack(fill="x", side="bottom")
        status_bar.pack_propagate(False)
        tk.Label(
            status_bar,
            textvariable=self.status_var,
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_panel"],
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        self._refresh_axis_buttons()
        self._refresh_window_mode_buttons()
        self._refresh_sidebar_nav_buttons()
        if self.resolution_var.get() == "自定义":
            self.custom_res_frame.pack(side="left", padx=2, after=self.res_combo)

    def _build_left_sidebar(self) -> None:
        # Navigation: All vs Recent
        nav_sec = self._make_section(self.left_sidebar, "项目视图")
        self.nav_all_btn = self._make_btn(
            nav_sec,
            "📂 全部本地项目",
            lambda: self._set_sidebar_filter("all"),
            bg=COLORS["accent_soft"],
            fg=COLORS["text_primary"],
            font_size=9,
            pady=5,
        )
        self.nav_all_btn.pack(fill="x", pady=(0, 4))

        self.nav_recent_btn = self._make_btn(
            nav_sec,
            "🕘 最近启动记录",
            lambda: self._set_sidebar_filter("recent"),
            bg=COLORS["bg_panel"],
            fg=COLORS["text_secondary"],
            font_size=9,
            pady=5,
        )
        self.nav_recent_btn.pack(fill="x")

        # Standalone Engine Launchers (直接单独启动某版本引擎，不绑定项目)
        self.standalone_engines_sec = self._make_section(self.left_sidebar, "单独启动 UE 引擎")
        self.standalone_engines_container = tk.Frame(self.standalone_engines_sec, bg=COLORS["bg_card"])
        self.standalone_engines_container.pack(fill="x")
        tk.Label(
            self.standalone_engines_container,
            text="正在检测本地引擎...",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_card"],
        ).pack(anchor="w")

        # Standalone Launcher Behavior Options
        opt_sec = self._make_section(self.left_sidebar, "单独启动器选项")

        tk.Label(
            opt_sec,
            text="启动/预览判定模式:",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_card"],
            anchor="w",
        ).pack(fill="x", pady=(0, 2))

        for mode_val, mode_txt in (
            ("fast_no_engine", "⚡ 免引擎game预览"),
            ("engine_game", "🎮 启动引擎预览"),
        ):
            tk.Radiobutton(
                opt_sec,
                text=mode_txt,
                variable=self.preview_mode_var,
                value=mode_val,
                command=self._on_launcher_option_changed,
                font=(FONT_FAMILY, 8),
                fg=COLORS["text_primary"],
                bg=COLORS["bg_card"],
                selectcolor=COLORS["bg_input"],
                activebackground=COLORS["bg_card"],
                activeforeground=COLORS["emerald"],
                anchor="w",
                cursor="hand2",
            ).pack(fill="x", pady=1)

        tk.Frame(opt_sec, bg=COLORS["border"], height=1).pack(fill="x", pady=6)

        tk.Checkbutton(
            opt_sec,
            text="启动后最小化启动器",
            variable=self.minimize_on_launch_var,
            command=self._on_launcher_option_changed,
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_card"],
            selectcolor=COLORS["bg_input"],
            activebackground=COLORS["bg_card"],
            activeforeground=COLORS["text_primary"],
            anchor="w",
            cursor="hand2",
        ).pack(fill="x", pady=1)

        tk.Checkbutton(
            opt_sec,
            text="点击锁画面 (启动不载入)",
            variable=self.mouse_free_var,
            command=self._on_window_option_changed,
            font=(FONT_FAMILY, 8),
            fg=COLORS["emerald"],
            bg=COLORS["bg_card"],
            selectcolor=COLORS["bg_input"],
            activebackground=COLORS["bg_card"],
            activeforeground=COLORS["emerald"],
            anchor="w",
            cursor="hand2",
        ).pack(fill="x", pady=1)

        hk_row = tk.Frame(opt_sec, bg=COLORS["bg_card"])
        hk_row.pack(fill="x", pady=(2, 4))
        tk.Label(
            hk_row,
            text="呼出键:",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_card"],
        ).pack(side="left")
        self.hotkey_combo = ttk.Combobox(
            hk_row,
            textvariable=self.mouse_release_key_var,
            values=list(HOTKEY_PRESETS),
            state="readonly",
            style="Glass.TCombobox",
            font=(FONT_FAMILY, 8),
            width=7,
        )
        self.hotkey_combo.pack(side="left", padx=(4, 4))
        self.hotkey_combo.bind("<<ComboboxSelected>>", self._on_hotkey_selected)
        self._make_btn(
            hk_row,
            "⌨ 自定义",
            self._open_hotkey_capture_dialog,
            COLORS["accent_soft"],
            COLORS["text_primary"],
            font_size=7,
            pady=2,
        ).pack(side="right")

        tk.Label(
            opt_sec,
            text="自动适配策略:",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_card"],
            anchor="w",
        ).pack(fill="x", pady=(6, 2))

        for pol_key, pol_label in ADAPTATION_POLICIES:
            tk.Radiobutton(
                opt_sec,
                text=pol_label,
                variable=self.policy_var,
                value=pol_key,
                command=self._on_policy_quick_changed,
                font=(FONT_FAMILY, 8),
                fg=COLORS["text_secondary"],
                bg=COLORS["bg_card"],
                selectcolor=COLORS["bg_input"],
                activebackground=COLORS["bg_card"],
                activeforeground=COLORS["text_primary"],
                anchor="w",
                cursor="hand2",
            ).pack(fill="x")

    def _build_inspector(self) -> None:
        self.proj_title_lbl = tk.Label(
            self.inspector,
            text="请选择一个 UE 项目",
            font=(FONT_FAMILY, 13, "bold"),
            fg=COLORS["text_primary"],
            bg=COLORS["bg_panel"],
            anchor="w",
            wraplength=300,
            justify="left",
        )
        self.proj_title_lbl.pack(fill="x")

        self.proj_path_lbl = tk.Label(
            self.inspector,
            text="点击中间项目卡片后，可使用上方功能键极速预览或启动",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_panel"],
            anchor="w",
            wraplength=300,
            justify="left",
        )
        self.proj_path_lbl.pack(fill="x", pady=(2, 4))

        self.proj_meta_lbl = tk.Label(
            self.inspector,
            text="",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_panel"],
            anchor="w",
            wraplength=300,
            justify="left",
        )
        self.proj_meta_lbl.pack(fill="x", pady=(0, 8))

        # Section 1: Engine Auto-Adaptation
        eng_sec = self._make_section(self.inspector, "引擎自动适配详情")

        self.match_status_lbl = tk.Label(
            eng_sec,
            text="未选择项目",
            font=(FONT_FAMILY, 9, "bold"),
            fg=COLORS["cyan"],
            bg=COLORS["bg_card"],
            anchor="w",
            wraplength=280,
            justify="left",
        )
        self.match_status_lbl.pack(fill="x", pady=(0, 2))

        self.match_reason_lbl = tk.Label(
            eng_sec,
            text="",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_card"],
            anchor="w",
            wraplength=280,
            justify="left",
        )
        self.match_reason_lbl.pack(fill="x", pady=(0, 6))

        tk.Label(
            eng_sec,
            text="切换 / 手动指定适配引擎:",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_card"],
            anchor="w",
        ).pack(fill="x")

        self.engine_combo = ttk.Combobox(
            eng_sec,
            textvariable=self.override_engine_var,
            state="readonly",
            style="Glass.TCombobox",
            font=(FONT_FAMILY, 8),
        )
        self.engine_combo.pack(fill="x", pady=(2, 6))
        self.engine_combo.bind("<<ComboboxSelected>>", self._on_override_engine_selected)

        eng_btn_row = tk.Frame(eng_sec, bg=COLORS["bg_card"])
        eng_btn_row.pack(fill="x")
        self.sync_uproj_btn = self._make_btn(
            eng_btn_row,
            "写入 .uproject",
            self._sync_project_association,
            bg=COLORS["accent_soft"],
            fg=COLORS["text_primary"],
            font_size=8,
        )
        self.sync_uproj_btn.pack(side="left", fill="x", expand=True, padx=(0, 4))

        self.open_dir_btn = self._make_btn(
            eng_btn_row,
            "打开项目目录",
            self._open_selected_project_dir,
            bg=COLORS["accent_soft"],
            fg=COLORS["text_primary"],
            font_size=8,
        )
        self.open_dir_btn.pack(side="left", fill="x", expand=True, padx=(4, 0))

        # Section 2: Extra Args & Command Preview
        cli_sec = self._make_section(self.inspector, "高级参数与命令预览")

        tk.Label(
            cli_sec,
            text="附加 CLI 参数 (如 -log -dx12):",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_card"],
            anchor="w",
        ).pack(fill="x")

        extra_entry = tk.Entry(
            cli_sec,
            textvariable=self.extra_args_var,
            font=(MONO_FONT, 8),
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            insertbackground=COLORS["emerald"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        extra_entry.pack(fill="x", ipady=3, pady=(2, 6))
        extra_entry.bind("<KeyRelease>", lambda _e: self._on_window_option_changed())

        self.cmd_preview_text = tk.Text(
            cli_sec,
            height=5,
            font=(MONO_FONT, 8),
            bg=COLORS["bg_input"],
            fg=COLORS["text_secondary"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            wrap="word",
            padx=6,
            pady=4,
        )
        self.cmd_preview_text.pack(fill="x")
        self.cmd_preview_text.configure(state="disabled")

        self.thumb_preview_btn = self._make_btn(
            self.inspector,
            "🖼 全屏查看项目封面截图",
            self._open_fullscreen_image_preview,
            bg=COLORS["emerald_bg"],
            fg=COLORS["emerald"],
            font_size=8,
            pady=5,
        )

    def _make_section(self, parent: tk.Widget, title: str) -> tk.Frame:
        outer = tk.Frame(parent, bg=parent.cget("bg"))
        outer.pack(fill="x", pady=(0, 8))
        tk.Label(
            outer,
            text=title,
            font=(FONT_FAMILY, 8, "bold"),
            fg=COLORS["text_secondary"],
            bg=parent.cget("bg"),
            anchor="w",
        ).pack(fill="x", pady=(0, 3))

        shadow = tk.Frame(outer, bg=COLORS["glass_shadow"])
        shadow.pack(fill="x")
        rim = tk.Frame(
            shadow,
            bg=COLORS["bg_card"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        rim.pack(fill="x", pady=(0, 2))
        tk.Frame(rim, bg=COLORS["glass_highlight"], height=1).pack(fill="x", side="top")

        card = tk.Frame(rim, bg=COLORS["bg_card"], padx=9, pady=7)
        card.pack(fill="x")
        return card

    def _make_btn(
        self,
        parent: tk.Widget,
        text: str,
        command,
        bg: str,
        fg: str,
        font_size: int = 9,
        bold: bool = False,
        pady: int = 4,
    ) -> tk.Button:
        weight = "bold" if bold else "normal"
        is_primary = bg == COLORS["accent"]
        active_bg = COLORS["accent_hover"] if is_primary else COLORS["bg_card_selected"]
        active_fg = COLORS["accent_text"] if is_primary else COLORS["text_primary"]
        return tk.Button(
            parent,
            text=text,
            command=command,
            font=(FONT_FAMILY, font_size, weight),
            bg=bg,
            fg=fg,
            activebackground=active_bg,
            activeforeground=active_fg,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=COLORS["border_active"] if is_primary else COLORS["border"],
            padx=9,
            pady=pady,
            cursor="hand2",
        )

    def _make_pill_btn(self, parent: tk.Widget, text: str, command) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            font=(FONT_FAMILY, 8),
            bg=COLORS["bg_panel"],
            fg=COLORS["text_secondary"],
            activebackground=COLORS["accent"],
            activeforeground=COLORS["accent_text"],
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            padx=8,
            pady=2,
            cursor="hand2",
        )

    def _bind_events(self) -> None:
        self.search_var.trace_add("write", lambda *_: self._render_projects())
        self.cards_frame.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self.canvas_window, width=e.width),
        )
        self.canvas.bind("<Enter>", lambda _e: self.canvas.bind_all("<MouseWheel>", self._on_mousewheel))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))
        self.root.bind("<Unmap>", self._on_window_unmap)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self) -> None:
        try:
            self._mouse_hotkey_listener.stop()
        except Exception:
            pass
        self.root.destroy()

    def _register_mouse_hotkey(self, show_toast_on_err: bool = True) -> None:
        key = (self.cfg.mouse_release_key or "F8").strip() or "F8"
        ok, err = self._mouse_hotkey_listener.start(key)
        self.mouse_top_chk.configure(text=self._format_mouse_top_label())
        if not ok and show_toast_on_err:
            self._show_toast(err, kind="warn", duration_ms=5000)

    def _on_hotkey_selected(self, _event=None) -> None:
        spec = self.mouse_release_key_var.get().strip()
        if not parse_hotkey_spec(spec):
            return
        self.cfg.mouse_release_key = spec
        save_config(self.cfg, self.config_path)
        self._register_mouse_hotkey(show_toast_on_err=True)
        self._show_toast(f"呼出鼠标快捷键已设为: {spec}", kind="ok")

    def _on_global_mouse_release_hotkey(self) -> None:
        try:
            self.root.after(0, self._perform_mouse_release)
        except tk.TclError:
            pass

    def _perform_mouse_release(self) -> None:
        hwnd = 0
        try:
            hwnd = int(self.root.winfo_id())
        except Exception:
            hwnd = 0
        released = release_mouse_from_foreground_ue(fallback_hwnd=hwnd)
        if released:
            key = self.cfg.mouse_release_key or "F8"
            self.status_var.set(f"已通过 [{key}] 呼出鼠标 · 点击 UE 画面可重新锁定窗口")
            self._show_toast(f"已通过 {key} 呼出鼠标 · 点击 UE 画面重新锁定", kind="ok", duration_ms=3500)

    def _open_hotkey_capture_dialog(self) -> None:
        cap = tk.Toplevel(self.root)
        cap.title("设置呼出鼠标快捷键")
        cap.geometry("380x165")
        cap.resizable(False, False)
        cap.configure(bg=COLORS["bg_panel"])
        cap.transient(self.root)
        cap.grab_set()

        tk.Label(
            cap,
            text="请按下任意快捷键或组合键",
            font=(FONT_FAMILY, 11, "bold"),
            fg=COLORS["text_primary"],
            bg=COLORS["bg_panel"],
        ).pack(pady=(18, 6))
        tk.Label(
            cap,
            text="支持 F1~F12、Tab、~、字母/数字 或 Ctrl/Alt/Shift + 键\n（点击 UE 画面锁定后，按此键即可呼出鼠标）",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_panel"],
            justify="center",
        ).pack(pady=(0, 10))

        preview_lbl = tk.Label(
            cap,
            text=f"当前: {self.cfg.mouse_release_key or 'F8'}",
            font=(MONO_FONT, 10, "bold"),
            fg=COLORS["accent"],
            bg=COLORS["bg_card"],
            padx=12,
            pady=5,
        )
        preview_lbl.pack()

        _KEYSYM_MAP = {
            "grave": "~",
            "asciitilde": "~",
            "quoteleft": "~",
            "Tab": "Tab",
            "space": "Space",
            "BackSpace": "BackSpace",
            "Insert": "Insert",
            "Delete": "Delete",
            "Home": "Home",
            "End": "End",
            "Prior": "PageUp",
            "Next": "PageDown",
            "Caps_Lock": "CapsLock",
        }

        def _on_key(event: tk.Event) -> str:
            ks = event.keysym
            if ks in ("Control_L", "Control_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R", "Win_L", "Win_R"):
                return "break"
            if ks == "Escape":
                cap.destroy()
                return "break"
            mods = []
            if event.state & 0x0004:
                mods.append("Ctrl")
            if event.state & 0x20000 or event.state & 0x0008:
                mods.append("Alt")
            if event.state & 0x0001:
                mods.append("Shift")

            tok = _KEYSYM_MAP.get(ks, "")
            if not tok:
                if ks.upper().startswith("F") and ks[1:].isdigit() and 1 <= int(ks[1:]) <= 12:
                    tok = ks.upper()
                elif len(ks) == 1 and ks.isalnum():
                    tok = ks.upper()
            if not tok:
                preview_lbl.configure(text="暂不支持该按键，请换其他键", fg=COLORS["danger"])
                return "break"

            spec = "+".join(mods + [tok])
            if not parse_hotkey_spec(spec):
                preview_lbl.configure(text=f"无效组合: {spec}", fg=COLORS["danger"])
                return "break"

            self.cfg.mouse_release_key = spec
            self.mouse_release_key_var.set(spec)
            save_config(self.cfg, self.config_path)
            self._register_mouse_hotkey(show_toast_on_err=True)
            cap.destroy()
            self._show_toast(f"呼出鼠标快捷键已更新为: {spec}", kind="ok")
            return "break"

        cap.bind("<KeyPress>", _on_key)
        cap.focus_force()

    def _on_window_unmap(self, event: tk.Event) -> None:
        if event.widget is self.root and self.root.state() == "iconic":
            trim_process_memory()

    def _schedule_trim(self, delay_ms: int = 350) -> None:
        if self._trim_after_id is not None:
            try:
                self.root.after_cancel(self._trim_after_id)
            except tk.TclError:
                pass
        self._trim_after_id = self.root.after(delay_ms, self._run_scheduled_trim)

    def _run_scheduled_trim(self) -> None:
        self._trim_after_id = None
        trim_process_memory()

    def _on_mousewheel(self, event: tk.Event) -> None:
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    # ------------------------------------------------------------------
    # Scanning & Matching
    # ------------------------------------------------------------------

    def start_scan(self) -> None:
        if self.is_scanning:
            return
        self.is_scanning = True
        self._thumb_cache.clear()
        self.scan_btn.configure(state="disabled", text="扫描中...")
        self.status_var.set("正在扫描本地 UE 引擎与 .uproject 项目...")

        roots = list(self.cfg.scan_roots)
        manual_engines = list(self.cfg.manual_engine_paths)
        manual_projects = list(self.cfg.manual_project_paths)
        auto_drives = bool(self.cfg.auto_scan_drives)

        def _worker() -> None:
            engines = scan_engines(
                roots,
                manual_engine_paths=manual_engines,
                max_depth=3,
                auto_scan_drives=auto_drives,
            )
            projects = scan_projects(
                roots,
                manual_project_paths=manual_projects,
                max_depth=5,
                engine_roots=[e.root_path for e in engines],
                auto_scan_drives=auto_drives,
            )
            self.root.after(0, lambda: self._on_scan_complete(engines, projects))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_scan_complete(self, engines: List[UEEngine], projects: List[UEProject]) -> None:
        self.is_scanning = False
        self.scan_btn.configure(state="normal", text="⟳ 重新扫描")
        self.engines = engines
        self.projects = projects
        self._recompute_matches()

        self.stats_badge.configure(text=f"引擎 {len(engines)} 个 · 项目 {len(projects)} 个")
        self.status_var.set(f"扫描完成：发现 {len(engines)} 个本地 UE 引擎，{len(projects)} 个项目。")

        if self.projects and (
            not self.selected_project_key
            or all(normalize_path(p.uproject_path) != self.selected_project_key for p in self.projects)
        ):
            self.selected_project_key = normalize_path(self.projects[0].uproject_path)

        self._render_standalone_engines_sidebar()
        self._render_version_tabs()
        self._render_projects()
        self._refresh_inspector()
        self._schedule_trim(250)

    def _render_standalone_engines_sidebar(self) -> None:
        for child in self.standalone_engines_container.winfo_children():
            child.destroy()
        if not self.engines:
            tk.Label(
                self.standalone_engines_container,
                text="未发现本地 UE 引擎",
                font=(FONT_FAMILY, 8),
                fg=COLORS["danger"],
                bg=COLORS["bg_card"],
            ).pack(anchor="w")
            return

        for eng in self.engines:
            btn = self._make_btn(
                self.standalone_engines_container,
                f"🚀 启动 {eng.display_name}",
                lambda e=eng: self._launch_standalone_engine(e),
                bg=COLORS["accent_soft"],
                fg=COLORS["emerald"],
                font_size=8,
                bold=True,
                pady=4,
            )
            btn.pack(fill="x", pady=2)

    def _launch_standalone_engine(self, engine: UEEngine) -> None:
        if not engine.editor_exe or not os.path.isfile(engine.editor_exe):
            messagebox.showerror("启动失败", f"未找到引擎可执行文件:\n{engine.editor_exe}")
            return
        child_env = None
        ddc_note = ""
        if self.cfg.shared_ddc_dir.strip():
            ver_tag = get_version_ddc_tag(engine.major, engine.minor)
            try:
                child_env, _ = prepare_versioned_ddc_env(self.cfg.shared_ddc_dir, ver_tag)
                ddc_note = f" · 共享 DDC: {ver_tag}"
            except OSError as exc:
                self._show_toast(f"共享 DDC 目录创建失败，将使用默认 DDC ({exc})", kind="warn")
        try:
            launch_ue_process([engine.editor_exe], working_dir=engine.root_path, env=child_env)
            msg = f"已单独启动 UE {engine.version_str}{ddc_note}"
            self.status_var.set(f"{msg} ({engine.root_path})")
            self._show_toast(msg, kind="ok")
            if self.minimize_on_launch_var.get():
                self.root.iconify()
        except OSError as exc:
            messagebox.showerror("启动失败", f"无法启动引擎:\n{exc}")

    def _recompute_matches(self) -> None:
        self.matches.clear()
        for proj in self.projects:
            key = normalize_path(proj.uproject_path)
            self.matches[key] = match_engine_for_project(
                proj,
                self.engines,
                overrides=self.cfg.project_engine_overrides,
                policy=self.cfg.adaptation_policy,
            )

    # ------------------------------------------------------------------
    # Sidebar Options & Version Distinction
    # ------------------------------------------------------------------

    def _set_sidebar_filter(self, key: str) -> None:
        self.sidebar_filter_var.set(key)
        self.cfg.sidebar_filter = key
        save_config(self.cfg, self.config_path)
        self._refresh_sidebar_nav_buttons()
        self._render_projects()

    def _refresh_sidebar_nav_buttons(self) -> None:
        curr = self.sidebar_filter_var.get()
        self.nav_all_btn.configure(
            bg=COLORS["accent"] if curr == "all" else COLORS["accent_soft"],
            fg=COLORS["accent_text"] if curr == "all" else COLORS["text_primary"],
        )
        self.nav_recent_btn.configure(
            bg=COLORS["accent"] if curr == "recent" else COLORS["accent_soft"],
            fg=COLORS["accent_text"] if curr == "recent" else COLORS["text_primary"],
        )

    def _on_launcher_option_changed(self) -> None:
        self.cfg.preview_mode = self.preview_mode_var.get()
        self.cfg.minimize_on_launch = bool(self.minimize_on_launch_var.get())
        save_config(self.cfg, self.config_path)
        self._update_cmd_preview()

    def _on_policy_quick_changed(self) -> None:
        self.cfg.adaptation_policy = self.policy_var.get()
        save_config(self.cfg, self.config_path)
        self._recompute_matches()
        self._render_version_tabs()
        self._render_projects()
        self._refresh_inspector()

    def _project_version_bucket(self, project: UEProject) -> str:
        if self.version_axis_var.get() == "adapted":
            m = self.matches.get(normalize_path(project.uproject_path))
            if m and m.engine:
                return f"UE {m.engine.major_minor}"
            return "未适配"
        return project.original_version_group

    def _set_version_axis(self, axis: str) -> None:
        self.version_axis_var.set(axis)
        self.cfg.version_axis = axis
        save_config(self.cfg, self.config_path)
        self.active_version_filter = "ALL"
        self._refresh_axis_buttons()
        self._render_version_tabs()
        self._render_projects()

    def _refresh_axis_buttons(self) -> None:
        axis = self.version_axis_var.get()
        self.axis_orig_btn.configure(
            bg=COLORS["accent"] if axis == "original" else COLORS["bg_panel"],
            fg=COLORS["accent_text"] if axis == "original" else COLORS["text_secondary"],
        )
        self.axis_adapt_btn.configure(
            bg=COLORS["accent"] if axis == "adapted" else COLORS["bg_panel"],
            fg=COLORS["accent_text"] if axis == "adapted" else COLORS["text_secondary"],
        )

    def _on_view_option_changed(self) -> None:
        self.cfg.group_by_version = bool(self.group_by_var.get())
        save_config(self.cfg, self.config_path)
        self._render_projects()

    def _render_version_tabs(self) -> None:
        for child in self.version_tabs_frame.winfo_children():
            child.destroy()

        counts: Dict[str, int] = {}
        need_adapt_count = 0
        for p in self.projects:
            bucket = self._project_version_bucket(p)
            counts[bucket] = counts.get(bucket, 0) + 1
            m = self.matches.get(normalize_path(p.uproject_path))
            if m and m.needs_conversion:
                need_adapt_count += 1

        sorted_buckets = sorted(counts.keys(), key=self._bucket_sort_key, reverse=True)
        tabs: List[Tuple[str, str]] = [("ALL", f"全部 ({len(self.projects)})")]
        for b in sorted_buckets:
            tabs.append((b, f"{b} ({counts[b]})"))
        if need_adapt_count > 0:
            tabs.append(("NEED_ADAPT", f"⚡ 自动适配 ({need_adapt_count})"))

        valid_keys = {k for k, _ in tabs}
        if self.active_version_filter not in valid_keys:
            self.active_version_filter = "ALL"

        for key, label in tabs:
            active = self.active_version_filter == key
            btn = tk.Button(
                self.version_tabs_frame,
                text=label,
                command=lambda k=key: self._select_version_filter(k),
                font=(FONT_FAMILY, 8, "bold" if active else "normal"),
                bg=COLORS["accent"] if active else COLORS["bg_card"],
                fg=COLORS["accent_text"] if active else COLORS["text_secondary"],
                activebackground=COLORS["accent_hover"],
                activeforeground=COLORS["accent_text"],
                relief="flat",
                bd=0,
                highlightthickness=1,
                highlightbackground=COLORS["border_active"] if active else COLORS["border"],
                padx=9,
                pady=3,
                cursor="hand2",
            )
            btn.pack(side="left", padx=(0, 5))

    @staticmethod
    def _bucket_sort_key(bucket: str) -> Tuple[int, int, str]:
        for token in bucket.replace("UE ", "").replace("(", " ").replace(")", " ").split():
            if "." in token:
                parts = token.split(".")
                if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                    return (int(parts[0]), int(parts[1]), bucket)
        return (0, 0, bucket)

    def _select_version_filter(self, filter_key: str) -> None:
        self.active_version_filter = filter_key
        self._render_version_tabs()
        self._render_projects()

    # ------------------------------------------------------------------
    # Project Cards Rendering
    # ------------------------------------------------------------------

    def _filtered_projects(self) -> List[UEProject]:
        query = self.search_var.get().strip().lower()
        recent_set = {normalize_path(x) for x in self.cfg.recent_projects}
        sidebar_mode = self.sidebar_filter_var.get()

        items: List[UEProject] = []
        for p in self.projects:
            key = normalize_path(p.uproject_path)
            if sidebar_mode == "recent" and key not in recent_set:
                continue

            match = self.matches.get(key)
            if self.active_version_filter == "NEED_ADAPT":
                if not match or not match.needs_conversion:
                    continue
            elif self.active_version_filter != "ALL":
                if self._project_version_bucket(p) != self.active_version_filter:
                    continue

            if query:
                haystack = f"{p.name} {p.uproject_path} {p.engine_association} {' '.join(p.plugins)}".lower()
                if query not in haystack:
                    continue
            items.append(p)
        return items

    def _render_projects(self) -> None:
        self._card_refs.clear()
        for child in self.cards_frame.winfo_children():
            child.destroy()

        filtered = self._filtered_projects()
        if not filtered:
            empty = tk.Frame(self.cards_frame, bg=COLORS["bg_root"], pady=60)
            empty.pack(fill="both", expand=True)
            msg = "暂无最近启动记录" if self.sidebar_filter_var.get() == "recent" else "未找到匹配的 UE 项目"
            tk.Label(
                empty,
                text=msg,
                font=(FONT_FAMILY, 12, "bold"),
                fg=COLORS["text_secondary"],
                bg=COLORS["bg_root"],
            ).pack()
            tk.Label(
                empty,
                text="可点击「全部本地项目」或右上角「添加目录」扫描更多项目。",
                font=(FONT_FAMILY, 9),
                fg=COLORS["text_muted"],
                bg=COLORS["bg_root"],
            ).pack(pady=(6, 0))
            return

        if self.group_by_var.get():
            grouped: Dict[str, List[UEProject]] = {}
            for p in filtered:
                b = self._project_version_bucket(p)
                grouped.setdefault(b, []).append(p)
            for bucket in sorted(grouped.keys(), key=self._bucket_sort_key, reverse=True):
                projs = grouped[bucket]
                self._render_group_header(bucket, len(projs))
                for p in projs:
                    self._render_project_card(p)
        else:
            for p in filtered:
                self._render_project_card(p)

    def _render_group_header(self, bucket: str, count: int) -> None:
        fg, bg = _version_badge_colors(bucket)
        hdr = tk.Frame(self.cards_frame, bg=COLORS["bg_root"], pady=3)
        hdr.pack(fill="x", pady=(6, 2))
        tk.Label(
            hdr,
            text=f" {bucket} ",
            font=(FONT_FAMILY, 8, "bold"),
            fg=fg,
            bg=bg,
            padx=8,
            pady=2,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        ).pack(side="left")
        tk.Label(
            hdr,
            text=f"{count} 个项目",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=COLORS["bg_root"],
            padx=8,
        ).pack(side="left")
        tk.Frame(hdr, bg=COLORS["border"], height=1).pack(side="left", fill="x", expand=True, pady=1)

    def _render_project_card(self, project: UEProject) -> None:
        key = normalize_path(project.uproject_path)
        is_sel = key == self.selected_project_key
        match = self.matches.get(key)
        card_bg = COLORS["bg_card_selected"] if is_sel else COLORS["bg_card"]
        border_col = COLORS["border_active"] if is_sel else COLORS["border"]

        shadow_wrap = tk.Frame(self.cards_frame, bg=COLORS["glass_shadow"])
        shadow_wrap.pack(fill="x", pady=4)

        outer_rim = tk.Frame(
            shadow_wrap,
            bg=card_bg,
            highlightthickness=1,
            highlightbackground=border_col,
            cursor="hand2",
        )
        outer_rim.pack(fill="x", pady=(0, 2))

        tk.Frame(outer_rim, bg=COLORS["glass_highlight"], height=1).pack(fill="x", side="top")

        card = tk.Frame(outer_rim, bg=card_bg, padx=11, pady=8)
        card.pack(fill="x")

        orig_fg, orig_bg = _version_badge_colors(project.original_version_group)
        thumb_img = self._get_small_thumbnail(project.thumbnail_path)
        if thumb_img is not None:
            icon_lbl = tk.Label(card, image=thumb_img, bg=card_bg, width=60, height=44)
            icon_lbl.pack(side="left", padx=(0, 10))
        else:
            short_ver = project.engine_association if len(project.engine_association) <= 6 else "GUID"
            if not short_ver:
                short_ver = "UE"
            icon_lbl = tk.Label(
                card,
                text=f"{project.name[:2].upper()}\n{short_ver}",
                font=(FONT_FAMILY, 8, "bold"),
                fg=orig_fg,
                bg=orig_bg,
                width=7,
                height=3,
                highlightthickness=1,
                highlightbackground=COLORS["border"],
            )
            icon_lbl.pack(side="left", padx=(0, 10))

        info = tk.Frame(card, bg=card_bg)
        info.pack(side="left", fill="both", expand=True)

        top_line = tk.Frame(info, bg=card_bg)
        top_line.pack(fill="x")

        name_lbl = tk.Label(
            top_line,
            text=project.name,
            font=(FONT_FAMILY, 10, "bold"),
            fg=COLORS["text_primary"],
            bg=card_bg,
        )
        name_lbl.pack(side="left")

        lang_tag = "C++" if project.has_cpp_modules else "蓝图"
        tk.Label(
            top_line,
            text=lang_tag,
            font=(FONT_FAMILY, 7, "bold"),
            fg=COLORS["text_secondary"],
            bg=COLORS["accent_soft"],
            padx=5,
            pady=1,
        ).pack(side="left", padx=(7, 3))

        orig_text = f"原: {project.engine_association or '无'}"
        if project.is_guid_association:
            orig_text = f"原: GUID ({project.inferred_version or '?'})"
        tk.Label(
            top_line,
            text=orig_text,
            font=(FONT_FAMILY, 8),
            fg=orig_fg,
            bg=orig_bg,
            padx=5,
            pady=1,
        ).pack(side="left", padx=2)

        if match:
            m_fg, m_bg = _match_badge_colors(match)
            tk.Label(
                top_line,
                text=match.badge_text,
                font=(FONT_FAMILY, 8, "bold"),
                fg=m_fg,
                bg=m_bg,
                padx=5,
                pady=1,
            ).pack(side="left", padx=3)

        mtime_str = (
            datetime.datetime.fromtimestamp(project.last_modified).strftime("%Y-%m-%d %H:%M")
            if project.last_modified
            else ""
        )
        sub_text = f"{project.uproject_path}" + (f"  ·  {mtime_str}" if mtime_str else "")
        sub_lbl = tk.Label(
            info,
            text=sub_text,
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_muted"],
            bg=card_bg,
            anchor="w",
        )
        sub_lbl.pack(fill="x", pady=(3, 0))

        # Quick action buttons on card
        actions = tk.Frame(card, bg=card_bg)
        actions.pack(side="right", padx=(6, 0))

        self._make_btn(
            actions,
            "⚡ 预览",
            lambda p=project: self._select_and_fast_preview(p, False),
            bg=COLORS["accent"],
            fg=COLORS["accent_text"],
            font_size=8,
            bold=True,
            pady=3,
        ).pack(side="left", padx=2)

        self._make_btn(
            actions,
            "▶ 启动",
            lambda p=project: self._select_and_launch(
                p,
                "game" if self.preview_mode_var.get() == "fast_no_engine" else "editor",
                False,
            ),
            bg=COLORS["accent_soft"],
            fg=COLORS["text_primary"],
            font_size=8,
            pady=3,
        ).pack(side="left", padx=2)

        bg_targets: List[tk.Widget] = [outer_rim, card, info, top_line, name_lbl, sub_lbl, actions]
        if thumb_img is not None:
            bg_targets.append(icon_lbl)
        self._card_refs[key] = (outer_rim, bg_targets)

        for widget in (outer_rim, card, icon_lbl, info, top_line):
            widget.bind("<Button-1>", lambda _e, k=key: self._select_project(k))
            widget.bind("<Double-Button-1>", lambda _e, p=project: self._select_and_fast_preview(p, False))
        for child in info.winfo_children() + top_line.winfo_children():
            child.bind("<Button-1>", lambda _e, k=key: self._select_project(k))
            child.bind("<Double-Button-1>", lambda _e, p=project: self._select_and_fast_preview(p, False))

    def _get_small_thumbnail(self, thumb_path: Optional[str]) -> Optional[tk.PhotoImage]:
        if not thumb_path or not os.path.isfile(thumb_path):
            return None
        if thumb_path in self._thumb_cache:
            return self._thumb_cache[thumb_path]
        try:
            raw = tk.PhotoImage(file=thumb_path)
            w, h = raw.width(), raw.height()
            factor = max(1, min(w // 60, h // 44))
            if factor > 1:
                small = raw.subsample(factor, factor)
                del raw
            else:
                small = raw
            self._thumb_cache[thumb_path] = small
            return small
        except tk.TclError:
            return None

    # ------------------------------------------------------------------
    # Inspector & Engine Adaptation Controls
    # ------------------------------------------------------------------

    def _get_selected_project(self) -> Optional[UEProject]:
        if not self.selected_project_key:
            return None
        for p in self.projects:
            if normalize_path(p.uproject_path) == self.selected_project_key:
                return p
        return None

    def _update_card_selection_style(self, prev_key: Optional[str], new_key: Optional[str]) -> None:
        for k, selected in ((prev_key, False), (new_key, True)):
            if not k or k not in self._card_refs:
                continue
            outer_rim, bg_targets = self._card_refs[k]
            bg = COLORS["bg_card_selected"] if selected else COLORS["bg_card"]
            border = COLORS["border_active"] if selected else COLORS["border"]
            try:
                outer_rim.configure(highlightbackground=border)
                for w in bg_targets:
                    w.configure(bg=bg)
            except tk.TclError:
                pass

    def _select_project(self, key: str) -> None:
        if key == self.selected_project_key:
            return
        prev_key = self.selected_project_key
        self.selected_project_key = key
        self._update_card_selection_style(prev_key, key)
        self._refresh_inspector()

    def _select_and_fast_preview(self, project: UEProject, force_fullscreen: bool) -> None:
        self._select_project(normalize_path(project.uproject_path))
        self._open_fast_preview(force_fullscreen=force_fullscreen)

    def _select_and_launch(self, project: UEProject, target: str, force_fullscreen: bool) -> None:
        self._select_project(normalize_path(project.uproject_path))
        self._launch_selected(target=target, force_fullscreen=force_fullscreen)

    def _refresh_inspector(self) -> None:
        proj = self._get_selected_project()
        self._engine_combo_map: Dict[str, Optional[str]] = {"自动适配 (推荐)": None}
        combo_labels = ["自动适配 (推荐)"]
        for eng in self.engines:
            lbl = f"{eng.display_name}  [{eng.root_path}]"
            combo_labels.append(lbl)
            self._engine_combo_map[lbl] = eng.root_path
        self.engine_combo.configure(values=combo_labels)

        if proj is None:
            self.proj_title_lbl.configure(text="请选择一个 UE 项目")
            self.proj_path_lbl.configure(text="点击中间卡片后可使用上方功能键极速预览或启动")
            self.proj_meta_lbl.configure(text="")
            self.match_status_lbl.configure(text="未选择项目", fg=COLORS["text_muted"])
            self.match_reason_lbl.configure(text="")
            self.thumb_preview_btn.pack_forget()
            self._update_cmd_preview()
            return

        key = normalize_path(proj.uproject_path)
        match = self.matches.get(key)

        self.proj_title_lbl.configure(text=proj.name)
        self.proj_path_lbl.configure(text=proj.uproject_path)

        kind = "C++ 工程" if proj.has_cpp_modules else "蓝图工程"
        assoc_disp = proj.engine_association or "未绑定"
        self.proj_meta_lbl.configure(
            text=f"类型: {kind}  ·  原版本: {assoc_disp}  ·  插件: {len(proj.plugins)} 个"
        )

        override_root = self.cfg.project_engine_overrides.get(key)
        selected_lbl = "自动适配 (推荐)"
        if override_root:
            norm_ov = normalize_path(override_root)
            for lbl, root_p in self._engine_combo_map.items():
                if root_p and normalize_path(root_p) == norm_ov:
                    selected_lbl = lbl
                    break
        self.override_engine_var.set(selected_lbl)

        if match:
            fg, _ = _match_badge_colors(match)
            self.match_status_lbl.configure(text=match.badge_text, fg=fg)
            self.match_reason_lbl.configure(text=match.reason)
        else:
            self.match_status_lbl.configure(text="未匹配", fg=COLORS["danger"])
            self.match_reason_lbl.configure(text="")

        if proj.thumbnail_path and os.path.isfile(proj.thumbnail_path):
            self.thumb_preview_btn.pack(fill="x", pady=(2, 0))
        else:
            self.thumb_preview_btn.pack_forget()

        self._update_cmd_preview()

    def _on_override_engine_selected(self, _event=None) -> None:
        proj = self._get_selected_project()
        if proj is None:
            return
        key = normalize_path(proj.uproject_path)
        chosen_lbl = self.override_engine_var.get()
        chosen_root = self._engine_combo_map.get(chosen_lbl)
        if chosen_root:
            self.cfg.project_engine_overrides[key] = chosen_root
        else:
            self.cfg.project_engine_overrides.pop(key, None)
        save_config(self.cfg, self.config_path)
        self._recompute_matches()
        self._render_version_tabs()
        self._render_projects()
        self._refresh_inspector()

    def _sync_project_association(self) -> None:
        proj = self._get_selected_project()
        if proj is None:
            return
        match = self.matches.get(normalize_path(proj.uproject_path))
        if not match or not match.engine:
            messagebox.showwarning("无法写入", "当前项目没有可用的适配引擎。")
            return
        eng = match.engine
        if not messagebox.askyesno(
            "确认更新 .uproject",
            f"将 {proj.name}.uproject 的 EngineAssociation 从\n"
            f"  '{proj.engine_association or '空'}'\n"
            f"更新为适配引擎版本 '{eng.major_minor}'？\n\n"
            "系统会自动创建 .uproject.bak 备份文件。",
        ):
            return
        try:
            backup, new_assoc = apply_engine_association(proj, eng, prefer_guid=False)
            self._recompute_matches()
            self._render_version_tabs()
            self._render_projects()
            self._refresh_inspector()
            self.status_var.set(f"已更新 {proj.name}.uproject → {new_assoc}（备份: {backup.name}）")
        except OSError as exc:
            messagebox.showerror("写入失败", f"无法写入 .uproject 文件:\n{exc}")

    def _open_selected_project_dir(self) -> None:
        proj = self._get_selected_project()
        if proj and os.path.isdir(proj.project_dir):
            os.startfile(proj.project_dir)

    # ------------------------------------------------------------------
    # Window Mode, Fast No-Engine Preview & UE Launch
    # ------------------------------------------------------------------

    def _set_window_mode(self, mode: str) -> None:
        self.window_mode_var.set(mode)
        self._refresh_window_mode_buttons()
        self._on_window_option_changed()

    def _refresh_window_mode_buttons(self) -> None:
        curr = self.window_mode_var.get()
        for key, btn in self.mode_buttons.items():
            active = key == curr
            btn.configure(
                bg=COLORS["accent"] if active else COLORS["bg_panel"],
                fg=COLORS["accent_text"] if active else COLORS["text_secondary"],
            )

    def _on_window_option_changed(self, _event=None) -> None:
        res_label = self.resolution_var.get()
        if res_label == "自定义":
            self.custom_res_frame.pack(side="left", padx=2, after=self.res_combo)
        else:
            self.custom_res_frame.pack_forget()

        self.cfg.window_mode = self.window_mode_var.get()
        self.cfg.resolution = "1280x720" if "1280x720" in res_label else res_label
        try:
            self.cfg.custom_width = max(640, int(self.custom_w_var.get()))
            self.cfg.custom_height = max(360, int(self.custom_h_var.get()))
        except ValueError:
            pass

        mon_labels = [m.label for m in self.monitors]
        if self.monitor_var.get() in mon_labels:
            self.cfg.monitor_index = mon_labels.index(self.monitor_var.get())
        self.cfg.mouse_free = bool(self.mouse_free_var.get())
        self.cfg.extra_args = self.extra_args_var.get()
        save_config(self.cfg, self.config_path)
        self._update_cmd_preview()

    def _current_monitor_and_size(self, force_fullscreen: bool) -> Tuple[MonitorInfo, int, int, str]:
        mon_idx = self.cfg.monitor_index
        mon = self.monitors[mon_idx] if 0 <= mon_idx < len(self.monitors) else self.monitors[0]
        try:
            cw = int(self.custom_w_var.get())
            ch = int(self.custom_h_var.get())
        except ValueError:
            cw, ch = 1280, 720
        res_label = self.resolution_var.get()
        if force_fullscreen:
            w, h = (mon.width, mon.height) if "桌面" in res_label else parse_resolution(res_label, cw, ch, mon)
            mode = "fullscreen"
        else:
            w, h = parse_resolution(res_label, cw, ch, mon)
            mode = self.window_mode_var.get()
        return mon, w, h, mode

    def _build_current_launch_options(self, target: str, force_fullscreen: bool) -> LaunchOptions:
        mon, w, h, mode = self._current_monitor_and_size(force_fullscreen)
        return LaunchOptions(
            launch_target=target,
            window_mode=mode,
            width=w,
            height=h,
            monitor_index=mon.index,
            mouse_free=bool(self.mouse_free_var.get()),
            extra_args=self.extra_args_var.get(),
        )

    def _update_cmd_preview(self) -> None:
        proj = self._get_selected_project()
        self.cmd_preview_text.configure(state="normal")
        self.cmd_preview_text.delete("1.0", "end")
        if proj is not None:
            match = self.matches.get(normalize_path(proj.uproject_path))
            if match and match.engine:
                eff_target = "game" if self.preview_mode_var.get() == "fast_no_engine" else "editor"
                opts = self._build_current_launch_options(eff_target, force_fullscreen=False)
                cmd = build_launch_command(match.engine, proj, opts, self.monitors)
                self.cmd_preview_text.insert("1.0", format_command_preview(cmd))
            else:
                self.cmd_preview_text.insert("1.0", "未匹配到可用引擎，仍可使用「⚡ 窗口快速预览 (免引擎)」")
        else:
            self.cmd_preview_text.insert("1.0", "请选择中间项目以预览命令")
        self.cmd_preview_text.configure(state="disabled")

    def _handle_fullscreen_preview_action(self) -> None:
        if self.preview_mode_var.get() == "fast_no_engine":
            # 左侧为「免引擎game预览」时：不经过编辑器/编译器，直接改为 -game 预览
            self._launch_selected(target="game", force_fullscreen=True)
        else:
            # 左侧为「启动引擎预览」时：直接启动 UE 引擎编辑器预览
            self._launch_selected(target="editor", force_fullscreen=True)

    def _open_fast_preview(self, force_fullscreen: bool = False) -> None:
        proj = self._get_selected_project()
        if proj is None:
            messagebox.showinfo("提示", "请先在中间选择一个 UE 项目。")
            return
        key = normalize_path(proj.uproject_path)
        match = self.matches.get(key)
        mon, w, h, _ = self._current_monitor_and_size(False)
        small_w = max(720, min(w, 960))
        small_h = max(460, min(h, 600))
        FastPreviewWindow(
            parent=self.root,
            project=proj,
            match=match,
            colors=COLORS,
            window_mode="windowed",
            width=small_w,
            height=small_h,
            monitor=mon,
            on_launch_editor=lambda: self._launch_selected(target="editor", force_fullscreen=False),
        )
        self.status_var.set(f"已开启免引擎快速预览: {proj.name} (默认小窗 {small_w}×{small_h})")

    def _record_recent(self, uproject_path: str) -> None:
        norm = normalize_path(uproject_path)
        self.cfg.recent_projects = [p for p in self.cfg.recent_projects if normalize_path(p) != norm]
        self.cfg.recent_projects.insert(0, os.path.normpath(uproject_path))
        self.cfg.recent_projects = self.cfg.recent_projects[:20]
        save_config(self.cfg, self.config_path)

    def _launch_selected(self, target: str, force_fullscreen: bool) -> None:
        proj = self._get_selected_project()
        if proj is None:
            messagebox.showinfo("提示", "请先在中间选择一个 UE 项目。")
            return
        key = normalize_path(proj.uproject_path)
        match = self.matches.get(key)
        if not match or not match.engine:
            messagebox.showerror(
                "未找到可用引擎",
                f"无法为 {proj.name} 匹配本地 Unreal Engine。\n请在「引擎与目录设置」中添加 UE 引擎目录。",
            )
            return

        eng = match.engine
        ver_tag = get_version_ddc_tag(eng.major, eng.minor)

        # 1. Dynamic memory protection -> DefaultEngine.ini [DevOptions.Shaders]
        toast_parts: List[str] = []
        toast_kind = "ok"
        if self.cfg.memory_protection:
            mem = get_memory_status()
            plan = compute_shader_thread_plan(mem.avail_gb)
            try:
                apply_shader_thread_limit(proj.project_dir, plan.unused_threads)
                toast_parts.append(
                    f"剩余内存 {mem.avail_gb:.1f}GB，已自动限制着色器并发为 {plan.worker_threads} 线程"
                )
            except OSError as exc:
                toast_parts.append(f"剩余内存 {mem.avail_gb:.1f}GB，写入 DefaultEngine.ini 失败 ({exc})")
                toast_kind = "warn"
            self._refresh_top_optimizer_bar(mem_avail_gb=mem.avail_gb)
        else:
            toast_parts.append(f"内存保护已关闭，按默认配置正常启动 UE {eng.version_str}")

        # 2. Versioned shared DDC -> process-scoped UE-LocalDataCachePath
        child_env = None
        if self.cfg.shared_ddc_dir.strip():
            try:
                child_env, _ = prepare_versioned_ddc_env(self.cfg.shared_ddc_dir, ver_tag)
                toast_parts.append(f"共享 DDC: {ver_tag}")
            except OSError as exc:
                toast_parts.append(f"共享 DDC 目录不可用 ({exc})")
                toast_kind = "warn"

        opts = self._build_current_launch_options(target=target, force_fullscreen=force_fullscreen)
        cmd = build_launch_command(eng, proj, opts, self.monitors)
        try:
            launch_ue_process(cmd, working_dir=proj.project_dir, env=child_env)
            self._record_recent(proj.uproject_path)
            mode_desc = "全屏预览" if force_fullscreen else ("独立预览" if target == "game" else "编辑器")
            hk = self.cfg.mouse_release_key or "F8"
            mouse_desc = f"点击锁画面({hk}呼出)" if opts.mouse_free else "默认鼠标行为"
            self.status_var.set(
                f"已启动 {proj.name} [{mode_desc} · UE {eng.version_str} · {opts.width}×{opts.height} · {mouse_desc}]"
            )
            self._show_toast(" · ".join(toast_parts), kind=toast_kind)
            if self.minimize_on_launch_var.get():
                self.root.iconify()
        except OSError as exc:
            messagebox.showerror("启动失败", f"执行 UE 启动命令失败:\n{exc}")

    # ------------------------------------------------------------------
    # Top Optimizer Controls & Toast Notification
    # ------------------------------------------------------------------

    def _refresh_top_optimizer_bar(self, mem_avail_gb: Optional[float] = None) -> None:
        enabled = bool(self.cfg.memory_protection)
        self.memory_protection_var.set(enabled)
        if enabled:
            self.mem_prot_btn.configure(
                text="🛡 内存保护: 开",
                bg=COLORS["emerald_bg"],
                fg=COLORS["emerald"],
                highlightbackground=COLORS["border"],
            )
        else:
            self.mem_prot_btn.configure(
                text="🛡 内存保护: 关",
                bg=COLORS["purple_bg"],
                fg=COLORS["text_muted"],
                highlightbackground=COLORS["border"],
            )
        avail = mem_avail_gb if mem_avail_gb is not None else get_memory_status().avail_gb
        self.mem_info_lbl.configure(text=f"可用物理内存: {avail:.1f} GB")
        self.shared_ddc_var.set(self._format_ddc_label())

    def _toggle_memory_protection(self) -> None:
        self.cfg.memory_protection = not self.cfg.memory_protection
        save_config(self.cfg, self.config_path)
        self._refresh_top_optimizer_bar()
        state_txt = "已开启内存保护（启动时自动限制着色器并发）" if self.cfg.memory_protection else "已关闭内存保护"
        self._show_toast(state_txt, kind="ok" if self.cfg.memory_protection else "info")

    def _pick_shared_ddc_dir(self) -> None:
        folder = filedialog.askdirectory(title="选择分版本共享 DDC 根目录")
        if not folder:
            return
        norm = os.path.normpath(folder)
        ok, reason = validate_ddc_clean_target(
            norm,
            known_project_dirs=[p.project_dir for p in self.projects],
            known_engine_dirs=[e.root_path for e in self.engines],
        )
        if not ok:
            messagebox.showwarning("路径不安全", f"{reason}\n请选择专用的缓存文件夹（如 D:\\UE_SharedDDC）。")
            return
        self.cfg.shared_ddc_dir = norm
        save_config(self.cfg, self.config_path)
        self._refresh_top_optimizer_bar()
        self._show_toast(f"已启用分版本共享 DDC: {norm}", kind="ok")

    def _clear_shared_ddc_dir(self) -> None:
        if not self.cfg.shared_ddc_dir:
            return
        self.cfg.shared_ddc_dir = ""
        save_config(self.cfg, self.config_path)
        self._refresh_top_optimizer_bar()
        self._show_toast("已清空共享 DDC 目录设置", kind="info")

    def _hide_toast(self) -> None:
        if self._toast_after_id is not None:
            try:
                self.root.after_cancel(self._toast_after_id)
            except tk.TclError:
                pass
            self._toast_after_id = None
        if self._toast_frame is not None:
            try:
                self._toast_frame.destroy()
            except tk.TclError:
                pass
            self._toast_frame = None

    def _show_toast(
        self,
        message: str,
        kind: str = "info",
        duration_ms: int = 4500,
        action_text: Optional[str] = None,
        action_cb=None,
    ) -> None:
        self._hide_toast()
        accent = COLORS["emerald"] if kind == "ok" else (COLORS["amber"] if kind == "warn" else COLORS["accent"])
        bg = COLORS["emerald_bg"] if kind == "ok" else (COLORS["amber_bg"] if kind == "warn" else COLORS["bg_card"])

        frame = tk.Frame(
            self.root,
            bg=bg,
            highlightthickness=1,
            highlightbackground=accent,
            padx=12,
            pady=8,
            cursor="hand2",
        )
        tk.Frame(frame, bg=accent, width=4).pack(side="left", fill="y", padx=(0, 8))
        lbl = tk.Label(
            frame,
            text=message,
            font=(FONT_FAMILY, 9, "bold"),
            fg=COLORS["text_primary"],
            bg=bg,
            wraplength=420,
            justify="left",
        )
        lbl.pack(side="left")
        for w in (frame, lbl):
            w.bind("<Button-1>", lambda _e: self._hide_toast())

        if action_text and callable(action_cb):
            def _on_action() -> None:
                self._hide_toast()
                action_cb()

            act_btn = tk.Button(
                frame,
                text=action_text,
                command=_on_action,
                font=(FONT_FAMILY, 8, "bold"),
                bg=COLORS["accent"],
                fg=COLORS["accent_text"],
                activebackground=COLORS["accent_hover"],
                activeforeground=COLORS["accent_text"],
                relief="flat",
                cursor="hand2",
                padx=8,
                pady=2,
                bd=0,
            )
            act_btn.pack(side="left", padx=(10, 0))

        frame.place(relx=0.985, rely=0.945, anchor="se")
        frame.lift()
        self._toast_frame = frame
        self._toast_after_id = self.root.after(duration_ms, self._hide_toast)

    def _open_fullscreen_image_preview(self) -> None:
        proj = self._get_selected_project()
        if not proj or not proj.thumbnail_path or not os.path.isfile(proj.thumbnail_path):
            return
        top = tk.Toplevel(self.root)
        top.title(f"全屏预览 - {proj.name}")
        top.configure(bg=COLORS["bg_root"])
        top.attributes("-fullscreen", True)
        top.bind("<Escape>", lambda _e: top.destroy())
        top.bind("<Button-1>", lambda _e: top.destroy())
        top.bind("<Destroy>", lambda e: trim_process_memory() if e.widget is top else None)

        try:
            img = tk.PhotoImage(file=proj.thumbnail_path)
            lbl = tk.Label(top, image=img, bg=COLORS["bg_root"])
            lbl.image = img
            lbl.pack(expand=True)
        except tk.TclError:
            tk.Label(top, text="无法加载截图", fg="white", bg=COLORS["bg_root"]).pack(expand=True)

        tk.Button(
            top,
            text="✕ 退出全屏预览 (Esc)",
            command=top.destroy,
            font=(FONT_FAMILY, 10, "bold"),
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            relief="flat",
            padx=14,
            pady=6,
        ).place(relx=0.98, rely=0.03, anchor="ne")

    # ------------------------------------------------------------------
    # Settings & Quick Folder Actions
    # ------------------------------------------------------------------

    def _add_scan_folder_quick(self) -> None:
        folder = filedialog.askdirectory(title="选择要扫描的 UE 项目或引擎目录")
        if not folder:
            return
        norm = os.path.normpath(folder)
        if norm not in self.cfg.scan_roots:
            self.cfg.scan_roots.append(norm)
            save_config(self.cfg, self.config_path)
        self.start_scan()

    def _open_settings_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("引擎与扫描目录设置")
        dlg.configure(bg=COLORS["bg_panel"])
        dlg.geometry("740x690")
        dlg.minsize(660, 620)
        dlg.transient(self.root)
        dlg.grab_set()
        _apply_windows_glass_frame(dlg)
        dlg.bind("<Destroy>", lambda e: trim_process_memory() if e.widget is dlg else None)

        content = tk.Frame(dlg, bg=COLORS["bg_panel"], padx=14, pady=10)
        content.pack(fill="both", expand=True)

        pol_frame = self._make_section(content, "自动选择适配引擎策略")
        policy_choice = tk.StringVar(value=self.cfg.adaptation_policy)
        for pol_key, pol_text in ADAPTATION_POLICIES:
            tk.Radiobutton(
                pol_frame,
                text=pol_text,
                variable=policy_choice,
                value=pol_key,
                font=(FONT_FAMILY, 9),
                fg=COLORS["text_primary"],
                bg=COLORS["bg_card"],
                selectcolor=COLORS["bg_input"],
                activebackground=COLORS["bg_card"],
                activeforeground=COLORS["text_primary"],
                anchor="w",
            ).pack(fill="x", pady=1)

        eng_frame = self._make_section(content, f"已发现本地 UE 引擎 ({len(self.engines)} 个)")
        eng_list = tk.Listbox(
            eng_frame,
            height=4,
            font=(MONO_FONT, 9),
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            selectbackground=COLORS["accent"],
            selectforeground=COLORS["accent_text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        eng_list.pack(fill="x", pady=(0, 6))

        def _reload_eng_list() -> None:
            eng_list.delete(0, "end")
            for e in self.engines:
                reg = f"已注册 {e.guid}" if e.guid else "未注册表(可直接启动)"
                eng_list.insert("end", f"UE {e.version_str:<8} | {e.root_path} | {reg}")

        _reload_eng_list()

        eng_btns = tk.Frame(eng_frame, bg=COLORS["bg_card"])
        eng_btns.pack(fill="x")

        def _add_manual_engine() -> None:
            folder = filedialog.askdirectory(title="选择 UE 引擎根目录 (包含 Engine 文件夹)")
            if not folder:
                return
            eng = inspect_engine_dir(Path(folder), source="manual")
            if eng is None:
                messagebox.showerror(
                    "无效引擎目录",
                    "该目录不是完整的 UE 引擎根目录（需包含 Engine\\Build\\Build.version、Engine\\Config\\BaseEngine.ini 及有效的 UnrealEditor.exe）。",
                )
                return
            norm = os.path.normpath(folder)
            if norm not in self.cfg.manual_engine_paths:
                self.cfg.manual_engine_paths.append(norm)
                save_config(self.cfg, self.config_path)
            self.engines = scan_engines(
                self.cfg.scan_roots,
                self.cfg.manual_engine_paths,
                max_depth=3,
                auto_scan_drives=self.cfg.auto_scan_drives,
            )
            _reload_eng_list()
            self._recompute_matches()
            self._render_standalone_engines_sidebar()
            self._render_version_tabs()
            self._render_projects()
            self._refresh_inspector()

        def _register_selected_engine() -> None:
            sel = eng_list.curselection()
            if not sel:
                messagebox.showinfo("提示", "请先在列表中选择一个引擎。")
                return
            eng = self.engines[sel[0]]
            try:
                guid = register_engine_in_hkcu(eng)
                _reload_eng_list()
                self._recompute_matches()
                self._render_projects()
                self._refresh_inspector()
                messagebox.showinfo("注册成功", f"已将 UE {eng.version_str} 注册到当前用户注册表:\n{guid}")
            except Exception as exc:
                messagebox.showerror("注册失败", str(exc))

        self._make_btn(eng_btns, "+ 手动添加引擎", _add_manual_engine, COLORS["accent_soft"], COLORS["text_primary"], 8).pack(
            side="left", padx=(0, 6)
        )
        self._make_btn(
            eng_btns, "写入系统注册表 (HKCU)", _register_selected_engine, COLORS["emerald_bg"], COLORS["emerald"], 8
        ).pack(side="left")

        dir_frame = self._make_section(content, "扫描目录列表")
        dir_list = tk.Listbox(
            dir_frame,
            height=4,
            font=(MONO_FONT, 9),
            bg=COLORS["bg_input"],
            fg=COLORS["text_primary"],
            selectbackground=COLORS["accent"],
            selectforeground=COLORS["accent_text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        dir_list.pack(fill="x", pady=(0, 6))

        def _reload_dir_list() -> None:
            dir_list.delete(0, "end")
            for r in self.cfg.scan_roots:
                dir_list.insert("end", r)

        _reload_dir_list()

        dir_btns = tk.Frame(dir_frame, bg=COLORS["bg_card"])
        dir_btns.pack(fill="x")

        def _add_dir() -> None:
            folder = filedialog.askdirectory(title="添加扫描目录")
            if folder:
                norm = os.path.normpath(folder)
                if norm not in self.cfg.scan_roots:
                    self.cfg.scan_roots.append(norm)
                    _reload_dir_list()

        removed_dirs: List[Tuple[int, str]] = []

        def _remove_dir() -> None:
            sel = dir_list.curselection()
            if sel:
                idx = sel[0]
                removed = self.cfg.scan_roots.pop(idx)
                removed_dirs.append((idx, removed))
                _reload_dir_list()
                self._show_toast(
                    f"已移除扫描目录: {Path(removed).name or removed}",
                    kind="info",
                    duration_ms=6000,
                    action_text="↩ 撤销移除",
                    action_cb=_undo_remove_dir,
                )

        def _undo_remove_dir() -> None:
            if not removed_dirs:
                messagebox.showinfo("提示", "当前没有可还原的移除目录记录。", parent=dlg)
                return
            idx, path_val = removed_dirs.pop()
            if path_val not in self.cfg.scan_roots:
                insert_at = max(0, min(idx, len(self.cfg.scan_roots)))
                self.cfg.scan_roots.insert(insert_at, path_val)
            try:
                if dlg.winfo_exists():
                    _reload_dir_list()
            except tk.TclError:
                pass
            self._show_toast(f"已还原扫描目录: {path_val}", kind="ok")

        def _add_single_uproject() -> None:
            f = filedialog.askopenfilename(
                title="选择单个 .uproject 文件",
                filetypes=[("Unreal Project", "*.uproject")],
            )
            if f:
                norm = os.path.normpath(f)
                if norm not in self.cfg.manual_project_paths:
                    self.cfg.manual_project_paths.append(norm)
                    save_config(self.cfg, self.config_path)
                p = parse_uproject(Path(norm))
                if all(normalize_path(x.uproject_path) != normalize_path(norm) for x in self.projects):
                    self.projects.insert(0, p)
                self.selected_project_key = normalize_path(norm)
                self._recompute_matches()
                self._render_version_tabs()
                self._render_projects()
                self._refresh_inspector()

        def _reset_dirs() -> None:
            self.cfg.scan_roots = discover_default_scan_roots()
            _reload_dir_list()

        self._make_btn(dir_btns, "+ 添加目录", _add_dir, COLORS["accent_soft"], COLORS["text_primary"], 8).pack(
            side="left", padx=(0, 4)
        )
        self._make_btn(dir_btns, "- 移除选中", _remove_dir, COLORS["accent_soft"], COLORS["text_primary"], 8).pack(
            side="left", padx=4
        )
        self._make_btn(dir_btns, "↩ 还原移除", _undo_remove_dir, COLORS["emerald_bg"], COLORS["emerald"], 8).pack(
            side="left", padx=4
        )
        self._make_btn(dir_btns, "+ 导入 .uproject", _add_single_uproject, COLORS["emerald_bg"], COLORS["emerald"], 8).pack(
            side="left", padx=4
        )
        self._make_btn(dir_btns, "重置默认目录", _reset_dirs, COLORS["bg_input"], COLORS["text_muted"], 8).pack(
            side="right"
        )

        # Shared DDC Management Section (查看 DDC 大小 / 一键清理 / 还原 / 彻底清空)
        ddc_frame = self._make_section(content, "共享 DDC 缓存管理 (分版本隔离 · 安全清理与还原)")
        ddc_status_lbl = tk.Label(
            ddc_frame,
            text="",
            font=(FONT_FAMILY, 8),
            fg=COLORS["text_secondary"],
            bg=COLORS["bg_card"],
            anchor="w",
            wraplength=680,
            justify="left",
        )
        ddc_status_lbl.pack(fill="x", pady=(0, 6))

        def _refresh_ddc_stats() -> None:
            ddc_dir = self.cfg.shared_ddc_dir.strip()
            if not ddc_dir:
                ddc_status_lbl.configure(
                    text="当前未配置共享 DDC 目录（点击下方「选择共享 DDC 目录」或顶部栏配置）",
                    fg=COLORS["text_muted"],
                )
                return
            st = get_ddc_stats(ddc_dir)
            if not st.exists:
                ddc_status_lbl.configure(
                    text=f"目录: {st.base_dir}  |  尚未生成缓存文件 (0 B)",
                    fg=COLORS["text_secondary"],
                )
                return
            ver_parts = [f"{k}: {format_bytes(v)}" for k, v in sorted(st.version_breakdown.items()) if v > 0]
            detail = f"  ({', '.join(ver_parts)})" if ver_parts else ""
            trash_part = (
                f"  |  可还原暂存: {format_bytes(st.trash_bytes)} ({st.trash_batches} 批)"
                if st.trash_batches > 0
                else ""
            )
            ddc_status_lbl.configure(
                text=f"目录: {st.base_dir}  |  活跃缓存: {format_bytes(st.total_bytes)} · {st.file_count} 个文件{detail}{trash_part}",
                fg=COLORS["text_primary"],
            )

        def _safe_refresh_ddc_stats() -> None:
            try:
                if dlg.winfo_exists():
                    _refresh_ddc_stats()
            except tk.TclError:
                pass

        def _pick_ddc_in_dlg() -> None:
            self._pick_shared_ddc_dir()
            _refresh_ddc_stats()

        def _restore_ddc_in_dlg(batch_id: Optional[str] = None) -> None:
            ddc_dir = self.cfg.shared_ddc_dir.strip()
            if not ddc_dir:
                messagebox.showinfo("提示", "请先选择共享 DDC 目录。", parent=dlg if dlg.winfo_exists() else self.root)
                return
            res = restore_ddc_backup(ddc_dir, batch_id=batch_id)
            _safe_refresh_ddc_stats()
            if not res.ok:
                parent_w = dlg if dlg.winfo_exists() else self.root
                messagebox.showinfo("无可还原内容", res.error_message, parent=parent_w)
                return
            restored_txt = format_bytes(res.restored_bytes)
            extra = f"（{res.skipped_conflicts} 个同名文件已跳过）" if res.skipped_conflicts > 0 else ""
            self._show_toast(f"已还原删除的 DDC 缓存：{restored_txt}{extra}", kind="ok")

        def _clean_ddc_in_dlg() -> None:
            ddc_dir = self.cfg.shared_ddc_dir.strip()
            ok, reason = validate_ddc_clean_target(
                ddc_dir,
                known_project_dirs=[p.project_dir for p in self.projects],
                known_engine_dirs=[e.root_path for e in self.engines],
            )
            if not ok:
                messagebox.showwarning("无法清理 DDC", reason, parent=dlg)
                return
            st = get_ddc_stats(ddc_dir)
            if st.file_count == 0 and st.total_bytes == 0:
                messagebox.showinfo("提示", "当前活跃 DDC 目录已经为空。", parent=dlg)
                return
            if not messagebox.askyesno(
                "确认清理共享 DDC",
                f"仅清理 DDC 缓存，不影响项目工程文件。\n"
                f"清理内容将暂存到同目录可还原区，随时可点击「↩ 还原删除内容」恢复。\n\n"
                f"目标目录: {ddc_dir}\n"
                f"当前活跃占用: {format_bytes(st.total_bytes)}（{st.file_count} 个文件）\n\n"
                "确定继续清理吗？",
                parent=dlg,
            ):
                return
            res = clean_ddc_directory(
                ddc_dir,
                known_project_dirs=[p.project_dir for p in self.projects],
                known_engine_dirs=[e.root_path for e in self.engines],
                move_to_trash=True,
            )
            _refresh_ddc_stats()
            if not res.ok:
                messagebox.showerror("清理失败", res.error_message, parent=dlg)
                return
            freed_txt = format_bytes(res.freed_bytes)
            if res.skipped_locked > 0:
                msg = f"已移至可还原区：{freed_txt}（{res.skipped_locked} 个文件正在被占用已跳过）"
                kind = "warn"
            else:
                msg = f"已将 {freed_txt} DDC 缓存移至可还原区"
                kind = "ok"
            self._show_toast(
                msg,
                kind=kind,
                duration_ms=8000,
                action_text="↩ 撤销还原",
                action_cb=(lambda bid=res.trash_batch_id: _restore_ddc_in_dlg(batch_id=bid)) if res.trash_batch_id else None,
            )

        def _purge_ddc_trash_in_dlg() -> None:
            ddc_dir = self.cfg.shared_ddc_dir.strip()
            ok, reason = validate_ddc_clean_target(
                ddc_dir,
                known_project_dirs=[p.project_dir for p in self.projects],
                known_engine_dirs=[e.root_path for e in self.engines],
            )
            if not ok:
                messagebox.showwarning("无法清空暂存", reason, parent=dlg)
                return
            st = get_ddc_stats(ddc_dir)
            if st.trash_batches == 0 and st.trash_bytes == 0:
                messagebox.showinfo("提示", "当前可还原暂存区已经为空。", parent=dlg)
                return
            if not messagebox.askyesno(
                "确认彻底清空暂存区",
                f"此操作将永久删除可还原暂存区中的 {format_bytes(st.trash_bytes)} 缓存（{st.trash_file_count} 个文件）并直接释放磁盘空间，删除后不可再还原。\n\n"
                "确认彻底清空吗？",
                parent=dlg,
            ):
                return
            res = purge_ddc_trash(
                ddc_dir,
                known_project_dirs=[p.project_dir for p in self.projects],
                known_engine_dirs=[e.root_path for e in self.engines],
            )
            _refresh_ddc_stats()
            if not res.ok:
                messagebox.showerror("清空失败", res.error_message, parent=dlg)
                return
            self._show_toast(f"已彻底清空暂存区，释放磁盘空间 {format_bytes(res.freed_bytes)}", kind="ok")

        _refresh_ddc_stats()

        ddc_btns = tk.Frame(ddc_frame, bg=COLORS["bg_card"])
        ddc_btns.pack(fill="x")
        self._make_btn(ddc_btns, "选择共享 DDC 目录", _pick_ddc_in_dlg, COLORS["accent_soft"], COLORS["text_primary"], 8).pack(
            side="left", padx=(0, 4)
        )
        self._make_btn(ddc_btns, "⟳ 刷新大小", _refresh_ddc_stats, COLORS["bg_input"], COLORS["text_secondary"], 8).pack(
            side="left", padx=(0, 4)
        )
        self._make_btn(ddc_btns, "🗑 一键清理 DDC", _clean_ddc_in_dlg, COLORS["danger_bg"], COLORS["danger"], 8, bold=True).pack(
            side="right"
        )
        self._make_btn(ddc_btns, "↩ 还原删除内容", _restore_ddc_in_dlg, COLORS["emerald_bg"], COLORS["emerald"], 8, bold=True).pack(
            side="right", padx=(0, 4)
        )
        self._make_btn(ddc_btns, "🧹 彻底清空暂存", _purge_ddc_trash_in_dlg, COLORS["amber_bg"], COLORS["amber"], 8).pack(
            side="right", padx=(0, 4)
        )

        bottom = tk.Frame(content, bg=COLORS["bg_panel"], pady=8)
        bottom.pack(fill="x")

        def _save_and_apply() -> None:
            self.cfg.adaptation_policy = policy_choice.get()
            self.policy_var.set(self.cfg.adaptation_policy)
            save_config(self.cfg, self.config_path)
            dlg.destroy()
            self.start_scan()

        self._make_btn(
            bottom, "保存并重新扫描", _save_and_apply, COLORS["accent"], COLORS["accent_text"], 10, bold=True
        ).pack(side="right")
        self._make_btn(bottom, "取消", dlg.destroy, COLORS["bg_card"], COLORS["text_secondary"], 10).pack(
            side="right", padx=(0, 8)
        )


def run_gui(config_path: Path = DEFAULT_CONFIG_PATH) -> int:
    _enable_dpi_awareness()
    root = tk.Tk()
    UELauncherApp(root, config_path=config_path)
    root.mainloop()
    return 0
