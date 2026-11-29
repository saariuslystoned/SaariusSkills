"""Offline brand-asset verification for the emdash-stitch-design skill."""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "emdash-stitch-design" / "scripts" / "verify_brand_assets.py"

LOGO_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4" fill="#123456"/></svg>'
LOGO_URI = "data:image/svg+xml;base64," + base64.b64encode(LOGO_SVG.encode()).decode()
HERO_URI = "data:image/png;base64," + base64.b64encode(b"\x89PNG-owner-hero").decode()
SWAPPED_URI = "data:image/png;base64," + base64.b64encode(b"\x89PNG-generated").decode()


def manifest() -> dict:
    return {
        "schema_version": "emdash-stitch-brand-assets/v1",
        "assets": [
            {"id": "site-logo", "role": "plugin_logo", "slot": "site-logo", "data_uri": LOGO_URI},
            {"id": "hero", "role": "hero", "slot": "hero", "data_uri": HERO_URI},
        ],
    }


def variant(logo: str, hero: str) -> str:
    return (
        "<!doctype html><html><body>"
        f'<header>{logo}</header>'
        f'<main><img data-brand-slot="hero" src="{hero}" alt=""></main>'
        "</body></html>"
    )


GOOD_LOGO_IMG = f'<img data-brand-slot="site-logo" src="{LOGO_URI}" alt="Logo">'
GOOD_LOGO_SVG = LOGO_SVG.replace("<svg ", '<svg data-brand-slot="site-logo" ', 1)


class BrandAssetTests(unittest.TestCase):
    def run_checker(self, files: dict[str, str]) -> subprocess.CompletedProcess[str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "assets.json").write_text(json.dumps(manifest()), encoding="utf-8")
        paths = []
        for name, body in files.items():
            path = root / name
            path.write_text(body, encoding="utf-8")
            paths.append(str(path))
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--manifest", str(root / "assets.json"), "--json", *paths],
            capture_output=True, text=True,
        )

    def test_multi_variant_round_preserving_supplied_assets_passes(self) -> None:
        result = self.run_checker({
            "variant-a.html": variant(GOOD_LOGO_IMG, HERO_URI),
            "variant-b.html": variant(GOOD_LOGO_SVG, HERO_URI),
            "variant-c.html": variant(f'<a data-brand-slot="site-logo"><img src="{LOGO_URI}" alt=""></a>', HERO_URI),
        })
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["files"]), 3)

    def test_swapped_image_fails_closed_with_exact_slot(self) -> None:
        result = self.run_checker({"variant.html": variant(GOOD_LOGO_IMG, SWAPPED_URI)})
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertFalse(report["ok"])
        failures = [f for f in report["failures"] if f["reason"] == "swapped-asset"]
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["slot"], "hero")
        self.assertIn("hero", failures[0]["detail"])

    def test_private_repo_url_fails_closed(self) -> None:
        private = "https://raw.githubusercontent.com/example-owner/example-repo/main/logo.png"
        body = variant(f'<img data-brand-slot="site-logo" src="{private}" alt="">', HERO_URI)
        result = self.run_checker({"variant.html": body})
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        reasons = {f["reason"] for f in report["failures"]}
        self.assertIn("forbidden-private-url", reasons)

    def test_missing_required_slot_fails_closed(self) -> None:
        body = f"<!doctype html><html><body>{GOOD_LOGO_IMG}</body></html>"
        result = self.run_checker({"variant.html": body})
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        failures = [f for f in report["failures"] if f["reason"] == "missing-slot"]
        self.assertEqual([f["slot"] for f in failures], ["hero"])


if __name__ == "__main__":
    unittest.main()
