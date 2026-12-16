"""Fast no-engine project inspection and instant window/fullscreen preview."""

from __future__ import annotations

import os
import re
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from engine_matcher import EngineMatch
from ue_runner import MonitorInfo, trim_process_memory
from ue_scanner import UEProject


INI_KV_RE = re.compile(r"^\s*([A-Za-z0-9_.]+)\s*=\s*(.+?)\s*$")


@dataclass(slots=True)
class ProjectPreviewData:
    """Fast-parsed metadata for instant preview without launching UnrealEditor.exe."""

    maps: List[str] = field(default_factory=list)
    uasset_count: int = 0
    content_bytes: int = 0
    scan_truncated: bool = False
    editor_startup_map: str = ""
    game_default_map: str = ""
    default_game_mode: str = ""
    renderer_features: List[str] = field(default_factory=list)
    screenshots: List[str] = field(default_factory=list)
    latest_log_name: str = ""
    latest_log_lines: List[str] = field(default_factory=list)


def inspect_project_preview_data(
    project: UEProject,
    max_content_files: int = 3000,
) -> ProjectPreviewData:
    """Collect project maps, asset counts, INI render settings, screenshots, and logs quickly."""
    data = ProjectPreviewData()
    proj_dir = Path(project.project_dir)

    # 1. Fast bounded Content/ scan for .umap levels & .uasset stats
    content_dir = proj_dir / "Content"
    if content_dir.is_dir():
        visited = 0
        stack = [content_dir]
        while stack:
            curr = stack.pop()
            try:
                with os.scandir(curr) as it:
                    for entry in it:
                        visited += 1
                        if visited > max_content_files:
                            data.scan_truncated = True
                            stack.clear()
                            break
                        if entry.is_dir(follow_symlinks=False):
                            if not entry.name.startswith("."):
                                stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            low = entry.name.lower()
                            try:
                                data.content_bytes += entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                pass
                            if low.endswith(".umap"):
                                rel = os.path.relpath(entry.path, content_dir).replace("\\", "/")
                                data.maps.append(rel)
                            elif low.endswith(".uasset"):
                                data.uasset_count += 1
            except OSError:
                continue
        data.maps.sort()

    # 2. Parse Config/DefaultEngine.ini
    default_engine = proj_dir / "Config" / "DefaultEngine.ini"
    if default_engine.is_file():
        try:
            text = default_engine.read_text(encoding="utf-8", errors="ignore")[:65536]
            kv: Dict[str, str] = {}
            for line in text.splitlines():
                m = INI_KV_RE.match(line)
                if m:
                    kv[m.group(1)] = m.group(2)
            data.editor_startup_map = kv.get("EditorStartupMap", "")
            data.game_default_map = kv.get("GameDefaultMap", "")
            data.default_game_mode = kv.get("GlobalDefaultGameMode", "")

            if kv.get("r.DynamicGlobalIlluminationMethod") == "1":
                data.renderer_features.append("Lumen GI")
            if kv.get("r.ReflectionMethod") == "1":
                data.renderer_features.append("Lumen 反射")
            if kv.get("r.Shadow.Virtual.Enable") == "1":
                data.renderer_features.append("Virtual Shadow Maps")
            if kv.get("r.AllowStaticLighting", "").lower() == "false":
                data.renderer_features.append("禁用静态烘焙光照")
            if "DefaultGraphicsRHI" in kv:
                data.renderer_features.append(kv["DefaultGraphicsRHI"])
        except OSError:
            pass

    # 3. Collect screenshots
    seen_shots = set()
    candidates = [
        proj_dir / f"{project.name}.png",
        proj_dir / "Saved" / "AutoScreenshot.png",
    ]
    shots_dir = proj_dir / "Saved" / "Screenshots" / "WindowsEditor"
    if shots_dir.is_dir():
        try:
            pngs = sorted(
                (p for p in shots_dir.iterdir() if p.is_file() and p.suffix.lower() == ".png"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:6]
            candidates.extend(pngs)
        except OSError:
            pass
    for c in candidates:
        if c.is_file():
            s = str(c)
            if s not in seen_shots:
                seen_shots.add(s)
                data.screenshots.append(s)

    # 4. Read latest log snippet
    logs_dir = proj_dir / "Saved" / "Logs"
    if logs_dir.is_dir():
        try:
            logs = sorted(
                (p for p in logs_dir.iterdir() if p.is_file() and p.suffix.lower() == ".log"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if logs:
                latest = logs[0]
                data.latest_log_name = latest.name
                raw_lines = latest.read_text(encoding="utf-8", errors="ignore").splitlines()
                data.latest_log_lines = raw_lines[:35] if len(raw_lines) <= 35 else raw_lines[:15] + ["..."] + raw_lines[-20:]
        except OSError:
            pass

    return data


def _format_size(num_bytes: int) -> str:
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0:
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} TB"


class FastPreviewWindow:
    """Instant dark-jade glass window preview that does NOT start UnrealEditor.exe."""

    def __init__(
        self,
        parent: tk.Misc,
        project: UEProject,
        match: Optional[EngineMatch],
        colors: Dict[str, str],
        window_mode: str = "windowed",
        width: int = 920,
        height: int = 580,
        monitor: Optional[MonitorInfo] = None,
        on_launch_editor: Optional[Callable[[], None]] = None,
        on_launch_game: Optional[Callable[[], None]] = None,
    ) -> None:
        self.colors = colors
        self.project = project
        self.match = match
        self.monitor = monitor or MonitorInfo(0, "DISPLAY1", 0, 0, 1920, 1080, True)
        # Default compact small-window dimensions (unless toggled to fullscreen inside preview)
        self.width = max(720, min(width, 960))
        self.height = max(460, min(height, 600))
        self.is_fullscreen = False
        self.on_launch_editor = on_launch_editor or (lambda: None)
        self.on_launch_game = on_launch_game
        self._photo_ref: Optional[tk.PhotoImage] = None

        self.data = inspect_project_preview_data(project)

        self.win = tk.Toplevel(parent)
        self.win.title(f"快速窗口预览 (免引擎) - {project.name}")
        self.win.configure(bg=colors["bg_root"])

        # Always open preview window as default compact small window
        self._apply_geometry("windowed")
        self.win.bind("<Escape>", self._on_escape)
        self.win.bind("<Destroy>", self._on_destroy)

        self._build_ui()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self.win:
            self._photo_ref = None
            trim_process_memory()

    def _apply_geometry(self, mode: str) -> None:
        if mode == "fullscreen":
            self.win.overrideredirect(False)
            self.win.geometry(f"{self.monitor.width}x{self.monitor.height}+{self.monitor.left}+{self.monitor.top}")
            self.win.attributes("-fullscreen", True)
            self.is_fullscreen = True
        elif mode == "borderless":
            self.win.attributes("-fullscreen", False)
            self.win.overrideredirect(True)
            self.win.geometry(f"{self.width}x{self.height}+{self.monitor.left}+{self.monitor.top}")
            self.is_fullscreen = False
        else:
            self.win.attributes("-fullscreen", False)
            self.win.overrideredirect(False)
            wx = self.monitor.left + max(0, (self.monitor.width - self.width) // 2)
            wy = self.monitor.top + max(0, (self.monitor.height - self.height) // 2)
            self.win.geometry(f"{self.width}x{self.height}+{wx}+{wy}")
            self.is_fullscreen = False

    def _on_escape(self, _event=None) -> None:
        if self.is_fullscreen:
            self.toggle_fullscreen()
        else:
            self.win.destroy()

    def toggle_fullscreen(self) -> None:
        self.is_fullscreen = not self.is_fullscreen
        self._apply_geometry("fullscreen" if self.is_fullscreen else "windowed")
        self.fs_btn.configure(text="🗔 退出全屏 (Esc)" if self.is_fullscreen else "⛶ 全屏预览")

    def _build_ui(self) -> None:
        c = self.colors
        font = "Microsoft YaHei UI"

        # Top control bar
        top = tk.Frame(self.win, bg=c["bg_panel"], padx=14, pady=10)
        top.pack(fill="x")

        tk.Label(
            top,
            text=f"⚡ {self.project.name}",
            font=(font, 13, "bold"),
            fg=c["text_primary"],
            bg=c["bg_panel"],
        ).pack(side="left")

        tk.Label(
            top,
            text="免引擎快速预览 · 默认小窗",
            font=(font, 8, "bold"),
            fg=c["emerald"],
            bg=c["emerald_bg"],
            padx=8,
            pady=2,
        ).pack(side="left", padx=(10, 6))

        if self.match:
            tk.Label(
                top,
                text=self.match.badge_text,
                font=(font, 8),
                fg=c["cyan"],
                bg=c["cyan_bg"],
                padx=8,
                pady=2,
            ).pack(side="left")

        btns = tk.Frame(top, bg=c["bg_panel"])
        btns.pack(side="right")

        self.fs_btn = tk.Button(
            btns,
            text="🗔 退出全屏 (Esc)" if self.is_fullscreen else "⛶ 全屏预览",
            command=self.toggle_fullscreen,
            font=(font, 9, "bold"),
            bg=c["emerald_bg"],
            fg=c["emerald"],
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.fs_btn.pack(side="left", padx=3)

        tk.Button(
            btns,
            text="▶ 启动 UE 编辑器",
            command=lambda: (self.win.destroy(), self.on_launch_editor()),
            font=(font, 9, "bold"),
            bg=c["accent"],
            fg=c["accent_text"],
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="left", padx=3)

        tk.Button(
            btns,
            text="✕ 关闭",
            command=self.win.destroy,
            font=(font, 9),
            bg=c["bg_card"],
            fg=c["text_secondary"],
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="left", padx=(3, 0))

        tk.Frame(self.win, bg=c["border"], height=1).pack(fill="x")

        # Main preview body (left visual stage + right maps/config/log details)
        body = tk.Frame(self.win, bg=c["bg_root"], padx=14, pady=12)
        body.pack(fill="both", expand=True)

        # Left stage: Screenshot or Project Hero Card
        stage = tk.Frame(
            body,
            bg=c["bg_card"],
            highlightthickness=1,
            highlightbackground=c["border"],
            padx=12,
            pady=12,
        )
        stage.pack(side="left", fill="both", expand=True, padx=(0, 10))

        if self.data.screenshots:
            shot_path = self.data.screenshots[0]
            try:
                raw = tk.PhotoImage(file=shot_path)
                max_w = max(400, self.width // 2)
                max_h = max(300, self.height - 180)
                factor = max(1, raw.width() // max_w, raw.height() // max_h)
                if factor > 1:
                    img = raw.subsample(factor, factor)
                    del raw
                else:
                    img = raw
                self._photo_ref = img
                tk.Label(stage, image=img, bg=c["bg_card"]).pack(expand=True, fill="both")
                tk.Label(
                    stage,
                    text=f"封面截图: {shot_path}",
                    font=(font, 8),
                    fg=c["text_muted"],
                    bg=c["bg_card"],
                ).pack(anchor="w", pady=(6, 0))
            except tk.TclError:
                self._render_summary_hero(stage, font)
        else:
            self._render_summary_hero(stage, font)

        # Right panel: Maps, Ini settings, Plugins, Recent Log
        info_col = tk.Frame(
            body,
            bg=c["bg_panel"],
            width=400,
            highlightthickness=1,
            highlightbackground=c["border"],
            padx=12,
            pady=10,
        )
        info_col.pack(side="right", fill="y")
        info_col.pack_propagate(False)

        self._add_info_block(
            info_col,
            font,
            "项目与资产概览",
            [
                f"路径: {self.project.uproject_path}",
                f"原引擎: {self.project.engine_association or '未绑定'}  |  类型: {'C++' if self.project.has_cpp_modules else '蓝图'}",
                f"关卡数: {len(self.data.maps)} 个  |  资产(.uasset): {self.data.uasset_count}{' +' if self.data.scan_truncated else ''}",
                f"Content 体积(已扫): {_format_size(self.data.content_bytes)}",
                f"默认地图: {self.data.editor_startup_map or self.data.game_default_map or '未在 INI 指定'}",
                f"渲染特性: {', '.join(self.data.renderer_features) or '默认渲染管线'}",
            ],
        )

        tk.Label(
            info_col,
            text=f"关卡列表 (.umap) · {len(self.data.maps)}",
            font=(font, 9, "bold"),
            fg=c["text_secondary"],
            bg=c["bg_panel"],
            anchor="w",
        ).pack(fill="x", pady=(8, 3))

        maps_box = tk.Listbox(
            info_col,
            height=6,
            font=("Consolas", 8),
            bg=c["bg_input"],
            fg=c["text_primary"],
            selectbackground=c["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=c["border"],
        )
        maps_box.pack(fill="x")
        if self.data.maps:
            for m in self.data.maps:
                maps_box.insert("end", m)
        else:
            maps_box.insert("end", "(未在 Content/ 下发现 .umap 关卡文件)")

        tk.Label(
            info_col,
            text=f"最近日志 ({self.data.latest_log_name or '无日志'})",
            font=(font, 9, "bold"),
            fg=c["text_secondary"],
            bg=c["bg_panel"],
            anchor="w",
        ).pack(fill="x", pady=(8, 3))

        log_box = tk.Text(
            info_col,
            font=("Consolas", 8),
            bg=c["bg_input"],
            fg=c["text_secondary"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=c["border"],
            wrap="none",
        )
        log_box.pack(fill="both", expand=True)
        if self.data.latest_log_lines:
            log_box.insert("1.0", "\n".join(self.data.latest_log_lines))
        else:
            log_box.insert("1.0", "(Saved/Logs 下暂无运行日志)")
        log_box.configure(state="disabled")

    def _render_summary_hero(self, parent: tk.Frame, font: str) -> None:
        c = self.colors
        center = tk.Frame(parent, bg=c["bg_card"])
        center.place(relx=0.5, rely=0.5, anchor="center")

        tk.Label(
            center,
            text="⚡ 免引擎快速窗口预览",
            font=(font, 16, "bold"),
            fg=c["emerald"],
            bg=c["bg_card"],
        ).pack(pady=(0, 8))

        tk.Label(
            center,
            text=self.project.name,
            font=(font, 20, "bold"),
            fg=c["text_primary"],
            bg=c["bg_card"],
        ).pack(pady=(0, 6))

        tk.Label(
            center,
            text="未启动 UnrealEditor.exe，零等待读取项目关卡、插件与 INI 配置\n"
                 "如该项目尚未生成 Saved/AutoScreenshot.png，此处展示即时结构摘要",
            font=(font, 9),
            fg=c["text_secondary"],
            bg=c["bg_card"],
            justify="center",
        ).pack(pady=(0, 12))

        plugins_txt = ", ".join(self.project.plugins[:8]) if self.project.plugins else "无额外启用插件"
        if len(self.project.plugins) > 8:
            plugins_txt += f" 等共 {len(self.project.plugins)} 个"
        tk.Label(
            center,
            text=f"启用插件: {plugins_txt}",
            font=(font, 8),
            fg=c["text_muted"],
            bg=c["bg_panel"],
            padx=12,
            pady=6,
            wraplength=420,
        ).pack()

    def _add_info_block(self, parent: tk.Frame, font: str, title: str, lines: List[str]) -> None:
        c = self.colors
        tk.Label(
            parent,
            text=title,
            font=(font, 9, "bold"),
            fg=c["text_secondary"],
            bg=c["bg_panel"],
            anchor="w",
        ).pack(fill="x", pady=(0, 3))
        box = tk.Frame(
            parent,
            bg=c["bg_card"],
            padx=8,
            pady=6,
            highlightthickness=1,
            highlightbackground=c["border"],
        )
        box.pack(fill="x")
        for line in lines:
            tk.Label(
                box,
                text=line,
                font=(font, 8),
                fg=c["text_primary"],
                bg=c["bg_card"],
                anchor="w",
                wraplength=355,
                justify="left",
            ).pack(fill="x", pady=1)
