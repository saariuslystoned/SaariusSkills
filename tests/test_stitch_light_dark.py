"""Focused offline checks for emdash-stitch-design light/dark candidates (issue #196)."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "emdash-stitch-design" / "SKILL.md"
CYCLE = ROOT / "skills" / "emdash-stitch-design" / "references" / "grilltrack-visual-cycle.md"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class StitchLightDarkTests(unittest.TestCase):
    def test_skill_and_cycle_contain_light_dark_rules(self) -> None:
        skill = _read(SKILL)
        cycle = _read(CYCLE)
        for text, label in ((skill, "SKILL.md"), (cycle, "grilltrack-visual-cycle.md")):
            with self.subTest(label=label):
                # 4-frame desktop/phone x light/dark matrix in rounds 1-3
                self.assertIn("rounds 1 to 3", text)
                self.assertIn("four frames per candidate", text)
                self.assertIn("desktop light", text)
                self.assertIn("desktop dark", text)
                self.assertIn("phone light", text)
                self.assertIn("phone dark", text)
                # palette candidate defines both modes as one token set
                self.assertIn("light-dark(<light>, <dark>)", text)
                self.assertIn("tokens.css", text)
                # hybrid lock: light from one palette + dark from another
                self.assertIn("hybrid lock", text)
                self.assertIn("P5 light + P2 dark", text)
                self.assertIn("tiebreaker", text.lower())
                # zero extra Stitch generation via prefers-color-scheme emulation
                self.assertIn("prefers-color-scheme: dark", text)
                self.assertIn("colorScheme: 'dark'", text)
                self.assertIn("no extra Stitch generation", text)

    def test_dual_mode_lock_recorded_in_grilltrack_and_design_md(self) -> None:
        skill = _read(SKILL)
        cycle = _read(CYCLE)
        combined = skill + "\n" + cycle
        self.assertIn(".stitch/DESIGN.md", combined)
        self.assertIn("GrillTrack lock", combined)
        # both modes recorded together
        self.assertIn("Record both modes", combined)

    def test_cycle_section_2a_covers_color_scheme_rendering(self) -> None:
        cycle = _read(CYCLE)
        self.assertIn("## 2a.", cycle)
        self.assertIn("colorScheme: 'light'", cycle)
        self.assertIn("colorScheme: 'dark'", cycle)


if __name__ == "__main__":
    unittest.main()
