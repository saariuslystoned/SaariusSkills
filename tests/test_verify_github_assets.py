"""Parser, validation, and snapshot tests for verify_github_assets.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "skills" / "smoky-github-design" / "scripts" / "verify_github_assets.py"

SPEC = importlib.util.spec_from_file_location("verify_github_assets", HELPER)
assert SPEC is not None and SPEC.loader is not None
vga = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(vga)

HIDDEN = "https://github.com/example/private-shelf/releases/download/v1/secret.png"
REAL = "https://github.com/example/private-shelf/releases/download/v1/badge.png"
ONE_MIB = 1_048_576


def _md(*lines: str) -> str:
    return "\n".join(lines) + "\n"


def _urls(text: str) -> list[str]:
    return vga.extract_readme_image_urls(vga._strip_code_and_comments(text))


def _png(width: int, height: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


def _run(argv: list[str]) -> tuple[int, dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = vga.main(argv)
    return code, json.loads(buf.getvalue())


def _info(role: str, size: int) -> dict:
    if role == "social":
        width, height, fmt = 1280, 640, "png"
    elif role == "avatar":
        width, height, fmt = 512, 512, "png"
    elif role == "gif":
        width, height, fmt = 256, 256, "gif"
    elif role == "banner":
        width, height, fmt = 1600, 900, "png"
    else:
        raise AssertionError(role)
    return {
        "path": f"{role}.bin",
        "bytes": size,
        "width": width,
        "height": height,
        "format": fmt,
    }


class VerifyGithubAssetsTests(unittest.TestCase):
    def test_bare_list_markers_do_not_abort_the_report(self) -> None:
        for marker in ("-", "*", "1.", "+", "1)"):
            with self.subTest(marker=marker):
                text = _md(marker, "![icon](docs/icon.png)")
                self.assertEqual(_urls(text), ["docs/icon.png"])
                with tempfile.TemporaryDirectory() as tmp:
                    readme = Path(tmp) / "README.md"
                    readme.write_text(text, encoding="utf-8")
                    code, payload = _run(["--readme", str(readme)])
                self.assertEqual(code, 0)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["errors"], [])
                self.assertEqual(payload["readme"]["image_ref_count"], 1)

    def test_nested_blockquote_keeps_enclosing_list_images(self) -> None:
        cases = {
            "indented continuation": _md(
                "- item",
                "",
                "  > quote",
                "",
                f"    ![real]({REAL})",
            ),
            "empty quote": _md(
                "- item",
                "  >",
                f"    ![real]({REAL})",
            ),
            "fence after quote": _md(
                "- item",
                "",
                "  > quote",
                "",
                "    ```",
                f"    ![hidden]({HIDDEN})",
                "    ```",
                f"    ![real]({REAL})",
            ),
            "indented code stays hidden": _md(
                "- item",
                "",
                "  > quote",
                "",
                f"      ![hidden]({HIDDEN})",
                f"    ![real]({REAL})",
            ),
            "list inside quote": _md(
                "- outer",
                "",
                "  > - inner",
                "  >",
                "  >   ~~~",
                f"  >   ![hidden]({HIDDEN})",
                "  >   ~~~",
                "",
                f"    ![real]({REAL})",
            ),
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.assertEqual(_urls(text), [REAL])

    def test_top_level_blockquote_ends_preceding_list(self) -> None:
        cases = {
            "top-level quote before four-space tilde": _md(
                "- item",
                "",
                "> quote",
                "",
                "    ~~~",
                f"  ![real]({REAL})",
            ),
            "top-level quote after nested quote": _md(
                "- outer",
                "  > - inner",
                "  >",
                "> sibling",
                ">",
                ">     ~~~",
                f">   ![real]({REAL})",
            ),
            "fence ended by sibling quote": _md(
                "- item",
                "  ```",
                "  in item fence",
                "> ```",
                f"> ![hidden]({HIDDEN})",
                "> ```",
                f"> ![real]({REAL})",
            ),
            "quote indented relative to list item": _md(
                "- item",
                "",
                "    > ```",
                f"    > ![hidden]({HIDDEN})",
                "    > ```",
                "    >",
                f"    > ![real]({REAL})",
            ),
            "lazy paragraph continuation preserves enclosing list": _md(
                "- item",
                "  > note",
                "continued",
                "",
                f"    ![real]({REAL})",
            ),
            "lazy continuation preserves list inside quote": _md(
                "> - note",
                "continued",
                ">",
                f">     ![real]({REAL})",
            ),
            "quote on list-marker line parses fence": _md(
                "- > ~~~",
                "    > ~~~",
                f"  > ![real]({REAL})",
            ),
            "ordered sibling list resets content indent": _md(
                "- a",
                "2.  b",
                "    ~~~",
                f"  ![real]({REAL})",
            ),
            "indented hash stays lazy continuation": _md(
                "-    item",
                "    # heading",
                "",
                f"       ![real]({REAL})",
            ),
            "setext heading ends paragraph before lazy line": _md(
                "- a",
                "  ===",
                "lazy",
                "",
                "    ~~~",
                f"  ![real]({REAL})",
            ),
            "bare list marker closes on blank line": _md(
                "-",
                "",
                "    ~~~",
                f"  ![real]({REAL})",
            ),
            "literal gt inside html block stays html": _md(
                "- <div>",
                "    > ~~~",
                f'    > <img src="{REAL}" alt="badge">',
            ),
            "empty sibling list item ends populated item": _md(
                "- a",
                "-",
                "",
                "    ~~~",
                f"  ![real]({REAL})",
            ),
            "source tag interrupts paragraph": _md(
                "intro",
                '<source srcset="docs/icon.png">',
                "~~~",
                f'<img src="{REAL}" alt="x">',
            ),
            "inline code does not cross list items": _md(
                "- `example",
                f"- ![x]({REAL}) `",
            ),
            "zero-padded ordered list item": _md(
                "text",
                "01. item",
                "",
                f"    ![x]({REAL})",
            ),
            "ordered list after quote": _md(
                "> a",
                "2. b",
                "",
                f"    ![x]({REAL})",
            ),
            "inline pre tag preserves trailing img": _md(
                f'<pre>sample</pre><img src="{REAL}" alt="x">',
            ),
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                if name == "source tag interrupts paragraph":
                    self.assertEqual(_urls(text), ["docs/icon.png", REAL])
                else:
                    self.assertEqual(_urls(text), [REAL])

    def test_paragraph_ref_text_does_not_override_later_definition(self) -> None:
        text = _md(
            "1.   Intro",
            "     [badge]: docs/local.png",
            "",
            f"[badge]: {REAL}",
            "",
            "![x][badge]",
        )
        self.assertEqual(_urls(text), [REAL])

    def test_multiline_ref_def_does_not_hide_following_definition(self) -> None:
        with_title = _md(
            "[other]: docs/other.png",
            '  "Other title"',
            f"[badge]: {REAL}",
            "",
            "![x][badge]",
        )
        with_next_line_dest = _md(
            "[other]:",
            "  docs/other.png",
            f"[badge]: {REAL}",
            "",
            "![x][badge]",
        )
        for name, text in (("title", with_title), ("next-line dest", with_next_line_dest)):
            with self.subTest(name=name):
                self.assertEqual(_urls(text), [REAL])

    def test_list_html_block_text_does_not_override_later_ref_definition(self) -> None:
        text = _md(
            "1.   <div>",
            "     [badge]: docs/local.png",
            "     </div>",
            "",
            f"[badge]: {REAL}",
            "",
            "![x][badge]",
        )
        self.assertEqual(_urls(text), [REAL])

    def test_pre_closing_line_ignores_trailing_markdown_and_unicode_digits(self) -> None:
        self.assertEqual(_urls(_md(f"<pre>sample</pre>![hidden]({HIDDEN})")), [])
        self.assertEqual(
            _urls(_md("Text", "\u0661. item", "", f"    ![hidden]({HIDDEN})")),
            [],
        )

    def test_sibling_quote_does_not_inherit_closed_inner_list_indent(self) -> None:
        text = _md(
            "- a",
            "  > - b",
            f">     > ![hidden]({HIDDEN})",
        )
        self.assertEqual(_urls(text), [])

    def test_html_block_ends_when_its_list_item_ends(self) -> None:
        text = _md(
            "- <div>",
            "  still html",
            "- ~~~",
            f"  ![hidden]({HIDDEN})",
            "  ~~~",
            f"![real]({REAL})",
        )
        self.assertEqual(_urls(text), [REAL])

        nested = _md(
            "- outer",
            "  - <div>",
            "    inside",
            "  - ~~~",
            f"    ![hidden]({HIDDEN})",
            "    ~~~",
            f"![real]({REAL})",
        )
        self.assertEqual(_urls(nested), [REAL])

    def test_top_level_html_block_still_runs_until_a_blank_line(self) -> None:
        self.assertEqual(
            _urls(
                _md(
                    "<div>",
                    "~~~",
                    f"![hidden]({HIDDEN})",
                    "~~~",
                    "",
                    f"![real]({REAL})",
                )
            ),
            [HIDDEN, REAL],
        )

    def test_list_fence_with_blockquote_marker_stays_hidden(self) -> None:
        text = _md(
            "- ~~~sh",
            "  > /tmp/out",
            f'  <img alt="fence" src="{HIDDEN}">',
            "  ~~~",
            "",
            f"![after]({REAL})",
        )
        self.assertEqual(_urls(text), [REAL])

    def test_settings_upload_cap_rejects_exact_mebibyte(self) -> None:
        for role in ("social", "avatar", "gif", "banner"):
            with self.subTest(role=role):
                under = vga.check_role(_info(role, ONE_MIB - 1), role)
                exact = vga.check_role(_info(role, ONE_MIB), role)
                over = vga.check_role(_info(role, ONE_MIB + 1), role)
                self.assertFalse(any("byte cap" in item for item in under), under)
                self.assertTrue(any(f"{ONE_MIB} >= {ONE_MIB}" in item for item in exact), exact)
                self.assertTrue(any("byte cap" in item for item in over), over)

    def test_malformed_url_records_a_finding_and_keeps_other_verdicts(self) -> None:
        text = _md(
            "![bad](http://[)",
            "![local](file:///tmp/icon.png)",
            f"![shelf]({REAL})",
        )
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text(text, encoding="utf-8")
            code, payload = _run(
                ["--readme", str(readme), "--repo-visibility", "PUBLIC"]
            )
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        blob = "\n".join(payload["errors"])
        self.assertIn("http://[", blob)
        self.assertIn("not parseable", blob)
        self.assertIn("file:///tmp/icon.png", blob)
        self.assertIn("example/private-shelf", blob)
        self.assertIn(REAL, blob)

    def test_readme_disappearing_after_stat_returns_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text("![icon](docs/icon.png)\n", encoding="utf-8")
            original = vga._read_regular_file_bytes

            def read_file(path, *, resolved=None, expected_stat=None):
                if Path(path).resolve(strict=False) == readme.resolve():
                    raise FileNotFoundError(2, "No such file or directory", str(path))
                return original(path, resolved=resolved, expected_stat=expected_stat)

            with mock.patch.object(vga, "_read_regular_file_bytes", side_effect=read_file):
                code, payload = _run(["--readme", str(readme)])
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertTrue(any("Missing README file" in item for item in payload["errors"]))
        self.assertIsNone(payload["readme"])

    def test_readme_oserror_returns_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text("![icon](docs/icon.png)\n", encoding="utf-8")
            original = vga._read_regular_file_bytes

            def read_file(path, *, resolved=None, expected_stat=None):
                if Path(path).resolve(strict=False) == readme.resolve():
                    raise OSError("readme read failed")
                return original(path, resolved=resolved, expected_stat=expected_stat)

            with mock.patch.object(vga, "_read_regular_file_bytes", side_effect=read_file):
                code, payload = _run(["--readme", str(readme)])
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertTrue(any("readme read failed" in item for item in payload["errors"]))
        self.assertIsNone(payload["readme"])

    def test_repeated_paths_share_one_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "banner.png"
            raw.write_bytes(_png(1600, 900))
            alias_str = os.path.join(str(raw.parent), ".", raw.name)
            calls = {"n": 0}
            original = vga._read_regular_file_bytes

            def read_file(path, *, resolved=None, expected_stat=None):
                target = resolved if resolved is not None else Path(path).resolve(strict=False)
                if target == raw.resolve():
                    calls["n"] += 1
                    data = original(path, resolved=resolved, expected_stat=expected_stat)
                    raw.write_bytes(_png(800, 400))
                    return data
                return original(path, resolved=resolved, expected_stat=expected_stat)

            with mock.patch.object(vga, "_read_regular_file_bytes", side_effect=read_file):
                code, payload = _run(["--banner", str(raw), "--banner", alias_str])
        self.assertEqual(calls["n"], 1)
        self.assertEqual(code, 0, payload)
        self.assertEqual([item["width"] for item in payload["assets"]], [1600, 1600])
        self.assertEqual([item["bytes"] for item in payload["assets"]], [len(_png(1600, 900))] * 2)

    def test_repeated_path_keeps_snapshot_if_file_disappears(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "avatar.png"
            target.write_bytes(_png(256, 256))
            calls = {"n": 0}
            original = vga._read_regular_file_bytes

            def read_file(path, *, resolved=None, expected_stat=None):
                res = resolved if resolved is not None else Path(path).resolve(strict=False)
                if res == target.resolve():
                    calls["n"] += 1
                    data = original(path, resolved=resolved, expected_stat=expected_stat)
                    target.unlink()
                    return data
                return original(path, resolved=resolved, expected_stat=expected_stat)

            with mock.patch.object(vga, "_read_regular_file_bytes", side_effect=read_file):
                code, payload = _run(
                    ["--avatar", str(target), "--avatar", str(target)]
                )
        self.assertEqual(calls["n"], 1)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["errors"], [])
        self.assertEqual([item["width"] for item in payload["assets"]], [256, 256])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX mkfifo required")
    def test_fifo_asset_and_readme_fail_promptly_without_hanging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "pipe.png"
            os.mkfifo(fifo)
            fifo_link = Path(tmp) / "pipe_link.png"
            fifo_link.symlink_to(fifo)

            for flag, target in (
                ("--banner", fifo),
                ("--readme", fifo),
                ("--banner", fifo_link),
            ):
                with self.subTest(flag=flag, target=target.name):
                    proc = subprocess.run(
                        [sys.executable, str(HELPER), flag, str(target)],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 1, proc.stderr)
                    payload = json.loads(proc.stdout)
                    self.assertFalse(payload["ok"])
                    self.assertTrue(
                        any("Not a regular file" in item for item in payload["errors"]),
                        payload["errors"],
                    )
                    if flag == "--readme":
                        self.assertIsNone(payload["readme"])

    def test_directory_input_reports_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            subdir = Path(tmp) / "subdir"
            subdir.mkdir()

            code, payload = _run(["--banner", str(subdir)])
            self.assertEqual(code, 1)
            self.assertFalse(payload["ok"])
            self.assertTrue(
                any("Missing banner file" in item for item in payload["errors"]),
                payload["errors"],
            )

            code, readme_payload = _run(["--readme", str(subdir)])
            self.assertEqual(code, 1)
            self.assertFalse(readme_payload["ok"])
            self.assertIsNone(readme_payload["readme"])
            self.assertTrue(
                any("Missing README file" in item for item in readme_payload["errors"]),
                readme_payload["errors"],
            )

    def test_symlink_to_valid_png_passes_and_caches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "real.png"
            target.write_bytes(_png(1600, 900))
            link = Path(tmp) / "link.png"
            link.symlink_to(target)
            calls = {"n": 0}
            original = vga._read_regular_file_bytes

            def read_file(path, *, resolved=None, expected_stat=None):
                calls["n"] += 1
                data = original(path, resolved=resolved, expected_stat=expected_stat)
                target.write_bytes(_png(800, 400))
                return data

            with mock.patch.object(vga, "_read_regular_file_bytes", side_effect=read_file):
                code, payload = _run(["--banner", str(link), "--banner", str(target)])
        self.assertEqual(calls["n"], 1)
        self.assertEqual(code, 0, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["errors"], [])
        self.assertEqual([item["width"] for item in payload["assets"]], [1600, 1600])
        self.assertEqual([item["path"] for item in payload["assets"]], [str(link), str(target)])

    def test_dangling_symlink_reports_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dangling = Path(tmp) / "dangling.png"
            dangling.symlink_to(Path(tmp) / "does-not-exist.png")

            code, payload = _run(["--banner", str(dangling)])
            self.assertEqual(code, 1)
            self.assertFalse(payload["ok"])
            self.assertTrue(
                any("Missing banner file" in item for item in payload["errors"]),
                payload["errors"],
            )

            code, readme_payload = _run(["--readme", str(dangling)])
            self.assertEqual(code, 1)
            self.assertFalse(readme_payload["ok"])
            self.assertIsNone(readme_payload["readme"])
            self.assertTrue(
                any("Missing README file" in item for item in readme_payload["errors"]),
                readme_payload["errors"],
            )

    def test_symlink_loop_returns_json_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "a.png"
            b = Path(tmp) / "b.png"
            a.symlink_to(b)
            b.symlink_to(a)

            code, payload = _run(["--banner", str(a)])
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertEqual(len(payload["errors"]), 1)

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "POSIX O_NOFOLLOW required")
    def test_symlink_swap_after_resolve_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.png"
            other = Path(tmp) / "other.png"
            real.write_bytes(_png(1600, 900))
            other.write_bytes(_png(800, 400))
            link = Path(tmp) / "alias.png"
            link.symlink_to(real)
            resolved_real = real.resolve()

            def swap_during_resolve(path: Path, *, strict: bool = False) -> Path:
                if real.exists() and not real.is_symlink():
                    real.unlink()
                    real.symlink_to(other)
                return resolved_real

            with mock.patch.object(vga, "_resolve_regular_target", side_effect=swap_during_resolve):
                code, payload = _run(["--banner", str(link)])
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["assets"], [])
        self.assertEqual(len(payload["errors"]), 1)

    def test_readme_normalizes_lf_crlf_cr_line_endings(self) -> None:
        lines = ["![badge][ref]", "", f"[ref]: {REAL}"]
        for name, sep in (("lf", "\n"), ("crlf", "\r\n"), ("cr", "\r")):
            with self.subTest(line_ending=name), tempfile.TemporaryDirectory() as tmp:
                readme = Path(tmp) / "README.md"
                readme.write_bytes((sep.join(lines) + sep).encode("utf-8"))
                code, payload = _run(["--readme", str(readme), "--repo-visibility", "PUBLIC"])
                self.assertEqual(code, 1, payload)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["readme"]["image_ref_count"], 1)

    def test_nonexistent_parent_traversal_fails_without_poisoning_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real.png"
            real.write_bytes(_png(1600, 900))
            readme = root / "README.md"
            readme.write_text("![icon](docs/icon.png)\n", encoding="utf-8")

            bad_readme = root / "missing-dir" / ".." / "README.md"
            code, payload = _run(["--readme", str(bad_readme)])
            self.assertEqual(code, 1)
            self.assertFalse(payload["ok"])
            self.assertIsNone(payload["readme"])
            self.assertTrue(
                any("Missing README file" in item for item in payload["errors"]),
                payload["errors"],
            )

            bad_banner = root / "missing-dir" / ".." / "real.png"
            code, asset_payload = _run(["--banner", str(bad_banner), "--banner", str(real)])
            self.assertEqual(code, 1)
            self.assertFalse(asset_payload["ok"])
            self.assertTrue(
                any("Missing banner file" in item for item in asset_payload["errors"]),
                asset_payload["errors"],
            )
            self.assertEqual(len(asset_payload["assets"]), 1)
            self.assertEqual(asset_payload["assets"][0]["width"], 1600)

            code, reverse_payload = _run(["--banner", str(real), "--banner", str(bad_banner)])
            self.assertEqual(code, 1)
            self.assertFalse(reverse_payload["ok"])
            self.assertTrue(
                any("Missing banner file" in item for item in reverse_payload["errors"]),
                reverse_payload["errors"],
            )
            self.assertEqual(len(reverse_payload["assets"]), 1)
            self.assertEqual(reverse_payload["assets"][0]["width"], 1600)

            non_dir_banner = root / "real.png" / ".." / "real.png"
            code, non_dir_payload = _run(["--banner", str(non_dir_banner)])
            self.assertEqual(code, 1)
            self.assertFalse(non_dir_payload["ok"])
            self.assertEqual(non_dir_payload["assets"], [])

    def test_retargeted_symlink_spelling_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "first.png"
            second = root / "second.png"
            first.write_bytes(_png(1600, 900))
            second.write_bytes(_png(800, 400))
            alias = root / "alias.png"
            alias.symlink_to(first)

            calls = {"n": 0}
            original = vga._read_regular_file_bytes

            def retarget_after_first_read(path, *, resolved=None, expected_stat=None):
                calls["n"] += 1
                data = original(path, resolved=resolved, expected_stat=expected_stat)
                if calls["n"] == 1:
                    alias.unlink()
                    alias.symlink_to(second)
                return data

            with mock.patch.object(
                vga, "_read_regular_file_bytes", side_effect=retarget_after_first_read
            ):
                code, payload = _run(["--banner", str(alias), "--banner", str(alias)])
        self.assertEqual(calls["n"], 1)
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertEqual(len(payload["assets"]), 1)
        self.assertEqual(len(payload["errors"]), 1)

    def test_ancestor_directory_swap_is_rejected_by_inode_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first_dir = root / "d1"
            second_dir = root / "d2"
            first_dir.mkdir()
            second_dir.mkdir()
            f1 = first_dir / "banner.png"
            f2 = second_dir / "banner.png"
            f1.write_bytes(_png(1600, 900))
            f2.write_bytes(_png(800, 400))
            stat1 = os.stat(f1)
            with self.assertRaises(OSError):
                vga._read_regular_file_bytes(f1, resolved=f2.resolve(), expected_stat=stat1)

    def test_new_spelling_on_cache_hit_validates_stat_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = root / "sub"
            sub.mkdir()
            first = root / "banner.png"
            other = root / "other.png"
            first.write_bytes(_png(1600, 900))
            other.write_bytes(_png(800, 400))
            alias = sub / ".." / "banner.png"
            other_stat = os.stat(other)
            real_stat = os.stat
            resolved_first = first.resolve()

            def fake_stat(p, *args, **kwargs):
                if os.fspath(p) == os.fspath(alias):
                    return other_stat
                return real_stat(p, *args, **kwargs)

            with (
                mock.patch.object(vga.os, "stat", side_effect=fake_stat),
                mock.patch.object(
                    vga, "_resolve_regular_target", return_value=resolved_first
                ),
            ):
                code, payload = _run(["--banner", str(first), "--banner", str(alias)])
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertEqual(len(payload["assets"]), 1)
        self.assertEqual(len(payload["errors"]), 1)


if __name__ == "__main__":
    unittest.main()
