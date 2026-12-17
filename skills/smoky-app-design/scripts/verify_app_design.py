#!/usr/bin/env python3
"""Deterministic stdlib verifier for Tactile Precision app design systems and Compose UI.

Validates:
- `DESIGN.md` required design-system sections, declared dark/light surface + ink
  WCAG 2.1 AA contrast ratios, and absence of banned neon-cyan / navy-slop tokens.
- Jetpack Compose (`.kt`) UI files for banned neon-cyan / slop color literals,
  unguarded `Arrangement.SpaceBetween` multi-`Text` truncation hazards, faux-cyberpunk
  uppercase tracking, and heavy border overuse (`Edge.NONE` tonal surface discipline).
- JSON and exit-code reporting (`0` pass, `1` fail, `2` usage/input error) using
  only the Python standard library.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SPEC_SCHEMA = "smoky-app-design.spec.v1"
VERIFY_SCHEMA = "smoky-app-design.verify.v1"

# Banned neon-cyan / hyper-saturated AI-slop and muddy navy-slate backdrop hexes
BANNED_SLOP_HEXES: dict[str, str] = {
    "#00FFFF": "pure neon cyan",
    "#00E5FF": "neon cyan",
    "#00F0FF": "neon cyan",
    "#22D3EE": "tailwind neon cyan-400",
    "#38BDF8": "neon sky-400",
    "#06B6D4": "saturated cyan-500",
    "#00FF00": "pure neon green",
    "#39FF14": "neon acid green",
    "#FF00FF": "pure neon magenta",
    "#0B1220": "muddy navy-slate dark-dashboard slop",
    "#0F172A": "generic slate-900 navy-slop backdrop",
    "#1E293B": "generic slate-800 navy-slop card",
}

REQUIRED_DESIGN_SECTIONS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "surface_architecture",
        re.compile(r"\b(surface|tonal|borderless|elevation)\b", re.IGNORECASE),
    ),
    (
        "color_palette",
        re.compile(r"\b(color|colour|palette|theme|obsidian|alabaster|contrast)\b", re.IGNORECASE),
    ),
    (
        "mineral_accents",
        re.compile(r"\b(accent|mineral|optical|spectrum|harmoni[sz]ation|semantic)\b", re.IGNORECASE),
    ),
    (
        "typography",
        re.compile(r"\b(typography|type\s+scale|type\s+system|font|register)\b", re.IGNORECASE),
    ),
    (
        "adaptive_layout",
        re.compile(r"\b(layout|adaptive|foldable|breakpoint|hud|component|auth|sheet)\b", re.IGNORECASE),
    ),
    (
        "anti_slop",
        re.compile(r"\b(anti-?slop|restraint|guardrail|audit|verification|reject)\b", re.IGNORECASE),
    ),
)

NEGATIVE_CONTEXT_RE = re.compile(
    r"\b(anti-?slop|reject|rejected|forbid|forbidden|ban|banned|avoid|never|do\s+not|don't|anti-pattern|slop\b)",
    re.IGNORECASE,
)

HEX_COLOR_RE = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
COMPOSE_COLOR_HEX_RE = re.compile(r"\bColor\s*\(\s*0x([0-9a-fA-F]{6,8})\s*\)")
COMPOSE_NAMED_SLOP_RE = re.compile(r"\bColor\.(Cyan|Magenta|Green)\b")
LIGHT_DARK_CSS_RE = re.compile(
    r"(--[a-zA-Z0-9_-]+)\s*:\s*light-dark\(\s*(#[0-9a-fA-F]{3,6})\s*,\s*(#[0-9a-fA-F]{3,6})\s*\)"
)

SURFACE_ROLE_RE = re.compile(
    r"\b(background|surface|surfacecontainer\w*|surface[_-]?\w*|bg|canvas|card|chip)\b",
    re.IGNORECASE,
)
INK_ROLE_RE = re.compile(
    r"\b(ink\w*|onbackground|onsurface\w*|text[_-]?(?:primary|secondary|muted)?|foreground)\b",
    re.IGNORECASE,
)
SECONDARY_INK_RE = re.compile(r"(secondary|variant|muted|subtle|meta)", re.IGNORECASE)
HIGHEST_SURFACE_RE = re.compile(r"(highest|elevated|active)", re.IGNORECASE)


def canonical_spec() -> dict[str, Any]:
    """Return the canonical Tactile Precision design token specification."""
    return {
        "schema": SPEC_SCHEMA,
        "design_language": "Tactile Precision",
        "border_policy": "Edge.NONE on cards, chips, pills, banners, and secondary buttons",
        "palettes": {
            "dark_obsidian_stone": {
                "background": "#0E0F12",
                "surfaceContainerLow": "#14161A",
                "surfaceContainer": "#1B1E24",
                "surfaceContainerHigh": "#23272F",
                "surfaceContainerHighest": "#2D323C",
                "inkPrimary": "#F2F3F5",
                "inkSecondary": "#9BA1AE",
            },
            "light_warm_alabaster": {
                "background": "#F7F7F5",
                "surfaceContainerLow": "#F1F1EE",
                "surfaceContainer": "#EAEAE6",
                "surfaceContainerHigh": "#E0E0DA",
                "surfaceContainerHighest": "#D6D6CE",
                "inkPrimary": "#14161A",
                "inkSecondary": "#5A606D",
            },
        },
        "mineral_optical_triad": {
            "focus_slate_cobalt": {"dark": "#7B9ED9", "light": "#335C99"},
            "ready_sage_emerald": {"dark": "#5BB98C", "light": "#228B5B"},
            "thermal_warm_quartz": {"dark": "#D99B52", "light": "#B46924"},
            "error_muted_coral": {"dark": "#E06C75", "light": "#C93B47"},
        },
        "cielch_harmonisation": {
            "max_hue_rotation_deg": 15.0,
            "min_primary_chroma": 5.0,
            "light_container": {"L": 92, "C": 24},
            "light_on_container": {"L": 30, "C": 45},
            "dark_container": {"L": 30, "C": 30},
            "dark_on_container": {"L": 90, "C": 20},
            "tertiary_rule": "Reserved strictly for non-status structural markers",
        },
        "typography": {
            "bundled_fonts": 0,
            "prose": {"family": "system-sans", "line_height_multiplier": 1.45, "max_measure_dp": 680, "max_measure_ch": 65},
            "instrument": {
                "family": "monospace",
                "case": "sentence-case",
                "letter_spacing_sp": 0.0,
                "font_feature_settings": "tnum",
                "roles": {
                    "section": {"size_sp": 12.0, "weight": "SemiBold"},
                    "chip": {"size_sp": 12.5, "weight": "Normal"},
                    "meta": {"size_sp": 11.0, "weight": "Normal"},
                    "button": {"size_sp": 14.0, "weight": "Medium"},
                },
            },
        },
        "adaptive": {
            "breakpoint_dp": 600,
            "compact_sheet_radius_dp": 24,
            "card_radius_dp": 24,
            "chip_radius_dp": 8,
            "expanded_split_ratio": "65/35",
            "status_dot_dp": 6,
            "micro_indicator_dp": 1.5,
        },
        "wcag_aa_thresholds": {
            "normal_text": 4.5,
            "large_or_ui_indicator": 3.0,
        },
        "required_design_sections": [name for name, _ in REQUIRED_DESIGN_SECTIONS],
        "banned_slop_hexes": sorted(BANNED_SLOP_HEXES.keys()),
    }


def normalize_hex(value: str) -> str:
    """Normalize `#RGB`, `#RRGGBB`, or `0xAARRGGBB` into uppercase `#RRGGBB`."""
    raw = value.strip()
    if raw.lower().startswith("0x"):
        digits = raw[2:]
        if len(digits) == 8:
            digits = digits[2:]
        if len(digits) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", digits):
            raise ValueError(f"Invalid hex literal: {value!r}")
        return f"#{digits.upper()}"
    if raw.startswith("#"):
        digits = raw[1:]
        if len(digits) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", digits):
            digits = "".join(ch * 2 for ch in digits)
        if len(digits) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", digits):
            raise ValueError(f"Invalid hex color: {value!r}")
        return f"#{digits.upper()}"
    raise ValueError(f"Invalid hex color: {value!r}")


def parse_hex_color(value: str) -> tuple[int, int, int]:
    """Parse a hex color string into `(r, g, b)` integers `0..255`."""
    norm = normalize_hex(value)
    return int(norm[1:3], 16), int(norm[3:5], 16), int(norm[5:7], 16)


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    """Compute WCAG 2.1 relative luminance for an sRGB `(r, g, b)` triple."""
    channels = []
    for channel in rgb:
        srgb = channel / 255.0
        if srgb <= 0.03928:
            channels.append(srgb / 12.92)
        else:
            channels.append(((srgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    """Compute WCAG 2.1 contrast ratio between two hex colors."""
    lum_a = relative_luminance(parse_hex_color(hex_a))
    lum_b = relative_luminance(parse_hex_color(hex_b))
    lighter = max(lum_a, lum_b)
    darker = min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)


def is_banned_slop_hex(hex_color: str) -> bool:
    """Return True if the normalized color is in the banned neon/navy-slop list."""
    try:
        return normalize_hex(hex_color) in BANNED_SLOP_HEXES
    except ValueError:
        return False


def _classify_role(label: str) -> tuple[str | None, str]:
    """Classify a token label as ('surface' | 'ink' | None, normalized_role_name)."""
    clean = re.sub(r"`|\*+", "", label).strip()
    if INK_ROLE_RE.search(clean) and not re.search(r"\bdivider\b|\bborder\b", clean, re.IGNORECASE):
        return "ink", clean
    if SURFACE_ROLE_RE.search(clean) and not re.search(r"\bdivider\b|\baccent\b|\boptical\b|\bfocus\b", clean, re.IGNORECASE):
        return "surface", clean
    return None, clean


def _register_token(
    tokens: dict[str, dict[str, dict[str, str]]],
    mode: str,
    kind: str,
    role: str,
    hex_value: str,
) -> None:
    norm = normalize_hex(hex_value)
    tokens[mode][kind][role] = norm


def inspect_design_doc(path: Path, min_contrast: float = 4.5) -> dict[str, Any]:
    """Audit a `DESIGN.md` file for required sections, WCAG AA contrast, and slop tokens."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    errors: list[str] = []
    warnings: list[str] = []
    headings: list[str] = []
    matched_sections: set[str] = set()

    tokens: dict[str, dict[str, dict[str, str]]] = {
        "dark": {"surface": {}, "ink": {}},
        "light": {"surface": {}, "ink": {}},
    }
    slop_hits: list[dict[str, Any]] = []

    in_fence = False
    fence_char = ""
    in_negative_section = False
    section_mode: str | None = None

    table_dark_col: int | None = None
    table_light_col: int | None = None

    for lineno, line in enumerate(lines, start=1):
        stripped = line.strip()
        fence_match = re.match(r"^(```+|~~~+)", stripped)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            table_dark_col = None
            table_light_col = None
            continue

        # Parse light-dark() CSS declarations even inside CSS fenced blocks
        if not in_negative_section and not NEGATIVE_CONTEXT_RE.search(line):
            for var_name, light_hex, dark_hex in LIGHT_DARK_CSS_RE.findall(line):
                kind, clean_role = _classify_role(var_name)
                if kind is not None:
                    _register_token(tokens, "light", kind, clean_role, light_hex)
                    _register_token(tokens, "dark", kind, clean_role, dark_hex)
                for mode_name, raw_hex in (("light", light_hex), ("dark", dark_hex)):
                    norm = normalize_hex(raw_hex)
                    if norm in BANNED_SLOP_HEXES:
                        slop_hits.append(
                            {
                                "line": lineno,
                                "hex": norm,
                                "reason": BANNED_SLOP_HEXES[norm],
                                "context": f"{var_name} ({mode_name})",
                            }
                        )

        if in_fence:
            continue

        heading_match = re.match(r"^#{1,6}\s+(.+)$", stripped)
        if heading_match:
            heading_text = heading_match.group(1).strip()
            headings.append(heading_text)
            for section_id, pattern in REQUIRED_DESIGN_SECTIONS:
                if pattern.search(heading_text):
                    matched_sections.add(section_id)
            in_negative_section = bool(NEGATIVE_CONTEXT_RE.search(heading_text))
            has_dark = bool(re.search(r"\b(dark|obsidian)\b", heading_text, re.IGNORECASE))
            has_light = bool(re.search(r"\b(light|alabaster)\b", heading_text, re.IGNORECASE))
            if has_dark and not has_light:
                section_mode = "dark"
            elif has_light and not has_dark:
                section_mode = "light"
            else:
                section_mode = None
            table_dark_col = None
            table_light_col = None
            continue

        line_is_negative = in_negative_section or bool(NEGATIVE_CONTEXT_RE.search(line))

        # Check active lines for banned neon-cyan / navy-slop hexes
        if not line_is_negative:
            for raw_hex in HEX_COLOR_RE.findall(line):
                norm = normalize_hex(raw_hex)
                if norm in BANNED_SLOP_HEXES:
                    slop_hits.append(
                        {
                            "line": lineno,
                            "hex": norm,
                            "reason": BANNED_SLOP_HEXES[norm],
                            "context": stripped[:100],
                        }
                    )

        # Markdown table parsing (dual-column dark/light tables or single-mode tables)
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells if c):
                continue
            lower_cells = [c.lower() for c in cells]
            dark_indices = [
                i for i, c in enumerate(lower_cells)
                if re.search(r"\b(dark|obsidian)\b", c) and not HEX_COLOR_RE.search(c)
            ]
            light_indices = [
                i for i, c in enumerate(lower_cells)
                if re.search(r"\b(light|alabaster)\b", c) and not HEX_COLOR_RE.search(c)
            ]
            if dark_indices or light_indices:
                table_dark_col = dark_indices[0] if dark_indices else None
                table_light_col = light_indices[0] if light_indices else None
                continue

            if not line_is_negative and cells:
                role_cell = cells[0]
                kind, clean_role = _classify_role(role_cell)
                if kind is not None:
                    # Handle combined "Ink Primary / Secondary" rows with two hexes in a cell
                    sub_roles = [r.strip() for r in clean_role.split("/")] if "/" in clean_role else [clean_role]
                    if table_dark_col is not None and table_dark_col < len(cells):
                        dark_hexes = HEX_COLOR_RE.findall(cells[table_dark_col])
                        for idx, hx in enumerate(dark_hexes):
                            label = sub_roles[idx] if idx < len(sub_roles) else f"{clean_role} #{idx + 1}"
                            _register_token(tokens, "dark", kind, label, hx)
                    if table_light_col is not None and table_light_col < len(cells):
                        light_hexes = HEX_COLOR_RE.findall(cells[table_light_col])
                        for idx, hx in enumerate(light_hexes):
                            label = sub_roles[idx] if idx < len(sub_roles) else f"{clean_role} #{idx + 1}"
                            _register_token(tokens, "light", kind, label, hx)
                    if table_dark_col is None and table_light_col is None and section_mode is not None:
                        row_hexes = HEX_COLOR_RE.findall(" ".join(cells[1:]))
                        for idx, hx in enumerate(row_hexes):
                            label = sub_roles[idx] if idx < len(sub_roles) else f"{clean_role} #{idx + 1}"
                            _register_token(tokens, section_mode, kind, label, hx)
            continue
        else:
            table_dark_col = None
            table_light_col = None

        # Bullet / key-value lines (e.g. "- Dark background: #0E0F12")
        if not line_is_negative:
            found_hexes = HEX_COLOR_RE.findall(line)
            if found_hexes:
                line_has_dark = bool(re.search(r"\b(dark|obsidian)\b", line, re.IGNORECASE))
                line_has_light = bool(re.search(r"\b(light|alabaster)\b", line, re.IGNORECASE))
                line_mode = section_mode
                if line_has_dark and not line_has_light:
                    line_mode = "dark"
                elif line_has_light and not line_has_dark:
                    line_mode = "light"
                if line_mode is not None:
                    before_hex = line.split("#", 1)[0]
                    kind, clean_role = _classify_role(before_hex)
                    if kind is not None:
                        _register_token(tokens, line_mode, kind, clean_role or "token", found_hexes[0])

    # Report missing required sections
    missing_sections = [name for name, _ in REQUIRED_DESIGN_SECTIONS if name not in matched_sections]
    for sec in missing_sections:
        errors.append(f"DESIGN.md ({path}): missing required section covering '{sec}'")

    # Report slop color violations
    for hit in slop_hits:
        errors.append(
            f"DESIGN.md ({path}:{hit['line']}): banned slop color {hit['hex']} ({hit['reason']})"
        )

    # Evaluate WCAG AA contrast on all declared dark & light surface+ink pairs
    contrast_checks: list[dict[str, Any]] = []
    modes_with_pairs = 0
    for mode in ("dark", "light"):
        surfaces = tokens[mode]["surface"]
        inks = tokens[mode]["ink"]
        if not surfaces or not inks:
            continue
        modes_with_pairs += 1
        for surf_role, surf_hex in surfaces.items():
            for ink_role, ink_hex in inks.items():
                ratio = round(contrast_ratio(surf_hex, ink_hex), 2)
                is_secondary = bool(SECONDARY_INK_RE.search(ink_role))
                is_highest = bool(HIGHEST_SURFACE_RE.search(surf_role))
                passed = ratio >= min_contrast
                contrast_checks.append(
                    {
                        "mode": mode,
                        "surface_role": surf_role,
                        "surface_hex": surf_hex,
                        "ink_role": ink_role,
                        "ink_hex": ink_hex,
                        "ratio": ratio,
                        "threshold": min_contrast,
                        "passed": passed,
                    }
                )
                if not passed:
                    # Secondary ink on highest elevated surface (where primary ink is standard)
                    # warns between 3.0..4.5 and errors below 3.0
                    if is_secondary and is_highest and ratio >= 3.0:
                        warnings.append(
                            f"DESIGN.md ({path}): {mode} {ink_role} ({ink_hex}) on {surf_role} ({surf_hex}) "
                            f"contrast is {ratio:.2f}:1 (< {min_contrast:.1f}:1); prefer primary ink on highest elevation"
                        )
                    else:
                        errors.append(
                            f"DESIGN.md ({path}): WCAG AA contrast failure in {mode} mode: "
                            f"{ink_role} ({ink_hex}) on {surf_role} ({surf_hex}) = {ratio:.2f}:1 (< {min_contrast:.1f}:1)"
                        )

    if modes_with_pairs == 0:
        errors.append(
            f"DESIGN.md ({path}): no verifiable dark or light surface+ink hex pairs declared for WCAG AA contrast check"
        )
    elif modes_with_pairs == 1:
        warnings.append(
            f"DESIGN.md ({path}): only one theme mode (dark or light) declared verifiable surface+ink hex pairs; specify both dark and light ladders"
        )

    return {
        "path": str(path),
        "headings_count": len(headings),
        "matched_sections": sorted(matched_sections),
        "missing_sections": missing_sections,
        "tokens": tokens,
        "contrast_checks": contrast_checks,
        "slop_hits": slop_hits,
        "warnings": warnings,
        "errors": errors,
    }


def strip_kotlin_comments(source: str) -> str:
    """Strip Kotlin `//` and nested `/* ... */` comments while preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        # Triple-quoted raw string
        if source[i : i + 3] == '"""':
            out.append('"""')
            i += 3
            while i < n and source[i : i + 3] != '"""':
                out.append(source[i])
                i += 1
            if i < n:
                out.append('"""')
                i += 3
            continue

        # Standard double-quoted string
        if ch == '"':
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                out.append(c)
                i += 1
                if c == "\\" and i < n:
                    out.append(source[i])
                    i += 1
                elif c == '"':
                    break
            continue

        # Char literal
        if ch == "'":
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                out.append(c)
                i += 1
                if c == "\\" and i < n:
                    out.append(source[i])
                    i += 1
                elif c == "'":
                    break
            continue

        # Line comment
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # Block comment (supports Kotlin nesting)
        if ch == "/" and nxt == "*":
            depth = 1
            out.append("  ")
            i += 2
            while i < n and depth > 0:
                if source[i : i + 2] == "/*":
                    depth += 1
                    out.append("  ")
                    i += 2
                elif source[i : i + 2] == "*/":
                    depth -= 1
                    out.append("  ")
                    i += 2
                else:
                    out.append("\n" if source[i] == "\n" else " ")
                    i += 1
            continue

        out.append(ch)
        i += 1
    return "".join(out)


def _find_balanced_block(text: str, start_idx: int, open_ch: str, close_ch: str) -> tuple[int, int] | None:
    """Return `(start_idx, end_idx_exclusive)` for balanced delimiters, ignoring strings."""
    if start_idx >= len(text) or text[start_idx] != open_ch:
        return None
    depth = 0
    i = start_idx
    n = len(text)
    while i < n:
        ch = text[i]
        if text[i : i + 3] == '"""':
            i += 3
            while i < n and text[i : i + 3] != '"""':
                i += 1
            i += 3
            continue
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return start_idx, i + 1
        i += 1
    return None


def _line_number_at(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def inspect_compose_source(source: str, rel_path: str) -> dict[str, Any]:
    """Audit a single Kotlin/Compose source string for anti-slop and layout invariants."""
    cleaned = strip_kotlin_comments(source)
    errors: list[str] = []
    warnings: list[str] = []
    findings: list[dict[str, Any]] = []

    # 1. Banned neon-cyan / slop Color(0x...) literals
    for match in COMPOSE_COLOR_HEX_RE.finditer(cleaned):
        raw_digits = match.group(1)
        rgb_hex = normalize_hex("0x" + raw_digits)
        if rgb_hex in BANNED_SLOP_HEXES:
            line = _line_number_at(cleaned, match.start())
            msg = (
                f"{rel_path}:{line}: banned slop color Color(0x{raw_digits}) -> {rgb_hex} "
                f"({BANNED_SLOP_HEXES[rgb_hex]})"
            )
            errors.append(msg)
            findings.append({"kind": "banned-slop-color", "severity": "error", "line": line, "message": msg})

    for match in COMPOSE_NAMED_SLOP_RE.finditer(cleaned):
        line = _line_number_at(cleaned, match.start())
        msg = f"{rel_path}:{line}: banned neon color literal Color.{match.group(1)}; use Mineral Optical Triad tokens"
        errors.append(msg)
        findings.append({"kind": "banned-slop-color", "severity": "error", "line": line, "message": msg})

    # 2. Arrangement.SpaceBetween unguarded multi-Text truncation hazards
    for row_match in re.finditer(r"\bRow\s*\(", cleaned):
        paren_open = cleaned.find("(", row_match.start())
        arg_span = _find_balanced_block(cleaned, paren_open, "(", ")")
        if arg_span is None:
            continue
        args_text = cleaned[arg_span[0] : arg_span[1]]
        if "Arrangement.SpaceBetween" not in args_text:
            continue

        # Locate trailing lambda `{ ... }` after `Row(...)`
        after_args = arg_span[1]
        ws_match = re.match(r"\s*", cleaned[after_args:])
        brace_idx = after_args + (ws_match.end() if ws_match else 0)
        body_span = _find_balanced_block(cleaned, brace_idx, "{", "}")
        if body_span is None:
            # Check if `content = { ... }` was passed inside args
            content_idx = args_text.find("{")
            if content_idx != -1:
                body_span = _find_balanced_block(cleaned, arg_span[0] + content_idx, "{", "}")
        if body_span is None:
            continue

        row_body = cleaned[body_span[0] : body_span[1]]
        text_calls = list(re.finditer(r"\b(?:Basic)?Text\s*\(", row_body))
        if len(text_calls) < 2:
            continue

        line = _line_number_at(cleaned, row_match.start())
        has_weight = bool(re.search(r"\.weight\s*\(", row_body))
        has_ellipsis = "TextOverflow.Ellipsis" in row_body
        has_max_lines = bool(re.search(r"\bmaxLines\s*=", row_body))

        if not has_weight:
            msg = (
                f"{rel_path}:{line}: Arrangement.SpaceBetween Row has {len(text_calls)} unbounded Text "
                f"composables without Modifier.weight(...); assign weight(1f) + gap (>= 8.dp) + "
                f"maxLines = 1, overflow = TextOverflow.Ellipsis or stack vertically"
            )
            errors.append(msg)
            findings.append(
                {"kind": "space-between-truncation-hazard", "severity": "error", "line": line, "message": msg}
            )
        elif not (has_ellipsis or has_max_lines):
            msg = (
                f"{rel_path}:{line}: Arrangement.SpaceBetween Row uses Modifier.weight(...) but omits "
                f"maxLines / TextOverflow.Ellipsis on weighted Text"
            )
            warnings.append(msg)
            findings.append(
                {"kind": "space-between-missing-ellipsis", "severity": "warning", "line": line, "message": msg}
            )

    # 3. Heavy borders & border overuse warnings (Edge.NONE discipline)
    border_calls = list(re.finditer(r"(?:\bBorderStroke|\.\bborder)\s*\(", cleaned))
    for b_match in border_calls:
        paren_open = cleaned.find("(", b_match.start())
        span = _find_balanced_block(cleaned, paren_open, "(", ")")
        if span is None:
            continue
        call_text = cleaned[span[0] : span[1]]
        line = _line_number_at(cleaned, b_match.start())
        dp_match = re.search(r"(\d+(?:\.\d+)?)\s*\.dp\b", call_text)
        if dp_match:
            width_dp = float(dp_match.group(1))
            if width_dp >= 2.0:
                msg = (
                    f"{rel_path}:{line}: heavy border ({width_dp:g}.dp) violates Edge.NONE tonal architecture; "
                    f"use tonal surfaceContainer steps (reserve <= 1.5.dp strictly for active focus rings)"
                )
                warnings.append(msg)
                findings.append({"kind": "heavy-border", "severity": "warning", "line": line, "message": msg})

    if len(border_calls) > 2:
        first_line = _line_number_at(cleaned, border_calls[0].start())
        msg = (
            f"{rel_path}:{first_line}: {len(border_calls)} border declarations detected; prefer borderless "
            f"tonal elevation (Edge.NONE) over outline-driven separation"
        )
        warnings.append(msg)
        findings.append({"kind": "border-overuse", "severity": "warning", "line": first_line, "message": msg})

    # Flag explicit OutlinedCard / bordered chip patterns
    for comp_match in re.finditer(r"\b(OutlinedCard|Card|FilterChip|AssistChip|SuggestionChip)\s*\(", cleaned):
        paren_open = cleaned.find("(", comp_match.start())
        span = _find_balanced_block(cleaned, paren_open, "(", ")")
        if span is None:
            continue
        comp_name = comp_match.group(1)
        args_text = cleaned[span[0] : span[1]]
        line = _line_number_at(cleaned, comp_match.start())
        if comp_name == "OutlinedCard" or re.search(r"\bborder\s*=\s*BorderStroke\s*\(", args_text):
            msg = (
                f"{rel_path}:{line}: {comp_name} uses an explicit border; prefer borderless tonal "
                f"surfaceContainer / surfaceContainerHigh (Edge.NONE)"
            )
            warnings.append(msg)
            findings.append(
                {"kind": "bordered-tonal-component", "severity": "warning", "line": line, "message": msg}
            )

    # 4. Faux-cyberpunk shouty ALL-CAPS + wide monospace letterSpacing
    for track_match in re.finditer(r"letterSpacing\s*=\s*(\d+(?:\.\d+)?)\s*\.sp\b", cleaned):
        sp_val = float(track_match.group(1))
        if sp_val >= 1.5:
            line = _line_number_at(cleaned, track_match.start())
            window_start = max(0, track_match.start() - 250)
            window_end = min(len(cleaned), track_match.end() + 250)
            window = cleaned[window_start:window_end]
            if "FontFamily.Monospace" in window or ".uppercase(" in window:
                msg = (
                    f"{rel_path}:{line}: wide monospace/uppercase tracking (letterSpacing = {sp_val:g}.sp); "
                    f"use calm sentence-case FontFamily.Monospace with 0.sp tracking and tabular numerals (tnum)"
                )
                warnings.append(msg)
                findings.append(
                    {"kind": "faux-cyberpunk-tracking", "severity": "warning", "line": line, "message": msg}
                )

    return {
        "file": rel_path,
        "border_count": len(border_calls),
        "findings": findings,
        "warnings": warnings,
        "errors": errors,
    }


def inspect_compose_path(target: Path) -> dict[str, Any]:
    """Scan a `.kt` file or directory tree of `.kt` Compose UI files."""
    if target.is_file():
        kt_files = [target]
        base = target.parent
    else:
        kt_files = sorted(p for p in target.rglob("*.kt") if p.is_file())
        base = target

    files_report: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []

    for kt_file in kt_files:
        try:
            rel = str(kt_file.relative_to(base))
        except ValueError:
            rel = kt_file.name
        report = inspect_compose_source(kt_file.read_text(encoding="utf-8"), rel)
        files_report.append(report)
        errors.extend(report["errors"])
        warnings.extend(report["warnings"])

    if not kt_files:
        warnings.append(f"No .kt files found under {target}")

    return {
        "target": str(target),
        "files_scanned": len(kt_files),
        "files": files_report,
        "warnings": warnings,
        "errors": errors,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_app_design.py",
        description=(
            "Deterministic Tactile Precision design-system and Jetpack Compose UI verifier "
            "(stdlib-only, JSON + exit-code reporting)."
        ),
    )
    parser.add_argument(
        "--spec",
        action="store_true",
        help="Print the canonical Tactile Precision design token specification as JSON and exit",
    )
    parser.add_argument(
        "--design",
        type=Path,
        default=None,
        help="Path to DESIGN.md to validate required sections, WCAG AA contrast, and anti-slop rules",
    )
    parser.add_argument(
        "--compose-dir",
        action="append",
        type=Path,
        default=[],
        help="Path to a Jetpack Compose .kt file or source directory to audit (repeatable)",
    )
    parser.add_argument(
        "--min-contrast",
        type=float,
        default=4.5,
        help="Minimum WCAG AA contrast ratio for text ink on surfaces (default: 4.5)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as errors (non-zero exit code when any warning is emitted)",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.spec:
        print(json.dumps(canonical_spec(), indent=2 if args.pretty else None))
        return 0

    if args.design is None and not args.compose_dir:
        parser.error("Provide --spec, --design <DESIGN.md>, and/or --compose-dir <path>")

    errors: list[str] = []
    warnings: list[str] = []
    design_report: dict[str, Any] | None = None
    compose_reports: list[dict[str, Any]] = []

    if args.design is not None:
        if not args.design.is_file():
            errors.append(f"Missing DESIGN.md file: {args.design}")
        else:
            design_report = inspect_design_doc(args.design, min_contrast=args.min_contrast)
            errors.extend(design_report["errors"])
            warnings.extend(design_report["warnings"])

    for compose_target in args.compose_dir:
        if not compose_target.exists():
            errors.append(f"Missing Compose path: {compose_target}")
        else:
            c_report = inspect_compose_path(compose_target)
            compose_reports.append(c_report)
            errors.extend(c_report["errors"])
            warnings.extend(c_report["warnings"])

    ok = len(errors) == 0 and (not args.strict or len(warnings) == 0)
    payload = {
        "schema": VERIFY_SCHEMA,
        "ok": ok,
        "strict": args.strict,
        "min_contrast": args.min_contrast,
        "design": design_report,
        "compose": compose_reports,
        "warning_count": len(warnings),
        "error_count": len(errors),
        "warnings": warnings,
        "errors": errors,
    }
    print(json.dumps(payload, indent=2 if args.pretty else None))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
