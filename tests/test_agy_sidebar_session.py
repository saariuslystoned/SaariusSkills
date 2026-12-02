"""Hermetic unit tests for skills/agy-sidebar-session/scripts/agy-session.py."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HELPER_PATH = ROOT / "skills" / "agy-sidebar-session" / "scripts" / "agy-session.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("agy_session", HELPER_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AgySessionUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_module()

    def test_host_position_before_and_after_subcommand(self) -> None:
        parser = self.mod.build_parser()
        ns_before = parser.parse_args(["--host", "devbox", "new", "--prompt", "hi"])
        ns_after = parser.parse_args(["new", "--host", "devbox", "--prompt", "hi"])
        ns_local = parser.parse_args(["new", "--prompt", "hi"])
        self.assertEqual(ns_before.host, "devbox")
        self.assertEqual(ns_after.host, "devbox")
        self.assertIsNone(ns_local.host)

    def test_validate_host_rejects_option_injection_and_metacharacters(self) -> None:
        self.assertEqual(self.mod._validate_host("devbox-01"), "devbox-01")
        self.assertEqual(self.mod._validate_host("user@100.64.0.1"), "user@100.64.0.1")
        for bad in (
            "",
            "   ",
            "-oProxyCommand=evil",
            "devbox; rm -rf /",
            "devbox && whoami",
            "dev box",
            "$(whoami)",
            "devbox\nnewline",
        ):
            with self.assertRaises(RuntimeError, msg=f"should reject {bad!r}"):
                self.mod._validate_host(bad)

    def test_config_roundtrip_and_env_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "nested" / "config.json"
            with mock.patch.dict(os.environ, {}, clear=False):
                for key in ("AGY_DEFAULT_PROJECT", "AGY_FLEET_HOSTS", "AGY_SSH_TIMEOUT"):
                    os.environ.pop(key, None)
                saved = self.mod.save_config(
                    {
                        "default_project": "core-app",
                        "hosts": ["local", "node-a", "node-b"],
                        "ssh_timeout": 12,
                    },
                    str(cfg_path),
                )
                self.assertTrue(cfg_path.is_file())
                self.assertEqual(saved["default_project"], "core-app")
                self.assertEqual(saved["hosts"], ["local", "node-a", "node-b"])
                self.assertEqual(saved["ssh_timeout"], 12)

                with mock.patch.dict(
                    os.environ,
                    {
                        "AGY_DEFAULT_PROJECT": "override-proj",
                        "AGY_FLEET_HOSTS": "local,node-c",
                        "AGY_SSH_TIMEOUT": "7",
                    },
                ):
                    loaded = self.mod.load_config(str(cfg_path))
                    self.assertEqual(loaded["default_project"], "override-proj")
                    self.assertEqual(loaded["hosts"], ["local", "node-c"])
                    self.assertEqual(loaded["ssh_timeout"], 7)

    def test_build_remote_args_propagates_default_project_and_reads_prompt_file(self) -> None:
        parser = self.mod.build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            prompt_file = Path(tmp) / "handoff.md"
            prompt_file.write_text("Line 1\nLine 2 with 'quotes' & $vars", encoding="utf-8")

            ns = parser.parse_args(
                [
                    "--host",
                    "node-a",
                    "new",
                    "--title",
                    "Remote Task",
                    "--model",
                    "opus",
                    "--prompt-file",
                    str(prompt_file),
                    "--wait",
                    "--timeout-seconds",
                    "180",
                ]
            )
            remote_args, timeout_hint = self.mod._build_remote_args(ns, "core-app")
            self.assertEqual(
                remote_args,
                [
                    "new",
                    "--project",
                    "core-app",
                    "--title",
                    "Remote Task",
                    "--model",
                    "opus",
                    "--prompt",
                    "Line 1\nLine 2 with 'quotes' & $vars",
                    "--wait",
                    "--timeout-seconds",
                    "180",
                ],
            )
            self.assertGreaterEqual(timeout_hint, 210)

            ns_auto = parser.parse_args(
                ["--host", "node-a", "new", "--project", "auto", "--prompt", "hi"]
            )
            args_auto, _ = self.mod._build_remote_args(ns_auto, "core-app")
            self.assertNotIn("--project", args_auto)

    def test_extract_last_planner_reply(self) -> None:
        md = (
            "# Chat Conversation\n\n"
            "### User Input\n\nFirst\n\n"
            "### Planner Response\n\nFirst answer.\n\n"
            "### User Input\n\nSecond\n\n"
            "### Planner Response\n\nFinal answer line 1.\nLine 2.\n"
        )
        count, reply = self.mod.extract_last_planner_reply(md)
        self.assertEqual(count, 2)
        self.assertEqual(reply, "Final answer line 1.\nLine 2.")
        self.assertEqual(self.mod.extract_last_planner_reply("no response yet"), (0, None))

    def test_summarize_quota(self) -> None:
        raw = {
            "response": {
                "groups": [
                    {
                        "displayName": "Gemini Models",
                        "buckets": [
                            {
                                "bucketId": "gemini-weekly",
                                "window": "weekly",
                                "remainingFraction": 0.9524,
                                "resetTime": "2026-12-08T00:00:00Z",
                            }
                        ],
                    },
                    {
                        "displayName": "Claude and GPT models",
                        "buckets": [
                            {
                                "bucketId": "3p-weekly",
                                "window": "weekly",
                                "remainingFraction": 0,
                                "disabled": True,
                            }
                        ],
                    },
                ]
            }
        }
        summary = self.mod.summarize_quota(raw)
        self.assertEqual(summary["gemini-weekly"]["remainingPct"], 95.2)
        self.assertEqual(summary["3p-weekly"]["remainingPct"], 0.0)
        self.assertTrue(summary["3p-weekly"]["disabled"])

    def test_model_aliases(self) -> None:
        expected = {
            # Orchestrators
            "orchestrator-neon": "gemini-pro-orchestrator-neon",
            "orch-neon": "gemini-pro-orchestrator-neon",
            "neon-orchestrator": "gemini-pro-orchestrator-neon",
            "orchestrator": "gemini-pro-orchestrator",
            "orchestrator-carbon": "gemini-pro-orchestrator",
            "orch-carbon": "gemini-pro-orchestrator",
            "carbon-orchestrator": "gemini-pro-orchestrator",
            "orchestrator-argon": "gemini-pro-orchestrator-argon",
            "orch-argon": "gemini-pro-orchestrator-argon",
            "argon-orchestrator": "gemini-pro-orchestrator-argon",
            # Gemini 4 tiers
            "neon": "gemini-4-neon-high",
            "neon-high": "gemini-4-neon-high",
            "neon-xhigh": "gemini-4-neon-xhigh",
            "neon-medium": "gemini-4-neon-medium",
            "neon-low": "gemini-4-neon-low",
            "hydrogen": "gemini-4-hydrogen-high",
            "hydrogen-high": "gemini-4-hydrogen-high",
            "hydrogen-xhigh": "gemini-4-hydrogen-xhigh",
            "hydrogen-medium": "gemini-4-hydrogen-medium",
            "hydrogen-low": "gemini-4-hydrogen-low",
            "carbon": "gemini-4-carbon-high",
            "carbon-high": "gemini-4-carbon-high",
            "carbon-medium": "gemini-4-carbon-medium",
            "carbon-low": "gemini-4-carbon-low",
            "argon": "gemini-4-argon-high",
            "argon-high": "gemini-4-argon-high",
            "argon-medium": "gemini-4-argon-medium",
            "argon-low": "gemini-4-argon-low",
            # Existing Claude aliases & passthrough tiers/exact IDs
            "opus": "claude-opus-5-5-high",
            "sonnet-medium": "claude-sonnet-5-5-medium",
            "pro": "pro",
            "flash": "flash",
            "flash_lite": "flash_lite",
            "gemini-4-neon-high": "gemini-4-neon-high",
        }
        for alias, target in expected.items():
            self.assertEqual(self.mod.resolve_model_id(alias), target, alias)
        self.assertEqual(self.mod.resolve_model_id("  ORCH-NEON  "), "gemini-pro-orchestrator-neon")
        self.assertIsNone(self.mod.resolve_model_id("   "))

    def test_swarm_tiered_prompt_idempotency_and_policy_contents(self) -> None:
        plain = self.mod.build_swarm_tiered_prompt("Ship feature X")
        self.assertTrue(plain.startswith("/swarm [Swarm 3-Tier Policy]\n"))
        self.assertIn('model:"gemini-4-hydrogen-high"', plain)
        self.assertIn('workspace:"share"', plain)
        self.assertIn('model:"gemini-4-neon-high"', plain)
        self.assertIn('swarm{action:"model", name:"<worker>", model:"gemini-4-neon-high"}', plain)
        self.assertTrue(plain.endswith("\n\nShip feature X"))

        # Leading /swarm prefix (with space or newline) is not duplicated.
        self.assertEqual(self.mod.build_swarm_tiered_prompt("/swarm Ship feature X"), plain)
        self.assertEqual(self.mod.build_swarm_tiered_prompt("  /swarm\n  Ship feature X"), plain)
        # Re-wrapping an already-rendered policy prompt is idempotent.
        self.assertEqual(self.mod.build_swarm_tiered_prompt(plain), plain)
        # Non-boundary /swarm-foo is preserved as task text.
        non_prefix = self.mod.build_swarm_tiered_prompt("/swarm-helper verify")
        self.assertTrue(non_prefix.startswith("/swarm [Swarm 3-Tier Policy]\n"))
        self.assertTrue(non_prefix.endswith("\n\n/swarm-helper verify"))

    def test_swarm_tiered_model_defaults_overrides_and_validation(self) -> None:
        parser = self.mod.build_parser()

        ns_default = parser.parse_args(["new", "--swarm-tiered", "--prompt", "Task A"])
        prep_default = self.mod.prepare_new_request(ns_default)
        self.assertEqual(prep_default["model"], "gemini-pro-orchestrator-neon")
        self.assertEqual(
            prep_default["swarm_config"],
            {
                "coordinatorModel": "gemini-pro-orchestrator-neon",
                "authorModel": "gemini-4-hydrogen-high",
                "verifierModel": "gemini-4-neon-high",
            },
        )

        # --swarm-tiered --swarm-xhigh and standalone --swarm-xhigh default to neon-xhigh.
        for argv in (
            ["new", "--swarm-tiered", "--swarm-xhigh", "--prompt", "Task B"],
            ["new", "--swarm-xhigh", "--prompt", "Task B"],
        ):
            prep_xhigh = self.mod.prepare_new_request(parser.parse_args(argv))
            self.assertEqual(prep_xhigh["model"], "gemini-4-neon-xhigh")
            self.assertTrue(prep_xhigh["swarm_tiered"])

        # Explicit --model takes precedence over --swarm-tiered and --swarm-xhigh.
        ns_override = parser.parse_args(
            [
                "new",
                "--swarm-tiered",
                "--swarm-xhigh",
                "--model",
                "opus",
                "--swarm-author-model",
                "carbon",
                "--swarm-verifier-model",
                "neon-xhigh",
                "--prompt",
                "Task C",
            ]
        )
        prep_override = self.mod.prepare_new_request(ns_override)
        self.assertEqual(prep_override["model"], "claude-opus-5-5-high")
        self.assertEqual(prep_override["swarm_config"]["authorModel"], "gemini-4-carbon-high")
        self.assertEqual(prep_override["swarm_config"]["verifierModel"], "gemini-4-neon-xhigh")
        self.assertIn('model:"gemini-4-carbon-high"', prep_override["prompt"])
        self.assertIn('model:"gemini-4-neon-xhigh"', prep_override["prompt"])

        # Worker model overrides without --swarm-tiered/--swarm-xhigh fail fast.
        with self.assertRaises(RuntimeError):
            self.mod.prepare_new_request(
                parser.parse_args(["new", "--swarm-author-model", "carbon", "--prompt", "Task D"])
            )
        with self.assertRaises(RuntimeError):
            self.mod.prepare_new_request(
                parser.parse_args(
                    ["new", "--swarm-tiered", "--swarm-verifier-model", "  ", "--prompt", "Task E"]
                )
            )

    def test_dry_run_local_and_remote_without_live_daemon_or_ssh(self) -> None:
        cfg = {
            "path": "/tmp/cfg.json",
            "exists": False,
            "default_project": "core-app",
            "hosts": ["local"],
            "ssh_timeout": 10,
        }
        with (
            mock.patch.object(self.mod, "load_config", return_value=cfg),
            mock.patch.object(self.mod, "run_agentapi", side_effect=AssertionError("must not run")),
            mock.patch.object(self.mod, "list_projects", side_effect=AssertionError("must not run")),
            mock.patch.object(self.mod, "run_remote", side_effect=AssertionError("must not ssh")),
        ):
            buf_local = io.StringIO()
            with contextlib.redirect_stdout(buf_local):
                rc_local = self.mod.main(
                    ["new", "--swarm-tiered", "--title", "Dry Local", "--prompt", "Build Y", "--dry-run"]
                )
            self.assertEqual(rc_local, 0)
            out_local = json.loads(buf_local.getvalue())
            self.assertTrue(out_local["dryRun"])
            self.assertEqual(out_local["host"], "local")
            self.assertEqual(out_local["project"], "core-app")
            self.assertEqual(out_local["model"], "gemini-pro-orchestrator-neon")
            self.assertTrue(out_local["swarmTiered"])
            self.assertIn("--model=gemini-pro-orchestrator-neon", out_local["agentapiArgs"])
            self.assertTrue(out_local["prompt"].startswith("/swarm [Swarm 3-Tier Policy]\n"))

            buf_remote = io.StringIO()
            with contextlib.redirect_stdout(buf_remote):
                rc_remote = self.mod.main(
                    [
                        "--host",
                        "node-a",
                        "new",
                        "--swarm-tiered",
                        "--swarm-xhigh",
                        "--prompt",
                        "/swarm Build Z",
                        "--dry-run",
                    ]
                )
            self.assertEqual(rc_remote, 0)
            out_remote = json.loads(buf_remote.getvalue())
            self.assertTrue(out_remote["dryRun"])
            self.assertEqual(out_remote["host"], "node-a")
            self.assertEqual(out_remote["model"], "gemini-4-neon-xhigh")
            self.assertIn("--model", out_remote["remoteArgs"])
            self.assertIn("gemini-4-neon-xhigh", out_remote["remoteArgs"])
            self.assertNotIn("--swarm-tiered", out_remote["remoteArgs"])
            self.assertNotIn("--dry-run", out_remote["remoteArgs"])
            prompt_idx = out_remote["remoteArgs"].index("--prompt")
            self.assertEqual(out_remote["remoteArgs"][prompt_idx + 1].count("/swarm "), 1)

            # Even in dry-run, invalid remote hosts are rejected.
            with self.assertRaises(RuntimeError):
                self.mod.main(["--host=-oBadOption", "new", "--prompt", "x", "--dry-run"])

    def test_new_with_wait_uses_default_project_and_collects_reply(self) -> None:
        projects = [{"id": "proj-uuid-1", "name": "core-app", "folders": []}]
        new_result = {
            "response": {
                "newConversation": {
                    "conversationId": "conv-123",
                    "prompt": "ping",
                }
            }
        }
        md_result = {
            "markdown": "### User Input\n\nping\n\n### Planner Response\n\npong from host\n"
        }

        def fake_call_rpc(method: str, payload=None, timeout: int = 30):
            if method == "WaitForConversationFullyIdle":
                self.assertEqual(payload, {"conversationId": "conv-123"})
                return {}
            if method == "ConvertTrajectoryToMarkdown":
                return md_result
            raise AssertionError(f"Unexpected RPC {method}")

        with (
            mock.patch.object(self.mod, "list_projects", return_value=projects),
            mock.patch.object(self.mod, "run_agentapi", return_value=new_result) as mock_api,
            mock.patch.object(self.mod, "call_rpc", side_effect=fake_call_rpc),
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                parser = self.mod.build_parser()
                ns = parser.parse_args(
                    ["new", "--title", "Ping", "--model", "opus", "--prompt", "ping", "--wait"]
                )
                rc = self.mod.cmd_new(ns, {"default_project": "core-app"})

        self.assertEqual(rc, 0)
        mock_api.assert_called_once_with(
            ["new-conversation", "--title=Ping", "--model=claude-opus-5-5-high", "ping"],
            project_id="proj-uuid-1",
        )
        out = json.loads(buf.getvalue())
        self.assertTrue(out["ok"])
        self.assertEqual(out["conversationId"], "conv-123")
        self.assertEqual(out["wait"]["status"], "idle")
        self.assertEqual(out["wait"]["reply"], "pong from host")
        self.assertNotIn("markdown", out["wait"])

    def test_remote_dispatch_uses_strict_ssh_and_streams_script(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["ssh"], returncode=0, stdout='{"ok": true}\n', stderr=""
        )
        with (
            mock.patch.object(self.mod, "load_config", return_value={
                "path": "/tmp/cfg.json",
                "exists": False,
                "default_project": "core-app",
                "hosts": ["local"],
                "ssh_timeout": 9,
            }),
            mock.patch.object(self.mod.subprocess, "run", return_value=completed) as mock_run,
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = self.mod.main(
                    ["--host", "node-a", "new", "--prompt", "hello world", "--wait"]
                )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue()), {"ok": True})
        cmd = mock_run.call_args.args[0]
        self.assertEqual(cmd[0], "ssh")
        self.assertIn("BatchMode=yes", cmd)
        self.assertIn("StrictHostKeyChecking=yes", cmd)
        self.assertIn("ConnectTimeout=9", cmd)
        self.assertIn("--", cmd)
        self.assertEqual(cmd[cmd.index("--") + 1], "node-a")
        remote_cmd = cmd[-1]
        self.assertIn("python3 - new --project core-app --prompt 'hello world' --wait", remote_cmd)
        self.assertIn("def build_parser()", mock_run.call_args.kwargs["input"])

    def test_fleet_isolates_offline_hosts(self) -> None:
        def fake_probe(host: str, default_project: str | None, ssh_timeout: int):
            if host == "local":
                return {
                    "host": "local",
                    "ok": True,
                    "hostname": "local-box",
                    "hasDefaultProject": True,
                    "projectCount": 2,
                    "projects": ["core-app", "default-cli-project"],
                    "quota": {"gemini-5h": {"remainingPct": 88.0}},
                }
            return {"host": host, "ok": False, "error": "daemon not running"}

        with mock.patch.object(self.mod, "_probe_host_status", side_effect=fake_probe):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                parser = self.mod.build_parser()
                ns = parser.parse_args(["fleet", "--hosts", "local,offline-node"])
                rc = self.mod.cmd_fleet(
                    ns, {"default_project": "core-app", "hosts": ["local"], "ssh_timeout": 10}
                )
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(len(out["hosts"]), 2)
        self.assertTrue(out["hosts"][0]["ok"])
        self.assertFalse(out["hosts"][1]["ok"])

    def test_send_with_wait_collects_latest_reply(self) -> None:
        calls = {"md": 0}

        def fake_call_rpc(method: str, payload=None, timeout: int = 30):
            if method == "ConvertTrajectoryToMarkdown":
                calls["md"] += 1
                if calls["md"] == 1:
                    return {"markdown": "### Planner Response\n\nold reply\n"}
                return {
                    "markdown": (
                        "### Planner Response\n\nold reply\n\n"
                        "### User Input\n\nfollow up\n\n"
                        "### Planner Response\n\nnew reply\n"
                    )
                }
            if method == "WaitForConversationFullyIdle":
                return {}
            raise AssertionError(f"Unexpected RPC {method}")

        with (
            mock.patch.object(self.mod, "run_agentapi", return_value={"response": {}}) as mock_api,
            mock.patch.object(self.mod, "call_rpc", side_effect=fake_call_rpc),
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                parser = self.mod.build_parser()
                ns = parser.parse_args(
                    ["send", "-c", "conv-1", "-m", "follow up", "--wait", "--markdown"]
                )
                rc = self.mod.cmd_send(ns, {})

        self.assertEqual(rc, 0)
        mock_api.assert_called_once_with(["send-message", "conv-1", "follow up"], project_id=None)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["wait"]["status"], "idle")
        self.assertEqual(out["wait"]["reply"], "new reply")
        self.assertIn("markdown", out["wait"])

    def test_cli_runtime_error_omits_traceback(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(HELPER_PATH), "--host=-oBadOption", "projects"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Invalid SSH host alias", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_discover_daemon_prefers_live_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daemon_dir = Path(tmp) / "daemon"
            daemon_dir.mkdir()
            live = daemon_dir / "hub_1111.json"
            stale = daemon_dir / "hub_2222.json"
            live.write_text(
                json.dumps({"httpPort": 1111, "csrfToken": "live-tok", "pid": os.getpid()}),
                encoding="utf-8",
            )
            stale.write_text(
                json.dumps({"httpPort": 2222, "csrfToken": "stale-tok", "pid": 99999999}),
                encoding="utf-8",
            )
            # Make stale newer by mtime so only PID liveness prefers live.
            os.utime(live, (1000, 1000))
            os.utime(stale, (2000, 2000))
            with mock.patch.dict(
                os.environ,
                {
                    "ANTIGRAVITY_APP_DATA_DIR": tmp,
                    "ANTIGRAVITY_LS_ADDRESS": "",
                    "ANTIGRAVITY_CSRF_TOKEN": "",
                },
            ):
                addr, tok = self.mod._discover_daemon()
        self.assertEqual(addr, "localhost:1111")
        self.assertEqual(tok, "live-tok")


if __name__ == "__main__":
    unittest.main()
