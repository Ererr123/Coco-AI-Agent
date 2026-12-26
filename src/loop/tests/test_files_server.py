"""
Unit tests for src/loop/servers/files_server.py and its mcp_servers.json entry.

Runs strictly against tempfile.TemporaryDirectory with injectable clock/FileOps —
never touches real Desktop/Downloads/Documents/Pictures or %APPDATA%\\coco.

    python -m unittest src.loop.tests.test_files_server -v
"""

import json
import os
import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LOOP = Path(__file__).resolve().parent.parent
SERVERS = LOOP / "servers"
MCP_CONFIG = LOOP / "mcp_servers.json"

for p in (str(LOOP), str(SERVERS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import files_server  # noqa: E402
from files_server import (  # noqa: E402
    PLAN_TTL_SECONDS,
    UNDO_FILENAME,
    UNDO_TEMP_FILENAME,
    FileOps,
    build_server,
    categorize_file,
    resolve_default_roots,
)
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402


def _call_tool(server, name: str, **kwargs) -> str:
    """Invoke a registered MCPServer tool function directly in-process."""
    tool = server._tool_manager._tools[name]
    return tool.fn(**kwargs)


def _extract_plan_id(preview_text: str) -> str:
    m = re.search(r"plan_id:\s*(\S+)", preview_text)
    if not m:
        raise AssertionError(f"Could not find plan_id in preview output:\n{preview_text}")
    return m.group(1)


class _FakeClock:
    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FailingMoveFS(FileOps):
    """FileOps wrapper that raises PermissionError on matching source filenames."""

    def __init__(self, fail_names: set[str]):
        self.fail_names = set(fail_names)
        self.moved: list[tuple[Path, Path]] = []

    def move(self, src: Path, dst: Path) -> None:
        if src.name in self.fail_names:
            raise PermissionError(13, "file in use", str(src))
        super().move(src, dst)
        self.moved.append((src, dst))


class _FixedDiskUsageFS(FileOps):
    def __init__(self, total: int, used: int, free: int):
        self._usage = (total, used, free)

    def disk_usage(self, path: Path) -> tuple[int, int, int]:
        return self._usage


class FilesServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.desktop = self.base / "Desktop"
        self.downloads = self.base / "Downloads"
        self.outside = self.base / "Outside"
        self.state_dir = self.base / "state"
        for d in (self.desktop, self.downloads, self.outside, self.state_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.roots = {"desktop": self.desktop, "downloads": self.downloads}
        self.clock = _FakeClock()
        self.iso_times = iter([
            "2026-12-25T10:00:00-05:00",
            "2026-12-25T10:05:00-05:00",
            "2026-12-25T10:10:00-05:00",
            "2026-12-25T10:15:00-05:00",
        ])
        self.server = build_server(
            roots=self.roots,
            state_dir=self.state_dir,
            clock=self.clock,
            now_iso=lambda: next(self.iso_times, "2026-12-25T10:59:00-05:00"),
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, path: Path, content: bytes = b"hello") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    # ── 1. Categorization & scan_folder ─────────────────────────────────────

    def test_categorize_file_screenshots_before_images(self):
        self.assertEqual(categorize_file("Screenshot 2026-12-25.png"), "Screenshots")
        self.assertEqual(categorize_file("screen_shot_1.jpg"), "Screenshots")
        self.assertEqual(categorize_file("quick_snip.webp"), "Screenshots")
        self.assertEqual(categorize_file("my_capture.bmp"), "Screenshots")
        # Non-image with screenshot keyword should NOT be categorized as Screenshots
        self.assertEqual(categorize_file("screenshot_notes.txt"), "Documents/PDFs")
        # Regular images
        self.assertEqual(categorize_file("vacation.png"), "Images")
        self.assertEqual(categorize_file("logo.svg"), "Images")
        # Other categories
        self.assertEqual(categorize_file("report.pdf"), "Documents/PDFs")
        self.assertEqual(categorize_file("setup.msi"), "Installers")
        self.assertEqual(categorize_file("backup.zip"), "Archives")
        self.assertEqual(categorize_file("song.mp3"), "Media")
        self.assertEqual(categorize_file("script.py"), "Code")
        self.assertEqual(categorize_file("mystery.bin"), "Other")

    def test_scan_folder_skips_shortcuts_dotfiles_desktop_ini_and_lists_categories(self):
        self._write(self.desktop / "report.pdf", b"pdf")
        self._write(self.desktop / "Screenshot 1.png", b"png")
        self._write(self.desktop / "photo.jpg", b"jpg")
        self._write(self.desktop / "app.lnk", b"lnk")
        self._write(self.desktop / "site.url", b"url")
        self._write(self.desktop / ".secret", b"dot")
        self._write(self.desktop / "desktop.ini", b"[ShellClassInfo]")
        (self.desktop / "SubFolder").mkdir()

        out = _call_tool(self.server, "scan_folder", folder="Desktop")
        self.assertIn("report.pdf", out)
        self.assertIn("Documents/PDFs", out)
        self.assertIn("Screenshot 1.png", out)
        self.assertIn("Screenshots", out)
        self.assertIn("photo.jpg", out)
        self.assertIn("Images", out)
        self.assertIn("app.lnk", out)
        self.assertNotIn("Shortcut (kept)", out)
        self.assertIn("— Shortcut", out)
        self.assertIn("site.url", out)
        self.assertIn("[DIR]  SubFolder/", out)
        # Hidden dotfiles & desktop.ini skipped by default
        self.assertNotIn(".secret", out)
        self.assertNotIn("desktop.ini", out)
        self.assertIn("Skipped hidden: 2", out)
        self.assertIn("Shortcuts: 2", out)

        # include_hidden=True surfaces dotfiles & desktop.ini
        out_hidden = _call_tool(self.server, "scan_folder", folder="Desktop", include_hidden=True)
        self.assertIn(".secret", out_hidden)
        self.assertIn("desktop.ini", out_hidden)

    def test_scan_folder_validates_max_items(self):
        self._write(self.desktop / "a.txt", b"1")
        self._write(self.desktop / "b.txt", b"2")
        with self.assertRaises(ToolError):
            _call_tool(self.server, "scan_folder", folder="Desktop", max_items=0)
        out = _call_tool(self.server, "scan_folder", folder="Desktop", max_items=1)
        self.assertIn("1 more items omitted", out)

    # ── 2. preview_organize ─────────────────────────────────────────────────

    def test_preview_organize_dry_run_no_moves_and_screenshot_priority(self):
        self._write(self.desktop / "Screenshot 2026.png", b"ss")
        self._write(self.desktop / "cat.png", b"cat")
        self._write(self.desktop / "notes.txt", b"txt")
        self._write(self.desktop / "app.lnk", b"lnk")
        self._write(self.desktop / ".hidden", b"hid")
        self._write(self.desktop / "desktop.ini", b"ini")
        (self.desktop / "ExistingDir").mkdir()

        out = _call_tool(self.server, "preview_organize", folder="Desktop")
        plan_id = _extract_plan_id(out)
        self.assertTrue(plan_id)
        self.assertIn("no files were moved", out)
        self.assertIn("Screenshots: 1", out)
        self.assertIn("Images: 1", out)
        self.assertIn("Documents/PDFs: 1", out)
        self.assertIn("shortcuts: 1", out)
        self.assertIn("hidden: 2", out)
        self.assertIn("folders: 1", out)

        # Verify zero filesystem mutations occurred during preview
        self.assertTrue((self.desktop / "Screenshot 2026.png").exists())
        self.assertTrue((self.desktop / "cat.png").exists())
        self.assertTrue((self.desktop / "notes.txt").exists())
        self.assertFalse((self.desktop / "Screenshots").exists())
        self.assertFalse((self.desktop / "Images").exists())
        self.assertFalse((self.desktop / "Documents").exists())
        self.assertFalse((self.state_dir / UNDO_FILENAME).exists())

    def test_preview_organize_empty_folder_returns_message_without_plan_id(self):
        out = _call_tool(self.server, "preview_organize", folder="Desktop")
        self.assertIn("Nothing to organize", out)
        self.assertNotIn("plan_id:", out)

    # ── 3. apply_organize (validation, collisions, atomic undo log) ─────────

    def test_apply_organize_rejects_missing_unknown_reused_and_expired_plan_id(self):
        self._write(self.desktop / "a.txt", b"a")

        with self.assertRaises(ToolError):
            _call_tool(self.server, "apply_organize", plan_id="")
        with self.assertRaises(ToolError):
            _call_tool(self.server, "apply_organize", plan_id="nonexistent")

        # Expired plan (> 15 min)
        preview = _call_tool(self.server, "preview_organize", folder="Desktop")
        expired_id = _extract_plan_id(preview)
        self.clock.advance(PLAN_TTL_SECONDS + 1.0)
        with self.assertRaises(ToolError) as ctx:
            _call_tool(self.server, "apply_organize", plan_id=expired_id)
        self.assertIn("expired", str(ctx.exception).lower())

        # Valid plan applied once, then reused -> rejected
        preview2 = _call_tool(self.server, "preview_organize", folder="Desktop")
        valid_id = _extract_plan_id(preview2)
        out = _call_tool(self.server, "apply_organize", plan_id=valid_id)
        self.assertIn("Moved: 1", out)
        with self.assertRaises(ToolError) as ctx2:
            _call_tool(self.server, "apply_organize", plan_id=valid_id)
        self.assertIn("already been applied", str(ctx2.exception).lower())

    def test_apply_organize_handles_collisions_and_writes_atomic_undo_log(self):
        existing = self._write(self.desktop / "Documents" / "PDFs" / "report.pdf", b"OLD_DATA")
        self._write(self.desktop / "report.pdf", b"NEW_DATA")

        plan_id = _extract_plan_id(_call_tool(self.server, "preview_organize", folder="Desktop"))
        out = _call_tool(self.server, "apply_organize", plan_id=plan_id)

        self.assertIn("Moved: 1", out)
        # Original file in destination must remain untouched
        self.assertEqual(existing.read_bytes(), b"OLD_DATA")
        # Moved file receives deterministic suffix
        renamed = self.desktop / "Documents" / "PDFs" / "report (1).pdf"
        self.assertTrue(renamed.exists())
        self.assertEqual(renamed.read_bytes(), b"NEW_DATA")
        self.assertFalse((self.desktop / "report.pdf").exists())

        # Undo log written atomically with no leftover temp file
        undo_path = self.state_dir / UNDO_FILENAME
        self.assertTrue(undo_path.exists())
        self.assertFalse((self.state_dir / UNDO_TEMP_FILENAME).exists())
        data = json.loads(undo_path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(len(data["batches"]), 1)
        batch = data["batches"][0]
        self.assertEqual(batch["plan_id"], plan_id)
        self.assertFalse(batch["undone"])
        self.assertEqual(Path(batch["moves"][0]["dst"]), renamed)

    def test_apply_organize_collision_created_between_preview_and_apply(self):
        self._write(self.desktop / "doc.txt", b"NEW")
        plan_id = _extract_plan_id(_call_tool(self.server, "preview_organize", folder="Desktop"))
        # Simulate another process creating the target after preview
        preexisting = self._write(self.desktop / "Documents" / "PDFs" / "doc.txt", b"EXISTING")

        out = _call_tool(self.server, "apply_organize", plan_id=plan_id)
        self.assertIn("Moved: 1 | Renamed on collision: 1", out)
        self.assertEqual(preexisting.read_bytes(), b"EXISTING")
        self.assertEqual((self.desktop / "Documents" / "PDFs" / "doc (1).txt").read_bytes(), b"NEW")

    # ── 4. Partial move failure ─────────────────────────────────────────────

    def test_partial_move_failure_records_succeeded_moves_and_reports_errors(self):
        self._write(self.desktop / "good.pdf", b"good")
        self._write(self.desktop / "locked.pdf", b"locked")
        fs = _FailingMoveFS({"locked.pdf"})
        srv = build_server(roots=self.roots, state_dir=self.state_dir, clock=self.clock, fs=fs)

        plan_id = _extract_plan_id(_call_tool(srv, "preview_organize", folder="Desktop"))
        out = _call_tool(srv, "apply_organize", plan_id=plan_id)

        self.assertIn("Moved: 1", out)
        self.assertIn("Skipped: 1", out)
        self.assertIn("locked.pdf", out)
        self.assertIn("PermissionError", out)
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "good.pdf").exists())
        self.assertTrue((self.desktop / "locked.pdf").exists())

        data = json.loads((self.state_dir / UNDO_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(len(data["batches"]), 1)
        self.assertEqual(len(data["batches"][0]["moves"]), 1)
        self.assertEqual(len(data["batches"][0]["skipped"]), 1)

    def test_all_moves_failed_does_not_record_empty_undo_batch(self):
        self._write(self.desktop / "locked.pdf", b"locked")
        fs = _FailingMoveFS({"locked.pdf"})
        srv = build_server(roots=self.roots, state_dir=self.state_dir, clock=self.clock, fs=fs)

        plan_id = _extract_plan_id(_call_tool(srv, "preview_organize", folder="Desktop"))
        out = _call_tool(srv, "apply_organize", plan_id=plan_id)
        self.assertIn("Moved: 0", out)
        self.assertIn("Skipped: 1", out)
        self.assertFalse((self.state_dir / UNDO_FILENAME).exists())

    # ── 5. undo_last_organize ───────────────────────────────────────────────

    def test_undo_last_organize_restores_skips_conflicts_and_pops_batches(self):
        self._write(self.desktop / "first.txt", b"first")
        self._write(self.desktop / "conflict.txt", b"orig_conflict")
        self._write(self.desktop / "vanished.txt", b"vanished")

        plan_id = _extract_plan_id(_call_tool(self.server, "preview_organize", folder="Desktop"))
        _call_tool(self.server, "apply_organize", plan_id=plan_id)

        # Create conflict at original src and remove one dst
        self._write(self.desktop / "conflict.txt", b"newer_at_src")
        moved_vanished = self.desktop / "Documents" / "PDFs" / "vanished.txt"
        moved_vanished.unlink()

        out = _call_tool(self.server, "undo_last_organize")
        self.assertIn("Restored: 1", out)
        self.assertIn("Missing destinations: 1", out)
        self.assertIn("Conflicts (kept existing): 1", out)

        self.assertEqual((self.desktop / "first.txt").read_bytes(), b"first")
        # Conflict must NOT overwrite newer file at src
        self.assertEqual((self.desktop / "conflict.txt").read_bytes(), b"newer_at_src")
        self.assertEqual((self.desktop / "Documents" / "PDFs" / "conflict.txt").read_bytes(), b"orig_conflict")

        # Calling undo again with no un-undone batches raises ToolError
        with self.assertRaises(ToolError):
            _call_tool(self.server, "undo_last_organize")

    def test_undo_pops_batches_in_lifo_order(self):
        self._write(self.desktop / "a.txt", b"a")
        p1 = _extract_plan_id(_call_tool(self.server, "preview_organize", folder="Desktop"))
        _call_tool(self.server, "apply_organize", plan_id=p1)

        self._write(self.desktop / "b.zip", b"b")
        p2 = _extract_plan_id(_call_tool(self.server, "preview_organize", folder="Desktop"))
        _call_tool(self.server, "apply_organize", plan_id=p2)

        out1 = _call_tool(self.server, "undo_last_organize")
        self.assertIn(p2, out1)
        self.assertTrue((self.desktop / "b.zip").exists())
        self.assertFalse((self.desktop / "a.txt").exists())

        out2 = _call_tool(self.server, "undo_last_organize")
        self.assertIn(p1, out2)
        self.assertTrue((self.desktop / "a.txt").exists())

    # ── 6. find_duplicates ──────────────────────────────────────────────────

    def test_find_duplicates_sha256_size_buckets_and_read_only(self):
        payload = b"A" * 2048
        other_same_size = b"B" * 2048
        unique_small = b"tiny"

        f1 = self._write(self.downloads / "dup1.bin", payload)
        f2 = self._write(self.downloads / "sub" / "dup2.bin", payload)
        f3 = self._write(self.downloads / "same_size_diff.bin", other_same_size)
        self._write(self.downloads / "small1.txt", unique_small)
        self._write(self.downloads / "small2.txt", unique_small)

        out = _call_tool(self.server, "find_duplicates", folder="Downloads", min_size_bytes=1024)
        self.assertIn("Groups found: 1", out)
        self.assertIn("Potential reclaimable space: 2.0 KB", out)
        self.assertIn("dup1.bin", out)
        self.assertIn(str(Path("sub") / "dup2.bin"), out)
        self.assertNotIn("same_size_diff.bin", out)
        self.assertNotIn("small1.txt", out)

        # Strictly read-only
        self.assertTrue(f1.exists() and f2.exists() and f3.exists())

    def test_find_duplicates_validates_args(self):
        with self.assertRaises(ToolError):
            _call_tool(self.server, "find_duplicates", folder="Downloads", min_size_bytes=0)
        with self.assertRaises(ToolError):
            _call_tool(self.server, "find_duplicates", folder="Downloads", max_groups=0)

    # ── 7. disk_usage_breakdown ─────────────────────────────────────────────

    def test_disk_usage_breakdown_totals_and_volume_free_space(self):
        self._write(self.downloads / "top.pdf", b"x" * 1000)
        self._write(self.downloads / "sub" / "img.png", b"y" * 2048)
        fs = _FixedDiskUsageFS(total=100 * 1024**3, used=40 * 1024**3, free=60 * 1024**3)
        srv = build_server(roots=self.roots, state_dir=self.state_dir, fs=fs)

        out = _call_tool(srv, "disk_usage_breakdown", folder="Downloads")
        self.assertIn("across 2 files", out)
        self.assertIn("Volume free: 60.0 GB / 100.0 GB", out)
        self.assertIn("sub/: 2.0 KB (1 files)", out)
        self.assertIn("(top-level): 1000 B (1 files)", out)
        self.assertIn("Images: 2.0 KB (1 files)", out)
        self.assertIn("Documents/PDFs: 1000 B (1 files)", out)

    def test_disk_usage_breakdown_validates_max_entries(self):
        with self.assertRaises(ToolError):
            _call_tool(self.server, "disk_usage_breakdown", folder="Downloads", max_entries=0)

    # ── 8. Path containment, traversal, symlink escape, OneDrive fallback ───

    def test_path_traversal_outside_root_and_unknown_alias_rejected(self):
        with self.assertRaises(ToolError):
            _call_tool(self.server, "scan_folder", folder="Desktop/../Outside")
        with self.assertRaises(ToolError):
            _call_tool(self.server, "scan_folder", folder=str(self.outside))
        with self.assertRaises(ToolError):
            _call_tool(self.server, "scan_folder", folder="NonExistentRoot")
        with self.assertRaises(ToolError):
            _call_tool(self.server, "preview_organize", folder=str(self.outside))
        with self.assertRaises(ToolError):
            _call_tool(self.server, "find_duplicates", folder=str(self.outside))
        with self.assertRaises(ToolError):
            _call_tool(self.server, "disk_usage_breakdown", folder=str(self.outside))

    def test_symlink_escape_rejected_via_resolved_target(self):
        """Verify symlink escape is blocked even on hosts without symlink creation privileges."""
        escape_path = self.desktop / "fake_symlink_to_outside"
        escape_path.mkdir()
        real_resolve = Path.resolve

        def fake_resolve(path_obj: Path, strict: bool = False) -> Path:
            if path_obj == escape_path:
                return self.outside
            return real_resolve(path_obj, strict=strict)

        with mock.patch.object(Path, "resolve", fake_resolve):
            with self.assertRaises(ToolError) as ctx:
                _call_tool(self.server, "scan_folder", folder=str(escape_path))
            self.assertIn("access denied", str(ctx.exception).lower())

            guard = files_server.PathGuard(self.roots, FileOps())
            with self.assertRaises(ToolError):
                guard.ensure_contained(escape_path, self.desktop)

    def test_symlink_escape_rejected_or_skipped(self):
        secret = self._write(self.outside / "secret.txt", b"secret")
        link_dir = self.desktop / "escape_dir"
        try:
            os.symlink(self.outside, link_dir, target_is_directory=True)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"OS does not permit creating directory symlinks here: {e}")

        with self.assertRaises(ToolError):
            _call_tool(self.server, "scan_folder", folder=str(link_dir))

        link_file = self.desktop / "escape.txt"
        try:
            os.symlink(secret, link_file)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"OS does not permit creating file symlinks here: {e}")

        preview = _call_tool(self.server, "preview_organize", folder="Desktop")
        self.assertNotIn("escape.txt", preview)

    def test_resolve_default_roots_onedrive_fallback(self):
        profile = self.base / "userprofile"
        onedrive = self.base / "OneDrive"
        (onedrive / "Desktop").mkdir(parents=True)
        (profile / "Desktop").mkdir(parents=True)
        (profile / "Downloads").mkdir(parents=True)

        roots = resolve_default_roots(
            env={"USERPROFILE": str(profile), "OneDrive": str(onedrive)},
            known_folder_fn=lambda _guid: None,
        )
        # OneDrive should win over USERPROFILE for Desktop
        self.assertEqual(roots["desktop"], (onedrive / "Desktop").resolve())
        self.assertEqual(roots["downloads"], (profile / "Downloads").resolve())
        self.assertNotIn("documents", roots)

    def test_scan_folder_depth_lists_subfolders(self):
        self._write(self.desktop / "New folder (5)" / "rom_part1.rar", b"x" * 2048)
        self._write(self.desktop / "New folder (5)" / "nested" / "deep.txt", b"d")

        shallow = _call_tool(self.server, "scan_folder", folder="Desktop", depth=1)
        self.assertIn("[DIR]  New folder (5)/", shallow)
        self.assertNotIn("rom_part1.rar", shallow)

        deep2 = _call_tool(self.server, "scan_folder", folder="Desktop", depth=2)
        self.assertIn("  [FILE] rom_part1.rar", deep2)
        self.assertIn("  [DIR]  nested/", deep2)
        self.assertNotIn("deep.txt", deep2)

        deep3 = _call_tool(self.server, "scan_folder", folder="Desktop", depth=3)
        self.assertIn("    [FILE] deep.txt", deep3)

    def test_preview_move_items_apply_and_undo_files_and_folders(self):
        rom_dir = self.desktop / "New folder (5)"
        self._write(rom_dir / "game.rar", b"rom")
        proj_zip = self._write(self.desktop / "Project1.zip", b"zip")

        preview = _call_tool(
            self.server,
            "preview_move_items",
            folder="Desktop",
            moves=[
                {"item": "New folder (5)", "dest_folder": "Games"},
                {"item": "Project1.zip", "dest_folder": "To Delete"},
            ],
        )
        plan_id = _extract_plan_id(preview)
        self.assertIn("New folder (5)/ -> Games\\New folder (5)", preview.replace("/", "\\").replace("\\ ->", "/ ->"))
        # Dry-run: nothing moved yet
        self.assertTrue(rom_dir.exists())
        self.assertTrue(proj_zip.exists())

        applied = _call_tool(self.server, "apply_organize", plan_id=plan_id)
        self.assertIn("Moved: 2", applied)
        self.assertFalse(rom_dir.exists())
        self.assertTrue((self.desktop / "Games" / "New folder (5)" / "game.rar").exists())
        self.assertFalse(proj_zip.exists())
        self.assertTrue((self.desktop / "To Delete" / "Project1.zip").exists())

        undone = _call_tool(self.server, "undo_last_organize")
        self.assertIn("Restored: 2", undone)
        self.assertTrue((self.desktop / "New folder (5)" / "game.rar").exists())
        self.assertTrue(proj_zip.exists())

    def test_preview_move_items_rejects_escape_and_self_move(self):
        self._write(self.desktop / "FolderA" / "a.txt", b"a")
        self._write(self.outside / "secret.txt", b"s")
        with self.assertRaises(ToolError):
            _call_tool(
                self.server,
                "preview_move_items",
                folder="Desktop",
                moves=[
                    {"item": "FolderA", "dest_folder": "FolderA/sub"},
                    {"item": "FolderA", "dest_folder": "../Outside"},
                    {"item": str(self.outside / "secret.txt"), "dest_folder": "To Delete"},
                ],
            )

    # ── 9. mcp_servers.json configuration check ─────────────────────────────

    def test_mcp_servers_json_files_entry_and_no_duplicate_tools(self):
        config = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))
        self.assertIn("files", config["servers"])
        entry = config["servers"]["files"]
        self.assertIs(entry.get("enabled"), False)
        self.assertIs(entry.get("log_payloads"), False)
        self.assertIs(entry.get("untrusted_content"), True)

        # Tool group should be lazy (no always: true)
        self.assertIn("files", config["tool_groups"])
        self.assertNotIn("always", config["tool_groups"]["files"])
        self.assertEqual(config["tool_groups"]["files"]["servers"], ["files"])

        # Allowlist matches registered tools on files_server
        server_tools = set(self.server._tool_manager._tools.keys())
        self.assertEqual(set(entry["tools"].keys()), server_tools)

        # Zero duplicate exposed tool names across ALL servers
        exposed: list[str] = []
        for srv in config["servers"].values():
            for raw_name, meta in srv.get("tools", {}).items():
                exposed.append(meta.get("name", raw_name))
        dupes = sorted({n for n in exposed if exposed.count(n) > 1})
        self.assertEqual(dupes, [], f"Duplicate tool names across mcp_servers.json: {dupes}")

    # ── 10. auto_organize ───────────────────────────────────────────────────

    def test_auto_organize_sorts_loose_files_and_records_single_atomic_undo_batch(self):
        self._write(self.desktop / "Screenshot 2026-12-25.png", b"ss")
        self._write(self.desktop / "report.pdf", b"pdf")
        self._write(self.desktop / "notes.txt", b"txt")
        self._write(self.desktop / "photo.jpg", b"jpg")
        self._write(self.desktop / "archive.zip", b"zip")
        self._write(self.desktop / "setup.exe", b"exe")
        self._write(self.desktop / "song.mp3", b"mp3")
        self._write(self.desktop / "script.py", b"py")
        self._write(self.desktop / "mystery.bin", b"bin")

        out = _call_tool(self.server, "auto_organize", folder="Desktop")
        self.assertIn("Moved: 9", out)
        self.assertIn("Documents/PDFs: 2", out)
        self.assertIn("Screenshots: 1", out)
        self.assertIn("Images: 1", out)
        self.assertIn("Archives: 1", out)
        self.assertIn("Installers: 1", out)
        self.assertIn("Media: 1", out)
        self.assertIn("Code: 1", out)
        self.assertIn("Other: 1", out)
        self.assertIn("undo_last_organize()", out)

        m = re.search(r"batch:\s*(auto-\S+)\)", out)
        self.assertIsNotNone(m, f"Expected auto-<token> batch id in output:\n{out}")
        batch_id = m.group(1)

        # Verify destinations (keeping "Documents/PDFs")
        self.assertTrue((self.desktop / "Screenshots" / "Screenshot 2026-12-25.png").exists())
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "report.pdf").exists())
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "notes.txt").exists())
        self.assertTrue((self.desktop / "Images" / "photo.jpg").exists())
        self.assertTrue((self.desktop / "Archives" / "archive.zip").exists())
        self.assertTrue((self.desktop / "Installers" / "setup.exe").exists())
        self.assertTrue((self.desktop / "Media" / "song.mp3").exists())
        self.assertTrue((self.desktop / "Code" / "script.py").exists())
        self.assertTrue((self.desktop / "Other" / "mystery.bin").exists())

        # Verify single atomic undo batch written cleanly
        undo_path = self.state_dir / UNDO_FILENAME
        self.assertTrue(undo_path.exists())
        self.assertFalse((self.state_dir / UNDO_TEMP_FILENAME).exists())
        data = json.loads(undo_path.read_text(encoding="utf-8"))
        self.assertEqual(len(data["batches"]), 1)
        self.assertEqual(data["batches"][0]["plan_id"], batch_id)
        self.assertEqual(len(data["batches"][0]["moves"]), 9)
        self.assertFalse(data["batches"][0]["undone"])

        # Single undo restores everything
        undone = _call_tool(self.server, "undo_last_organize")
        self.assertIn(batch_id, undone)
        self.assertIn("Restored: 9", undone)
        self.assertTrue((self.desktop / "Screenshot 2026-12-25.png").exists())
        self.assertTrue((self.desktop / "report.pdf").exists())
        self.assertTrue((self.desktop / "notes.txt").exists())
        self.assertTrue((self.desktop / "mystery.bin").exists())

    def test_auto_organize_stages_junk_files_to_delete(self):
        junk_names = [
            "scratch.tmp",
            "config.BAK",
            "legacy.old",
            "download.crdownload",
            "video.part",
            "crash.dmp",
            "~$report.docx",
            "~WRL0001.tmp",
        ]
        for name in junk_names:
            self._write(self.desktop / name, f"data-{name}".encode("utf-8"))

        out = _call_tool(self.server, "auto_organize", folder="Desktop")
        self.assertIn(f"Moved: {len(junk_names)}", out)
        self.assertIn(f"To Delete: {len(junk_names)}", out)

        for name in junk_names:
            self.assertFalse((self.desktop / name).exists())
            staged = self.desktop / "To Delete" / name
            self.assertTrue(staged.exists(), f"Expected {staged} to exist")
            self.assertEqual(staged.read_bytes(), f"data-{name}".encode("utf-8"))

        # Single undo restores junk files too
        undone = _call_tool(self.server, "undo_last_organize")
        self.assertIn(f"Restored: {len(junk_names)}", undone)
        for name in junk_names:
            self.assertTrue((self.desktop / name).exists())

    def test_auto_organize_empty_dirs_hidden_only_nonempty_and_managed_dirs(self):
        (self.desktop / "TrulyEmpty").mkdir()
        (self.desktop / "HiddenOnlyDesktopIni").mkdir()
        self._write(self.desktop / "HiddenOnlyDesktopIni" / "desktop.ini", b"[ShellClassInfo]")
        (self.desktop / "HiddenOnlyDotfile").mkdir()
        self._write(self.desktop / "HiddenOnlyDotfile" / ".gitkeep", b"")
        (self.desktop / "ProjectDir").mkdir()
        self._write(self.desktop / "ProjectDir" / "main.py", b"print(1)")

        # Managed top-level dirs must never be moved even when empty
        for managed in ("Screenshots", "Documents", "Installers", "Archives", "Images", "Media", "Code", "Other", "Games", "To Delete"):
            (self.desktop / managed).mkdir()

        out = _call_tool(self.server, "auto_organize", folder="Desktop")
        self.assertIn("Moved: 1", out)
        self.assertIn("To Delete: 1", out)
        self.assertFalse((self.desktop / "TrulyEmpty").exists())
        self.assertTrue((self.desktop / "To Delete" / "TrulyEmpty").is_dir())

        # Hidden-only and non-empty project folders remain untouched
        self.assertTrue((self.desktop / "HiddenOnlyDesktopIni").is_dir())
        self.assertTrue((self.desktop / "HiddenOnlyDotfile").is_dir())
        self.assertTrue((self.desktop / "ProjectDir").is_dir())
        self.assertTrue((self.desktop / "ProjectDir" / "main.py").exists())

        # Managed dirs remain untouched
        for managed in ("Screenshots", "Documents", "Installers", "Archives", "Images", "Media", "Code", "Other", "Games", "To Delete"):
            self.assertTrue((self.desktop / managed).is_dir(), f"{managed} should remain untouched")

        # Undo restores the moved empty dir
        undone = _call_tool(self.server, "undo_last_organize")
        self.assertIn("Restored: 1", undone)
        self.assertTrue((self.desktop / "TrulyEmpty").is_dir())

    def test_auto_organize_stages_exact_duplicates_deterministically_and_respects_flag(self):
        # Tie-breaker 1: shortest filename wins
        p_short = self._write(self.desktop / "doc.pdf", b"SAME_CONTENT_1")
        p_long = self._write(self.desktop / "doc - Copy.pdf", b"SAME_CONTENT_1")

        # Tie-breaker 2: same length -> earliest mtime wins
        p_older = self._write(self.desktop / "b_file.txt", b"SAME_CONTENT_2")
        p_newer = self._write(self.desktop / "a_file.txt", b"SAME_CONTENT_2")
        os.utime(p_older, (1000, 1000))
        os.utime(p_newer, (2000, 2000))

        # Tie-breaker 3: same length & same mtime -> lexicographically smallest wins
        p_lex_a = self._write(self.desktop / "alpha.txt", b"SAME_CONTENT_3")
        p_lex_b = self._write(self.desktop / "bravo.txt", b"SAME_CONTENT_3")
        os.utime(p_lex_a, (3000, 3000))
        os.utime(p_lex_b, (3000, 3000))

        # 0-byte files must NOT be treated as duplicates
        self._write(self.desktop / "empty1.txt", b"")
        self._write(self.desktop / "empty2.txt", b"")

        out = _call_tool(self.server, "auto_organize", folder="Desktop")
        self.assertIn("Moved: 8", out)
        self.assertIn("Documents/PDFs: 5", out)
        self.assertIn("To Delete/Duplicates: 3", out)

        # Canonical copies organized normally
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "doc.pdf").exists())
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "b_file.txt").exists())
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "alpha.txt").exists())
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "empty1.txt").exists())
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "empty2.txt").exists())

        # Extra copies staged in To Delete/Duplicates/
        self.assertTrue((self.desktop / "To Delete" / "Duplicates" / "doc - Copy.pdf").exists())
        self.assertTrue((self.desktop / "To Delete" / "Duplicates" / "a_file.txt").exists())
        self.assertTrue((self.desktop / "To Delete" / "Duplicates" / "bravo.txt").exists())

        # Undo restores all 8 files in one call
        undone = _call_tool(self.server, "undo_last_organize")
        self.assertIn("Restored: 8", undone)
        self.assertTrue(p_short.exists() and p_long.exists())
        self.assertTrue(p_older.exists() and p_newer.exists())
        self.assertTrue(p_lex_a.exists() and p_lex_b.exists())

        # stage_duplicates=False organizes all copies normally
        out_no_dup = _call_tool(self.server, "auto_organize", folder="Desktop", stage_duplicates=False)
        self.assertIn("Moved: 8", out_no_dup)
        self.assertNotIn("To Delete/Duplicates", out_no_dup)
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "doc - Copy.pdf").exists())
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "a_file.txt").exists())
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "bravo.txt").exists())

    def test_auto_organize_skips_shortcuts_hidden_desktop_ini_and_escaping_symlink(self):
        self._write(self.desktop / "app.lnk", b"lnk")
        self._write(self.desktop / "site.url", b"url")
        self._write(self.desktop / "linux.desktop", b"desk")
        self._write(self.desktop / ".secret", b"dot")
        self._write(self.desktop / "desktop.ini", b"[ShellClassInfo]")
        sys_hidden = self._write(self.desktop / "sysfile.txt", b"sys")
        escape_file = self._write(self.desktop / "escape_link.txt", b"esc")

        real_is_hidden = FileOps.is_hidden
        real_resolve = Path.resolve

        def fake_is_hidden(fs_self, path: Path) -> bool:
            if path == sys_hidden:
                return True
            return real_is_hidden(fs_self, path)

        def fake_resolve(path_obj: Path, strict: bool = False) -> Path:
            if path_obj == escape_file:
                return self.outside / "secret.txt"
            return real_resolve(path_obj, strict=strict)

        with mock.patch.object(FileOps, "is_hidden", fake_is_hidden), mock.patch.object(Path, "resolve", fake_resolve):
            # Default include_hidden=False: everything skipped, no undo batch created
            out = _call_tool(self.server, "auto_organize", folder="Desktop")
            self.assertIn("Nothing to organize", out)
            self.assertIn("shortcuts: 3", out)
            self.assertIn("hidden: 4", out)
            self.assertFalse((self.state_dir / UNDO_FILENAME).exists())

            # With include_hidden=True: desktop.ini, shortcuts, and escaping symlink MUST stay skipped
            out_inc = _call_tool(self.server, "auto_organize", folder="Desktop", include_hidden=True)
            self.assertIn("Moved: 2", out_inc)
            self.assertIn("shortcuts: 3", out_inc)
            self.assertIn("hidden: 2", out_inc)

        self.assertTrue((self.desktop / "app.lnk").exists())
        self.assertTrue((self.desktop / "site.url").exists())
        self.assertTrue((self.desktop / "linux.desktop").exists())
        self.assertTrue((self.desktop / "desktop.ini").exists())
        self.assertTrue(escape_file.exists())
        self.assertTrue((self.desktop / "Other" / ".secret").exists())
        self.assertTrue((self.desktop / "Documents" / "PDFs" / "sysfile.txt").exists())

    def test_auto_organize_zero_moves_and_idempotent_rerun_no_empty_undo_batch(self):
        # Initially empty -> no undo batch
        out_empty = _call_tool(self.server, "auto_organize", folder="Desktop")
        self.assertIn("Nothing to organize", out_empty)
        self.assertFalse((self.state_dir / UNDO_FILENAME).exists())

        # First real run moves 2 items and writes 1 batch
        self._write(self.desktop / "report.pdf", b"pdf")
        self._write(self.desktop / "temp.tmp", b"tmp")
        out_first = _call_tool(self.server, "auto_organize", folder="Desktop")
        self.assertIn("Moved: 2", out_first)
        data1 = json.loads((self.state_dir / UNDO_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(len(data1["batches"]), 1)

        # Re-run on already-organized folder is a safe no-op and appends no empty batch
        out_second = _call_tool(self.server, "auto_organize", folder="Desktop")
        self.assertIn("Nothing to organize", out_second)
        data2 = json.loads((self.state_dir / UNDO_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(len(data2["batches"]), 1)

    def test_auto_organize_collisions_and_partial_move_failure(self):
        existing = self._write(self.desktop / "Documents" / "PDFs" / "report.pdf", b"EXISTING")
        self._write(self.desktop / "report.pdf", b"NEW")
        self._write(self.desktop / "~$locked.docx", b"locked")
        fs = _FailingMoveFS({"~$locked.docx"})
        srv = build_server(roots=self.roots, state_dir=self.state_dir, clock=self.clock, fs=fs)

        out = _call_tool(srv, "auto_organize", folder="Desktop")
        self.assertIn("Moved: 1 | Renamed on collision: 1 | Skipped/Errors: 1", out)
        self.assertIn("~$locked.docx", out)
        self.assertIn("PermissionError", out)
        self.assertEqual(existing.read_bytes(), b"EXISTING")
        self.assertEqual((self.desktop / "Documents" / "PDFs" / "report (1).pdf").read_bytes(), b"NEW")
        self.assertTrue((self.desktop / "~$locked.docx").exists())

        # Undo log records only the succeeded move and the skipped item
        data = json.loads((self.state_dir / UNDO_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(len(data["batches"]), 1)
        self.assertEqual(len(data["batches"][0]["moves"]), 1)
        self.assertEqual(len(data["batches"][0]["skipped"]), 1)

    def test_auto_organize_all_moves_failed_records_no_empty_undo_batch(self):
        self._write(self.desktop / "~$locked.docx", b"locked")
        fs = _FailingMoveFS({"~$locked.docx"})
        srv = build_server(roots=self.roots, state_dir=self.state_dir, clock=self.clock, fs=fs)

        out = _call_tool(srv, "auto_organize", folder="Desktop")
        self.assertIn("Moved: 0", out)
        self.assertIn("Skipped/Errors: 1", out)
        self.assertNotIn("Undo batch recorded", out)
        self.assertFalse((self.state_dir / UNDO_FILENAME).exists())

    # ── 11. move_items, _validate_move_specs, scan_folder(depth=2) tuning ───

    def test_move_items_creates_folders_and_moves_files_and_folders_immediately(self):
        rom_dir = self.desktop / "Old Games"
        self._write(rom_dir / "game.rom", b"romdata")
        notes = self._write(self.desktop / "notes.txt", b"notes")
        junk = self._write(self.desktop / "trash.tmp", b"junk")

        out = _call_tool(
            self.server,
            "move_items",
            folder="Desktop",
            moves=[
                {"item": "Old Games", "dest_folder": "Games"},
                {"item": "notes.txt", "dest_folder": "Work"},
                {"item": "trash.tmp", "dest_folder": "To Delete"},
            ],
        )

        self.assertIn("Moved: 3", out)
        self.assertIn("Folders created:", out)
        self.assertIn("Games", out)
        self.assertIn("Work", out)
        self.assertIn("To Delete", out)
        self.assertIn("undo_last_organize()", out)
        self.assertRegex(out, r"batch:\s*move-\S+\)")
        self.assertFalse(rom_dir.exists())
        self.assertTrue((self.desktop / "Games" / "Old Games" / "game.rom").exists())
        self.assertFalse(notes.exists())
        self.assertTrue((self.desktop / "Work" / "notes.txt").exists())
        self.assertFalse(junk.exists())
        self.assertTrue((self.desktop / "To Delete" / "trash.tmp").exists())

    def test_move_items_allows_explicit_shortcuts_but_blocks_hidden_desktop_ini_and_symlinks(self):
        lnk = self._write(self.desktop / "app.lnk", b"lnk")
        url = self._write(self.desktop / "site.url", b"url")
        dsk = self._write(self.desktop / "linux.desktop", b"desk")
        dot = self._write(self.desktop / ".secret", b"dot")
        ini = self._write(self.desktop / "desktop.ini", b"[ShellClassInfo]")
        sys_hidden = self._write(self.desktop / "sysfile.txt", b"sys")
        escape_file = self._write(self.desktop / "escape_link.txt", b"esc")

        real_is_hidden = FileOps.is_hidden
        real_resolve = Path.resolve

        def fake_is_hidden(fs_self, path: Path) -> bool:
            if path == sys_hidden:
                return True
            return real_is_hidden(fs_self, path)

        def fake_resolve(path_obj: Path, strict: bool = False) -> Path:
            if path_obj == escape_file:
                return self.outside / "secret.txt"
            return real_resolve(path_obj, strict=strict)

        with mock.patch.object(FileOps, "is_hidden", fake_is_hidden), mock.patch.object(Path, "resolve", fake_resolve):
            out = _call_tool(
                self.server,
                "move_items",
                folder="Desktop",
                moves=[
                    {"item": "app.lnk", "dest_folder": "Shortcuts"},
                    {"item": "site.url", "dest_folder": "Shortcuts"},
                    {"item": "linux.desktop", "dest_folder": "Shortcuts"},
                    {"item": ".secret", "dest_folder": "To Delete"},
                    {"item": "desktop.ini", "dest_folder": "To Delete"},
                    {"item": "sysfile.txt", "dest_folder": "To Delete"},
                    {"item": "escape_link.txt", "dest_folder": "To Delete"},
                ],
            )

        self.assertIn("Moved: 3", out)
        self.assertIn("Skipped/Errors: 4", out)
        # Explicit shortcuts moved
        self.assertFalse(lnk.exists())
        self.assertFalse(url.exists())
        self.assertFalse(dsk.exists())
        self.assertTrue((self.desktop / "Shortcuts" / "app.lnk").exists())
        self.assertTrue((self.desktop / "Shortcuts" / "site.url").exists())
        self.assertTrue((self.desktop / "Shortcuts" / "linux.desktop").exists())
        # Refused items remained untouched
        self.assertTrue(dot.exists())
        self.assertTrue(ini.exists())
        self.assertTrue(sys_hidden.exists())
        self.assertTrue(escape_file.exists())

    def test_move_items_rejects_traversal_abs_self_subfolder_and_duplicates_without_aborting_valid(self):
        good = self._write(self.desktop / "good.txt", b"ok")
        self._write(self.desktop / "FolderA" / "a.txt", b"a")
        self._write(self.outside / "secret.txt", b"s")

        out = _call_tool(
            self.server,
            "move_items",
            folder="Desktop",
            moves=[
                {"item": "good.txt", "dest_folder": "Work"},
                {"item": "good.txt", "dest_folder": "Other"},          # duplicate source
                {"item": str(self.outside / "secret.txt"), "dest_folder": "Work"},  # absolute path
                {"item": "FolderA", "dest_folder": str(self.outside)},  # absolute dest
                {"item": "../Outside/secret.txt", "dest_folder": "Work"},  # .. traversal src
                {"item": "FolderA", "dest_folder": "../Outside"},       # .. traversal dest
                {"item": ".", "dest_folder": "Work"},                   # target itself
                {"item": "FolderA", "dest_folder": "FolderA/sub"},      # folder into subfolder
                {"item": "FolderA", "dest_folder": "FolderA"},          # folder into itself
            ],
        )

        self.assertIn("Moved: 1", out)
        self.assertIn("Skipped/Errors: 8", out)
        self.assertIn("Skipped items:", out)
        self.assertFalse(good.exists())
        self.assertTrue((self.desktop / "Work" / "good.txt").exists())
        self.assertTrue((self.desktop / "FolderA" / "a.txt").exists())
        self.assertTrue((self.outside / "secret.txt").exists())

    def test_move_items_collision_safe_rename_never_overwrites(self):
        existing = self._write(self.desktop / "Work" / "report.pdf", b"EXISTING")
        self._write(self.desktop / "report.pdf", b"NEW")

        out = _call_tool(
            self.server,
            "move_items",
            folder="Desktop",
            moves=[{"item": "report.pdf", "dest_folder": "Work"}],
        )

        self.assertIn("Moved: 1", out)
        self.assertEqual(existing.read_bytes(), b"EXISTING")
        renamed = self.desktop / "Work" / "report (1).pdf"
        self.assertTrue(renamed.exists())
        self.assertEqual(renamed.read_bytes(), b"NEW")
        self.assertFalse((self.desktop / "report.pdf").exists())
        # Verify summary also reports the collision rename count accurately
        self.assertIn("Renamed on collision: 1", out)

    def test_move_items_single_undo_batch_and_revert(self):
        self._write(self.desktop / "a.txt", b"a")
        self._write(self.desktop / "MyDir" / "b.txt", b"b")

        out = _call_tool(
            self.server,
            "move_items",
            folder="Desktop",
            moves=[
                {"item": "a.txt", "dest_folder": "Docs"},
                {"item": "MyDir", "dest_folder": "Projects"},
            ],
        )
        m = re.search(r"batch:\s*(move-\S+)\)", out)
        self.assertIsNotNone(m, f"Expected move-<token> batch id in output:\n{out}")
        batch_id = m.group(1)

        undo_path = self.state_dir / UNDO_FILENAME
        self.assertTrue(undo_path.exists())
        self.assertFalse((self.state_dir / UNDO_TEMP_FILENAME).exists())
        data = json.loads(undo_path.read_text(encoding="utf-8"))
        self.assertEqual(len(data["batches"]), 1)
        self.assertEqual(data["batches"][0]["plan_id"], batch_id)
        self.assertEqual(len(data["batches"][0]["moves"]), 2)
        self.assertFalse(data["batches"][0]["undone"])

        undone = _call_tool(self.server, "undo_last_organize")
        self.assertIn(batch_id, undone)
        self.assertIn("Restored: 2", undone)
        self.assertTrue((self.desktop / "a.txt").exists())
        self.assertTrue((self.desktop / "MyDir" / "b.txt").exists())

    def test_move_items_partial_failure_records_succeeded_and_zero_moves_appends_no_batch(self):
        self._write(self.desktop / "good.txt", b"good")
        self._write(self.desktop / "locked.txt", b"locked")
        fs = _FailingMoveFS({"locked.txt"})
        srv = build_server(roots=self.roots, state_dir=self.state_dir, clock=self.clock, fs=fs)

        # Partial failure: records only succeeded move + skipped item
        out = _call_tool(
            srv,
            "move_items",
            folder="Desktop",
            moves=[
                {"item": "good.txt", "dest_folder": "Work"},
                {"item": "locked.txt", "dest_folder": "Work"},
            ],
        )
        self.assertIn("Moved: 1", out)
        self.assertIn("Skipped/Errors: 1", out)
        self.assertIn("locked.txt", out)
        self.assertIn("PermissionError", out)
        self.assertTrue((self.desktop / "Work" / "good.txt").exists())
        self.assertTrue((self.desktop / "locked.txt").exists())
        data = json.loads((self.state_dir / UNDO_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(len(data["batches"]), 1)
        self.assertEqual(len(data["batches"][0]["moves"]), 1)
        self.assertEqual(len(data["batches"][0]["skipped"]), 1)

        # All-invalid on fresh state_dir -> no empty undo batch
        fresh_state = self.base / "state_empty"
        fresh_state.mkdir()
        srv_empty = build_server(roots=self.roots, state_dir=fresh_state, clock=self.clock, fs=fs)
        out_invalid = _call_tool(
            srv_empty,
            "move_items",
            folder="Desktop",
            moves=[{"item": "nonexistent.txt", "dest_folder": "Work"}],
        )
        self.assertIn("Moved: 0", out_invalid)
        self.assertFalse((fresh_state / UNDO_FILENAME).exists())

        # All-failed moves on fresh state_dir -> no empty undo batch
        out_all_fail = _call_tool(
            srv_empty,
            "move_items",
            folder="Desktop",
            moves=[{"item": "locked.txt", "dest_folder": "Work"}],
        )
        self.assertIn("Moved: 0", out_all_fail)
        self.assertIn("Skipped/Errors: 1", out_all_fail)
        self.assertNotIn("Undo batch recorded", out_all_fail)
        self.assertFalse((fresh_state / UNDO_FILENAME).exists())

    def test_move_items_warns_when_more_than_ten_top_level_destinations(self):
        moves = []
        for i in range(11):
            name = f"file_{i:02d}.txt"
            self._write(self.desktop / name, f"data-{i}".encode("utf-8"))
            moves.append({"item": name, "dest_folder": f"Folder_{i:02d}"})

        out = _call_tool(self.server, "move_items", folder="Desktop", moves=moves)
        self.assertIn("Moved: 11", out)
        self.assertIn("Warning: 11 distinct destination folders used", out)
        self.assertIn("guideline is <= 10 top-level folders", out)
        for i in range(11):
            self.assertTrue((self.desktop / f"Folder_{i:02d}" / f"file_{i:02d}.txt").exists())

    def test_preview_move_items_shares_hidden_and_desktop_ini_validation(self):
        self._write(self.desktop / "desktop.ini", b"[ShellClassInfo]")
        self._write(self.desktop / ".secret", b"dot")
        self._write(self.desktop / "ok.txt", b"ok")

        # All invalid (only desktop.ini and dotfile) -> raises ToolError
        with self.assertRaises(ToolError) as ctx:
            _call_tool(
                self.server,
                "preview_move_items",
                folder="Desktop",
                moves=[
                    {"item": "desktop.ini", "dest_folder": "To Delete"},
                    {"item": ".secret", "dest_folder": "To Delete"},
                ],
            )
        self.assertIn("no valid moves to preview", str(ctx.exception).lower())

        # Mixed with valid -> previews valid, lists skipped, and applies cleanly
        preview = _call_tool(
            self.server,
            "preview_move_items",
            folder="Desktop",
            moves=[
                {"item": "desktop.ini", "dest_folder": "To Delete"},
                {"item": ".secret", "dest_folder": "To Delete"},
                {"item": "ok.txt", "dest_folder": "Work"},
            ],
        )
        plan_id = _extract_plan_id(preview)
        self.assertIn("Planned moves: 1", preview)
        self.assertIn("Skipped invalid items:", preview)
        self.assertIn("desktop.ini", preview)
        self.assertIn(".secret", preview)

        applied = _call_tool(self.server, "apply_organize", plan_id=plan_id)
        self.assertIn("Moved: 1", applied)
        self.assertTrue((self.desktop / "Work" / "ok.txt").exists())
        self.assertTrue((self.desktop / "desktop.ini").exists())
        self.assertTrue((self.desktop / ".secret").exists())

    def test_scan_folder_depth2_56_folders_with_large_child_dir_no_top_level_truncation(self):
        for i in range(56):
            d = self.desktop / f"TopDir_{i:02d}"
            d.mkdir()
            if i == 0:
                # Giant subfolder with 50 files should be capped at SCAN_CHILDREN_PREVIEW_CAP (4)
                for j in range(50):
                    self._write(d / f"huge_{j:02d}.txt", b"x")
            else:
                self._write(d / "child.txt", b"c")

        out = _call_tool(self.server, "scan_folder", folder="Desktop", depth=2)
        for i in range(56):
            self.assertIn(f"[DIR]  TopDir_{i:02d}/", out)
        # Giant folder capped at 4 children + summary line
        self.assertIn("... (+46 more in TopDir_00/)", out)
        self.assertNotIn("more items omitted", out)

    def test_mcp_servers_json_smart_organize_routing(self):
        config = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))
        group_desc = config["tool_groups"]["files"]["description"]
        self.assertIn("scan_folder(depth=2)", group_desc)
        self.assertIn("<= 10", group_desc)
        self.assertIn("move_items", group_desc)

        tools = config["servers"]["files"]["tools"]
        self.assertIn("move_items", tools)
        self.assertIn("scan_folder(folder='Desktop', depth=2)", tools["scan_folder"]["description"])
        self.assertIn("AT MOST 10", tools["move_items"]["description"])
        self.assertIn("undo_last_organize()", tools["move_items"]["description"])
        self.assertIn("extension-based", tools["auto_organize"]["description"])
        self.assertIn("Do NOT use as the default", tools["auto_organize"]["description"])

    # ── 12. Smart Organize v2 (shortcut inspection, new_name, undo, routing) ─

    @staticmethod
    def _build_synthetic_lnk(
        local_base: str,
        common_suffix: str = "",
        *,
        unicode_info: bool = False,
        include_id_list: bool = True,
        clsid: bytes | None = None,
    ) -> bytes:
        header_size = files_server.LNK_HEADER_SIZE
        lnk_clsid = clsid if clsid is not None else files_server.LNK_CLSID
        flags = files_server.LNK_FLAG_HAS_LINK_INFO
        id_list_bytes = b""
        if include_id_list:
            flags |= files_server.LNK_FLAG_HAS_ID_LIST
            payload = b"\x00" * 6
            id_list_bytes = struct.pack("<H", len(payload)) + payload

        header = bytearray(header_size)
        struct.pack_into("<I", header, 0, header_size)
        header[4:20] = lnk_clsid
        struct.pack_into("<I", header, 20, flags)

        info_flags = files_server.LNK_INFO_FLAG_VOLUME_ID_AND_LOCAL_BASE
        if unicode_info:
            info_header_size = 0x24
            base_u = local_base.encode("utf-16-le") + b"\x00\x00"
            suffix_u = common_suffix.encode("utf-16-le") + b"\x00\x00"
            local_base_u_off = info_header_size
            suffix_u_off = local_base_u_off + len(base_u)
            info = bytearray(info_header_size)
            struct.pack_into("<I", info, 0, info_header_size + len(base_u) + len(suffix_u))
            struct.pack_into("<I", info, 4, info_header_size)
            struct.pack_into("<I", info, 8, info_flags)
            struct.pack_into("<I", info, 28, local_base_u_off)
            struct.pack_into("<I", info, 32, suffix_u_off)
            link_info = bytes(info) + base_u + suffix_u
        else:
            info_header_size = 0x1C
            base_a = local_base.encode("cp1252") + b"\x00"
            suffix_a = common_suffix.encode("cp1252") + b"\x00"
            local_base_off = info_header_size
            suffix_off = local_base_off + len(base_a)
            info = bytearray(info_header_size)
            struct.pack_into("<I", info, 0, info_header_size + len(base_a) + len(suffix_a))
            struct.pack_into("<I", info, 4, info_header_size)
            struct.pack_into("<I", info, 8, info_flags)
            struct.pack_into("<I", info, 16, local_base_off)
            struct.pack_into("<I", info, 24, suffix_off)
            link_info = bytes(info) + base_a + suffix_a

        return bytes(header) + id_list_bytes + link_info

    def test_scan_folder_never_outputs_shortcut_kept(self):
        self._write(self.desktop / "plain.lnk", b"not-a-real-lnk")
        self._write(self.desktop / "web.url", b"[InternetShortcut]\nURL=https://example.com\n")
        self._write(self.desktop / "app.desktop", b"[Desktop Entry]\nName=App\n")
        out = _call_tool(self.server, "scan_folder", folder="Desktop")
        self.assertNotIn("Shortcut (kept)", out)
        self.assertIn("Shortcuts: 3", out)
        self.assertIn("app.desktop", out)
        self.assertIn("— Shortcut", out)

    def test_url_shortcut_parsing_sections_schemes_malformed_and_oversized(self):
        self._write(
            self.desktop / "docs.url",
            b"[OtherSection]\nURL=https://wrong.example\n[InternetShortcut]\nURL=https://right.example/path\n",
        )
        self._write(
            self.desktop / "game.url",
            b"[InternetShortcut]\r\nURL=steam://rungameid/12345\r\n",
        )
        self._write(
            self.desktop / "other_section_only.url",
            b"[Settings]\nURL=https://ignored.example\n",
        )
        self._write(self.desktop / "malformed.url", b"\xff\xfe\x00garbage")
        # Oversized >64 KiB with URL= after the 64 KiB read cap
        pad = b"; " + b"x" * (files_server.SHORTCUT_MAX_BYTES + 256) + b"\n"
        self._write(
            self.desktop / "oversized.url",
            pad + b"[InternetShortcut]\nURL=https://past-cap.example\n",
        )
        self._write(self.desktop / "unreadable.url", b"[InternetShortcut]\nURL=https://nope.example\n")

        real_open_rb = FileOps.open_rb

        def fake_open_rb(fs_self, path: Path):
            if path.name == "unreadable.url":
                raise PermissionError(13, "denied", str(path))
            return real_open_rb(fs_self, path)

        with mock.patch.object(FileOps, "open_rb", fake_open_rb):
            out = _call_tool(self.server, "scan_folder", folder="Desktop")

        self.assertNotIn("Shortcut (kept)", out)
        self.assertIn("docs.url", out)
        self.assertIn("Shortcut -> https://right.example/path", out)
        self.assertNotIn("wrong.example", out)
        self.assertIn("game.url", out)
        self.assertIn("Shortcut -> steam://rungameid/12345", out)
        self.assertNotIn("[BROKEN]", out)
        self.assertIn("other_section_only.url", out)
        self.assertNotIn("ignored.example", out)
        self.assertIn("malformed.url", out)
        self.assertNotIn("past-cap.example", out)
        self.assertIn("unreadable.url", out)
        self.assertNotIn("nope.example", out)
        self.assertIn("Shortcuts: 6", out)

    def test_lnk_parsing_ansi_unicode_broken_fallback_and_indeterminate_targets(self):
        existing_target = self._write(self.base / "RealApp.exe", b"mz")
        missing_target = self.base / "MissingApp.exe"

        self._write(
            self.desktop / "ansi_ok.lnk",
            self._build_synthetic_lnk(str(existing_target), unicode_info=False),
        )
        self._write(
            self.desktop / "unicode_ok.lnk",
            self._build_synthetic_lnk(str(self.base), common_suffix="RealApp.exe", unicode_info=True),
        )
        self._write(
            self.desktop / "broken_local.lnk",
            self._build_synthetic_lnk(str(missing_target), unicode_info=False),
        )
        self._write(
            self.desktop / "perm_denied.lnk",
            self._build_synthetic_lnk(str(self.base / "ProtectedApp.exe"), unicode_info=False),
        )
        self._write(
            self.desktop / "env_target.lnk",
            self._build_synthetic_lnk(r"%LOCALAPPDATA%\Tool\tool.exe", unicode_info=False),
        )
        self._write(
            self.desktop / "uri_target.lnk",
            self._build_synthetic_lnk("ms-settings:display", unicode_info=False),
        )
        self._write(
            self.desktop / "clsid_target.lnk",
            self._build_synthetic_lnk("::{20D04FE0-3AEA-1069-A2D8-08002B30309D}", unicode_info=False),
        )
        self._write(self.desktop / "truncated.lnk", b"\x4c\x00\x00\x00short")
        self._write(
            self.desktop / "bad_clsid.lnk",
            self._build_synthetic_lnk(str(existing_target), clsid=b"\x00" * 16),
        )

        real_stat = FileOps.stat

        def fake_stat(fs_self, path: Path):
            if path.name == "ProtectedApp.exe":
                raise PermissionError(13, "access denied", str(path))
            return real_stat(fs_self, path)

        with mock.patch.object(FileOps, "stat", fake_stat):
            out = _call_tool(self.server, "scan_folder", folder="Desktop")

        self.assertNotIn("Shortcut (kept)", out)
        by_name = {
            line.split("] ", 1)[1].split(" (", 1)[0]: line
            for line in out.splitlines()
            if line.startswith("[FILE] ")
        }

        self.assertIn(f"Shortcut -> {existing_target}", by_name["ansi_ok.lnk"])
        self.assertNotIn("[BROKEN]", by_name["ansi_ok.lnk"])

        self.assertIn(f"Shortcut -> {existing_target}", by_name["unicode_ok.lnk"])
        self.assertNotIn("[BROKEN]", by_name["unicode_ok.lnk"])

        self.assertIn(f"Shortcut [BROKEN] -> {missing_target}", by_name["broken_local.lnk"])

        self.assertIn("ProtectedApp.exe", by_name["perm_denied.lnk"])
        self.assertNotIn("[BROKEN]", by_name["perm_denied.lnk"])

        self.assertIn(r"Shortcut -> %LOCALAPPDATA%\Tool\tool.exe", by_name["env_target.lnk"])
        self.assertNotIn("[BROKEN]", by_name["env_target.lnk"])

        self.assertIn("Shortcut -> ms-settings:display", by_name["uri_target.lnk"])
        self.assertNotIn("[BROKEN]", by_name["uri_target.lnk"])

        self.assertIn("Shortcut -> ::{20D04FE0-3AEA-1069-A2D8-08002B30309D}", by_name["clsid_target.lnk"])
        self.assertNotIn("[BROKEN]", by_name["clsid_target.lnk"])

        self.assertTrue(by_name["truncated.lnk"].endswith("— Shortcut"))
        self.assertTrue(by_name["bad_clsid.lnk"].endswith("— Shortcut"))
        self.assertNotIn("subprocess", files_server.__dict__)

    def test_move_items_and_preview_with_new_name_move_rename_inplace_collision_and_undo(self):
        self._write(self.desktop / "New folder (5)" / "rom.bin", b"rom")
        self._write(self.desktop / "cryptic_123.txt", b"hello")
        self._write(self.desktop / "existing.txt", b"stay")
        self._write(self.desktop / "Games" / "Pokemon ROMs" / "old.txt", b"existing-folder")
        self._write(self.desktop / "dup_name.txt", b"new-dup")
        self._write(self.desktop / "Games" / "clean_name.txt", b"old-dup")

        preview = _call_tool(
            self.server,
            "preview_move_items",
            folder="Desktop",
            moves=[
                {"item": "New folder (5)", "dest_folder": "Games", "new_name": "Pokemon ROMs"},
                {"item": "cryptic_123.txt", "dest_folder": ".", "new_name": "Notes.txt"},
                {"item": "dup_name.txt", "dest_folder": "Games", "new_name": "clean_name.txt"},
                {"item": "existing.txt", "dest_folder": ".", "new_name": ""},
            ],
        )
        self.assertIn("Planned moves: 3", preview)
        self.assertIn("Notes.txt", preview)
        self.assertIn("clean_name (1).txt", preview)
        self.assertIn("Pokemon ROMs (1)", preview)
        self.assertIn("existing.txt", preview)
        # Zero filesystem changes during preview
        self.assertTrue((self.desktop / "New folder (5)" / "rom.bin").exists())
        self.assertTrue((self.desktop / "cryptic_123.txt").exists())
        self.assertTrue((self.desktop / "dup_name.txt").exists())
        self.assertFalse((self.desktop / "Notes.txt").exists())

        out = _call_tool(
            self.server,
            "move_items",
            folder="Desktop",
            moves=[
                {"item": "New folder (5)", "dest_folder": "Games", "new_name": "Pokemon ROMs"},
                {"item": "cryptic_123.txt", "dest_folder": ".", "new_name": "Notes.txt"},
                {"item": "dup_name.txt", "dest_folder": "Games", "new_name": "clean_name.txt"},
                {"item": "existing.txt", "dest_folder": ".", "new_name": ""},
            ],
        )
        self.assertIn("Moved: 3", out)
        self.assertIn("Skipped/Errors: 1", out)
        self.assertTrue((self.desktop / "Games" / "Pokemon ROMs (1)" / "rom.bin").exists())
        self.assertTrue((self.desktop / "Games" / "Pokemon ROMs" / "old.txt").exists())
        self.assertTrue((self.desktop / "Notes.txt").exists())
        self.assertTrue((self.desktop / "Games" / "clean_name (1).txt").exists())
        self.assertEqual((self.desktop / "Games" / "clean_name.txt").read_bytes(), b"old-dup")
        self.assertFalse((self.desktop / "New folder (5)").exists())
        self.assertFalse((self.desktop / "cryptic_123.txt").exists())
        self.assertFalse((self.desktop / "dup_name.txt").exists())

        undone = _call_tool(self.server, "undo_last_organize")
        self.assertIn("Restored: 3", undone)
        self.assertTrue((self.desktop / "New folder (5)" / "rom.bin").exists())
        self.assertTrue((self.desktop / "cryptic_123.txt").exists())
        self.assertTrue((self.desktop / "dup_name.txt").exists())
        self.assertFalse((self.desktop / "Notes.txt").exists())
        self.assertFalse((self.desktop / "Games" / "Pokemon ROMs (1)").exists())
        self.assertFalse((self.desktop / "Games" / "clean_name (1).txt").exists())

    def test_case_only_rename_file_and_folder_and_full_undo(self):
        self._write(self.desktop / "readme.txt", b"case-file")
        self._write(self.desktop / "myfolder" / "inside.txt", b"case-dir")

        out = _call_tool(
            self.server,
            "move_items",
            folder="Desktop",
            moves=[
                {"item": "readme.txt", "dest_folder": ".", "new_name": "ReadMe.txt"},
                {"item": "myfolder", "dest_folder": ".", "new_name": "MyFolder"},
            ],
        )
        self.assertIn("Moved: 2", out)
        top_names = {p.name for p in self.desktop.iterdir()}
        self.assertIn("ReadMe.txt", top_names)
        self.assertIn("MyFolder", top_names)
        self.assertNotIn("readme.txt", top_names)
        self.assertNotIn("myfolder", top_names)
        self.assertEqual((self.desktop / "MyFolder" / "inside.txt").read_bytes(), b"case-dir")

        undone = _call_tool(self.server, "undo_last_organize")
        self.assertIn("Restored: 2", undone)
        restored_names = {p.name for p in self.desktop.iterdir()}
        self.assertIn("readme.txt", restored_names)
        self.assertIn("myfolder", restored_names)
        self.assertNotIn("ReadMe.txt", restored_names)
        self.assertNotIn("MyFolder", restored_names)
        self.assertEqual((self.desktop / "myfolder" / "inside.txt").read_bytes(), b"case-dir")

    def test_new_name_validation_rejects_invalid_and_reserved_names(self):
        self._write(self.desktop / "good.txt", b"good")
        bad_names = [
            "a/b.txt",
            "a\\b.txt",
            "a:b.txt",
            "a*b.txt",
            "a?b.txt",
            'a"b.txt',
            "a<b.txt",
            "a>b.txt",
            "a|b.txt",
            "bad\x00name.txt",
            "bad\x07name.txt",
            "bad\nname.txt",
            ".",
            "..",
            ".hidden",
            "trailing ",
            "trailing.",
            "   ",
            "desktop.ini",
            "DESKTOP.INI",
            "CON",
            "con.txt",
            "PRN",
            "AUX",
            "NUL",
            "nul.txt",
            "COM1",
            "LPT9.log",
        ]
        moves = [{"item": "good.txt", "dest_folder": ".", "new_name": bad} for bad in bad_names]
        # Append one valid entry at the end to verify batch continues after rejections
        self._write(self.desktop / "ok_item.txt", b"ok")
        moves.append({"item": "ok_item.txt", "dest_folder": "Work", "new_name": "CleanItem.txt"})

        out = _call_tool(self.server, "move_items", folder="Desktop", moves=moves)
        self.assertIn("Moved: 1", out)
        self.assertIn(f"Skipped/Errors: {len(bad_names)}", out)
        self.assertTrue((self.desktop / "good.txt").exists())
        self.assertTrue((self.desktop / "Work" / "CleanItem.txt").exists())

    def test_mcp_servers_json_smart_organize_v2_routing_copy(self):
        config = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))
        group_desc = config["tool_groups"]["files"]["description"]
        tools = config["servers"]["files"]["tools"]
        scan_desc = tools["scan_folder"]["description"]
        move_desc = tools["move_items"]["description"]
        moves_arg = tools["move_items"]["arg_descriptions"]["moves"]
        preview_desc = tools["preview_move_items"]["description"]

        for expected in ("Games", "Apps", "[BROKEN]", "new_name", "<= 10", "remember"):
            self.assertIn(expected, group_desc, f"Missing {expected!r} in tool_groups.files.description")

        self.assertIn("[BROKEN]", scan_desc)
        self.assertIn("shortcut", scan_desc.lower())

        for expected in ("Games", "Apps", "[BROKEN]", "new_name", "remember"):
            self.assertIn(expected, move_desc, f"Missing {expected!r} in move_items.description")
        self.assertIn("AT MOST 10", move_desc)
        self.assertIn("new_name", moves_arg)
        self.assertIn("<= 10", moves_arg)
        self.assertIn("new_name", preview_desc)


if __name__ == "__main__":
    unittest.main()
