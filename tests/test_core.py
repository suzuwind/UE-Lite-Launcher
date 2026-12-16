"""Unit tests for UE Light Launcher core scanner, matcher, and command builder."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from engine_matcher import apply_engine_association, match_engine_for_project
from fast_preview import FastPreviewWindow, inspect_project_preview_data
from launcher_config import LauncherConfig, load_config, save_config
from ue_optimizer import (
    apply_shader_thread_limit,
    clean_ddc_directory,
    compute_shader_thread_plan,
    format_bytes,
    get_available_memory_gb,
    get_ddc_stats,
    get_memory_status,
    get_version_ddc_tag,
    prepare_versioned_ddc_env,
    purge_ddc_trash,
    restore_ddc_backup,
    validate_ddc_clean_target,
)
from ue_runner import LaunchOptions, MonitorInfo, build_launch_command, parse_hotkey_spec, parse_resolution
from ue_scanner import UEEngine, UEProject, inspect_engine_dir, normalize_path, scan_engines, scan_projects


def _create_fake_engine(base: Path, name: str, major: int, minor: int, patch: int = 0) -> Path:
    eng_dir = base / name
    (eng_dir / "Engine" / "Build").mkdir(parents=True, exist_ok=True)
    (eng_dir / "Engine" / "Config").mkdir(parents=True, exist_ok=True)
    (eng_dir / "Engine" / "Content").mkdir(parents=True, exist_ok=True)
    (eng_dir / "Engine" / "Binaries" / "Win64").mkdir(parents=True, exist_ok=True)
    (eng_dir / "Engine" / "Build" / "Build.version").write_text(
        json.dumps(
            {
                "MajorVersion": major,
                "MinorVersion": minor,
                "PatchVersion": patch,
                "BranchName": f"++UE{major}+Release-{major}.{minor}",
            }
        ),
        encoding="utf-8",
    )
    (eng_dir / "Engine" / "Config" / "BaseEngine.ini").write_text("[/Script/Engine.Engine]\n", encoding="utf-8")
    exe_name = "UE4Editor.exe" if major == 4 else "UnrealEditor.exe"
    (eng_dir / "Engine" / "Binaries" / "Win64" / exe_name).write_bytes(b"MZ" + b"\x00" * 16384)
    return eng_dir


def _create_fake_uproject(
    base: Path,
    name: str,
    assoc: str,
    plugins: list[str] | None = None,
    has_cpp: bool = False,
) -> Path:
    proj_dir = base / name
    proj_dir.mkdir(parents=True, exist_ok=True)
    payload: dict = {"FileVersion": 3, "EngineAssociation": assoc}
    if plugins:
        payload["Plugins"] = [{"Name": p, "Enabled": True} for p in plugins]
    if has_cpp:
        payload["Modules"] = [{"Name": name, "Type": "Runtime"}]
    uproj = proj_dir / f"{name}.uproject"
    uproj.write_text(json.dumps(payload), encoding="utf-8")
    return uproj


class TestUELightLauncher(unittest.TestCase):
    def test_scan_engines_and_projects_distinguishes_versions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            e54 = _create_fake_engine(root, "UE_5.4", 5, 4, 4)
            e58 = _create_fake_engine(root, "UE_5.8", 5, 8, 4)

            _create_fake_uproject(root, "Proj427", "4.27")
            _create_fake_uproject(root, "Proj54", "5.4", has_cpp=True)
            _create_fake_uproject(root, "Proj58", "5.8")
            _create_fake_uproject(
                root,
                "ProjGuid",
                "{49BE51E3-456E-CFA5-09C8-1C84D607046C}",
                plugins=["GameplayStateTree"],
            )

            engines = scan_engines([str(root)], max_depth=2)
            # Note: registry engines on host might also appear; assert our synthetic ones exist
            roots_found = {normalize_path(e.root_path) for e in engines}
            self.assertIn(normalize_path(str(e54)), roots_found)
            self.assertIn(normalize_path(str(e58)), roots_found)

            projects = scan_projects([str(root)], max_depth=2)
            by_name = {p.name: p for p in projects}
            self.assertEqual(set(by_name.keys()), {"Proj427", "Proj54", "Proj58", "ProjGuid"})
            self.assertEqual(by_name["Proj427"].original_version_group, "UE 4.27")
            self.assertEqual(by_name["Proj54"].original_version_group, "UE 5.4")
            self.assertTrue(by_name["Proj54"].has_cpp_modules)
            self.assertEqual(by_name["Proj58"].original_version_group, "UE 5.8")
            self.assertEqual(by_name["ProjGuid"].inferred_version, "5.4")
            self.assertIn("5.4", by_name["ProjGuid"].original_version_group)

    def test_engine_auto_matching_logic(self) -> None:
        eng54 = UEEngine(
            root_path=r"E:\ue\UE_5.4",
            major=5,
            minor=4,
            patch=4,
            editor_exe=r"E:\ue\UE_5.4\Engine\Binaries\Win64\UnrealEditor.exe",
            guid="{33848E41-46CB-1C6C-C8B9-2DB21E26821F}",
        )
        eng58 = UEEngine(
            root_path=r"E:\ue\UE_5.8",
            major=5,
            minor=8,
            patch=4,
            editor_exe=r"E:\ue\UE_5.8\Engine\Binaries\Win64\UnrealEditor.exe",
            guid=None,
        )
        engines = [eng58, eng54]

        # 1. Exact version match (unregistered UE 5.8)
        p58 = UEProject(uproject_path=r"E:\p\A.uproject", name="A", engine_association="5.8")
        m58 = match_engine_for_project(p58, engines)
        self.assertEqual(m58.engine, eng58)
        self.assertEqual(m58.match_type, "exact_version")

        # 2. Exact GUID match
        pguid = UEProject(
            uproject_path=r"E:\p\B.uproject",
            name="B",
            engine_association="{33848E41-46CB-1C6C-C8B9-2DB21E26821F}",
        )
        mguid = match_engine_for_project(pguid, engines)
        self.assertEqual(mguid.engine, eng54)
        self.assertEqual(mguid.match_type, "exact_guid")

        # 3. Cross-version minimal upward jump: 4.27 -> 5.4 (not 5.8!)
        p427 = UEProject(uproject_path=r"E:\p\C.uproject", name="C", engine_association="4.27")
        m427 = match_engine_for_project(p427, engines, policy="smart_compatible")
        self.assertEqual(m427.engine, eng54)
        self.assertEqual(m427.match_type, "auto_upgrade")
        self.assertTrue(m427.needs_conversion)

        # 4. Latest-first policy picks 5.8 for 4.27
        m427_latest = match_engine_for_project(p427, engines, policy="latest_first")
        self.assertEqual(m427_latest.engine, eng58)

        # 5. Exact-only policy returns unmatched for 4.27
        m427_exact = match_engine_for_project(p427, engines, policy="exact_only")
        self.assertIsNone(m427_exact.engine)
        self.assertEqual(m427_exact.match_type, "unmatched")

        # 6. Manual override takes priority over everything
        overrides = {normalize_path(p427.uproject_path): eng58.root_path}
        m427_manual = match_engine_for_project(p427, engines, overrides=overrides)
        self.assertEqual(m427_manual.engine, eng58)
        self.assertEqual(m427_manual.match_type, "manual")

    def test_apply_engine_association_creates_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uproj = _create_fake_uproject(root, "GameTest", "4.27")
            proj = UEProject(uproject_path=str(uproj), name="GameTest", engine_association="4.27")
            eng54 = UEEngine(root_path=r"E:\ue\UE_5.4", major=5, minor=4, patch=4)

            backup, new_assoc = apply_engine_association(proj, eng54)
            self.assertTrue(backup.exists())
            self.assertEqual(new_assoc, "5.4")
            updated = json.loads(uproj.read_text(encoding="utf-8"))
            self.assertEqual(updated["EngineAssociation"], "5.4")
            bak_data = json.loads(backup.read_text(encoding="utf-8"))
            self.assertEqual(bak_data["EngineAssociation"], "4.27")

    def test_launch_command_windowed_mouse_free_and_fullscreen_preview(self) -> None:
        eng = UEEngine(
            root_path=r"E:\ue\UE_5.4",
            major=5,
            minor=4,
            patch=4,
            editor_exe=r"E:\ue\UE_5.4\Engine\Binaries\Win64\UnrealEditor.exe",
        )
        proj = UEProject(uproject_path=r"E:\ue\g04\g04.uproject", name="g04", engine_association="4.27")
        monitors = [MonitorInfo(index=0, name="DISPLAY1", left=0, top=0, width=1920, height=1080, is_primary=True)]

        # Default windowed + mouse free
        cmd_win = build_launch_command(
            eng,
            proj,
            LaunchOptions(launch_target="game", window_mode="windowed", width=1280, height=720, mouse_free=True),
            monitors=monitors,
        )
        self.assertIn("-game", cmd_win)
        self.assertIn("-windowed", cmd_win)
        self.assertIn("-ResX=1280", cmd_win)
        self.assertIn("-ResY=720", cmd_win)
        self.assertIn("-WinX=320", cmd_win)
        self.assertIn("-WinY=180", cmd_win)
        self.assertIn("-ini:Input:[/Script/Engine.InputSettings]:bCaptureMouseOnLaunch=False", cmd_win)
        self.assertIn(
            "-ini:Input:[/Script/Engine.InputSettings]:DefaultViewportMouseCaptureMode=CapturePermanently_IncludingInitialMouseDown",
            cmd_win,
        )
        self.assertIn("-ini:Input:[/Script/Engine.InputSettings]:DefaultViewportMouseLockMode=LockOnCapture", cmd_win)

        # Fullscreen preview + default raw mouse behavior
        cmd_fs = build_launch_command(
            eng,
            proj,
            LaunchOptions(launch_target="game", window_mode="fullscreen", width=1920, height=1080, mouse_free=False),
            monitors=monitors,
        )
        self.assertIn("-game", cmd_fs)
        self.assertIn("-fullscreen", cmd_fs)
        self.assertNotIn("-windowed", cmd_fs)
        self.assertFalse(any("DefaultViewportMouseLockMode=LockOnCapture" in arg for arg in cmd_fs))

    def test_config_roundtrip_and_resolution_parser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "cfg.json"
            cfg = LauncherConfig(scan_roots=[tmp], window_mode="borderless", mouse_free=True)
            save_config(cfg, cfg_path)
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.scan_roots, [tmp])
            self.assertEqual(loaded.window_mode, "borderless")
            self.assertTrue(loaded.mouse_free)

        mon = MonitorInfo(index=0, name="D1", left=0, top=0, width=2560, height=1440, is_primary=True)
        self.assertEqual(parse_resolution("1280x720 (默认)", monitor=mon), (1280, 720))
        self.assertEqual(parse_resolution("桌面分辨率", monitor=mon), (2560, 1440))

    def test_frozen_app_dir_resolution(self) -> None:
        from unittest.mock import patch
        import launcher_config

        with patch.object(sys, "frozen", True, create=True), patch.object(
            sys, "executable", r"D:\ant\UELightLauncher\Lite Launcher.exe"
        ):
            self.assertEqual(launcher_config.get_app_dir(), Path(r"D:\ant\UELightLauncher").resolve())

    def test_fast_preview_inspection_without_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uproj = _create_fake_uproject(root, "FastPrev", "5.8", plugins=["ModelingToolsEditorMode"])
            proj_dir = uproj.parent
            (proj_dir / "Content" / "Maps").mkdir(parents=True, exist_ok=True)
            (proj_dir / "Content" / "Maps" / "Main.umap").write_bytes(b"mapdata")
            (proj_dir / "Content" / "Hero.uasset").write_bytes(b"assetdata")
            (proj_dir / "Config").mkdir(exist_ok=True)
            (proj_dir / "Config" / "DefaultEngine.ini").write_text(
                "EditorStartupMap=/Game/Maps/Main.Main\nr.DynamicGlobalIlluminationMethod=1\n",
                encoding="utf-8",
            )
            (proj_dir / "Saved" / "Logs").mkdir(parents=True, exist_ok=True)
            (proj_dir / "Saved" / "Logs" / "FastPrev.log").write_text("LogInit: OK\n", encoding="utf-8")

            proj = UEProject(
                uproject_path=str(uproj),
                name="FastPrev",
                engine_association="5.8",
                plugins=["ModelingToolsEditorMode"],
            )
            pdata = inspect_project_preview_data(proj)
            self.assertEqual(pdata.maps, ["Maps/Main.umap"])
            self.assertEqual(pdata.uasset_count, 1)
            self.assertEqual(pdata.editor_startup_map, "/Game/Maps/Main.Main")
            self.assertIn("Lumen GI", pdata.renderer_features)
            self.assertEqual(pdata.latest_log_name, "FastPrev.log")

    def test_scan_projects_handles_build_folder_and_engine_siblings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eng_dir = _create_fake_engine(root / "Tools", "UE_5.4", 5, 4, 4)
            uproj = _create_fake_uproject(root / "Tools" / "Build", "MyGame", "5.4")

            found_explicit = scan_projects([str(root / "Tools")], max_depth=4)
            self.assertEqual([normalize_path(p.uproject_path) for p in found_explicit], [normalize_path(str(uproj))])

            from unittest.mock import patch
            with patch("ue_scanner.discover_fixed_drives", return_value=[]), patch(
                "ue_scanner._read_ue_known_project_paths", return_value=([], [])
            ):
                found_auto = scan_projects(
                    [],
                    max_depth=4,
                    engine_roots=[str(eng_dir)],
                    auto_scan_drives=True,
                )
                self.assertIn(normalize_path(str(uproj)), [normalize_path(p.uproject_path) for p in found_auto])

    def test_incomplete_or_nonexistent_engine_rejected_and_stale_config_refreshed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(inspect_engine_dir(root / "MissingEngine"))

            broken = root / "UE_5.9_Broken"
            (broken / "Engine" / "Binaries" / "Win64").mkdir(parents=True)
            (broken / "Engine" / "Binaries" / "Win64" / "UnrealEditor.exe").write_bytes(b"tiny")
            self.assertIsNone(inspect_engine_dir(broken))

            fn = _create_fake_engine(root, "FortniteStudio", 5, 4, 0)
            (fn / "Engine" / "Build" / "Build.version").write_text(
                json.dumps({"MajorVersion": 5, "MinorVersion": 4, "BranchName": "++Fortnite+Release-30.00"}),
                encoding="utf-8",
            )
            self.assertIsNone(inspect_engine_dir(fn))

            cfg_path = root / "stale.json"
            cfg_path.write_text(json.dumps({"scan_roots": [r"Z:\NoSuchDrive\NoSuchDir"]}), encoding="utf-8")
            loaded = load_config(cfg_path)
            self.assertTrue(all(Path(r).is_dir() for r in loaded.scan_roots))

    def test_memory_status_and_shader_thread_plan(self) -> None:
        status = get_memory_status()
        self.assertGreater(status.avail_gb, 0.0)
        self.assertGreater(status.total_gb, 0.0)
        self.assertGreater(get_available_memory_gb(), 0.0)

        p1 = compute_shader_thread_plan(2.8, cpu_cores=16)
        self.assertEqual(p1.worker_threads, 2)
        self.assertEqual(p1.unused_threads, 14)

        p2 = compute_shader_thread_plan(5.0, cpu_cores=16)
        self.assertEqual(p2.worker_threads, 4)
        self.assertEqual(p2.unused_threads, 12)

        p3 = compute_shader_thread_plan(7.5, cpu_cores=16)
        self.assertEqual(p3.worker_threads, 8)
        self.assertEqual(p3.unused_threads, 8)

        p4 = compute_shader_thread_plan(12.0, cpu_cores=16)
        self.assertEqual(p4.unused_threads, 2)
        self.assertEqual(p4.worker_threads, 14)

        # Bounds check: unused_threads clamped to [2, cpu_cores - 1]
        p_low = compute_shader_thread_plan(1.5, cpu_cores=3)
        self.assertEqual(p_low.unused_threads, 2)
        self.assertEqual(p_low.worker_threads, 1)

    def test_apply_shader_thread_limit_preserves_duplicate_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "Game"
            ini_dir = proj / "Config"
            ini_dir.mkdir(parents=True)
            ini_path = ini_dir / "DefaultEngine.ini"
            original = (
                "[/Script/Engine.CollisionProfile]\n"
                "+Profiles=(Name=\"NoCollision\")\n"
                "+Profiles=(Name=\"BlockAll\")\n"
                "; Keep comment\n"
                "\n"
                "[/Script/Engine.InputSettings]\n"
                "+AxisConfig=(AxisKeyName=\"MouseX\")\n"
                "+AxisConfig=(AxisKeyName=\"MouseY\")\n"
            )
            ini_path.write_text(original, encoding="utf-8")

            apply_shader_thread_limit(proj, 10)
            text1 = ini_path.read_text(encoding="utf-8")
            self.assertIn("[DevOptions.Shaders]", text1)
            self.assertIn("NumUnusedShaderCompilingThreads=10", text1)
            self.assertEqual(text1.count("+Profiles="), 2)
            self.assertEqual(text1.count("+AxisConfig="), 2)
            self.assertIn("; Keep comment", text1)

            # Update existing value without duplicating key or section
            apply_shader_thread_limit(proj, 6)
            text2 = ini_path.read_text(encoding="utf-8")
            self.assertEqual(text2.count("[DevOptions.Shaders]"), 1)
            self.assertEqual(text2.count("NumUnusedShaderCompilingThreads="), 1)
            self.assertIn("NumUnusedShaderCompilingThreads=6", text2)
            self.assertEqual(text2.count("+Profiles="), 2)
            self.assertEqual(text2.count("+AxisConfig="), 2)

    def test_versioned_ddc_env_and_cleanup_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ddc_root = root / "SharedDDC"
            env_before = os.environ.get("UE-LocalDataCachePath")

            tag = get_version_ddc_tag(5, 4)
            self.assertEqual(tag, "UE_5.4")
            env, target_dir = prepare_versioned_ddc_env(str(ddc_root), tag)
            self.assertIsNotNone(env)
            self.assertTrue(Path(target_dir).is_dir())
            self.assertEqual(env["UE-LocalDataCachePath"], target_dir)
            self.assertEqual(os.environ.get("UE-LocalDataCachePath"), env_before)

            # Create dummy cached files in two version dirs
            sample_a = Path(target_dir) / "bucket" / "shader.ddc"
            sample_a.parent.mkdir(parents=True, exist_ok=True)
            sample_a.write_bytes(b"x" * 2048)

            _, target_58 = prepare_versioned_ddc_env(str(ddc_root), "UE_5.8")
            sample_b = Path(target_58) / "mesh.ddc"
            sample_b.write_bytes(b"y" * 1024)

            stats = get_ddc_stats(str(ddc_root))
            self.assertTrue(stats.exists)
            self.assertEqual(stats.total_bytes, 3072)
            self.assertEqual(stats.file_count, 2)
            self.assertEqual(stats.version_breakdown["UE_5.4"], 2048)
            self.assertEqual(stats.version_breakdown["UE_5.8"], 1024)
            self.assertIn("KB", format_bytes(3072))

            # Validation guards
            ok_empty, _ = validate_ddc_clean_target("")
            self.assertFalse(ok_empty)
            ok_drive, _ = validate_ddc_clean_target("C:\\")
            self.assertFalse(ok_drive)
            ok_home, _ = validate_ddc_clean_target(str(Path.home()))
            self.assertFalse(ok_home)
            proj_dir = root / "MyProj"
            proj_dir.mkdir()
            (proj_dir / "MyProj.uproject").write_text("{}", encoding="utf-8")
            ok_proj, _ = validate_ddc_clean_target(str(proj_dir), known_project_dirs=[str(proj_dir)])
            self.assertFalse(ok_proj)
            ok_eng, _ = validate_ddc_clean_target(str(ddc_root), known_engine_dirs=[str(ddc_root)])
            self.assertFalse(ok_eng)

            # Safe clean moves contents to .uel_trash while preserving ddc_root
            res = clean_ddc_directory(str(ddc_root), known_project_dirs=[str(proj_dir)], move_to_trash=True)
            self.assertTrue(res.ok)
            self.assertTrue(res.moved_to_trash)
            self.assertTrue(bool(res.trash_batch_id))
            self.assertEqual(res.freed_bytes, 3072)
            self.assertTrue(ddc_root.is_dir())
            self.assertFalse(sample_a.exists())
            self.assertFalse(sample_b.exists())

            after_clean = get_ddc_stats(str(ddc_root))
            self.assertEqual(after_clean.total_bytes, 0)
            self.assertEqual(after_clean.trash_bytes, 3072)
            self.assertEqual(after_clean.trash_batches, 1)

            # Restore brings all cleaned files back cleanly
            restored = restore_ddc_backup(str(ddc_root))
            self.assertTrue(restored.ok)
            self.assertEqual(restored.restored_bytes, 3072)
            self.assertEqual(sample_a.read_bytes(), b"x" * 2048)
            self.assertEqual(sample_b.read_bytes(), b"y" * 1024)

            after_restore = get_ddc_stats(str(ddc_root))
            self.assertEqual(after_restore.total_bytes, 3072)
            self.assertEqual(after_restore.trash_bytes, 0)
            self.assertEqual(after_restore.trash_batches, 0)

            # Clean again and permanently purge trash -> ddc_root remains empty
            res2 = clean_ddc_directory(str(ddc_root), known_project_dirs=[str(proj_dir)], move_to_trash=True)
            self.assertTrue(res2.ok)
            purged = purge_ddc_trash(str(ddc_root), known_project_dirs=[str(proj_dir)])
            self.assertTrue(purged.ok)
            self.assertEqual(purged.freed_bytes, 3072)
            self.assertTrue(ddc_root.is_dir())
            self.assertEqual(list(ddc_root.iterdir()), [])

    def test_config_persists_optimizer_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ddc = root / "DDC"
            ddc.mkdir()
            cfg_path = root / "config.json"
            cfg = LauncherConfig(
                scan_roots=[str(root)],
                memory_protection=False,
                shared_ddc_dir=str(ddc),
                mouse_release_key="Alt+M",
            )
            save_config(cfg, cfg_path)
            loaded = load_config(cfg_path)
            self.assertFalse(loaded.memory_protection)
            self.assertEqual(loaded.shared_ddc_dir, str(ddc))
            self.assertEqual(loaded.mouse_release_key, "Alt+M")

    def test_hotkey_parser_and_small_preview_without_game_button(self) -> None:
        import tkinter as tk
        from ui_app import COLORS

        p1 = parse_hotkey_spec("F8")
        self.assertIsNotNone(p1)
        self.assertEqual(p1[1], 0x77)

        p2 = parse_hotkey_spec("Alt+M")
        self.assertIsNotNone(p2)
        self.assertTrue(p2[0] & 0x0001)
        self.assertEqual(p2[1], ord("M"))

        p3 = parse_hotkey_spec("~")
        self.assertIsNotNone(p3)
        self.assertEqual(p3[1], 0xC0)

        self.assertIsNone(parse_hotkey_spec(""))
        self.assertIsNone(parse_hotkey_spec("BadMod+X"))

        with tempfile.TemporaryDirectory() as tmp:
            proj_dir = Path(tmp) / "PreviewProj"
            proj_dir.mkdir()
            uproj = proj_dir / "PreviewProj.uproject"
            uproj.write_text('{"FileVersion":3,"EngineAssociation":"5.8"}', encoding="utf-8")
            proj = UEProject(uproject_path=str(uproj), name="PreviewProj", engine_association="5.8")

            root = tk.Tk()
            root.withdraw()
            prev = FastPreviewWindow(root, proj, None, COLORS, window_mode="fullscreen", width=1920, height=1080)
            root.update()
            self.assertFalse(prev.is_fullscreen)
            self.assertLessEqual(prev.width, 960)
            self.assertLessEqual(prev.height, 600)

            def _collect_btn_texts(widget: tk.Misc) -> list[str]:
                out = []
                for ch in widget.winfo_children():
                    if isinstance(ch, tk.Button):
                        out.append(str(ch.cget("text")))
                    out.extend(_collect_btn_texts(ch))
                return out

            btn_texts = _collect_btn_texts(prev.win)
            self.assertFalse(any("-game" in t.lower() or "引擎 -game" in t for t in btn_texts))
            self.assertIn("▶ 启动 UE 编辑器", btn_texts)
            prev.win.destroy()
            root.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
