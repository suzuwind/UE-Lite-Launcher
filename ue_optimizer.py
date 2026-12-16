"""UE launch optimizer: real-time memory guard, safe DefaultEngine.ini shader threading, and versioned shared DDC management."""

from __future__ import annotations

import ctypes
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


SHADER_SECTION = "[DevOptions.Shaders]"
SHADER_KEY = "NumUnusedShaderCompilingThreads"
DDC_TRASH_DIR_NAME = ".uel_trash"
SECTION_HEADER_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*$")
SHADER_KEY_RE = re.compile(r"^\s*NumUnusedShaderCompilingThreads\s*=.*$", re.IGNORECASE)


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


@dataclass(slots=True)
class MemoryStatus:
    avail_gb: float
    total_gb: float
    memory_load_pct: int


@dataclass(slots=True)
class ShaderThreadPlan:
    avail_gb: float
    cpu_cores: int
    unused_threads: int
    worker_threads: int


@dataclass(slots=True)
class DDCStats:
    base_dir: str
    exists: bool
    total_bytes: int = 0
    file_count: int = 0
    version_breakdown: Dict[str, int] = field(default_factory=dict)
    trash_bytes: int = 0
    trash_file_count: int = 0
    trash_batches: int = 0


@dataclass(slots=True)
class DDCCleanResult:
    ok: bool
    freed_bytes: int = 0
    deleted_entries: int = 0
    skipped_locked: int = 0
    error_message: str = ""
    moved_to_trash: bool = False
    trash_batch_id: str = ""


@dataclass(slots=True)
class DDCRestoreResult:
    ok: bool
    restored_bytes: int = 0
    restored_entries: int = 0
    skipped_conflicts: int = 0
    batch_id: str = ""
    error_message: str = ""


def format_bytes(num_bytes: int) -> str:
    """Format byte count into human-readable MB or GB (or KB/B for small sizes)."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    kb = num_bytes / 1024.0
    if kb < 1024.0:
        return f"{kb:.1f} KB"
    mb = kb / 1024.0
    if mb < 1024.0:
        return f"{mb:.1f} MB"
    gb = mb / 1024.0
    return f"{gb:.2f} GB"


def get_memory_status() -> MemoryStatus:
    """Query Windows physical memory status via GlobalMemoryStatusEx."""
    stat = _MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    try:
        ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        if ok:
            gb = 1024.0 ** 3
            return MemoryStatus(
                avail_gb=round(stat.ullAvailPhys / gb, 2),
                total_gb=round(stat.ullTotalPhys / gb, 2),
                memory_load_pct=int(stat.dwMemoryLoad),
            )
    except Exception:
        pass
    return MemoryStatus(avail_gb=8.0, total_gb=16.0, memory_load_pct=50)


def get_available_memory_gb() -> float:
    """Return currently available physical RAM in GB."""
    return get_memory_status().avail_gb


def compute_shader_thread_plan(avail_gb: float, cpu_cores: Optional[int] = None) -> ShaderThreadPlan:
    """Compute NumUnusedShaderCompilingThreads from available physical memory and logical cores."""
    cores = max(2, int(cpu_cores if cpu_cores is not None else (os.cpu_count() or 4)))

    if avail_gb < 3.5:
        target_workers = 2
        raw_unused = cores - target_workers
    elif avail_gb < 6.0:
        target_workers = 4
        raw_unused = cores - target_workers
    elif avail_gb < 9.0:
        target_workers = max(4, cores // 2)
        raw_unused = cores - target_workers
    else:
        raw_unused = 2

    # Keep at least 2 unused threads and at most cpu_cores - 1
    unused = max(2, min(cores - 1, raw_unused))
    workers = max(1, cores - unused)
    return ShaderThreadPlan(
        avail_gb=round(avail_gb, 2),
        cpu_cores=cores,
        unused_threads=unused,
        worker_threads=workers,
    )


def apply_shader_thread_limit(project_dir: str | Path, unused_threads: int) -> Path:
    """Safely update or insert NumUnusedShaderCompilingThreads under [DevOptions.Shaders] line-by-line."""
    cfg_dir = Path(project_dir) / "Config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    ini_path = cfg_dir / "DefaultEngine.ini"
    target_line = f"{SHADER_KEY}={int(unused_threads)}"

    if not ini_path.is_file():
        ini_path.write_text(f"{SHADER_SECTION}\n{target_line}\n", encoding="utf-8")
        return ini_path

    raw_bytes = ini_path.read_bytes()
    newline = "\r\n" if b"\r\n" in raw_bytes else "\n"
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()

    sec_start = -1
    sec_end = len(lines)
    for idx, line in enumerate(lines):
        m = SECTION_HEADER_RE.match(line)
        if m:
            sec_name = m.group(1).strip().lower()
            if sec_start == -1 and sec_name == "devoptions.shaders":
                sec_start = idx
            elif sec_start != -1:
                sec_end = idx
                break

    if sec_start == -1:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(SHADER_SECTION)
        lines.append(target_line)
    else:
        replaced = False
        for i in range(sec_start + 1, sec_end):
            if SHADER_KEY_RE.match(lines[i]):
                lines[i] = target_line
                replaced = True
                break
        if not replaced:
            insert_at = sec_end
            while insert_at > sec_start + 1 and not lines[insert_at - 1].strip():
                insert_at -= 1
            lines.insert(insert_at, target_line)

    out_text = newline.join(lines) + newline
    ini_path.write_text(out_text, encoding="utf-8")
    return ini_path


def get_version_ddc_tag(major: int, minor: int) -> str:
    """Return normalized version directory name such as UE_5.4 or UE_4.27."""
    return f"UE_{major}.{minor}"


def prepare_versioned_ddc_env(
    base_ddc_dir: str,
    version_tag: str,
    base_env: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[Dict[str, str]], str]:
    """Create <base_ddc_dir>/<version_tag> and return process-scoped env dict with UE-LocalDataCachePath."""
    cleaned = base_ddc_dir.strip()
    if not cleaned:
        return None, ""

    target_dir = Path(cleaned) / version_tag
    target_dir.mkdir(parents=True, exist_ok=True)

    env = dict(base_env if base_env is not None else os.environ)
    env["UE-LocalDataCachePath"] = os.path.normpath(str(target_dir))
    return env, os.path.normpath(str(target_dir))


def _dir_size_and_count(root: Path) -> Tuple[int, int]:
    total_bytes = 0
    file_count = 0
    stack = [root]
    while stack:
        curr = stack.pop()
        try:
            with os.scandir(curr) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total_bytes += entry.stat(follow_symlinks=False).st_size
                            file_count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total_bytes, file_count


def get_ddc_stats(base_ddc_dir: str) -> DDCStats:
    """Calculate total active DDC usage, per-version breakdown, and restorable trash size."""
    cleaned = base_ddc_dir.strip()
    if not cleaned:
        return DDCStats(base_dir="", exists=False)

    root = Path(cleaned)
    if not root.is_dir():
        return DDCStats(base_dir=os.path.normpath(cleaned), exists=False)

    total_bytes = 0
    file_count = 0
    breakdown: Dict[str, int] = {}
    trash_bytes = 0
    trash_files = 0
    trash_batches = 0

    try:
        with os.scandir(root) as it:
            for entry in it:
                try:
                    if entry.name == DDC_TRASH_DIR_NAME and entry.is_dir(follow_symlinks=False):
                        trash_root = Path(entry.path)
                        trash_bytes, trash_files = _dir_size_and_count(trash_root)
                        with os.scandir(trash_root) as tit:
                            for b_entry in tit:
                                if b_entry.is_dir(follow_symlinks=False):
                                    _, b_files = _dir_size_and_count(Path(b_entry.path))
                                    if b_files > 0:
                                        trash_batches += 1
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        sub_bytes, sub_files = _dir_size_and_count(Path(entry.path))
                        total_bytes += sub_bytes
                        file_count += sub_files
                        breakdown[entry.name] = sub_bytes
                    elif entry.is_file(follow_symlinks=False):
                        sz = entry.stat(follow_symlinks=False).st_size
                        total_bytes += sz
                        file_count += 1
                except OSError:
                    continue
    except OSError:
        pass

    return DDCStats(
        base_dir=os.path.normpath(str(root)),
        exists=True,
        total_bytes=total_bytes,
        file_count=file_count,
        version_breakdown=breakdown,
        trash_bytes=trash_bytes,
        trash_file_count=trash_files,
        trash_batches=trash_batches,
    )


def _norm_real(p: Path) -> str:
    return os.path.normcase(os.path.normpath(os.path.realpath(str(p))))


def validate_ddc_clean_target(
    base_ddc_dir: str,
    known_project_dirs: Iterable[str] = (),
    known_engine_dirs: Iterable[str] = (),
) -> Tuple[bool, str]:
    """Ensure base_ddc_dir is safe to clean (forbids drive roots, system/home dirs, projects, and engines)."""
    cleaned = base_ddc_dir.strip()
    if not cleaned:
        return False, "未设置共享 DDC 目录"

    target = Path(cleaned)
    if not target.is_dir():
        return False, f"共享 DDC 目录不存在: {cleaned}"

    resolved = Path(os.path.realpath(str(target)))
    if resolved == resolved.parent or len(resolved.parts) <= 1:
        return False, f"安全校验拦截：禁止清理磁盘根目录 ({resolved})"

    norm_target = _norm_real(resolved)

    home = Path.home()
    forbidden_exact = {
        _norm_real(Path(os.environ.get("SystemRoot", r"C:\Windows"))),
        _norm_real(Path(os.environ.get("ProgramFiles", r"C:\Program Files"))),
        _norm_real(Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))),
        _norm_real(Path(os.environ.get("ProgramData", r"C:\ProgramData"))),
        _norm_real(home),
        _norm_real(home.parent),
        _norm_real(home / "Desktop"),
        _norm_real(home / "Documents"),
        _norm_real(home / "Downloads"),
    }
    if norm_target in forbidden_exact:
        return False, f"安全校验拦截：禁止清理系统或用户目录 ({resolved})"

    for proj_dir in known_project_dirs:
        if not proj_dir:
            continue
        np = _norm_real(Path(proj_dir))
        if norm_target == np or np.startswith(norm_target + os.sep) or norm_target.startswith(np + os.sep):
            return False, f"安全校验拦截：目标目录与 UE 项目目录重叠 ({proj_dir})"

    for eng_dir in known_engine_dirs:
        if not eng_dir:
            continue
        ne = _norm_real(Path(eng_dir))
        if norm_target == ne or ne.startswith(norm_target + os.sep) or norm_target.startswith(ne + os.sep):
            return False, f"安全校验拦截：目标目录与 UE 引擎目录重叠 ({eng_dir})"

    try:
        for entry in os.scandir(resolved):
            if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".uproject"):
                return False, "安全校验拦截：目录内包含 .uproject 工程文件"
        if (resolved / "Config" / "DefaultEngine.ini").is_file() and (resolved / "Content").is_dir():
            return False, "安全校验拦截：目标看起来是 UE 项目工程目录"
        if (resolved / "Engine" / "Build" / "Build.version").is_file():
            return False, "安全校验拦截：目标看起来是 UE 引擎目录"
    except OSError:
        pass

    return True, ""


def _remove_tree_best_effort(target: Path) -> Tuple[int, int, int]:
    """Recursively delete unlocked files/dirs inside target; return (freed_bytes, deleted_entries, skipped_locked)."""
    freed = 0
    deleted = 0
    skipped = 0
    if not target.exists():
        return 0, 0, 0

    for sub_root, dirs, files in os.walk(target, topdown=False):
        for fname in files:
            fp = Path(sub_root) / fname
            try:
                sz = fp.stat(follow_symlinks=False).st_size
                fp.unlink()
                freed += sz
                deleted += 1
            except OSError:
                skipped += 1
        for dname in dirs:
            dp = Path(sub_root) / dname
            try:
                dp.rmdir()
            except OSError:
                pass
    try:
        target.rmdir()
        deleted += 1
    except OSError:
        pass
    return freed, deleted, skipped


def _move_tree_to_dest(src_root: Path, dst_root: Path, skip_existing: bool = False) -> Tuple[int, int, int]:
    """Move files/dirs from src_root into dst_root atomically per item; return (moved_bytes, moved_entries, skipped)."""
    moved_bytes = 0
    moved_entries = 0
    skipped = 0

    if not dst_root.exists():
        sz, fcount = _dir_size_and_count(src_root)
        try:
            dst_root.parent.mkdir(parents=True, exist_ok=True)
            os.replace(str(src_root), str(dst_root))
            return sz, max(1, fcount), 0
        except OSError:
            pass

    dst_root.mkdir(parents=True, exist_ok=True)
    for sub_root, dirs, files in os.walk(src_root, topdown=True):
        rel = os.path.relpath(sub_root, src_root)
        target_dir = dst_root if rel == "." else (dst_root / rel)
        target_dir.mkdir(parents=True, exist_ok=True)

        remaining_dirs: List[str] = []
        for dname in dirs:
            s_dir = Path(sub_root) / dname
            t_dir = target_dir / dname
            if not t_dir.exists():
                sz, fcount = _dir_size_and_count(s_dir)
                try:
                    os.replace(str(s_dir), str(t_dir))
                    moved_bytes += sz
                    moved_entries += max(1, fcount)
                    continue
                except OSError:
                    pass
            remaining_dirs.append(dname)
        dirs[:] = remaining_dirs

        for fname in files:
            s_file = Path(sub_root) / fname
            t_file = target_dir / fname
            if skip_existing and t_file.exists():
                skipped += 1
                continue
            try:
                sz = s_file.stat(follow_symlinks=False).st_size
                os.replace(str(s_file), str(t_file))
                moved_bytes += sz
                moved_entries += 1
            except OSError:
                skipped += 1

    for sub_root, dirs, _files in os.walk(src_root, topdown=False):
        for dname in dirs:
            try:
                (Path(sub_root) / dname).rmdir()
            except OSError:
                pass
    try:
        src_root.rmdir()
    except OSError:
        pass
    return moved_bytes, moved_entries, skipped


def clean_ddc_directory(
    base_ddc_dir: str,
    known_project_dirs: Iterable[str] = (),
    known_engine_dirs: Iterable[str] = (),
    move_to_trash: bool = True,
) -> DDCCleanResult:
    """Safely clean cached files inside base_ddc_dir while preserving base_ddc_dir itself."""
    ok, reason = validate_ddc_clean_target(
        base_ddc_dir,
        known_project_dirs=known_project_dirs,
        known_engine_dirs=known_engine_dirs,
    )
    if not ok:
        return DDCCleanResult(ok=False, error_message=reason)

    root = Path(base_ddc_dir.strip())
    freed = 0
    deleted = 0
    skipped = 0
    batch_id = ""
    batch_dir: Optional[Path] = None

    try:
        entries = [e for e in os.scandir(root) if e.name != DDC_TRASH_DIR_NAME]
    except OSError as exc:
        return DDCCleanResult(ok=False, error_message=f"无法读取 DDC 目录: {exc}")

    if not entries:
        return DDCCleanResult(ok=True, moved_to_trash=move_to_trash)

    if move_to_trash:
        trash_root = root / DDC_TRASH_DIR_NAME
        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        batch_dir = trash_root / batch_id
        try:
            batch_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return DDCCleanResult(ok=False, error_message=f"无法创建 DDC 暂存回收目录: {exc}")

    for entry in entries:
        entry_path = Path(entry.path)
        try:
            if move_to_trash and batch_dir is not None:
                dest_path = batch_dir / entry.name
                if entry.is_dir(follow_symlinks=False):
                    b_sz, b_cnt, b_skip = _move_tree_to_dest(entry_path, dest_path)
                    freed += b_sz
                    deleted += b_cnt
                    skipped += b_skip
                elif entry.is_file(follow_symlinks=False):
                    sz = entry.stat(follow_symlinks=False).st_size
                    os.replace(str(entry_path), str(dest_path))
                    freed += sz
                    deleted += 1
            else:
                if entry.is_dir(follow_symlinks=False):
                    d_sz, d_cnt, d_skip = _remove_tree_best_effort(entry_path)
                    freed += d_sz
                    deleted += d_cnt
                    skipped += d_skip
                elif entry.is_file(follow_symlinks=False):
                    sz = entry.stat(follow_symlinks=False).st_size
                    entry_path.unlink()
                    freed += sz
                    deleted += 1
        except OSError:
            skipped += 1

    if batch_dir is not None and deleted == 0:
        try:
            batch_dir.rmdir()
        except OSError:
            pass
        batch_id = ""

    return DDCCleanResult(
        ok=True,
        freed_bytes=freed,
        deleted_entries=deleted,
        skipped_locked=skipped,
        moved_to_trash=move_to_trash,
        trash_batch_id=batch_id,
    )


def restore_ddc_backup(
    base_ddc_dir: str,
    batch_id: Optional[str] = None,
) -> DDCRestoreResult:
    """Restore previously cleaned DDC items from <base_ddc_dir>/.uel_trash back to <base_ddc_dir>."""
    cleaned = base_ddc_dir.strip()
    if not cleaned:
        return DDCRestoreResult(ok=False, error_message="未设置共享 DDC 目录")

    root = Path(cleaned)
    trash_root = root / DDC_TRASH_DIR_NAME
    if not trash_root.is_dir():
        return DDCRestoreResult(ok=False, error_message="当前没有可还原的清理记录")

    if batch_id:
        target_batch = trash_root / batch_id
        chosen_id = batch_id
    else:
        candidates = sorted(
            [p for p in trash_root.iterdir() if p.is_dir() and _dir_size_and_count(p)[1] > 0],
            key=lambda p: p.name,
            reverse=True,
        )
        if not candidates:
            return DDCRestoreResult(ok=False, error_message="暂存回收区为空，无可还原内容")
        target_batch = candidates[0]
        chosen_id = target_batch.name

    if not target_batch.is_dir():
        return DDCRestoreResult(ok=False, error_message=f"未找到可还原的批次: {chosen_id}")

    restored_bytes = 0
    restored_entries = 0
    skipped = 0

    for entry in list(os.scandir(target_batch)):
        src_path = Path(entry.path)
        dst_path = root / entry.name
        try:
            if entry.is_dir(follow_symlinks=False):
                b_sz, b_cnt, b_skip = _move_tree_to_dest(src_path, dst_path, skip_existing=True)
                restored_bytes += b_sz
                restored_entries += b_cnt
                skipped += b_skip
            elif entry.is_file(follow_symlinks=False):
                if dst_path.exists():
                    skipped += 1
                    continue
                sz = entry.stat(follow_symlinks=False).st_size
                os.replace(str(src_path), str(dst_path))
                restored_bytes += sz
                restored_entries += 1
        except OSError:
            skipped += 1

    try:
        target_batch.rmdir()
    except OSError:
        pass
    try:
        trash_root.rmdir()
    except OSError:
        pass

    return DDCRestoreResult(
        ok=True,
        restored_bytes=restored_bytes,
        restored_entries=restored_entries,
        skipped_conflicts=skipped,
        batch_id=chosen_id,
    )


def purge_ddc_trash(
    base_ddc_dir: str,
    known_project_dirs: Iterable[str] = (),
    known_engine_dirs: Iterable[str] = (),
) -> DDCCleanResult:
    """Permanently delete everything inside <base_ddc_dir>/.uel_trash to reclaim physical disk space."""
    ok, reason = validate_ddc_clean_target(
        base_ddc_dir,
        known_project_dirs=known_project_dirs,
        known_engine_dirs=known_engine_dirs,
    )
    if not ok:
        return DDCCleanResult(ok=False, error_message=reason)

    trash_root = Path(base_ddc_dir.strip()) / DDC_TRASH_DIR_NAME
    if not trash_root.is_dir():
        return DDCCleanResult(ok=True, moved_to_trash=False)

    freed, deleted, skipped = _remove_tree_best_effort(trash_root)
    return DDCCleanResult(
        ok=True,
        freed_bytes=freed,
        deleted_entries=deleted,
        skipped_locked=skipped,
        moved_to_trash=False,
    )
