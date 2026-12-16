"""Smart engine matching and auto-adaptation logic for Unreal Engine projects."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ue_scanner import UEEngine, UEProject, normalize_path, parse_version_str


@dataclass(slots=True)
class EngineMatch:
    """Result of matching a UEProject against available local UEEngines."""

    engine: Optional[UEEngine]
    match_type: str  # "manual" | "exact_guid" | "exact_version" | "inferred_exact" | "auto_upgrade" | "fallback_latest" | "downgrade_risk" | "unmatched"
    confidence: str  # "manual" | "exact" | "adapted" | "warning" | "none"
    reason: str
    needs_conversion: bool = False

    @property
    def badge_text(self) -> str:
        if self.engine is None:
            return "未找到可用引擎"
        ver = self.engine.version_str
        if self.match_type == "manual":
            return f"手动指定 UE {ver}"
        if self.match_type in ("exact_guid", "exact_version"):
            return f"精确匹配 UE {ver}"
        if self.match_type == "inferred_exact":
            return f"智能识别 → UE {ver}"
        if self.match_type == "auto_upgrade":
            return f"自动适配 → UE {ver}"
        if self.match_type == "fallback_latest":
            return f"默认适配 → UE {ver}"
        if self.match_type == "downgrade_risk":
            return f"低版本回退 → UE {ver}"
        return f"UE {ver}"


def _norm_guid(guid: str) -> str:
    return guid.strip().strip("{}").upper()


def _version_distance(candidate: Tuple[int, int, int], target: Tuple[int, int, int]) -> Tuple[int, int, int]:
    """Comparable distance tuple favoring smallest major/minor/patch jump."""
    return (
        candidate[0] - target[0],
        candidate[1] - target[1],
        candidate[2] - target[2],
    )


def _select_compatible_engine(
    engines: List[UEEngine],
    target_tuple: Optional[Tuple[int, int, int]],
    policy: str,
) -> Tuple[Optional[UEEngine], str, str, str, bool]:
    """Select the best compatible engine according to policy.

    Returns (engine, match_type, confidence, reason, needs_conversion).
    """
    if not engines:
        return None, "unmatched", "none", "本机未发现任何可用 UE 引擎", False

    if policy == "latest_first":
        best = max(engines, key=lambda e: (e.major, e.minor, e.patch, 1 if e.guid else 0))
        needs_conv = target_tuple is None or (best.major, best.minor) != (target_tuple[0], target_tuple[1])
        t_str = f"{target_tuple[0]}.{target_tuple[1]}" if target_tuple else "未知版本"
        return (
            best,
            "fallback_latest",
            "adapted",
            f"最新引擎优先策略 ({t_str} → UE {best.version_str})",
            needs_conv,
        )

    if target_tuple is not None:
        t_maj, t_min, _ = target_tuple
        # 1. Forward-compatible engines (same or newer Major.Minor), pick closest upward jump
        forward = [e for e in engines if (e.major, e.minor) >= (t_maj, t_min)]
        if forward:
            # Prefer smallest (major, minor) above target, then highest patch of that version, then registered
            best = min(
                forward,
                key=lambda e: (
                    e.major - t_maj,
                    e.minor - t_min,
                    -e.patch,
                    0 if e.guid else 1,
                ),
            )
            same_mm = (best.major, best.minor) == (t_maj, t_min)
            return (
                best,
                "auto_upgrade" if not same_mm else "inferred_exact",
                "adapted",
                f"智能兼容适配 ({t_maj}.{t_min} → UE {best.version_str}，最小版本跨度优先)",
                not same_mm,
            )

        # 2. No newer engine installed -> fallback to highest older engine with warning
        oldest_fallback = max(engines, key=lambda e: (e.major, e.minor, e.patch))
        return (
            oldest_fallback,
            "downgrade_risk",
            "warning",
            f"缺少 >= {t_maj}.{t_min} 引擎，回退到 UE {oldest_fallback.version_str} (可能存在资产不兼容)",
            True,
        )

    # Target completely unknown (e.g., orphaned GUID with no hints):
    # Prefer registered UE5 engine if available, otherwise closest stable UE5 (lowest 5.x or highest overall)
    registered = [e for e in engines if e.guid]
    if registered:
        best = max(registered, key=lambda e: (e.major, e.minor, e.patch))
        return (
            best,
            "fallback_latest",
            "adapted",
            f"原 GUID 未注册且无版本线索，自动选择已注册引擎 UE {best.version_str}",
            True,
        )

    best = max(engines, key=lambda e: (e.major, e.minor, e.patch))
    return (
        best,
        "fallback_latest",
        "adapted",
        f"原版本未识别，自动选择本机可用引擎 UE {best.version_str}",
        True,
    )


def match_engine_for_project(
    project: UEProject,
    engines: List[UEEngine],
    overrides: Optional[Dict[str, str]] = None,
    policy: str = "smart_compatible",
) -> EngineMatch:
    """Resolve the best local UEEngine for a given UEProject."""
    if not engines:
        return EngineMatch(
            engine=None,
            match_type="unmatched",
            confidence="none",
            reason="本机未检测到 Unreal Engine，请先添加或扫描引擎目录",
            needs_conversion=False,
        )

    overrides = overrides or {}
    norm_proj = normalize_path(project.uproject_path)

    # 1. Explicit manual override saved by user
    override_root = overrides.get(norm_proj)
    if override_root:
        norm_override = normalize_path(override_root)
        for eng in engines:
            if normalize_path(eng.root_path) == norm_override:
                return EngineMatch(
                    engine=eng,
                    match_type="manual",
                    confidence="manual",
                    reason=f"使用用户手动指定的引擎 UE {eng.version_str}",
                    needs_conversion=False,
                )

    assoc = project.engine_association.strip()

    # 2. Exact GUID match (registered source/custom build)
    if assoc and project.is_guid_association:
        target_guid = _norm_guid(assoc)
        for eng in engines:
            if eng.guid and _norm_guid(eng.guid) == target_guid:
                return EngineMatch(
                    engine=eng,
                    match_type="exact_guid",
                    confidence="exact",
                    reason=f"精确匹配本机注册 GUID {eng.guid}",
                    needs_conversion=False,
                )

    # 3. Exact numeric version match (e.g., "5.4", "5.8", "5.4.4")
    parsed_assoc = parse_version_str(assoc) if assoc else None
    if parsed_assoc is not None:
        t_maj, t_min, t_patch = parsed_assoc
        exact_mm = [e for e in engines if e.major == t_maj and e.minor == t_min]
        if exact_mm:
            # Prefer exact patch if specified, else highest patch + registered
            best = max(
                exact_mm,
                key=lambda e: (
                    1 if (t_patch > 0 and e.patch == t_patch) else 0,
                    e.patch,
                    1 if e.guid else 0,
                ),
            )
            return EngineMatch(
                engine=best,
                match_type="exact_version",
                confidence="exact",
                reason=f"精确匹配项目版本 {assoc} → UE {best.version_str}",
                needs_conversion=False,
            )

    # 4. Stop if user explicitly disabled auto-adaptation
    if policy == "exact_only":
        return EngineMatch(
            engine=None,
            match_type="unmatched",
            confidence="none",
            reason=f"未找到与 '{assoc or '未绑定'}' 精确匹配的引擎（已关闭自动适配）",
            needs_conversion=True,
        )

    # 5. Inferred version match (for orphaned GUID or empty association)
    if parsed_assoc is None and project.inferred_version:
        inferred_tuple = parse_version_str(project.inferred_version)
        if inferred_tuple is not None:
            i_maj, i_min, _ = inferred_tuple
            inferred_exact = [e for e in engines if e.major == i_maj and e.minor == i_min]
            if inferred_exact:
                best = max(inferred_exact, key=lambda e: (e.patch, 1 if e.guid else 0))
                return EngineMatch(
                    engine=best,
                    match_type="inferred_exact",
                    confidence="adapted",
                    reason=f"通过{project.inferred_reason}自动匹配 UE {best.version_str}",
                    needs_conversion=True,
                )
            # No exact match for inferred version -> adapt from inferred target
            eng, mtype, conf, reason, needs_conv = _select_compatible_engine(
                engines, inferred_tuple, policy
            )
            return EngineMatch(
                engine=eng,
                match_type=mtype,
                confidence=conf,
                reason=f"基于{project.inferred_reason}，{reason}",
                needs_conversion=needs_conv,
            )

    # 6. Cross-version / fallback auto-adaptation
    eng, mtype, conf, reason, needs_conv = _select_compatible_engine(
        engines, parsed_assoc, policy
    )
    return EngineMatch(
        engine=eng,
        match_type=mtype,
        confidence=conf,
        reason=reason,
        needs_conversion=needs_conv,
    )


def apply_engine_association(
    project: UEProject,
    engine: UEEngine,
    prefer_guid: bool = False,
) -> Tuple[Path, str]:
    """Update a .uproject file's EngineAssociation to match the chosen engine (creating a .bak backup first)."""
    uproject_file = Path(project.uproject_path)
    backup_file = uproject_file.with_suffix(".uproject.bak")
    if not backup_file.exists():
        shutil.copy2(uproject_file, backup_file)

    data = json.loads(uproject_file.read_text(encoding="utf-8-sig"))
    new_assoc = engine.guid if (prefer_guid and engine.guid) else engine.major_minor
    data["EngineAssociation"] = new_assoc
    uproject_file.write_text(
        json.dumps(data, ensure_ascii=False, indent="\t") + "\n",
        encoding="utf-8",
    )
    project.engine_association = new_assoc
    return backup_file, new_assoc
