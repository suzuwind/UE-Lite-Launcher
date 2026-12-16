"""Fast discovery and metadata parsing for local Unreal Engine installs and .uproject files."""

from __future__ import annotations

import ctypes
import json
import os
import re
import string
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows fallback
    winreg = None  # type: ignore[assignment]


SKIP_SCAN_DIRS = {
    "saved",
    "intermediate",
    "deriveddatacache",
    "binaries",
    ".git",
    ".svn",
    ".vs",
    ".idea",
    "__pycache__",
    "node_modules",
    "venv",
    ".venv",
    "$recycle.bin",
    "system volume information",
    "windows",
    "appdata",
    "program files",
    "program files (x86)",
    "programdata",
    "recovery",
    "perflogs",
    "msocache",
    "steamlibrary",
}

PROJECT_INTERNAL_SKIP_DIRS = {"content", "build", "platforms", "source", "config"}
UPROJECT_PATH_IN_TEXT_RE = re.compile(r'([A-Za-z]:[/\\][^"\r\n<>|?*]+\.uproject)', re.IGNORECASE)
CREATED_PATH_IN_INI_RE = re.compile(r'CreatedProjectPaths\s*=\s*(.+)', re.IGNORECASE)

GUID_RE = re.compile(r"^\{?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\}?$")
VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?$")
FOLDER_VERSION_HINT_RE = re.compile(r"(?<!\d)(4\.\d{1,2}|5\.\d{1,2})(?!\d)")
LOG_BRANCH_RE = re.compile(r"\+\+UE([45])\+Release-(\d+)\.(\d+)", re.IGNORECASE)
LOG_VERSION_RE = re.compile(r"EngineVersion[:=]\s*(\d+)\.(\d+)\.(\d+)", re.IGNORECASE)


@dataclass(slots=True)
class UEEngine:
    """Represents a discovered local Unreal Engine installation."""

    root_path: str
    major: int
    minor: int
    patch: int = 0
    changelist: int = 0
    compatible_changelist: int = 0
    branch_name: str = ""
    editor_exe: str = ""
    guid: Optional[str] = None
    source: str = "disk"  # "registry" | "launcher" | "disk" | "manual"
    is_licensee: bool = False

    @property
    def major_minor(self) -> str:
        return f"{self.major}.{self.minor}"

    @property
    def version_str(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    @property
    def display_name(self) -> str:
        tag = " (自定义源码)" if self.is_licensee else ""
        return f"UE {self.version_str}{tag}"

    @property
    def version_tuple(self) -> Tuple[int, int, int]:
        return (self.major, self.minor, self.patch)


@dataclass(slots=True)
class UEProject:
    """Represents a discovered .uproject file and its parsed metadata."""

    uproject_path: str
    name: str
    engine_association: str
    description: str = ""
    category: str = ""
    plugins: List[str] = field(default_factory=list)
    has_cpp_modules: bool = False
    thumbnail_path: Optional[str] = None
    last_modified: float = 0.0
    inferred_version: Optional[str] = None
    inferred_reason: str = ""
    parse_error: Optional[str] = None

    @property
    def project_dir(self) -> str:
        return str(Path(self.uproject_path).parent)

    @property
    def is_guid_association(self) -> bool:
        return bool(self.engine_association and GUID_RE.match(self.engine_association.strip()))

    @property
    def original_version_group(self) -> str:
        """Bucket label used for automatic version distinction."""
        assoc = self.engine_association.strip()
        if not assoc:
            if self.inferred_version:
                return f"未绑定 (推断 {self.inferred_version})"
            return "未绑定引擎"
        m = VERSION_RE.match(assoc)
        if m:
            return f"UE {m.group(1)}.{m.group(2)}"
        if self.is_guid_association:
            if self.inferred_version:
                return f"GUID (推断 UE {self.inferred_version})"
            return "自定义/GUID 版本"
        return f"自定义 ({assoc})"


def normalize_path(path_str: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.realpath(path_str)))


def parse_version_str(ver: str) -> Optional[Tuple[int, int, int]]:
    m = VERSION_RE.match(ver.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def _find_editor_exe(engine_root: Path) -> Optional[Path]:
    win64 = engine_root / "Engine" / "Binaries" / "Win64"
    for exe_name in ("UnrealEditor.exe", "UE4Editor.exe"):
        candidate = win64 / exe_name
        if candidate.is_file():
            try:
                if candidate.stat().st_size >= 10_000:
                    return candidate
            except OSError:
                continue
    return None


def inspect_engine_dir(
    engine_root: Path,
    guid: Optional[str] = None,
    source: str = "disk",
) -> Optional[UEEngine]:
    """Validate a real Unreal Engine root folder and parse Build.version."""
    try:
        if not engine_root.is_dir():
            return None
        editor_exe = _find_editor_exe(engine_root)
        if editor_exe is None:
            return None

        engine_dir = engine_root / "Engine"
        build_ver_path = engine_dir / "Build" / "Build.version"
        base_ini_path = engine_dir / "Config" / "BaseEngine.ini"
        content_dir = engine_dir / "Content"
        if not build_ver_path.is_file() or not base_ini_path.is_file() or not content_dir.is_dir():
            return None

        try:
            data = json.loads(build_ver_path.read_text(encoding="utf-8-sig"))
            major = int(data.get("MajorVersion", 0))
            minor = int(data.get("MinorVersion", 0))
            patch = int(data.get("PatchVersion", 0))
            changelist = int(data.get("Changelist", 0))
            compat_cl = int(data.get("CompatibleChangelist", 0))
            branch_name = str(data.get("BranchName", ""))
            is_licensee = bool(data.get("IsLicenseeVersion", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

        if major < 4:
            return None
        low_branch = branch_name.lower()
        if "fortnite" in low_branch or "twinmotion" in low_branch:
            return None

        return UEEngine(
            root_path=os.path.normpath(os.path.realpath(str(engine_root))),
            major=major,
            minor=minor,
            patch=patch,
            changelist=changelist,
            compatible_changelist=compat_cl,
            branch_name=branch_name,
            editor_exe=str(editor_exe),
            guid=guid,
            source=source,
            is_licensee=is_licensee,
        )
    except OSError:
        return None


def _read_registry_engines() -> Tuple[Dict[str, UEEngine], Dict[str, str]]:
    """Return (engines_by_norm_path, guid_by_norm_path) from Windows Registry."""
    engines: Dict[str, UEEngine] = {}
    guids: Dict[str, str] = {}
    if winreg is None:
        return engines, guids

    # 1. HKCU\SOFTWARE\Epic Games\Unreal Engine\Builds (GUID -> Path)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\Epic Games\Unreal Engine\Builds") as key:
            idx = 0
            while True:
                try:
                    name, val, _ = winreg.EnumValue(key, idx)
                    idx += 1
                    if isinstance(val, str) and val.strip():
                        p = Path(val.strip())
                        norm = normalize_path(str(p))
                        guids[norm] = name.strip()
                        eng = inspect_engine_dir(p, guid=name.strip(), source="registry")
                        if eng is not None:
                            engines[norm] = eng
                except OSError:
                    break
    except OSError:
        pass

    # 2. HKLM\SOFTWARE\EpicGames\Unreal Engine\*
    for root_hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for subkey in (
            r"SOFTWARE\EpicGames\Unreal Engine",
            r"SOFTWARE\WOW6432Node\EpicGames\Unreal Engine",
        ):
            try:
                with winreg.OpenKey(root_hive, subkey) as key:
                    idx = 0
                    while True:
                        try:
                            sub_name = winreg.EnumKey(key, idx)
                            idx += 1
                            with winreg.OpenKey(key, sub_name) as ver_key:
                                installed_dir, _ = winreg.QueryValueEx(ver_key, "InstalledDirectory")
                                if isinstance(installed_dir, str) and installed_dir.strip():
                                    p = Path(installed_dir.strip())
                                    norm = normalize_path(str(p))
                                    eng = inspect_engine_dir(p, guid=guids.get(norm), source="registry")
                                    if eng is not None and norm not in engines:
                                        engines[norm] = eng
                        except OSError:
                            break
            except OSError:
                pass

    return engines, guids


def _read_launcher_installed_dat() -> List[Path]:
    """Read Epic Games Launcher LauncherInstalled.dat for installed UE paths."""
    dat_path = Path(r"C:\ProgramData\Epic\UnrealEngineLauncher\LauncherInstalled.dat")
    paths: List[Path] = []
    if not dat_path.is_file():
        return paths
    try:
        data = json.loads(dat_path.read_text(encoding="utf-8-sig"))
        for item in data.get("InstallationList", []):
            app_name = str(item.get("AppName", ""))
            loc = str(item.get("InstallLocation", ""))
            if loc and app_name.startswith("UE_") and Path(loc, "Engine").is_dir():
                paths.append(Path(loc))
    except (OSError, json.JSONDecodeError):
        pass
    return paths


def discover_fixed_drives() -> List[str]:
    """Return existing local fixed drive roots (e.g. ['C:\\\\', 'D:\\\\']), skipping network/removable drives."""
    drives: List[str] = []
    get_drive_type = None
    try:
        get_drive_type = ctypes.windll.kernel32.GetDriveTypeW
    except Exception:
        get_drive_type = None

    for letter in string.ascii_uppercase:
        drive = f"{letter}:\\"
        if not os.path.exists(drive):
            continue
        if get_drive_type is not None:
            try:
                if get_drive_type(drive) != 3:
                    continue
            except Exception:
                pass
        drives.append(drive)
    return drives


def _read_ue_known_project_paths() -> Tuple[List[Path], List[Path]]:
    """Return (uproject_files, project_root_dirs) recorded in UE / Epic config files."""
    uprojects: List[Path] = []
    project_dirs: List[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "")
    if not local_app:
        return uprojects, project_dirs

    ini_candidates: List[Path] = []
    ue_dir = Path(local_app) / "UnrealEngine"
    if ue_dir.is_dir():
        try:
            for ver_dir in ue_dir.iterdir():
                cfg_dir = ver_dir / "Saved" / "Config" / "WindowsEditor"
                if cfg_dir.is_dir():
                    for name in ("EditorSettings.ini", "Editor.ini", "Game.ini"):
                        f = cfg_dir / name
                        if f.is_file():
                            ini_candidates.append(f)
        except OSError:
            pass

    epic_cfg = Path(local_app) / "EpicGamesLauncher" / "Saved" / "Config" / "Windows"
    if epic_cfg.is_dir():
        for name in ("GameUserSettings.ini", "Engine.ini"):
            f = epic_cfg / name
            if f.is_file():
                ini_candidates.append(f)

    for ini_file in ini_candidates:
        try:
            text = ini_file.read_text(encoding="utf-8", errors="ignore")[:65536]
        except OSError:
            continue
        for m in UPROJECT_PATH_IN_TEXT_RE.finditer(text):
            p = Path(m.group(1).strip().strip('"'))
            if p.is_file():
                uprojects.append(p)
        for m in CREATED_PATH_IN_INI_RE.finditer(text):
            raw = m.group(1).strip().strip('"')
            if raw and os.path.isdir(raw):
                project_dirs.append(Path(raw))

    return uprojects, project_dirs


def scan_engines(
    scan_roots: Iterable[str],
    manual_engine_paths: Iterable[str] = (),
    max_depth: int = 3,
    auto_scan_drives: bool = False,
) -> List[UEEngine]:
    """Discover all local Unreal Engine installations from registry, launcher manifest, and disk."""
    engines_map, guid_map = _read_registry_engines()

    for loc in _read_launcher_installed_dat():
        norm = normalize_path(str(loc))
        if norm not in engines_map:
            eng = inspect_engine_dir(loc, guid=guid_map.get(norm), source="launcher")
            if eng:
                engines_map[norm] = eng

    for manual_path in manual_engine_paths:
        p = Path(manual_path)
        norm = normalize_path(str(p))
        eng = inspect_engine_dir(p, guid=guid_map.get(norm), source="manual")
        if eng:
            engines_map[norm] = eng

    visited_engine_dirs: Set[str] = set()

    def _walk_for_engines(root: Path, depth: int, depth_limit: int) -> None:
        if depth > depth_limit or not root.is_dir():
            return
        norm_dir = normalize_path(str(root))
        if norm_dir in visited_engine_dirs:
            return
        visited_engine_dirs.add(norm_dir)

        if (root / "Engine" / "Build" / "Build.version").is_file() or (
            root / "Engine" / "Binaries" / "Win64"
        ).is_dir():
            if norm_dir not in engines_map:
                eng = inspect_engine_dir(root, guid=guid_map.get(norm_dir), source="disk")
                if eng:
                    engines_map[norm_dir] = eng
            return

        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    low = entry.name.lower()
                    if low in SKIP_SCAN_DIRS or low in PROJECT_INTERNAL_SKIP_DIRS or low.startswith("."):
                        continue
                    if depth == 0 and low == "users":
                        continue
                    _walk_for_engines(Path(entry.path), depth + 1, depth_limit)
        except OSError:
            pass

    for root_str in scan_roots:
        if root_str and os.path.isdir(root_str):
            _walk_for_engines(Path(root_str), 0, max_depth)

    if auto_scan_drives:
        for drive in discover_fixed_drives():
            _walk_for_engines(Path(drive), 0, 2)

    result = list(engines_map.values())
    result.sort(key=lambda e: (e.major, e.minor, e.patch, e.root_path.lower()), reverse=True)
    return result


def register_engine_in_hkcu(engine: UEEngine) -> str:
    """Register an engine path in HKCU\\SOFTWARE\\Epic Games\\Unreal Engine\\Builds and return its GUID."""
    if winreg is None:
        raise RuntimeError("Windows Registry is unavailable on this platform.")
    guid = engine.guid or f"{{{str(uuid.uuid4()).upper()}}}"
    reg_path = r"SOFTWARE\Epic Games\Unreal Engine\Builds"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
        winreg.SetValueEx(key, guid, 0, winreg.REG_SZ, engine.root_path.replace("\\", "/"))
    engine.guid = guid
    return guid


def _infer_version_from_project(project_dir: Path, assoc: str, plugins: List[str]) -> Tuple[Optional[str], str]:
    """Infer UE version hints when EngineAssociation is missing or an orphaned GUID."""
    # 1. Check folder name (e.g., "我的项目2 5.8")
    folder_hint = FOLDER_VERSION_HINT_RE.search(project_dir.name)
    if folder_hint:
        return folder_hint.group(1), f"目录名提示 ({folder_hint.group(1)})"

    # 2. Check recent Saved/Logs/*.log for EngineVersion or BranchName
    logs_dir = project_dir / "Saved" / "Logs"
    if logs_dir.is_dir():
        try:
            log_files = sorted(
                (p for p in logs_dir.iterdir() if p.is_file() and p.suffix.lower() == ".log"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:3]
            for log_file in log_files:
                try:
                    head = log_file.read_text(encoding="utf-8", errors="ignore")[:16384]
                except OSError:
                    continue
                m_ver = LOG_VERSION_RE.search(head)
                if m_ver:
                    ver = f"{m_ver.group(1)}.{m_ver.group(2)}"
                    return ver, f"日志记录 ({ver})"
                m_branch = LOG_BRANCH_RE.search(head)
                if m_branch:
                    ver = f"{m_branch.group(2)}.{m_branch.group(3)}"
                    return ver, f"日志分支 ({ver})"
        except OSError:
            pass

    # 3. Check Plugins / Config heuristics
    plugin_set = {p.lower() for p in plugins}
    if "aiassistant" in plugin_set or "ineditordocumentation" in plugin_set:
        return "5.8", "插件特征 (AIAssistant -> UE 5.x)"
    if "gameplaystatetree" in plugin_set:
        return "5.4", "插件特征 (GameplayStateTree -> UE 5.4+)"

    default_engine = project_dir / "Config" / "DefaultEngine.ini"
    if default_engine.is_file():
        try:
            ini_text = default_engine.read_text(encoding="utf-8", errors="ignore")[:32768]
            if "r.Shadow.Virtual.Enable=1" in ini_text or "r.DynamicGlobalIlluminationMethod=1" in ini_text:
                return "5.0", "配置特征 (Lumen/VSM -> UE 5.x)"
        except OSError:
            pass

    if assoc and GUID_RE.match(assoc):
        return None, "孤立 GUID (未在本机注册表找到)"
    return None, ""


def _find_project_thumbnail(project_dir: Path, project_name: str) -> Optional[str]:
    candidates = [
        project_dir / f"{project_name}.png",
        project_dir / "Saved" / "AutoScreenshot.png",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def parse_uproject(uproject_path: Path) -> UEProject:
    """Parse a single .uproject file into a UEProject instance."""
    project_dir = uproject_path.parent
    name = uproject_path.stem
    try:
        mtime = uproject_path.stat().st_mtime
    except OSError:
        mtime = 0.0

    try:
        raw = uproject_path.read_text(encoding="utf-8-sig")
        data = json.loads(raw)
        assoc = str(data.get("EngineAssociation", "")).strip()
        desc = str(data.get("Description", "")).strip()
        cat = str(data.get("Category", "")).strip()
        plugins = [
            str(p.get("Name", "")).strip()
            for p in data.get("Plugins", [])
            if isinstance(p, dict) and p.get("Enabled", True) and p.get("Name")
        ]
        modules = data.get("Modules", [])
        has_cpp = bool(modules) or (project_dir / "Source").is_dir()

        inferred_ver, inferred_reason = (None, "")
        if not VERSION_RE.match(assoc):
            inferred_ver, inferred_reason = _infer_version_from_project(project_dir, assoc, plugins)

        return UEProject(
            uproject_path=os.path.normpath(str(uproject_path)),
            name=name,
            engine_association=assoc,
            description=desc,
            category=cat,
            plugins=plugins,
            has_cpp_modules=has_cpp,
            thumbnail_path=_find_project_thumbnail(project_dir, name),
            last_modified=mtime,
            inferred_version=inferred_ver,
            inferred_reason=inferred_reason,
        )
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return UEProject(
            uproject_path=os.path.normpath(str(uproject_path)),
            name=name,
            engine_association="",
            last_modified=mtime,
            parse_error=str(exc),
        )


def scan_projects(
    scan_roots: Iterable[str],
    manual_project_paths: Iterable[str] = (),
    max_depth: int = 4,
    engine_roots: Iterable[str] = (),
    auto_scan_drives: bool = False,
) -> List[UEProject]:
    """Scan configured directories and (optionally) fixed drives/user folders for .uproject files."""
    seen: Set[str] = set()
    visited_dirs: Set[str] = set()
    projects: List[UEProject] = []

    def _add_project(p: Path) -> None:
        if not p.is_file() or p.suffix.lower() != ".uproject":
            return
        norm = normalize_path(str(p))
        if norm in seen:
            return
        seen.add(norm)
        projects.append(parse_uproject(p))

    for manual_p in manual_project_paths:
        _add_project(Path(manual_p))

    def _walk(
        directory: Path,
        depth: int,
        depth_limit: int,
        skip_users_at_root: bool = False,
        budget: Optional[List[int]] = None,
    ) -> None:
        if depth > depth_limit or not directory.is_dir():
            return
        if budget is not None:
            if budget[0] <= 0:
                return
            budget[0] -= 1

        norm_dir = normalize_path(str(directory))
        if norm_dir in visited_dirs:
            return
        visited_dirs.add(norm_dir)

        if (directory / "Engine" / "Build" / "Build.version").is_file():
            return

        found_here = False
        subdirs: List[Path] = []
        try:
            with os.scandir(directory) as entries:
                entry_list = list(entries)
        except OSError:
            return

        dir_names_low = {
            entry.name.lower() for entry in entry_list if entry.is_dir(follow_symlinks=False)
        }
        is_ue_proj_folder = "config" in dir_names_low and "content" in dir_names_low

        for entry in entry_list:
            if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".uproject"):
                _add_project(Path(entry.path))
                found_here = True
            elif entry.is_dir(follow_symlinks=False):
                low = entry.name.lower()
                if low in SKIP_SCAN_DIRS or low.startswith(".") or low == "engine":
                    continue
                if skip_users_at_root and depth == 0 and low == "users":
                    continue
                if is_ue_proj_folder and low in PROJECT_INTERNAL_SKIP_DIRS:
                    continue
                subdirs.append(Path(entry.path))

        if not found_here:
            for sub in subdirs:
                _walk(sub, depth + 1, depth_limit, skip_users_at_root=False, budget=budget)

    for root_str in scan_roots:
        if root_str and os.path.isdir(root_str):
            _walk(Path(root_str), 0, max_depth)

    if auto_scan_drives:
        known_uprojs, known_dirs = _read_ue_known_project_paths()
        for kp in known_uprojs:
            _add_project(kp)
        for kd in known_dirs:
            if kd.is_dir():
                _walk(kd, 0, max_depth)

        for eng_root in engine_roots:
            if eng_root:
                parent = Path(eng_root).parent
                if parent.is_dir() and parent != parent.parent:
                    _walk(parent, 0, max_depth, budget=[4000])

        home = Path.home()
        for user_sub in (
            home / "Documents" / "Unreal Projects",
            home / "Desktop",
            home / "Documents",
            home / "Downloads",
            home / "OneDrive" / "Desktop",
            home / "OneDrive" / "Documents",
        ):
            if user_sub.is_dir():
                _walk(user_sub, 0, 4, budget=[3000])

        sys_drive = os.path.splitdrive(os.environ.get("SystemRoot", "C:\\Windows"))[0].lower()
        for drive in discover_fixed_drives():
            is_sys = os.path.splitdrive(drive)[0].lower() == sys_drive
            _walk(
                Path(drive),
                0,
                3 if is_sys else 4,
                skip_users_at_root=True,
                budget=[6000],
            )

    projects.sort(key=lambda pr: (-pr.last_modified, pr.name.lower()))
    return projects
