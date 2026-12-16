"""Guards for picker manifest parsing and slot identity."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "grilltrack" / "scripts" / "validate_picker.py"
FIXTURE = ROOT / "fixtures" / "frontend-picker" / "manifest.json"

SPEC = importlib.util.spec_from_file_location("validate_picker_guards", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _write_manifest(text: str) -> Path:
    directory = Path(tempfile.mkdtemp())
    path = directory / "manifest.json"
    path.write_text(text, encoding="utf-8")
    return path


class PickerManifestGuardTests(unittest.TestCase):
    def test_duplicate_production_key_does_not_validate(self) -> None:
        text = FIXTURE.read_text(encoding="utf-8").replace(
            '"production": false',
            '"production": true, "production": false',
            1,
        )
        path = _write_manifest(text)
        self.assertEqual(MODULE.main([str(path)]), 2)

    def test_duplicate_nested_recommended_key_does_not_validate(self) -> None:
        text = FIXTURE.read_text(encoding="utf-8").replace(
            '"id": "a"',
            '"id": "a", "recommended": true, "recommended": false',
            1,
        )
        path = _write_manifest(text)
        self.assertEqual(MODULE.main([str(path)]), 2)

    def test_padded_active_slot_is_not_the_same_slot(self) -> None:
        manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
        manifest["active_slot"] = " hero-layout"
        with self.assertRaises(MODULE.PickerError):
            MODULE.validate(manifest)

    def test_exact_active_slot_still_validates(self) -> None:
        manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
        MODULE.validate(manifest)


if __name__ == "__main__":
    unittest.main()
