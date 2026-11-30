"""Parser, validation, and snapshot tests for verify_github_assets.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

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
            original = Path.read_text

            def read_text(self, *args, **kwargs):
                if Path(self).resolve() == readme.resolve():
                    raise FileNotFoundError(2, "No such file or directory", str(self))
                return original(self, *args, **kwargs)

            Path.read_text = read_text
            try:
                code, payload = _run(["--readme", str(readme)])
            finally:
                Path.read_text = original
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertTrue(any("Missing README file" in item for item in payload["errors"]))
        self.assertIsNone(payload["readme"])

    def test_readme_oserror_returns_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text("![icon](docs/icon.png)\n", encoding="utf-8")
            original = Path.read_text

            def read_text(self, *args, **kwargs):
                if Path(self).resolve() == readme.resolve():
                    raise OSError("readme read failed")
                return original(self, *args, **kwargs)

            Path.read_text = read_text
            try:
                code, payload = _run(["--readme", str(readme)])
            finally:
                Path.read_text = original
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertTrue(any("readme read failed" in item for item in payload["errors"]))
        self.assertIsNone(payload["readme"])

    def test_repeated_paths_share_one_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "banner.png"
            raw.write_bytes(_png(1600, 900))
            alias = raw.parent / "." / raw.name
            calls = {"n": 0}
            original = Path.read_bytes

            def read_bytes(self):
                if Path(self).resolve() == raw.resolve():
                    calls["n"] += 1
                    return _png(1600, 900) if calls["n"] == 1 else _png(800, 400)
                return original(self)

            Path.read_bytes = read_bytes
            try:
                code, payload = _run(["--banner", str(raw), "--banner", str(alias)])
            finally:
                Path.read_bytes = original
        self.assertEqual(calls["n"], 1)
        self.assertEqual(code, 0, payload)
        self.assertEqual([item["width"] for item in payload["assets"]], [1600, 1600])
        self.assertEqual([item["bytes"] for item in payload["assets"]], [len(_png(1600, 900))] * 2)

    def test_repeated_path_keeps_snapshot_if_file_disappears(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "avatar.png"
            target.write_bytes(_png(256, 256))
            calls = {"n": 0}
            original = Path.read_bytes

            def read_bytes(self):
                if Path(self).resolve() == target.resolve():
                    calls["n"] += 1
                    if calls["n"] == 1:
                        target.unlink()
                        return _png(256, 256)
                    raise FileNotFoundError(target)
                return original(self)

            Path.read_bytes = read_bytes
            try:
                code, payload = _run(
                    ["--avatar", str(target), "--avatar", str(target)]
                )
            finally:
                Path.read_bytes = original
        self.assertEqual(calls["n"], 1)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["errors"], [])
        self.assertEqual([item["width"] for item in payload["assets"]], [256, 256])


if __name__ == "__main__":
    unittest.main()
