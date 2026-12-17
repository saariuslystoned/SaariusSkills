#!/usr/bin/env python3
"""Deterministic offline verifier for owner brand assets in Stitch variants.

Reads a ``.stitch/assets.json`` manifest and one or more downloaded variant
HTML files (``stitch download screen --html`` / ``stitch_download_screen``)
and verifies that every required brand slot still uses the supplied asset:
an exact data URI, an approved public URL, or an inline SVG whose normalized
content hashes to the supplied SVG. Flags missing slots, swapped/generated
replacements, and forbidden private-repository URLs.

Exit codes: 0 pass, 1 verification failure, 2 usage/input error.
Standard library only; no network access.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html as html_module
import json
import re
import sys
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "emdash-stitch-brand-assets/v1"
ROLES = frozenset({"hero", "trio", "plugin_logo", "favicon", "logo", "brand_image", "other"})
FORBIDDEN_HOSTS = frozenset({"raw.githubusercontent.com"})
URL_ATTRS = ("src", "href", "xlink:href", "poster", "data")


class InputError(RuntimeError):
    pass


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def decode_data_uri(uri: str) -> bytes | None:
    if not uri.startswith("data:"):
        return None
    header, _, payload = uri[5:].partition(",")
    if not _:
        return None
    if ";base64" in header.lower():
        try:
            return base64.b64decode(re.sub(r"\s+", "", payload), validate=False)
        except Exception:
            return None
    return urllib.parse.unquote_to_bytes(payload)


def normalize_svg(text: str) -> bytes:
    cleaned = re.sub(r"<\?xml[^>]*\?>", "", text)
    cleaned = re.sub(r"""\sdata-brand-slot\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", "", cleaned)
    cleaned = re.sub(r">\s+<", "><", cleaned)
    cleaned = re.sub(r"[ \t\r\n]+", " ", cleaned)
    return cleaned.strip().encode("utf-8")


def _is_svg_uri(uri: str) -> bool:
    return uri.startswith("data:image/svg+xml")


def collect_accepted(node: Any, manifest_dir: Path, out: dict[str, set[str]]) -> None:
    """Collect accepted uris/hashes from an asset or a light/dark variant."""
    if isinstance(node, str):
        value = node.strip()
        if value.startswith(("data:", "http://", "https://")):
            out["uris"].add(value)
            payload = decode_data_uri(value)
            if payload is not None:
                out["hashes"].add(_sha256(payload))
                if _is_svg_uri(value):
                    out["hashes"].add(_sha256(normalize_svg(payload.decode("utf-8", "replace"))))
        return
    if not isinstance(node, dict):
        return
    for key in ("data_uri", "url"):
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            collect_accepted(value.strip(), manifest_dir, out)
    sha = node.get("sha256")
    if isinstance(sha, str) and re.fullmatch(r"[0-9a-fA-F]{64}", sha.strip()):
        out["hashes"].add(sha.strip().lower())
    svg_text = node.get("svg")
    if isinstance(svg_text, str) and "<svg" in svg_text:
        out["hashes"].add(_sha256(normalize_svg(svg_text)))
        out["hashes"].add(_sha256(svg_text.encode("utf-8")))
    path_value = node.get("path")
    if isinstance(path_value, str) and path_value.strip():
        for base in (manifest_dir, manifest_dir.parent, Path.cwd()):
            candidate = base / path_value
            if candidate.is_file():
                data = candidate.read_bytes()
                out["hashes"].add(_sha256(data))
                if candidate.suffix.lower() == ".svg" or b"<svg" in data[:1024]:
                    out["hashes"].add(_sha256(normalize_svg(data.decode("utf-8", "replace"))))
                break
    for variant in ("light", "dark"):
        if variant in node:
            collect_accepted(node[variant], manifest_dir, out)


def load_manifest(path: Path) -> list[dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise InputError(f"cannot read manifest {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"manifest {path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise InputError("manifest must be a JSON object")
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise InputError(f"schema_version must be {SCHEMA_VERSION}")
    assets = raw.get("assets")
    if not isinstance(assets, list) or not assets:
        raise InputError("assets must be a non-empty array")
    manifest_dir = path.resolve().parent
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, asset in enumerate(assets, start=1):
        if not isinstance(asset, dict):
            raise InputError(f"asset {index} must be an object")
        asset_id = asset.get("id")
        if not isinstance(asset_id, str) or not asset_id.strip():
            raise InputError(f"asset {index}.id must be a non-empty string")
        asset_id = asset_id.strip()
        if asset_id in seen:
            raise InputError(f"duplicate asset id: {asset_id}")
        seen.add(asset_id)
        role = asset.get("role", "other")
        if role not in ROLES:
            raise InputError(f"asset {asset_id}.role must be one of {sorted(ROLES)}, got {role!r}")
        slot = asset.get("slot", asset_id)
        if not isinstance(slot, str) or not slot.strip():
            raise InputError(f"asset {asset_id}.slot must be a non-empty string")
        accepted: dict[str, set[str]] = {"uris": set(), "hashes": set()}
        collect_accepted(asset, manifest_dir, accepted)
        if not accepted["uris"] and not accepted["hashes"]:
            raise InputError(
                f"asset {asset_id} declares no verifiable data_uri, url, svg, sha256, or readable path"
            )
        parsed.append(
            {
                "id": asset_id,
                "role": role,
                "slot": slot.strip(),
                "required": asset.get("required", True) is not False,
                "uris": accepted["uris"],
                "hashes": accepted["hashes"],
            }
        )
    return parsed


def _srcset_uris(value: str) -> list[str]:
    parts = re.split(r",\s+(?=(?:https?:|data:|/|\.))", value.strip())
    return [part.strip().split()[0] for part in parts if part.strip()]


class SlotCollector(HTMLParser):
    """Collect data-brand-slot elements with their descendant media."""

    VOID = frozenset({"img", "source", "link", "meta", "br", "hr", "input", "use", "image"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.slots: list[dict[str, Any]] = []
        self.all_uris: list[str] = []
        self.inline_svgs: list[str] = []
        self._stack: list[dict[str, Any]] = []
        self._svg_depth = 0
        self._svg_buf: list[str] = []
        self._self_closing = False

    def _record_uri(self, value: str | None) -> None:
        if value:
            self.all_uris.append(html_module.unescape(value).strip())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k.lower(): (v or "") for k, v in attrs}
        raw = self.get_starttag_text() or f"<{tag}>"
        if tag == "svg" or self._svg_depth:
            self._svg_buf.append(raw)
            if tag == "svg":
                self._svg_depth += 1
        for name in URL_ATTRS:
            self._record_uri(attr.get(name))
        if attr.get("srcset"):
            for uri in _srcset_uris(attr["srcset"]):
                self._record_uri(uri)
        style = attr.get("style", "")
        for match in re.finditer(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", style):
            self._record_uri(match.group(1))
        slot_id = attr.get("data-brand-slot", "").strip()
        entry: dict[str, Any] | None = None
        if slot_id:
            entry = {"slot": slot_id, "tag": tag, "uris": [], "svgs": []}
            self.slots.append(entry)
        # Media on the slot element itself or any open slot ancestor counts.
        targets = [item["slot_entry"] for item in self._stack if item.get("slot_entry")]
        if entry is not None:
            targets.append(entry)
        if targets:
            uris: list[str] = []
            for name in URL_ATTRS:
                if attr.get(name):
                    uris.append(html_module.unescape(attr[name]).strip())
            if attr.get("srcset"):
                uris.extend(_srcset_uris(attr["srcset"]))
            for match in re.finditer(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", style):
                uris.append(match.group(1).strip())
            for target in targets:
                target["uris"].extend(uris)
        if tag not in self.VOID:
            self._stack.append({"tag": tag, "slot_entry": entry})

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self._self_closing = True
        try:
            self.handle_endtag(tag)
        finally:
            self._self_closing = False

    def handle_data(self, data: str) -> None:
        if self._svg_depth:
            self._svg_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._svg_depth:
            if not self._self_closing:
                self._svg_buf.append(f"</{tag}>")
            if tag == "svg":
                self._svg_depth -= 1
                if self._svg_depth == 0:
                    svg_text = "".join(self._svg_buf)
                    self.inline_svgs.append(svg_text)
                    for item in self._stack:
                        if item.get("slot_entry"):
                            item["slot_entry"]["svgs"].append(svg_text)
                    self._svg_buf = []
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx]["tag"] == tag:
                del self._stack[idx:]
                break


def _uri_matches(uri: str, asset: dict[str, Any]) -> bool:
    if uri in asset["uris"]:
        return True
    payload = decode_data_uri(uri)
    if payload is not None:
        if _sha256(payload) in asset["hashes"]:
            return True
        if _is_svg_uri(uri) and _sha256(normalize_svg(payload.decode("utf-8", "replace"))) in asset["hashes"]:
            return True
    return False


def _svg_matches(svg_text: str, asset: dict[str, Any]) -> bool:
    if _sha256(normalize_svg(svg_text)) in asset["hashes"]:
        return True
    if _sha256(svg_text.encode("utf-8")) in asset["hashes"]:
        return True
    for match in re.finditer(r"""(?:href|xlink:href)\s*=\s*(?:"([^"]*)"|'([^']*)')""", svg_text):
        uri = html_module.unescape(match.group(1) or match.group(2) or "").strip()
        if uri and _uri_matches(uri, asset):
            return True
    return False


def _is_forbidden(uri: str, approved: set[str]) -> str | None:
    if uri in approved:
        return None
    lowered = uri.lower()
    for host in FORBIDDEN_HOSTS:
        if host in lowered:
            return f"private-repository URL ({host}) is not an approved public URL"
    if re.search(r"https?://(?:www\.)?github\.com/[^/]+/[^/]+/(?:blob|raw)/", lowered):
        return "private-repository URL (github.com blob/raw) is not an approved public URL"
    return None


def _short(value: str, limit: int = 120) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def verify_file(path: Path, assets: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise InputError(f"cannot read HTML file {path}: {exc}") from exc
    collector = SlotCollector()
    collector.feed(text)
    collector.close()
    approved: set[str] = set()
    for asset in assets:
        approved.update(asset["uris"])
    failures: list[dict[str, str]] = []
    checks: list[dict[str, str]] = []

    def fail(slot: str, reason: str, detail: str) -> None:
        failures.append({"file": str(path), "slot": slot, "reason": reason, "detail": detail})

    # Forbidden private-repository URLs anywhere a browser would fetch them,
    # plus any remaining raw occurrence in markup (style blocks, srcset text).
    candidate_uris = list(collector.all_uris)
    candidate_uris.extend(re.findall(r"https?://raw\.githubusercontent\.com[^\s'\"<>()]+", text))
    candidate_uris.extend(re.findall(r"https?://(?:www\.)?github\.com/[^/\s'\"]+/[^/\s'\"]+/(?:blob|raw)/[^\s'\"<>()]+", text))
    seen_forbidden: set[str] = set()
    for uri in candidate_uris:
        reason = _is_forbidden(uri, approved)
        if reason and uri not in seen_forbidden:
            seen_forbidden.add(uri)
            fail("", "forbidden-private-url", f"{reason}: {_short(uri)}")

    for asset in assets:
        if not asset["required"]:
            continue
        slot = asset["slot"]
        entries = [entry for entry in collector.slots if entry["slot"] == slot]
        if not entries:
            if any(_uri_matches(uri, asset) for uri in collector.all_uris) or any(
                _svg_matches(svg, asset) for svg in collector.inline_svgs
            ):
                checks.append({"slot": slot, "asset": asset["id"], "status": "pass", "detail": "declared asset present without slot marker"})
            else:
                fail(slot, "missing-slot", f"required brand slot '{slot}' (asset '{asset['id']}') not found and declared asset not present")
                checks.append({"slot": slot, "asset": asset["id"], "status": "fail", "detail": "missing-slot"})
            continue
        for entry in entries:
            if any(_uri_matches(uri, asset) for uri in entry["uris"]) or any(
                _svg_matches(svg, asset) for svg in entry["svgs"]
            ):
                checks.append({"slot": slot, "asset": asset["id"], "status": "pass", "detail": "supplied asset preserved"})
            elif not entry["uris"] and not entry["svgs"]:
                fail(slot, "missing-slot", f"brand slot '{slot}' (asset '{asset['id']}') is empty: no <img>, <svg>, or asset URL")
                checks.append({"slot": slot, "asset": asset["id"], "status": "fail", "detail": "missing-slot"})
            else:
                found = entry["uris"][0] if entry["uris"] else _short(re.sub(r"\s+", " ", entry["svgs"][0]))
                fail(slot, "swapped-asset", f"brand slot '{slot}' (asset '{asset['id']}') does not use the supplied asset; found: {_short(found)}")
                checks.append({"slot": slot, "asset": asset["id"], "status": "fail", "detail": "swapped-asset"})
    return {"file": str(path), "ok": not failures, "checks": checks, "failures": failures}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="Path to .stitch/assets.json")
    parser.add_argument("--json", action="store_true", help="Emit a JSON report")
    parser.add_argument("html", nargs="+", help="Downloaded variant HTML file(s)")
    args = parser.parse_args(argv)
    try:
        assets = load_manifest(Path(args.manifest))
        results = [verify_file(Path(name), assets) for name in args.html]
    except InputError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2
    failures = [failure for result in results for failure in result["failures"]]
    report = {"ok": not failures, "manifest": args.manifest, "files": results, "failures": failures}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for result in results:
            status = "PASS" if result["ok"] else "FAIL"
            print(f"{status} {result['file']}")
            for check in result["checks"]:
                print(f"  {check['status']}: slot '{check['slot']}' asset '{check['asset']}' - {check['detail']}")
        for failure in failures:
            slot = f" slot '{failure['slot']}'" if failure["slot"] else ""
            print(f"FAIL {failure['file']}{slot} [{failure['reason']}] {failure['detail']}", file=sys.stderr)
        print(f"{'PASS' if report['ok'] else 'FAIL'}: {len(results)} file(s), {len(failures)} failure(s)")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

