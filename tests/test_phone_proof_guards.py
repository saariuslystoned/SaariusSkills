"""Guards for phone-proof parsing, capture writes, and device cleanup."""

from __future__ import annotations

import importlib.util
import json
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "phone-proof" / "scripts" / "phone_proof.py"
SPEC = importlib.util.spec_from_file_location("phone_proof_guards", SCRIPT)
assert SPEC and SPEC.loader
phone_proof = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(phone_proof)


def png_chunk(kind: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(payload, zlib.crc32(kind))
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", crc & 0xFFFFFFFF)
    )


def valid_png(width: int = 8, height: int = 8) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        phone_proof.PNG_SIGNATURE
        + png_chunk(b"IHDR", ihdr)
        + png_chunk(b"IDAT", b"x")
        + png_chunk(b"IEND", b"")
    )


ADB_TEMPLATE = """#!/usr/bin/env python3
import pathlib
import sys

args = sys.argv[1:]
if args[:2] == ["-s", "TARGET-1"]:
    args = args[2:]
if args == ["devices", "-l"]:
    print("List of devices attached")
    print("TARGET-1 device product:test model:Pixel_Test device:test")
elif args == ["shell", "getprop", "ro.product.model"]:
    print("Pixel Test")
elif args == ["shell", "dumpsys", "SurfaceFlinger", "--display-id"]:
    print('Display 4619827000000000000 (HWC display 0): port=0 displayName="test"')
elif args == ["shell", "dumpsys", "display"]:
    print("DisplayViewport{type=INTERNAL, valid=true, isActive=true, displayId=0, uniqueId='local:4619827000000000000'}")
elif args == ["exec-out", "screencap", "-p", "-d", "4619827000000000000"]:
    sys.stdout.buffer.write(pathlib.Path(sys.argv[0]).with_name("fixture.png").read_bytes())
elif args == ["shell", "uiautomator", "dump", "/data/local/tmp/phone_proof_a11y.xml"]:
    print("UI hierarchy dumped to: /data/local/tmp/phone_proof_a11y.xml")
elif args == ["exec-out", "cat", "/data/local/tmp/phone_proof_a11y.xml"]:
    sys.stdout.buffer.write(b'<hierarchy><node text="visible" /></hierarchy>')
elif args == ["shell", "rm", "-f", "/data/local/tmp/phone_proof_a11y.xml"]:
    raise SystemExit(RM_CODE)
else:
    print("unexpected args: " + " ".join(args), file=sys.stderr)
    raise SystemExit(9)
"""


def write_fake_adb(directory: Path, *, rm_code: int = 0) -> Path:
    (directory / "fixture.png").write_bytes(valid_png())
    adb = directory / "adb"
    adb.write_text(ADB_TEMPLATE.replace("RM_CODE", str(rm_code)), encoding="utf-8")
    adb.chmod(adb.stat().st_mode | stat.S_IXUSR)
    return adb


class PhoneProofGuardTests(unittest.TestCase):
    def test_trailing_bytes_after_iend_are_rejected(self) -> None:
        with self.assertRaises(phone_proof.PhoneProofError) as raised:
            phone_proof.inspect_png(valid_png() + b"WARNING\n")
        self.assertEqual(raised.exception.code, "CAPTURE_MALFORMED_PNG")

    def test_chunk_crc_mismatch_is_rejected(self) -> None:
        data = bytearray(valid_png())
        data[40] ^= 0x01
        with self.assertRaises(phone_proof.PhoneProofError) as raised:
            phone_proof.inspect_png(bytes(data))
        self.assertEqual(raised.exception.code, "CAPTURE_MALFORMED_PNG")

    def test_iend_letters_without_a_terminal_chunk_are_rejected(self) -> None:
        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        forged = phone_proof.PNG_SIGNATURE + png_chunk(b"IHDR", ihdr) + b"IEND" + b"\x00" * 8
        with self.assertRaises(phone_proof.PhoneProofError) as raised:
            phone_proof.inspect_png(forged)
        self.assertEqual(raised.exception.code, "CAPTURE_MALFORMED_PNG")

    def test_ancillary_chunk_before_terminal_iend_stays_valid(self) -> None:
        ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
        data = (
            phone_proof.PNG_SIGNATURE
            + png_chunk(b"IHDR", ihdr)
            + png_chunk(b"IDAT", b"x")
            + png_chunk(b"tEXt", b"Comment\x00hi")
            + png_chunk(b"IEND", b"")
        )
        report = phone_proof.inspect_png(data)
        self.assertEqual(report["width"], 2)
        self.assertEqual(report["height"], 2)
        self.assertTrue(report["png_valid"])

    def test_regex_fallback_ignores_comment_text(self) -> None:
        xml_text = '<hierarchy><!-- <node text="hidden"/> --><'
        result = phone_proof.parse_a11y_tree(xml_text)
        self.assertEqual(result["parser"], "regex-fallback")
        self.assertEqual(result["texts"], [])
        self.assertEqual(result["node_count"], 0)

    def test_regex_fallback_still_reads_malformed_node_text(self) -> None:
        xml_text = (
            '<hierarchy><node text="line1&#10;line2" bounds="[0,0][1,1]" '
            "<node text='single delim' bounds=\"[0,0][1,1]\"/></hierarchy>"
        )
        result = phone_proof.parse_a11y_tree(xml_text)
        self.assertEqual(result["parser"], "regex-fallback")
        self.assertIn("line1\nline2", result["texts"])
        self.assertIn("single delim", result["texts"])

    def test_capture_does_not_follow_a_symlink_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            adb = write_fake_adb(temp)
            secret = temp / "secret.bin"
            secret.write_bytes(b"SECRET-DATA")
            output = temp / "shot.png"
            output.symlink_to(secret)
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--adb",
                    str(adb),
                    "--serial",
                    "TARGET-1",
                    "capture",
                    "--output",
                    str(output),
                    "--min-bytes",
                    "0",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertEqual(secret.read_bytes(), b"SECRET-DATA")
            self.assertTrue(output.is_symlink())

    def test_capture_does_not_follow_a_directory_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            adb = write_fake_adb(temp)
            outside = temp / "outside"
            outside.mkdir()
            linkdir = temp / "linkdir"
            linkdir.symlink_to(outside, target_is_directory=True)
            output = linkdir / "cap.png"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--adb",
                    str(adb),
                    "--serial",
                    "TARGET-1",
                    "capture",
                    "--output",
                    str(output),
                    "--min-bytes",
                    "0",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertFalse((outside / "cap.png").exists())

    def test_tree_cleanup_failure_is_not_success(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            adb = write_fake_adb(temp, rm_code=1)
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--adb",
                    str(adb),
                    "--serial",
                    "TARGET-1",
                    "tree",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 3, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["result"], "ok")
            self.assertIn("visible", payload["tree"]["texts"])
            self.assertFalse(payload["tree"]["device_temp_removed"])


if __name__ == "__main__":
    unittest.main()
