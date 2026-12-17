#!/usr/bin/env python3
"""Deterministic stdlib verifier for GitHub front-door assets and README markup.

Validates:
- Image dimensions & aspect ratios for PNG, JPEG, WebP, GIF, and SVG without
  requiring third-party packages.
- GitHub's strict < 1 MiB (1,048,576 bytes) upload limit on avatars and
  1280x640 social preview images.
- README `<picture>` dark/light `prefers-color-scheme` sources, `alt` text, and
  public-repository asset URL safety (flagging private-only or local-filesystem
  image links).
"""

from __future__ import annotations

import argparse
import errno
import html
import json
import os
import re
import stat
import struct
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

GITHUB_ONE_MIB = 1_048_576
GITHUB_SETTINGS_RASTER_FORMATS = frozenset({"png", "jpeg", "gif"})
EPHEMERAL_GITHUB_HOSTS = frozenset(
    {
        "private-user-images.githubusercontent.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)


def parse_png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("Invalid PNG header")
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def parse_gif_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 10 or data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("Invalid GIF header")
    width, height = struct.unpack("<HH", data[6:10])
    return int(width), int(height)


def parse_webp_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("Invalid WebP header")
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        w = 1 + int.from_bytes(data[24:27], "little")
        h = 1 + int.from_bytes(data[27:30], "little")
        return w, h
    if chunk == b"VP8 " and len(data) >= 30:
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if chunk == b"VP8L" and len(data) >= 25:
        bits = int.from_bytes(data[21:25], "little")
        w = (bits & 0x3FFF) + 1
        h = ((bits >> 14) & 0x3FFF) + 1
        return w, h
    raise ValueError(f"Unsupported WebP chunk: {chunk!r}")


def parse_jpeg_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ValueError("Invalid JPEG header")
    idx = 2
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3,
        0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB,
        0xCD, 0xCE, 0xCF,
    }
    while idx + 4 <= len(data):
        while idx < len(data) and data[idx] != 0xFF:
            idx += 1
        while idx < len(data) and data[idx] == 0xFF:
            idx += 1
        if idx >= len(data):
            break
        marker = data[idx]
        idx += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if idx + 2 > len(data):
            break
        seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
        if seg_len < 2 or idx + seg_len > len(data):
            break
        if marker in sof_markers and seg_len >= 7:
            height, width = struct.unpack(">HH", data[idx + 3 : idx + 7])
            return int(width), int(height)
        idx += seg_len
    raise ValueError("Could not locate JPEG SOF dimensions")


def parse_svg_dimensions(data: bytes) -> tuple[int, int]:
    root = ET.fromstring(data.decode("utf-8"))
    view_box = root.attrib.get("viewBox")
    if view_box:
        parts = [float(p) for p in re.split(r"[\s,]+", view_box.strip()) if p]
        if len(parts) == 4:
            return int(round(parts[2])), int(round(parts[3]))
    w_raw = re.sub(r"[^0-9.]", "", root.attrib.get("width", ""))
    h_raw = re.sub(r"[^0-9.]", "", root.attrib.get("height", ""))
    if w_raw and h_raw:
        return int(round(float(w_raw))), int(round(float(h_raw)))
    raise ValueError("SVG missing numeric viewBox or width/height attributes")


def _resolve_regular_target(path: Path, *, strict: bool = False) -> Path:
    """Resolve symlinks, converting symlink-loop RuntimeError into ELOOP OSError."""
    try:
        if strict:
            # Verify every intermediate path component via the kernel (including Python 3.9).
            os.stat(path)
        return path.resolve(strict=strict)
    except RuntimeError as exc:
        raise OSError(errno.ELOOP, str(exc), str(path)) from exc


def _read_regular_file_bytes(
    path: Path,
    *,
    resolved: Path | None = None,
    expected_stat: os.stat_result | None = None,
) -> bytes:
    """Open a resolved target non-blockingly and read bytes only for a regular file."""
    if resolved is None:
        if expected_stat is None:
            expected_stat = os.stat(path)
        target = _resolve_regular_target(path, strict=True)
    else:
        target = resolved
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(target, flags)
    try:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(path))
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, f"Not a regular file: {path}")
        if expected_stat is not None and (
            st.st_dev != expected_stat.st_dev or st.st_ino != expected_stat.st_ino
        ):
            raise OSError(errno.ELOOP, f"Path changed during open: {path}")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read()
    finally:
        if fd != -1:
            os.close(fd)


def inspect_image(path: Path, data: bytes | None = None) -> dict[str, Any]:
    if data is None:
        data = _read_regular_file_bytes(path)
    suffix = path.suffix.lower()
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        fmt = "png"
        width, height = parse_png_dimensions(data)
    elif data[:2] == b"\xff\xd8":
        fmt = "jpeg"
        width, height = parse_jpeg_dimensions(data)
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        fmt = "webp"
        width, height = parse_webp_dimensions(data)
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        fmt = "gif"
        width, height = parse_gif_dimensions(data)
    elif suffix == ".svg" or b"<svg" in data[:512]:
        fmt = "svg"
        width, height = parse_svg_dimensions(data)
    else:
        raise ValueError(f"Unrecognized image format for {path}")
    return {
        "path": str(path),
        "format": fmt,
        "bytes": len(data),
        "width": width,
        "height": height,
        "aspect_ratio": round(width / height, 4) if height else 0.0,
    }


def check_role(
    info: dict[str, Any],
    role: str,
    max_bytes: int = GITHUB_ONE_MIB,
) -> list[str]:
    errors: list[str] = []
    # GitHub settings upload rejects a file at the 1,048,576-byte cap (strict <).
    if info["bytes"] >= max_bytes:
        errors.append(
            f"{role} ({info['path']}) exceeds byte cap: {info['bytes']} >= {max_bytes}"
        )
    w, h = info["width"], info["height"]
    if w <= 0 or h <= 0:
        errors.append(
            f"{role} ({info['path']}) must have positive dimensions, got {w}x{h}"
        )
        return errors
    ratio = w / h
    if role == "social":
        if info["format"] not in GITHUB_SETTINGS_RASTER_FORMATS:
            errors.append(
                f"social preview ({info['path']}) must be PNG, JPEG, or GIF for GitHub upload, got {info['format']}"
            )
        if (w, h) != (1280, 640):
            errors.append(
                f"social preview ({info['path']}) must be exact 1280x640, got {w}x{h}"
            )
    elif role == "avatar":
        if info["format"] not in GITHUB_SETTINGS_RASTER_FORMATS:
            errors.append(
                f"avatar ({info['path']}) must be PNG, JPEG, or GIF for GitHub upload, got {info['format']}"
            )
        if w != h or w < 256:
            errors.append(
                f"avatar ({info['path']}) must be 1:1 square >= 256x256, got {w}x{h}"
            )
    elif role == "banner":
        if not (1.65 <= ratio <= 3.6):
            errors.append(
                f"banner ({info['path']}) aspect ratio {ratio:.2f} outside 16:9..3.5:1 range ({w}x{h})"
            )
    elif role == "mark":
        if w != h:
            errors.append(f"mark ({info['path']}) must have 1:1 aspect ratio, got {w}x{h}")
    elif role == "gif":
        if info["format"] != "gif":
            errors.append(
                f"gif ({info['path']}) must be GIF format, got {info['format']}"
            )
        if not (64 <= w <= 800 and 64 <= h <= 800):
            errors.append(
                f"gif ({info['path']}) dimensions must be within 64..800px, got {w}x{h}"
            )
        if not (0.5 <= ratio <= 2.5):
            errors.append(
                f"gif ({info['path']}) aspect ratio {ratio:.2f} outside 0.5..2.5 range ({w}x{h})"
            )
    return errors


def _normalize_ref_label(label: str) -> str:
    return re.sub(r"\s+", " ", label.strip()).casefold()


_PARAGRAPH_INTERRUPT_HTML_TAGS = frozenset(
    {
        "address", "article", "aside", "base", "basefont", "blockquote", "body",
        "caption", "center", "col", "colgroup", "dd", "details", "dialog", "dir",
        "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form",
        "frame", "frameset", "h1", "h2", "h3", "h4", "h5", "h6", "head", "header",
        "hr", "html", "iframe", "legend", "li", "link", "main", "menu", "menuitem",
        "nav", "noframes", "ol", "optgroup", "option", "p", "param", "search",
        "section", "source", "summary", "table", "tbody", "td", "tfoot", "th",
        "thead", "title", "tr", "track", "ul",
    }
)


class _BlockContainer:
    """Open CommonMark container frame (blockquote or list item)."""

    __slots__ = ("kind", "content_indent", "has_content", "saw_blank")

    def __init__(
        self,
        kind: str,
        content_indent: int = 0,
        has_content: bool = True,
        saw_blank: bool = False,
    ) -> None:
        self.kind = kind
        self.content_indent = content_indent
        self.has_content = has_content
        self.saw_blank = saw_blank


def _can_interrupt_paragraph(
    lead: int, stripped: str, *, exiting_container: bool = False
) -> bool:
    if lead > 3:
        return False
    if stripped.startswith(">"):
        return True
    if re.match(
        r"^(?:-[ \t]*){3,}$|^(?:\*[ \t]*){3,}$|^(?:_[ \t]*){3,}$",
        stripped.strip(),
    ):
        return True
    if re.match(r"^#{1,6}(?:[ \t]+|$)", stripped):
        return True
    m_fence = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
    if m_fence and ("`" not in m_fence.group(2) if m_fence.group(1)[0] == "`" else True):
        return True
    if stripped.startswith("<!--"):
        return True
    if re.match(
        r"^<(?:pre|script|style|textarea)(?:[\s>]|$)|^<![A-Za-z]|^<\?",
        stripped,
        flags=re.IGNORECASE,
    ):
        return True
    m_tag = re.match(r"^</?([A-Za-z][A-Za-z0-9-]*)(?:[\s/>]|$)", stripped)
    if m_tag and m_tag.group(1).lower() in _PARAGRAPH_INTERRUPT_HTML_TAGS:
        return True
    if exiting_container and re.match(r"^(?:[-*+]|[0-9]{1,9}[.)])(?:[ \t]|$)", stripped):
        return True
    m_list = re.match(r"^([-*+]|[0-9]{1,9}[.)])[ \t]+\S", stripped)
    if m_list:
        marker = m_list.group(1)
        if not ("0" <= marker[0] <= "9"):
            return True
        return int(marker[:-1]) == 1
    return False


_HTML_MEDIA_TAG_RE = re.compile(
    r"<(?:img|source|video|object|embed|image)\b(?:[^>'\"/]|/[^>]|\"[^\"]*\"|'[^']*')*/?>",
    flags=re.IGNORECASE,
)
_REF_DEF_HEAD_RE = re.compile(r"^[ ]{0,3}\[(?!\^)(?:\\.|[^\[\]\\])+\]:[ \t]*(.*)$")
_REF_DEST_RE = r"(?:<(?:\\.|[^<>\n\\])*>|(?:\([^\s()]*\)|[^\s()<>])+)"
_REF_TITLE_RE = r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\))"""
_REF_DEST_ONLY_RE = re.compile(rf"^{_REF_DEST_RE}[ \t]*$")
_REF_DEST_TITLE_RE = re.compile(rf"^{_REF_DEST_RE}[ \t]+{_REF_TITLE_RE}[ \t]*$")
_REF_TITLE_ONLY_RE = re.compile(rf"^{_REF_TITLE_RE}[ \t]*$")


def _extract_html_media_fragment(text: str) -> str:
    return " ".join(_HTML_MEDIA_TAG_RE.findall(text))


def _strip_code_and_comments(markdown_text: str) -> str:
    blocks_out: list[str] = []
    current_block: list[str] = []
    containers: list[_BlockContainer] = []
    leaf: str | None = None
    fence_char = ""
    fence_len = 0
    raw_html_close: str | None = None

    def flush_block() -> None:
        if current_block:
            blocks_out.append("".join(current_block))
            current_block.clear()

    def append_paragraph_line(line_text: str, eol: str) -> None:
        # A link reference definition cannot interrupt an already-open paragraph.
        if leaf == "paragraph" and re.match(r"^[ ]{0,3}\[[^\^\]]+\]:", line_text):
            current_block.append("    " + line_text + eol)
        else:
            current_block.append(line_text + eol)

    for line in markdown_text.splitlines(keepends=True):
        nl = "\n" if line.endswith("\n") else ""
        body_line = line.expandtabs(4).rstrip("\r\n")
        pos = 0
        matched = 0

        # Step 1: Match open containers from outer to inner.
        for container in containers:
            rem = body_line[pos:]
            if container.kind == "blockquote":
                rem_stripped = rem.lstrip(" ")
                lead = len(rem) - len(rem_stripped)
                if lead <= 3 and rem_stripped.startswith(">"):
                    pos += lead + 1
                    if pos < len(body_line) and body_line[pos] == " ":
                        pos += 1
                    matched += 1
                else:
                    break
            else:
                rem_stripped = rem.lstrip(" ")
                if rem_stripped == "":
                    if not container.has_content and container.saw_blank:
                        break
                    container.saw_blank = True
                    matched += 1
                else:
                    lead = len(rem) - len(rem_stripped)
                    if lead >= container.content_indent:
                        if not container.has_content and container.saw_blank:
                            break
                        pos += container.content_indent
                        matched += 1
                    else:
                        break

        rem = body_line[pos:]
        rem_stripped = rem.lstrip(" ")
        lead = len(rem) - len(rem_stripped)
        is_blank = rem_stripped == ""

        # Step 2: Lazy continuation or close unmatched containers.
        if matched < len(containers):
            if (
                leaf == "paragraph"
                and not is_blank
                and not _can_interrupt_paragraph(lead, rem_stripped, exiting_container=True)
            ):
                append_paragraph_line(rem, nl)
                continue
            flush_block()
            del containers[matched:]
            leaf = None
            fence_char = ""
            fence_len = 0
            raw_html_close = None

        # Step 3: Continue open multi-line leaf blocks before peeling new containers.
        if leaf == "fence":
            if not is_blank and lead <= 3 and re.match(
                rf"^({re.escape(fence_char)}{{{fence_len},}})[ \t]*$",
                rem_stripped,
            ):
                leaf = None
                fence_char = ""
                fence_len = 0
            flush_block()
            blocks_out.append(nl)
            continue

        if leaf == "html_comment":
            if "-->" in rem:
                idx_end = rem.find("-->") + 3
                current_block.append(rem[idx_end:] + nl)
                leaf = None
            else:
                blocks_out.append(nl)
            continue

        if leaf == "raw_html":
            m_close_raw = re.search(rf"</{raw_html_close}\s*>", rem, flags=re.IGNORECASE)
            if m_close_raw:
                after_raw = rem[m_close_raw.end() :]
                raw_html_close = None
                leaf = None
                flush_block()
                media_tail = _extract_html_media_fragment(after_raw)
                if media_tail:
                    current_block.append(media_tail + nl)
                else:
                    blocks_out.append(nl)
            else:
                flush_block()
                blocks_out.append(nl)
            continue

        if leaf == "html_block":
            if is_blank:
                leaf = None
                flush_block()
                blocks_out.append(nl)
            elif re.match(r"^[ ]{0,3}\[[^\^\]]+\]:", rem):
                # Do not let literal HTML-block text register as a Markdown reference def.
                current_block.append("    " + rem + nl)
            else:
                current_block.append(rem + nl)
            continue

        if is_blank:
            leaf = None
            flush_block()
            blocks_out.append(nl)
            continue

        if leaf == "indented_code":
            if lead >= 4:
                flush_block()
                blocks_out.append(nl)
                continue
            leaf = None

        if leaf == "ref_need_dest":
            if lead <= 3:
                if _REF_DEST_TITLE_RE.match(rem_stripped):
                    current_block.append(rem + nl)
                    leaf = None
                    continue
                if _REF_DEST_ONLY_RE.match(rem_stripped):
                    current_block.append(rem + nl)
                    leaf = "ref_need_title"
                    continue
            leaf = "paragraph"

        if leaf == "ref_need_title":
            if lead <= 3 and _REF_TITLE_ONLY_RE.match(rem_stripped):
                current_block.append(rem + nl)
                leaf = None
                continue
            leaf = None
            flush_block()

        # Peel new blockquotes and list markers from outer to inner.
        empty_list_line = False
        while True:
            rem = body_line[pos:]
            rem_stripped = rem.lstrip(" ")
            lead = len(rem) - len(rem_stripped)
            if rem_stripped == "":
                empty_list_line = True
                break
            if lead > 3:
                break
            if rem_stripped.startswith(">"):
                flush_block()
                leaf = None
                if containers and containers[-1].kind == "list":
                    containers[-1].has_content = True
                pos += lead + 1
                if pos < len(body_line) and body_line[pos] == " ":
                    pos += 1
                containers.append(_BlockContainer("blockquote"))
                continue
            if re.match(
                r"^(?:-[ \t]*){3,}$|^(?:\*[ \t]*){3,}$|^(?:_[ \t]*){3,}$",
                rem_stripped.strip(),
            ):
                break
            m_list = re.match(r"^([-*+]|[0-9]{1,9}[.)])(?:([ \t]+)(.*)|()())$", rem_stripped)
            if not m_list:
                break
            marker = m_list.group(1)
            spaces = m_list.group(2) or ""
            rest = m_list.group(3) if m_list.group(3) is not None else ""
            if leaf == "paragraph" and (
                rest == "" or ("0" <= marker[0] <= "9" and int(marker[:-1]) != 1)
            ):
                break
            flush_block()
            leaf = None
            if containers and containers[-1].kind == "list":
                containers[-1].has_content = True
            marker_len = len(marker)
            if rest == "":
                pos += lead + marker_len
                containers.append(
                    _BlockContainer("list", content_indent=lead + marker_len + 1, has_content=False)
                )
                empty_list_line = True
                break
            space_count = len(spaces)
            step = marker_len + (1 if space_count >= 5 else space_count)
            pos += lead + step
            containers.append(
                _BlockContainer("list", content_indent=lead + step, has_content=True)
            )

        if empty_list_line:
            flush_block()
            blocks_out.append(nl)
            continue

        if containers and containers[-1].kind == "list":
            containers[-1].has_content = True

        rem = body_line[pos:]
        rem_stripped = rem.lstrip(" ")
        lead = len(rem) - len(rem_stripped)

        if lead <= 3:
            m_fence = re.match(r"^(`{3,}|~{3,})(.*)$", rem_stripped)
            if m_fence and ("`" not in m_fence.group(2) if m_fence.group(1)[0] == "`" else True):
                flush_block()
                fence_char = m_fence.group(1)[0]
                fence_len = len(m_fence.group(1))
                leaf = "fence"
                blocks_out.append(nl)
                continue

        if lead >= 4 and leaf != "paragraph":
            flush_block()
            leaf = "indented_code"
            blocks_out.append(nl)
            continue

        if lead <= 3:
            if rem_stripped.startswith("<!--"):
                flush_block()
                leaf = None
                cleaned_line = re.sub(r"<!--.*?-->", "", rem)
                if "<!--" in cleaned_line:
                    leaf = "html_comment"
                    current_block.append(cleaned_line[: cleaned_line.find("<!--")] + nl)
                else:
                    blocks_out.append(cleaned_line + nl)
                continue

            m_raw = re.match(
                r"^<(pre|script|style|textarea)(?:[\s>]|$)",
                rem_stripped,
                flags=re.IGNORECASE,
            )
            if m_raw:
                flush_block()
                tag_nm = m_raw.group(1).lower()
                leaf = None
                m_close_raw = re.search(rf"</{tag_nm}\s*>", rem, flags=re.IGNORECASE)
                if not m_close_raw:
                    raw_html_close = tag_nm
                    leaf = "raw_html"
                    blocks_out.append(nl)
                else:
                    after_raw = rem[m_close_raw.end() :]
                    media_tail = _extract_html_media_fragment(after_raw)
                    if media_tail:
                        current_block.append(media_tail + nl)
                    else:
                        blocks_out.append(nl)
                continue

            m_html_tag = re.match(r"^</?([A-Za-z][A-Za-z0-9-]*)(?:[\s/>]|$)", rem_stripped)
            is_html_open = bool(
                (
                    m_html_tag
                    and (
                        leaf != "paragraph"
                        or m_html_tag.group(1).lower() in _PARAGRAPH_INTERRUPT_HTML_TAGS
                    )
                )
                or re.match(r"^<![A-Za-z]|^<\?", rem_stripped)
            )
            if is_html_open:
                flush_block()
                leaf = "html_block"
                current_block.append(rem + nl)
                continue

            if re.match(r"^#{1,6}(?:[ \t]+|$)", rem_stripped) or re.match(
                r"^(?:-[ \t]*){3,}$|^(?:\*[ \t]*){3,}$|^(?:_[ \t]*){3,}$",
                rem_stripped.strip(),
            ):
                flush_block()
                leaf = None
                blocks_out.append(rem + nl)
                continue

            if leaf == "paragraph" and re.match(r"^(?:=+|-+)[ \t]*$", rem_stripped):
                leaf = None
                current_block.append(rem + nl)
                flush_block()
                continue

        if leaf is None:
            m_ref_head = _REF_DEF_HEAD_RE.match(rem)
            if m_ref_head:
                after_colon = m_ref_head.group(1).strip()
                if after_colon == "":
                    flush_block()
                    leaf = "ref_need_dest"
                    current_block.append(rem + nl)
                    continue
                if _REF_DEST_TITLE_RE.match(after_colon):
                    flush_block()
                    current_block.append(rem + nl)
                    flush_block()
                    continue
                if _REF_DEST_ONLY_RE.match(after_colon):
                    flush_block()
                    leaf = "ref_need_title"
                    current_block.append(rem + nl)
                    continue

        if leaf != "paragraph":
            flush_block()
        append_paragraph_line(rem, nl)
        leaf = "paragraph"

    flush_block()

    # Blank CommonMark inline code spans within each leaf block before HTML parsing
    cleaned_blocks = [
        re.sub(
            r"(`+)(?!`)([\s\S]*?)(?<!`)\1(?!`)",
            lambda m: re.sub(r"[^\r\n]", " ", m.group(0)),
            blk,
        )
        for blk in blocks_out
    ]
    without_inline_code = "".join(cleaned_blocks)
    without_comments = re.sub(r"<!--[\s\S]*?-->", "", without_inline_code)
    return re.sub(
        r"<(code|pre)\b[^>]*>[\s\S]*?</\1>",
        lambda m: re.sub(r"[^\r\n]", " ", m.group(0)),
        without_comments,
        flags=re.IGNORECASE,
    )


def _find_balanced_bracket(text: str, open_idx: int) -> int:
    depth = 0
    idx = open_idx
    while idx < len(text):
        ch = text[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return idx
        idx += 1
    return -1


def extract_readme_image_urls(rendered_text: str) -> list[str]:
    urls: list[str] = []

    # 1. HTML media tags (<img>, <source>, <video poster>, <object data>, <embed>, <image>)
    for tag_match in re.finditer(
        r"<(?:img|source|video|object|embed|image)\b(?:[^>'\"/]|/[^>]|\"[^\"]*\"|'[^']*')*/?>",
        rendered_text,
        flags=re.IGNORECASE,
    ):
        tag = tag_match.group(0)
        for attr_match in re.finditer(
            r"""\b(src|srcset|poster|data|href|xlink:href)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"']+))""",
            tag,
            flags=re.IGNORECASE,
        ):
            attr_name = attr_match.group(1).lower()
            raw_val = html.unescape(
                attr_match.group(2)
                if attr_match.group(2) is not None
                else (
                    attr_match.group(3)
                    if attr_match.group(3) is not None
                    else (attr_match.group(4) or "")
                )
            ).strip()
            if not raw_val:
                continue
            if attr_name == "srcset":
                for candidate in raw_val.split(","):
                    parts = candidate.strip().split()
                    if parts:
                        urls.append(parts[0])
            else:
                urls.append(raw_val)

    # 2. GFM link reference definitions: [label]: url or [label]: <url>
    no_inline_code = rendered_text
    ref_defs: dict[str, str] = {}
    for ref_match in re.finditer(
        r"^[ ]{0,3}\[([^\^\]]+)\]:[ \t]*(?:\n[ \t]*)?(?:<([^>\n]+)>|([^\s\n]+))",
        no_inline_code,
        flags=re.MULTILINE,
    ):
        key = _normalize_ref_label(ref_match.group(1))
        dest = (ref_match.group(2) or ref_match.group(3) or "").strip()
        if key and dest and key not in ref_defs:
            ref_defs[key] = html.unescape(dest)

    # 3. GFM inline ![alt](dest), full ![alt][ref], collapsed ![alt][], and shortcut ![alt]
    idx = 0
    length = len(no_inline_code)
    while idx < length - 1:
        if no_inline_code[idx] == "\\":
            idx += 2
            continue
        if no_inline_code[idx : idx + 2] == "![":
            close_alt = _find_balanced_bracket(no_inline_code, idx + 1)
            if close_alt != -1:
                alt_text = no_inline_code[idx + 2 : close_alt]
                nxt = close_alt + 1
                if nxt < length and no_inline_code[nxt] == "(":
                    p = nxt + 1
                    while p < length and no_inline_code[p] in " \t\r\n":
                        p += 1
                    if p < length and no_inline_code[p] == "<":
                        end_angle = no_inline_code.find(">", p + 1)
                        if end_angle != -1:
                            urls.append(html.unescape(no_inline_code[p + 1 : end_angle].strip()))
                            close_paren = no_inline_code.find(")", end_angle + 1)
                            idx = (close_paren + 1) if close_paren != -1 else (end_angle + 1)
                            continue
                    elif p < length:
                        paren_depth = 0
                        start_dest = p
                        while p < length:
                            ch = no_inline_code[p]
                            if ch == "\\":
                                p += 2
                                continue
                            if ch == "(":
                                paren_depth += 1
                            elif ch == ")":
                                if paren_depth == 0:
                                    break
                                paren_depth -= 1
                            elif ch in " \t\r\n" and paren_depth == 0:
                                break
                            p += 1
                        dest = no_inline_code[start_dest:p].strip()
                        close_paren = p
                        while close_paren < length and no_inline_code[close_paren] != ")":
                            close_paren += 1
                        if close_paren < length and dest:
                            urls.append(html.unescape(dest))
                            idx = close_paren + 1
                            continue
                elif nxt < length and no_inline_code[nxt] == "[":
                    close_ref = _find_balanced_bracket(no_inline_code, nxt)
                    if close_ref != -1:
                        raw_label = no_inline_code[nxt + 1 : close_ref] or alt_text
                        resolved = ref_defs.get(_normalize_ref_label(raw_label))
                        if resolved:
                            urls.append(resolved)
                        idx = close_ref + 1
                        continue
                else:
                    resolved = ref_defs.get(_normalize_ref_label(alt_text))
                    if resolved:
                        urls.append(resolved)
                        idx = close_alt + 1
                        continue
        idx += 1

    return urls


def classify_github_asset_repo(url: str) -> tuple[str | None, str | None, bool]:
    """Return ((owner/repo) or None, surface_kind or None, is_ephemeral_signed_host)."""
    candidate = "https:" + url if url.startswith("//") else url
    parsed = urllib.parse.urlsplit(candidate)
    host = urllib.parse.unquote(parsed.hostname or "").lower()
    if not host:
        return None, None, False
    if host in EPHEMERAL_GITHUB_HOSTS:
        return None, "ephemeral", True
    segments = [
        urllib.parse.unquote(seg)
        for seg in parsed.path.split("/")
        if seg
    ]
    if host in {"github.com", "www.github.com"} and len(segments) >= 3:
        owner, repo, surface = segments[0], segments[1], segments[2].lower()
        if owner.lower() != "user-attachments" and surface in {
            "releases",
            "raw",
            "blob",
            "assets",
            "archive",
        }:
            return f"{owner}/{repo}", surface, False
    elif host in {"raw.githubusercontent.com", "codeload.github.com"} and len(segments) >= 2:
        return f"{segments[0]}/{segments[1]}", "raw", False
    elif host == "media.githubusercontent.com" and len(segments) >= 3 and segments[0].lower() == "media":
        return f"{segments[1]}/{segments[2]}", "media", False
    return None, None, False


def inspect_readme(
    readme_path: Path,
    repo_visibility: str,
    private_hosts_or_repos: list[str],
    allowed_public_shelves: list[str] | None = None,
) -> dict[str, Any]:
    raw_text = (
        _read_regular_file_bytes(readme_path)
        .decode("utf-8")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    text = _strip_code_and_comments(raw_text)
    errors: list[str] = []
    warnings: list[str] = []
    allowed_shelves = {
        shelf.strip().strip("/").lower()
        for shelf in (allowed_public_shelves or [])
        if shelf and shelf.strip()
    }

    has_picture = bool(
        re.search(r"<picture\b", text, flags=re.IGNORECASE)
        and re.search(r"</picture>", text, flags=re.IGNORECASE)
    )
    has_dark = "prefers-color-scheme: dark" in text.lower()
    has_light = "prefers-color-scheme: light" in text.lower()
    if has_picture and not (has_dark and has_light):
        warnings.append(
            "<picture> present without both prefers-color-scheme: dark and light <source> tags"
        )

    for img_match in re.finditer(
        r"<img\b(?:[^>'\"/]|/[^>]|\"[^\"]*\"|'[^']*')*/?>",
        text,
        flags=re.IGNORECASE,
    ):
        img_tag = img_match.group(0)
        alt_match = re.search(
            r"""\balt\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"'=]+))""",
            img_tag,
            flags=re.IGNORECASE,
        )
        alt_val = html.unescape(
            (
                alt_match.group(1)
                if alt_match and alt_match.group(1) is not None
                else (
                    alt_match.group(2)
                    if alt_match and alt_match.group(2) is not None
                    else (alt_match.group(3) if alt_match else "")
                )
            )
            or ""
        ).strip()
        if not alt_val:
            errors.append(f"<img> tag missing non-empty alt attribute: {img_tag[:80]}")

    urls = extract_readme_image_urls(text)

    for raw_url in urls:
        url = raw_url.strip()
        unquoted_url = urllib.parse.unquote(url)
        if url.startswith(("file://", "/Users/", "/home/")):
            errors.append(f"README references machine-local path: {url}")
        try:
            gh_repo_slug, gh_surface, is_ephemeral = classify_github_asset_repo(url)
        except ValueError:
            errors.append(f"README image URL is not parseable: {url}")
            continue
        if is_ephemeral:
            errors.append(f"README references expiring signed GitHub asset URL: {url}")
        if repo_visibility == "PUBLIC":
            matched_forbidden = False
            for priv in private_hosts_or_repos:
                if priv and (
                    priv.lower() in url.lower() or priv.lower() in unquoted_url.lower()
                ):
                    errors.append(
                        f"PUBLIC README references private asset shelf '{priv}': {url}"
                    )
                    matched_forbidden = True
            if gh_repo_slug and not matched_forbidden:
                if gh_repo_slug.lower() not in allowed_shelves:
                    errors.append(
                        f"PUBLIC README references unverified GitHub asset shelf '{gh_repo_slug}' "
                        f"(verify unauthenticated HTTP 200 and pass --allow-public-shelf {gh_repo_slug}, "
                        f"or use repo-local .github/assets/): {url}"
                    )
        elif (
            repo_visibility == "PRIVATE"
            and gh_repo_slug
            and gh_surface == "releases"
            and gh_repo_slug.lower() not in allowed_shelves
        ):
            errors.append(
                f"PRIVATE README embeds GitHub release URL '{gh_repo_slug}' that fails under "
                f"GitHub's unauthenticated Camo image proxy (use repo-local .github/assets/ for "
                f"embedded README images, or pass --allow-public-shelf {gh_repo_slug} if the shelf is public): {url}"
            )

    return {
        "path": str(readme_path),
        "has_picture": has_picture,
        "has_dark_source": has_dark,
        "has_light_source": has_light,
        "image_ref_count": len(urls),
        "errors": errors,
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify GitHub repository/org banners, social previews, marks, and README markup."
    )
    parser.add_argument("--banner", action="append", default=[], help="16:9 or wide README banner file")
    parser.add_argument("--social", action="append", default=[], help="1280x640 social preview file")
    parser.add_argument("--avatar", action="append", default=[], help="1:1 square avatar/badge file")
    parser.add_argument("--gif", action="append", default=[], help="Animated README mascot GIF (< 1 MiB, 64..800px)")
    parser.add_argument("--mark", action="append", default=[], help="1:1 SVG/PNG mark file")
    parser.add_argument("--readme", type=Path, help="README.md or profile/README.md to audit")
    parser.add_argument(
        "--repo-visibility",
        choices=("PUBLIC", "PRIVATE"),
        default="PUBLIC",
        help="Target repository GitHub visibility (default: PUBLIC)",
    )
    parser.add_argument(
        "--forbid-in-public",
        action="append",
        default=[],
        help="Substring (e.g. private asset repo slug or internal host) forbidden in PUBLIC README image URLs",
    )
    parser.add_argument(
        "--allow-public-shelf",
        action="append",
        default=[],
        help="GitHub <owner/repo> shelf explicitly verified as PUBLIC (unauthenticated HTTP 200) for PUBLIC README release/raw image URLs",
    )
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    return parser


def _validate_regular_stat(path: Path) -> os.stat_result:
    st = os.stat(path)
    if stat.S_ISDIR(st.st_mode):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(path))
    if not stat.S_ISREG(st.st_mode):
        raise OSError(errno.EINVAL, f"Not a regular file: {path}")
    return st


def _read_path_snapshot(
    path: Path,
    cache: dict[Path, bytes | BaseException],
    validated: dict[Path, tuple[Path, os.stat_result]] | None = None,
    key_stats: dict[Path, tuple[int, int]] | None = None,
) -> bytes:
    """Read each resolved path once so repeated references share one snapshot."""
    key = _resolve_regular_target(path)
    spelling = path if path.is_absolute() else Path(os.path.join(os.getcwd(), path))
    expected_stat: os.stat_result | None = None
    if validated is not None:
        if spelling not in validated:
            expected_stat = _validate_regular_stat(path)
            strict_target = _resolve_regular_target(path, strict=True)
            if strict_target != key:
                raise OSError(errno.ELOOP, f"Path resolution changed during read: {path}")
            if key_stats is not None and key in key_stats:
                if (expected_stat.st_dev, expected_stat.st_ino) != key_stats[key]:
                    raise OSError(errno.ELOOP, f"Path target changed during read: {path}")
            validated[spelling] = (key, expected_stat)
        else:
            prev_key, expected_stat = validated[spelling]
            if prev_key != key:
                raise OSError(errno.ELOOP, f"Path target changed during read: {path}")
    else:
        expected_stat = _validate_regular_stat(path)
        strict_target = _resolve_regular_target(path, strict=True)
        if strict_target != key:
            raise OSError(errno.ELOOP, f"Path resolution changed during read: {path}")
    if key not in cache:
        try:
            cache[key] = _read_regular_file_bytes(
                path, resolved=key, expected_stat=expected_stat
            )
            if key_stats is not None and expected_stat is not None:
                key_stats[key] = (expected_stat.st_dev, expected_stat.st_ino)
        except OSError as exc:
            cache[key] = exc
    cached = cache[key]
    if isinstance(cached, BaseException):
        raise cached
    return cached


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    assets: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []
    snapshots: dict[Path, bytes | BaseException] = {}
    validated_paths: dict[Path, tuple[Path, os.stat_result]] = {}
    key_stats: dict[Path, tuple[int, int]] = {}

    for role, paths in (
        ("banner", args.banner),
        ("social", args.social),
        ("avatar", args.avatar),
        ("gif", args.gif),
        ("mark", args.mark),
    ):
        for raw in paths:
            p = Path(raw)
            try:
                data = _read_path_snapshot(p, snapshots, validated_paths, key_stats)
            except (FileNotFoundError, IsADirectoryError):
                errors.append(f"Missing {role} file: {p}")
                continue
            except OSError as exc:
                errors.append(f"{role} ({p}): {exc}")
                continue
            try:
                info = inspect_image(p, data)
                info["role"] = role
                assets.append(info)
                errors.extend(check_role(info, role))
                if role == "gif" and info["bytes"] > 524_288 and info["bytes"] < GITHUB_ONE_MIB:
                    warnings.append(
                        f"gif ({info['path']}) is {info['bytes']} bytes (> 512 KiB); target < 500 KB for fast README autoplay"
                    )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{role} ({p}): {exc}")

    readme_report: dict[str, Any] | None = None
    if args.readme is not None:
        try:
            readme_report = inspect_readme(
                args.readme,
                args.repo_visibility,
                args.forbid_in_public,
                args.allow_public_shelf,
            )
        except (FileNotFoundError, IsADirectoryError):
            errors.append(f"Missing README file: {args.readme}")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"README ({args.readme}): {exc}")
        else:
            errors.extend(readme_report["errors"])
            warnings.extend(readme_report["warnings"])

    payload = {
        "schema": "smoky-github-design.verify.v1",
        "ok": len(errors) == 0,
        "assets": assets,
        "readme": readme_report,
        "warnings": warnings,
        "errors": errors,
    }
    print(json.dumps(payload, indent=2 if args.pretty else None))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
