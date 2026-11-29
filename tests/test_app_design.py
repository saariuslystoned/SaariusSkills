"""Unit tests for skills/smoky-app-design/scripts/verify_app_design.py."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "skills" / "smoky-app-design" / "scripts" / "verify_app_design.py"


def _load_verifier():
    spec = importlib.util.spec_from_file_location("verify_app_design", HELPER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CLEAN_DESIGN_MD = """# App Design System

## 1. Borderless Tonal Surface Architecture

Cards (`24.dp`) and chips (`8.dp`) use `Edge.NONE` with tonal elevation.

## 2. Color Palette & Contrast

| Token | Obsidian Stone (Dark) | Warm Alabaster (Light) |
| --- | --- | --- |
| `background` | `#0E0F12` | `#F7F7F5` |
| `surfaceContainerLow` | `#14161A` | `#F1F1EE` |
| `surfaceContainer` | `#1B1E24` | `#EAEAE6` |
| `surfaceContainerHigh` | `#23272F` | `#E0E0DA` |
| `inkPrimary` | `#F2F3F5` | `#14161A` |
| `inkSecondary` | `#9BA1AE` | `#5A606D` |

## 3. Mineral Optical Accents & CIELCh Harmonisation

- Primary Focus Slate-Cobalt: `#7B9ED9` dark / `#335C99` light
- Optical Ready Sage Emerald: `#5BB98C` dark / `#228B5B` light
- Hardware Thermal Warm Quartz: `#D99B52` dark / `#B46924` light
- Signal Error Muted Coral: `#E06C75` dark / `#C93B47` light

## 4. Dual-Register Typography

Native system sans-serif prose (`1.45x` line height) + sentence-case `FontFamily.Monospace` (`0.sp`, `tnum`).

## 5. Adaptive Foldable Layout & Two-Tier HUD

`600.dp` breakpoint transitions from `ModalBottomSheet` to a 65/35 dual-pane split rail.

## 6. Anti-Slop Guardrails

Reject muddy navy-slate dashboards (`#0B1220`, `#0F172A`) and neon cyan outlines (`#00FFFF`, `#22D3EE`).
"""

CLEAN_COMPOSE_KT = """package com.example.app.ui

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

// Comment mentioning #00FFFF or Color.Cyan must be ignored by the linter.
/* Block comment mentioning Color(0xFF22D3EE) and BorderStroke(4.dp, Color.Cyan) */
private val ObsidianBackground = Color(0xFF0E0F12)
private val SlateCobalt = Color(0xFF7B9ED9)

@Composable
fun SpecRow(label: String, value: String) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            modifier = Modifier.weight(1f),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Text(
            text = value,
            fontFamily = FontFamily.Monospace,
            letterSpacing = 0.sp,
            softWrap = false,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
fun TonalMetricCard(title: String, metric: String) {
    Card(
        colors = CardDefaults.cardColors(containerColor = Color(0xFF1B1E24)),
        border = null,
    ) {
        SpecRow(label = title, value = metric)
    }
}
"""


class VerifyAppDesignTests(unittest.TestCase):
    def test_wcag_contrast_math_matches_known_values(self) -> None:
        mod = _load_verifier()
        self.assertAlmostEqual(mod.contrast_ratio("#FFFFFF", "#000000"), 21.0, places=2)
        self.assertGreater(mod.contrast_ratio("#0E0F12", "#F2F3F5"), 17.0)
        self.assertGreater(mod.contrast_ratio("#23272F", "#9BA1AE"), 5.5)
        self.assertGreater(mod.contrast_ratio("#F7F7F5", "#14161A"), 16.5)
        self.assertGreater(mod.contrast_ratio("#E0E0DA", "#5A606D"), 4.7)
        self.assertTrue(mod.is_banned_slop_hex("#00ffff"))
        self.assertTrue(mod.is_banned_slop_hex("0xFF22D3EE"))
        self.assertFalse(mod.is_banned_slop_hex("#7B9ED9"))

    def test_clean_design_and_compose_pass_strict_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            design = root / "DESIGN.md"
            design.write_text(CLEAN_DESIGN_MD, encoding="utf-8")
            ui_dir = root / "ui"
            ui_dir.mkdir()
            (ui_dir / "SpecRow.kt").write_text(CLEAN_COMPOSE_KT, encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(HELPER),
                    "--design",
                    str(design),
                    "--compose-dir",
                    str(ui_dir),
                    "--strict",
                    "--pretty",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["schema"], "smoky-app-design.verify.v1")
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["error_count"], 0)
            self.assertEqual(payload["warning_count"], 0)
            self.assertEqual(payload["design"]["missing_sections"], [])
            self.assertGreaterEqual(len(payload["design"]["contrast_checks"]), 16)
            self.assertTrue(all(c["passed"] for c in payload["design"]["contrast_checks"]))
            self.assertEqual(payload["compose"][0]["files_scanned"], 1)

    def test_design_doc_catches_missing_sections_low_contrast_and_slop_colors(self) -> None:
        bad_design = """# App Theme

## Color Palette

| Token | Dark | Light |
| --- | --- | --- |
| `background` | `#0F172A` | `#F7F7F5` |
| `surfaceContainer` | `#1B1E24` | `#EAEAE6` |
| `inkPrimary` | `#2D323C` | `#D6D6CE` |

Primary accent: `#00FFFF` neon cyan glow.
"""
        with tempfile.TemporaryDirectory() as tmp:
            design = Path(tmp) / "DESIGN.md"
            design.write_text(bad_design, encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, str(HELPER), "--design", str(design)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["ok"])
            self.assertIn("typography", payload["design"]["missing_sections"])
            self.assertIn("anti_slop", payload["design"]["missing_sections"])
            self.assertTrue(any("#00FFFF" in e for e in payload["errors"]))
            self.assertTrue(any("#0F172A" in e for e in payload["errors"]))
            self.assertTrue(any("WCAG AA contrast failure" in e for e in payload["errors"]))

    def test_compose_audit_catches_slop_space_between_and_border_warnings(self) -> None:
        bad_kt = """package com.example.app.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
fun SlopDashboard(title: String, status: String) {
    OutlinedCard(
        modifier = Modifier.border(2.5.dp, Color(0xFF22D3EE)),
        border = BorderStroke(2.dp, Color.Cyan),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().border(1.dp, Color(0xFF7B9ED9)),
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(text = title.uppercase(), fontFamily = FontFamily.Monospace, letterSpacing = 2.sp)
            Text(text = status)
        }
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            kt_file = Path(tmp) / "SlopDashboard.kt"
            kt_file.write_text(bad_kt, encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, str(HELPER), "--compose-dir", str(kt_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["ok"])
            kinds = {f["kind"] for f in payload["compose"][0]["files"][0]["findings"]}
            self.assertIn("banned-slop-color", kinds)
            self.assertIn("space-between-truncation-hazard", kinds)
            self.assertIn("heavy-border", kinds)
            self.assertIn("border-overuse", kinds)
            self.assertIn("bordered-tonal-component", kinds)
            self.assertIn("faux-cyberpunk-tracking", kinds)

    def test_strict_flag_fails_on_warnings_only(self) -> None:
        warn_only_kt = """package com.example.app.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

@Composable
fun WarningCard(a: String, b: String) {
    Card(border = BorderStroke(2.dp, Color(0xFF7B9ED9))) {
        Row(horizontalArrangement = Arrangement.SpaceBetween) {
            Text(text = a, modifier = Modifier.weight(1f))
            Text(text = b)
        }
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            kt_file = Path(tmp) / "WarningCard.kt"
            kt_file.write_text(warn_only_kt, encoding="utf-8")

            non_strict = subprocess.run(
                [sys.executable, str(HELPER), "--compose-dir", str(kt_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(non_strict.returncode, 0, non_strict.stdout)
            non_strict_payload = json.loads(non_strict.stdout)
            self.assertEqual(non_strict_payload["error_count"], 0)
            self.assertGreaterEqual(non_strict_payload["warning_count"], 2)

            strict = subprocess.run(
                [sys.executable, str(HELPER), "--compose-dir", str(kt_file), "--strict"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(strict.returncode, 1)
            strict_payload = json.loads(strict.stdout)
            self.assertFalse(strict_payload["ok"])


if __name__ == "__main__":
    unittest.main()
