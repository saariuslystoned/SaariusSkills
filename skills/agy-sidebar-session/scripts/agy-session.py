#!/usr/bin/env python3
"""Antigravity Sidebar Session & LanguageServerService ConnectRPC helper.

Wraps `~/.gemini/antigravity/bin/agentapi` and the local ConnectRPC
`LanguageServerService` endpoints without printing CSRF tokens. Supports
single-call cross-host handoff over SSH (`--host`), combined launch+wait+reply
(`new --wait` / `send --wait`), per-user default project config, and parallel
multi-host fleet status & quota inspection (`fleet`, `quota --fleet`).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import glob
import json
import os
from pathlib import Path
import re
import shlex
import socket
import sqlite3
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.request


_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]{0,127}$")
_DEFAULT_SSH_TIMEOUT = 10
_PLANNER_HEADING_RE = re.compile(r"^###\s+Planner Response\s*$", re.MULTILINE)
_ANY_H3_RE = re.compile(r"^###\s+", re.MULTILINE)
_SWARM_PREFIX_RE = re.compile(r"^\s*/swarm(?=$|\s)", re.IGNORECASE)
_SWARM_POLICY_MARKER = "[Swarm 3-Tier Policy]"

SWARM_DEFAULT_COORDINATOR_MODEL = "gemini-pro-orchestrator-neon"
SWARM_XHIGH_COORDINATOR_MODEL = "gemini-4-neon-xhigh"
SWARM_DEFAULT_AUTHOR_MODEL = "gemini-4-hydrogen-high"
SWARM_DEFAULT_VERIFIER_MODEL = "gemini-4-neon-high"


def default_config_path(override: str | None = None) -> Path:
    if override:
        return Path(override).expanduser()
    env_path = os.environ.get("AGY_SESSION_CONFIG", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    return Path.home() / ".config" / "agy-session" / "config.json"


def _parse_hosts_csv(raw: str) -> list[str]:
    hosts: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if cleaned and cleaned not in hosts:
            hosts.append(cleaned)
    return hosts


def load_config(config_path: str | None = None) -> dict[str, Any]:
    path = default_config_path(config_path)
    file_data: dict[str, Any] = {}
    exists = path.is_file()
    if exists:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSON in config file {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"Config file {path} must contain a JSON object.")
        file_data = parsed

    default_project = file_data.get("default_project")
    if isinstance(default_project, str):
        default_project = default_project.strip() or None
    else:
        default_project = None
    env_project = os.environ.get("AGY_DEFAULT_PROJECT", "").strip()
    if env_project:
        default_project = env_project

    raw_hosts = file_data.get("hosts")
    if isinstance(raw_hosts, list):
        hosts = [str(h).strip() for h in raw_hosts if str(h).strip()]
    else:
        hosts = []
    env_hosts = os.environ.get("AGY_FLEET_HOSTS", "").strip()
    if env_hosts:
        hosts = _parse_hosts_csv(env_hosts)
    if not hosts:
        hosts = ["local"]

    ssh_timeout = _DEFAULT_SSH_TIMEOUT
    raw_timeout = file_data.get("ssh_timeout")
    if isinstance(raw_timeout, int) and raw_timeout > 0:
        ssh_timeout = raw_timeout
    env_timeout = os.environ.get("AGY_SSH_TIMEOUT", "").strip()
    if env_timeout:
        try:
            parsed_timeout = int(env_timeout)
            if parsed_timeout > 0:
                ssh_timeout = parsed_timeout
        except ValueError as exc:
            raise RuntimeError(
                f"AGY_SSH_TIMEOUT must be a positive integer, got {env_timeout!r}"
            ) from exc

    return {
        "path": str(path),
        "exists": exists,
        "default_project": default_project,
        "hosts": hosts,
        "ssh_timeout": ssh_timeout,
    }


def save_config(
    updates: dict[str, Any], config_path: str | None = None
) -> dict[str, Any]:
    path = default_config_path(config_path)
    existing: dict[str, Any] = {}
    if path.is_file():
        parsed = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
            existing = parsed
    for key, val in updates.items():
        if val is None:
            existing.pop(key, None)
        else:
            existing[key] = val
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)
    return load_config(str(path))


def _is_local_host(host: str | None) -> bool:
    return not host or host.strip().lower() in ("local", "localhost")


def _validate_host(host: str) -> str:
    cleaned = host.strip()
    if not cleaned or not _HOST_RE.fullmatch(cleaned):
        raise RuntimeError(
            f"Invalid SSH host alias {host!r}. Use a valid hostname or SSH alias "
            "(alphanumeric start, no leading '-', spaces, or shell metacharacters)."
        )
    return cleaned


def _app_data_dir() -> Path:
    env_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".gemini" / "antigravity"


def _pid_is_alive(pid: Any) -> bool:
    if pid is None or os.name == "nt":
        return True
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return True
    if pid_int <= 0:
        return True
    try:
        os.kill(pid_int, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _discover_daemon() -> tuple[str, str]:
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if addr and csrf:
        return addr, csrf

    daemon_dir = _app_data_dir() / "daemon"
    candidates = sorted(
        glob.glob(str(daemon_dir / "hub_*.json")),
        key=lambda p: os.path.getmtime(p),
        reverse=True,
    )
    fallback: tuple[str, str] | None = None
    for path in candidates:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            port = data.get("httpPort")
            token = data.get("csrfToken")
            if not (port and token):
                continue
            pair = (f"localhost:{port}", str(token))
            if _pid_is_alive(data.get("pid")):
                return pair
            if fallback is None:
                fallback = pair
        except Exception:
            continue
    if fallback is not None:
        return fallback
    raise RuntimeError(
        f"Could not discover Antigravity daemon on {socket.gethostname()} "
        "(ANTIGRAVITY_LS_ADDRESS / hub_*.json). Ensure Antigravity is running."
    )


def _agentapi_cmd(extra_args: list[str]) -> list[str]:
    exe = os.environ.get("ANTIGRAVITY_AGENTAPI_EXE", "").strip()
    if exe and Path(exe).is_file():
        return [exe, "agentapi", *extra_args]
    shim = _app_data_dir() / "bin" / "agentapi"
    if shim.is_file():
        return [str(shim), *extra_args]
    mac_ls = Path(
        "/Applications/Antigravity.app/Contents/Resources/bin/language_server"
    )
    if mac_ls.is_file():
        return [str(mac_ls), "agentapi", *extra_args]
    return ["agentapi", *extra_args]


def call_rpc(
    method: str, payload: dict[str, Any] | None = None, timeout: int = 30
) -> dict[str, Any]:
    addr, csrf = _discover_daemon()
    url = f"http://{addr}/exa.language_server_pb.LanguageServerService/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload or {}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-codeium-csrf-token": csrf,
            "Connect-Protocol-Version": "1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")
        raise RuntimeError(f"RPC {method} failed (HTTP {exc.code}): {body}") from exc


def list_projects() -> list[dict[str, Any]]:
    res = call_rpc("ListProjects", {})
    ids = res.get("projectIds", [])
    projects: list[dict[str, Any]] = []
    for pid in ids:
        if pid in ("default-cli-project", "outside-of-project"):
            projects.append({"id": pid, "name": pid, "folders": []})
            continue
        try:
            proj = call_rpc("ReadProject", {"id": pid}).get("project", {})
            resources = proj.get("projectResources", {}).get("resources", [])
            folders = [
                r.get("gitFolder", {}).get("folderUri", "")
                for r in resources
                if r.get("gitFolder")
            ]
            projects.append(
                {
                    "id": proj.get("id", pid),
                    "name": proj.get("name", ""),
                    "folders": folders,
                }
            )
        except Exception:
            projects.append({"id": pid, "name": "", "folders": []})
    return projects


def resolve_project_id(
    selector: str | None, default_project: str | None = None
) -> str | None:
    if selector is not None:
        sel = selector.strip()
        if sel.lower() in ("auto", "current"):
            return os.environ.get("ANTIGRAVITY_PROJECT_ID")
    elif default_project:
        sel = default_project.strip()
    else:
        return os.environ.get("ANTIGRAVITY_PROJECT_ID")

    if not sel:
        return os.environ.get("ANTIGRAVITY_PROJECT_ID")

    projects = list_projects()
    for p in projects:
        if p["id"] == sel:
            return p["id"]
    for p in projects:
        if p["name"].lower() == sel.lower():
            return p["id"]
    for p in projects:
        for folder in p["folders"]:
            if folder.rstrip("/").endswith("/" + sel.strip("/")) or sel in folder:
                return p["id"]
    available = [p["name"] or p["id"] for p in projects]
    raise RuntimeError(
        f"Project '{sel}' not found on {socket.gethostname()}. "
        f"Available projects: {', '.join(available)}"
    )


def run_agentapi(args: list[str], project_id: str | None = None) -> dict[str, Any]:
    addr, csrf = _discover_daemon()
    env = dict(os.environ)
    env["ANTIGRAVITY_LS_ADDRESS"] = addr
    env["ANTIGRAVITY_CSRF_TOKEN"] = csrf
    if project_id:
        env["ANTIGRAVITY_PROJECT_ID"] = project_id
    cmd = _agentapi_cmd(args)
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    out = proc.stdout.strip()
    if proc.returncode != 0 and not out:
        raise RuntimeError(proc.stderr.strip() or f"agentapi exited {proc.returncode}")
    try:
        return json.loads(out) if out else {}
    except json.JSONDecodeError:
        return {"raw": out, "stderr": proc.stderr.strip(), "returncode": proc.returncode}


MODEL_ALIASES: dict[str, str] = {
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
    # Gemini 4 Neon
    "neon": "gemini-4-neon-high",
    "neon-high": "gemini-4-neon-high",
    "neon-xhigh": "gemini-4-neon-xhigh",
    "neon-medium": "gemini-4-neon-medium",
    "neon-low": "gemini-4-neon-low",
    # Gemini 4 Hydrogen
    "hydrogen": "gemini-4-hydrogen-high",
    "hydrogen-high": "gemini-4-hydrogen-high",
    "hydrogen-xhigh": "gemini-4-hydrogen-xhigh",
    "hydrogen-medium": "gemini-4-hydrogen-medium",
    "hydrogen-low": "gemini-4-hydrogen-low",
    # Gemini 4 Carbon
    "carbon": "gemini-4-carbon-high",
    "carbon-high": "gemini-4-carbon-high",
    "carbon-medium": "gemini-4-carbon-medium",
    "carbon-low": "gemini-4-carbon-low",
    # Gemini 4 Argon
    "argon": "gemini-4-argon-high",
    "argon-high": "gemini-4-argon-high",
    "argon-medium": "gemini-4-argon-medium",
    "argon-low": "gemini-4-argon-low",
    # Claude 5.5
    "opus": "claude-opus-5-5-high",
    "opus-5.5": "claude-opus-5-5-high",
    "claude-opus-5.5": "claude-opus-5-5-high",
    "opus-high": "claude-opus-5-5-high",
    "opus-medium": "claude-opus-5-5-medium",
    "opus-low": "claude-opus-5-5-low",
    "sonnet": "claude-sonnet-5-5-high",
    "sonnet-5.5": "claude-sonnet-5-5-high",
    "claude-sonnet-5.5": "claude-sonnet-5-5-high",
    "sonnet-high": "claude-sonnet-5-5-high",
    "sonnet-medium": "claude-sonnet-5-5-medium",
    "sonnet-low": "claude-sonnet-5-5-low",
}


def resolve_model_id(model: str | None) -> str | None:
    if not model:
        return None
    cleaned = model.strip()
    if not cleaned:
        return None
    return MODEL_ALIASES.get(cleaned.lower(), cleaned)


def build_swarm_tiered_prompt(
    prompt: str,
    *,
    author_model: str = SWARM_DEFAULT_AUTHOR_MODEL,
    verifier_model: str = SWARM_DEFAULT_VERIFIER_MODEL,
) -> str:
    """Render an idempotent `/swarm` prompt with the 3-tier worker policy header."""
    match = _SWARM_PREFIX_RE.match(prompt)
    body = prompt[match.end() :].lstrip() if match else prompt.lstrip()
    if body.startswith(_SWARM_POLICY_MARKER):
        return f"/swarm {body}"
    header = (
        f"/swarm {_SWARM_POLICY_MARKER}\n"
        f'- Authors / Scouts / Test Runners: spawn with model:"{author_model}". '
        'Give parallel editors workspace:"share" and non-overlapping file ownership.\n'
        f'- Verifiers: spawn with model:"{verifier_model}" (1 verifier per 2-3 authors).\n'
        "- In-Place Auto-Escalation: upgrade a waiting author in-place via "
        f'swarm{{action:"model", name:"<worker>", model:"{verifier_model}"}} '
        "(preserving its conversation and workspace — never kill and re-add) ONLY when: "
        "(1) it fails tests/builds twice on the same error, "
        "(2) the verifier rejects the same issue twice, or "
        "(3) it touches UB, concurrency, ABI, or security-critical code.\n"
        "- Teardown & Quota Hygiene: scope briefs to concrete acceptance criteria, "
        "avoid PR/diff spam, land/harvest work before killing workers, and post [done] when complete."
    )
    return f"{header}\n\n{body}" if body else header


def prepare_new_request(ns: argparse.Namespace) -> dict[str, Any]:
    """Single owner for resolving `new` prompt, model, and `--swarm-tiered` policy."""
    raw_prompt = _read_text_input(ns.prompt, ns.prompt_file, "prompt")
    swarm_xhigh = bool(getattr(ns, "swarm_xhigh", False))
    swarm_tiered = bool(getattr(ns, "swarm_tiered", False) or swarm_xhigh)
    author_override = getattr(ns, "swarm_author_model", None)
    verifier_override = getattr(ns, "swarm_verifier_model", None)

    if (author_override is not None or verifier_override is not None) and not swarm_tiered:
        raise RuntimeError(
            "--swarm-author-model and --swarm-verifier-model require --swarm-tiered (or --swarm-xhigh)."
        )

    explicit_model = resolve_model_id(ns.model)
    if swarm_tiered:
        if author_override is not None and not author_override.strip():
            raise RuntimeError("--swarm-author-model cannot be empty.")
        if verifier_override is not None and not verifier_override.strip():
            raise RuntimeError("--swarm-verifier-model cannot be empty.")
        coordinator_model = (
            explicit_model
            or (SWARM_XHIGH_COORDINATOR_MODEL if swarm_xhigh else SWARM_DEFAULT_COORDINATOR_MODEL)
        )
        author_model = resolve_model_id(author_override) or SWARM_DEFAULT_AUTHOR_MODEL
        verifier_model = resolve_model_id(verifier_override) or SWARM_DEFAULT_VERIFIER_MODEL
        prompt_text = build_swarm_tiered_prompt(
            raw_prompt,
            author_model=author_model,
            verifier_model=verifier_model,
        )
        swarm_config: dict[str, str] | None = {
            "coordinatorModel": coordinator_model,
            "authorModel": author_model,
            "verifierModel": verifier_model,
        }
        return {
            "prompt": prompt_text,
            "model": coordinator_model,
            "remote_model": ns.model if explicit_model else coordinator_model,
            "swarm_tiered": True,
            "swarm_config": swarm_config,
        }

    return {
        "prompt": raw_prompt,
        "model": explicit_model,
        "remote_model": ns.model if explicit_model else None,
        "swarm_tiered": False,
        "swarm_config": None,
    }


def extract_last_planner_reply(markdown: str) -> tuple[int, str | None]:
    """Return (planner_response_count, last_planner_response_text)."""
    matches = list(_PLANNER_HEADING_RE.finditer(markdown))
    if not matches:
        return 0, None
    last = matches[-1]
    tail = markdown[last.end() :]
    next_heading = _ANY_H3_RE.search(tail)
    body = tail[: next_heading.start()] if next_heading else tail
    return len(matches), body.strip() or None


def summarize_quota(raw_quota: dict[str, Any]) -> dict[str, Any]:
    buckets: dict[str, dict[str, Any]] = {}
    groups = raw_quota.get("response", {}).get("groups", [])
    for group in groups:
        group_name = group.get("displayName", "")
        for bucket in group.get("buckets", []):
            bid = bucket.get("bucketId") or bucket.get("displayName") or "unknown"
            frac = bucket.get("remainingFraction")
            entry: dict[str, Any] = {
                "group": group_name,
                "window": bucket.get("window"),
                "remainingPct": round(float(frac) * 100.0, 1)
                if frac is not None
                else None,
                "resetTime": bucket.get("resetTime"),
            }
            if bucket.get("disabled"):
                entry["disabled"] = True
            buckets[str(bid)] = entry
    return buckets


def _wait_and_collect_reply(
    conv_id: str,
    timeout_seconds: int,
    prev_reply_count: int = 0,
    include_markdown: bool = False,
) -> tuple[dict[str, Any], int]:
    deadline = time.monotonic() + max(1, timeout_seconds)
    attempts = 0
    while True:
        remaining = max(1, int(deadline - time.monotonic()))
        try:
            call_rpc(
                "WaitForConversationFullyIdle",
                {"conversationId": conv_id},
                timeout=remaining,
            )
        except (TimeoutError, urllib.error.URLError) as exc:
            if isinstance(exc, TimeoutError) or isinstance(
                getattr(exc, "reason", None), TimeoutError
            ):
                return (
                    {
                        "status": "running",
                        "timeoutSeconds": timeout_seconds,
                    },
                    2,
                )
            raise

        md_res = call_rpc("ConvertTrajectoryToMarkdown", {"conversationId": conv_id})
        markdown = md_res.get("markdown", "")
        reply_count, last_reply = extract_last_planner_reply(markdown)
        attempts += 1
        # Guard against racing immediately after enqueue before the turn starts.
        if (
            reply_count <= prev_reply_count
            and attempts < 4
            and time.monotonic() < deadline - 1
        ):
            time.sleep(0.5)
            continue

        wait_info: dict[str, Any] = {
            "status": "idle",
            "reply": last_reply,
        }
        if include_markdown:
            wait_info["markdown"] = markdown
        return wait_info, 0


def _read_text_input(
    inline_value: str | None, file_path: str | None, flag_name: str
) -> str:
    if inline_value is not None and file_path is not None:
        raise RuntimeError(f"Specify either --{flag_name} or --{flag_name}-file, not both.")
    if file_path is not None:
        if file_path == "-":
            if Path(__file__).name == "<stdin>":
                raise RuntimeError(f"--{flag_name}-file - cannot be used on remote stdin.")
            return sys.stdin.read()
        return Path(file_path).expanduser().read_text(encoding="utf-8")
    if inline_value is not None:
        return inline_value
    raise RuntimeError(f"Either --{flag_name} or --{flag_name}-file is required.")


def _script_source() -> str:
    script_path = Path(__file__)
    if script_path.name == "<stdin>" or not script_path.is_file():
        raise RuntimeError(
            "Cannot dispatch --host from a stdin invocation; run agy-session.py from disk."
        )
    return script_path.read_text(encoding="utf-8")


def _resolve_remote_project_selector(
    project: str | None, default_project: str | None
) -> str | None:
    eff = project if project is not None else default_project
    if not eff:
        return None
    cleaned = eff.strip()
    if not cleaned or cleaned.lower() in ("auto", "current"):
        return None
    return cleaned


def _build_remote_args(
    ns: argparse.Namespace,
    default_project: str | None,
    prepared_new: dict[str, Any] | None = None,
) -> tuple[list[str], int]:
    cmd = ns.command
    timeout_hint = 45
    if cmd == "new":
        prepared = prepared_new if prepared_new is not None else prepare_new_request(ns)
        args = ["new"]
        eff_project = _resolve_remote_project_selector(ns.project, default_project)
        if eff_project:
            args.extend(["--project", eff_project])
        if ns.title:
            args.extend(["--title", ns.title])
        if prepared["remote_model"]:
            args.extend(["--model", prepared["remote_model"]])
        if ns.profile:
            args.extend(["--profile", ns.profile])
        args.extend(["--prompt", prepared["prompt"]])
        if ns.wait or ns.markdown:
            args.append("--wait")
            args.extend(["--timeout-seconds", str(ns.timeout_seconds)])
            timeout_hint = max(timeout_hint, ns.timeout_seconds + 30)
        if ns.markdown:
            args.append("--markdown")
        return args, timeout_hint

    if cmd == "send":
        msg_text = _read_text_input(ns.message, ns.message_file, "message")
        args = ["send", "--conversation", ns.conversation, "--message", msg_text]
        if ns.title:
            args.extend(["--title", ns.title])
        if ns.project:
            args.extend(["--project", ns.project])
        if ns.wait or ns.markdown:
            args.append("--wait")
            args.extend(["--timeout-seconds", str(ns.timeout_seconds)])
            timeout_hint = max(timeout_hint, ns.timeout_seconds + 30)
        if ns.markdown:
            args.append("--markdown")
        return args, timeout_hint

    if cmd == "metadata":
        return ["metadata", ns.conversation], timeout_hint
    if cmd == "projects":
        return ["projects"], timeout_hint
    if cmd == "list":
        args = ["list", "--limit", str(ns.limit)]
        if ns.project:
            args.extend(["--project", ns.project])
        if ns.include_subagents:
            args.append("--include-subagents")
        return args, timeout_hint
    if cmd == "export-md":
        args = ["export-md", ns.conversation]
        if ns.json:
            args.append("--json")
        return args, timeout_hint
    if cmd == "fork":
        args = ["fork", ns.conversation]
        if ns.step_index is not None:
            args.extend(["--step-index", str(ns.step_index)])
        return args, timeout_hint
    if cmd == "wait":
        timeout_hint = max(timeout_hint, ns.timeout_seconds + 30)
        return ["wait", ns.conversation, "--timeout-seconds", str(ns.timeout_seconds)], timeout_hint
    if cmd == "stop":
        return ["stop", ns.conversation], timeout_hint
    if cmd == "models":
        return ["models"], timeout_hint
    if cmd == "quota":
        args = ["quota"]
        if ns.summary:
            args.append("--summary")
        return args, timeout_hint
    if cmd == "status":
        args = ["status"]
        eff_project = ns.default_project or default_project
        if eff_project:
            args.extend(["--default-project", eff_project])
        return args, timeout_hint
    if cmd == "rpc":
        timeout_hint = max(timeout_hint, ns.timeout + 20)
        return ["rpc", ns.method, ns.payload, "--timeout", str(ns.timeout)], timeout_hint
    raise RuntimeError(f"Command '{cmd}' does not support --host remote dispatch.")


def run_remote(
    host: str,
    remote_args: list[str],
    ssh_timeout: int = _DEFAULT_SSH_TIMEOUT,
    proc_timeout: int = 45,
) -> subprocess.CompletedProcess[str]:
    validated_host = _validate_host(host)
    source = _script_source()
    quoted = " ".join(shlex.quote(arg) for arg in remote_args)
    ssh_cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={ssh_timeout}",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
        "--",
        validated_host,
        f"python3 - {quoted}",
    ]
    return subprocess.run(
        ssh_cmd,
        input=source,
        capture_output=True,
        text=True,
        timeout=max(proc_timeout, ssh_timeout + 15),
        check=False,
    )


def _local_status_payload(default_project: str | None) -> dict[str, Any]:
    projects = list_projects()
    project_names = [p["name"] or p["id"] for p in projects]
    quota_raw = call_rpc("RetrieveUserQuotaSummary", {})
    has_default: bool | None = None
    if default_project:
        low = default_project.strip().lower()
        has_default = any(
            p["id"] == default_project.strip()
            or p["name"].lower() == low
            or any(
                f.rstrip("/").endswith("/" + default_project.strip("/"))
                for f in p["folders"]
            )
            for p in projects
        )
    return {
        "ok": True,
        "hostname": socket.gethostname(),
        "defaultProject": default_project,
        "hasDefaultProject": has_default,
        "projectCount": len(projects),
        "projects": project_names,
        "quota": summarize_quota(quota_raw),
    }


def _probe_host_status(
    host: str, default_project: str | None, ssh_timeout: int
) -> dict[str, Any]:
    if _is_local_host(host):
        try:
            payload = _local_status_payload(default_project)
            return {"host": "local", **payload}
        except Exception as exc:
            return {
                "host": "local",
                "ok": False,
                "hostname": socket.gethostname(),
                "error": str(exc),
            }
    try:
        args = ["status"]
        if default_project:
            args.extend(["--default-project", default_project])
        proc = run_remote(
            host, args, ssh_timeout=ssh_timeout, proc_timeout=ssh_timeout + 20
        )
        if proc.returncode != 0:
            err = proc.stderr.strip() or proc.stdout.strip() or f"ssh exited {proc.returncode}"
            return {"host": host, "ok": False, "error": err}
        data = json.loads(proc.stdout)
        return {"host": host, **data}
    except Exception as exc:
        return {"host": host, "ok": False, "error": str(exc)}


def _emit_new_dry_run(
    *,
    host: str,
    project: str | None,
    ns: argparse.Namespace,
    prepared: dict[str, Any],
    args_key: str,
    args_value: list[str],
) -> int:
    payload: dict[str, Any] = {
        "ok": True,
        "dryRun": True,
        "host": host,
        "project": project,
        "title": ns.title,
        "model": prepared["model"],
        "profile": ns.profile,
        "prompt": prepared["prompt"],
        args_key: args_value,
    }
    if prepared["swarm_tiered"]:
        payload["swarmTiered"] = True
        payload["swarmConfig"] = prepared["swarm_config"]
    print(json.dumps(payload, indent=2))
    return 0


def cmd_new(ns: argparse.Namespace, cfg: dict[str, Any]) -> int:
    prepared = prepare_new_request(ns)
    resolved_model = prepared["model"]
    prompt_text = prepared["prompt"]
    args = ["new-conversation"]
    if ns.title:
        args.append(f"--title={ns.title}")
    if resolved_model:
        args.append(f"--model={resolved_model}")
    if ns.profile:
        args.append(f"--profile={ns.profile}")
    args.append(prompt_text)

    if getattr(ns, "dry_run", False):
        if ns.project is not None:
            sel = ns.project.strip()
            eff_project = (
                os.environ.get("ANTIGRAVITY_PROJECT_ID")
                if not sel or sel.lower() in ("auto", "current")
                else sel
            )
        else:
            eff_project = cfg.get("default_project") or os.environ.get(
                "ANTIGRAVITY_PROJECT_ID"
            )
        return _emit_new_dry_run(
            host="local",
            project=eff_project,
            ns=ns,
            prepared=prepared,
            args_key="agentapiArgs",
            args_value=args,
        )

    pid = resolve_project_id(ns.project, default_project=cfg.get("default_project"))
    result = run_agentapi(args, project_id=pid)
    conv_id = (
        result.get("response", {})
        .get("newConversation", {})
        .get("conversationId")
    )
    ok = bool(conv_id) and not result.get("error")
    payload: dict[str, Any] = {
        "ok": ok,
        "hostname": socket.gethostname(),
        "conversationId": conv_id,
        "conversationLink": f"conversation://{conv_id}" if conv_id else None,
        "projectId": pid,
        "title": ns.title,
        "model": resolved_model,
        "profile": ns.profile,
        "result": result,
    }
    if prepared["swarm_tiered"]:
        payload["swarmTiered"] = True
        payload["swarmConfig"] = prepared["swarm_config"]
    exit_code = 0 if ok else 1
    if ok and conv_id and (ns.wait or ns.markdown):
        wait_info, exit_code = _wait_and_collect_reply(
            conv_id,
            timeout_seconds=ns.timeout_seconds,
            prev_reply_count=0,
            include_markdown=ns.markdown,
        )
        payload["wait"] = wait_info
    print(json.dumps(payload, indent=2))
    return exit_code


def cmd_send(ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    msg_text = _read_text_input(ns.message, ns.message_file, "message")
    pid = resolve_project_id(ns.project) if ns.project else None
    prev_reply_count = 0
    if ns.wait or ns.markdown:
        try:
            prev_md = call_rpc(
                "ConvertTrajectoryToMarkdown", {"conversationId": ns.conversation}
            ).get("markdown", "")
            prev_reply_count, _ = extract_last_planner_reply(prev_md)
        except Exception:
            prev_reply_count = 0

    args = ["send-message"]
    if ns.title:
        args.append(f"--title={ns.title}")
    args.extend([ns.conversation, msg_text])
    result = run_agentapi(args, project_id=pid)
    ok = not result.get("error")
    exit_code = 0 if ok else 1
    if ok and (ns.wait or ns.markdown):
        wait_info, exit_code = _wait_and_collect_reply(
            ns.conversation,
            timeout_seconds=ns.timeout_seconds,
            prev_reply_count=prev_reply_count,
            include_markdown=ns.markdown,
        )
        payload = {
            "ok": True,
            "hostname": socket.gethostname(),
            "conversationId": ns.conversation,
            "result": result,
            "wait": wait_info,
        }
        print(json.dumps(payload, indent=2))
        return exit_code
    print(json.dumps(result, indent=2))
    return exit_code


def cmd_metadata(ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    result = run_agentapi(["get-conversation-metadata", ns.conversation])
    print(json.dumps(result, indent=2))
    return 0 if not result.get("error") else 1


def cmd_projects(_ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    print(json.dumps({"projects": list_projects()}, indent=2))
    return 0


def cmd_list(ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    db_path = _app_data_dir() / "conversation_summaries.db"
    if not db_path.is_file():
        raise RuntimeError(f"Summaries DB not found at {db_path}")
    pid = resolve_project_id(ns.project) if ns.project else None
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    sql = (
        "SELECT conversation_id, title, status, project_id, workspace_uris, "
        "parent_conversation_id, nesting_depth, last_modified_time "
        "FROM conversation_summaries WHERE 1=1"
    )
    params: list[Any] = []
    if not ns.include_subagents:
        sql += " AND nesting_depth = 0 AND parent_conversation_id = ''"
    if pid:
        sql += " AND project_id = ?"
        params.append(pid)
    sql += " ORDER BY last_modified_time DESC LIMIT ?"
    params.append(ns.limit)
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    conn.close()
    print(json.dumps({"conversations": rows}, indent=2))
    return 0


def cmd_export_md(ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    res = call_rpc("ConvertTrajectoryToMarkdown", {"conversationId": ns.conversation})
    if ns.json:
        print(json.dumps(res, indent=2))
    else:
        print(res.get("markdown", ""))
    return 0


def cmd_fork(ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    payload: dict[str, Any] = {"sourceCascadeId": ns.conversation}
    if ns.step_index is not None:
        payload["forkAtStepIndex"] = ns.step_index
    res = call_rpc("ForkConversation", payload)
    print(json.dumps(res, indent=2))
    return 0


def cmd_wait(ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    payload: dict[str, Any] = {
        "conversationId": ns.conversation,
    }
    try:
        res = call_rpc(
            "WaitForConversationFullyIdle", payload, timeout=ns.timeout_seconds
        )
        print(
            json.dumps(
                {
                    "status": "idle",
                    "conversationId": ns.conversation,
                    "response": res,
                },
                indent=2,
            )
        )
        return 0
    except (TimeoutError, urllib.error.URLError) as exc:
        if isinstance(exc, TimeoutError) or isinstance(
            getattr(exc, "reason", None), TimeoutError
        ):
            print(
                json.dumps(
                    {
                        "status": "running",
                        "conversationId": ns.conversation,
                        "timeoutSeconds": ns.timeout_seconds,
                    },
                    indent=2,
                )
            )
            return 2
        raise


def cmd_stop(ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    res = call_rpc("CancelCascadeInvocation", {"cascadeId": ns.conversation})
    print(json.dumps(res, indent=2))
    return 0


def cmd_models(_ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    res = call_rpc("GetCascadeModelConfigData", {})
    print(json.dumps(res, indent=2))
    return 0


def cmd_quota(ns: argparse.Namespace, cfg: dict[str, Any]) -> int:
    if ns.fleet or ns.hosts:
        hosts = _parse_hosts_csv(ns.hosts) if ns.hosts else list(cfg["hosts"])
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(hosts)))) as pool:
            results = list(
                pool.map(
                    lambda h: _probe_host_status(h, None, cfg["ssh_timeout"]),
                    hosts,
                )
            )
        compact = [
            {
                "host": r["host"],
                "ok": r["ok"],
                **(
                    {"hostname": r.get("hostname"), "quota": r.get("quota")}
                    if r["ok"]
                    else {"error": r.get("error")}
                ),
            }
            for r in results
        ]
        print(json.dumps({"hosts": compact}, indent=2))
        return 0 if any(r["ok"] for r in compact) else 1

    res = call_rpc("RetrieveUserQuotaSummary", {})
    if ns.summary:
        print(
            json.dumps(
                {
                    "hostname": socket.gethostname(),
                    "quota": summarize_quota(res),
                },
                indent=2,
            )
        )
    else:
        print(json.dumps(res, indent=2))
    return 0


def cmd_status(ns: argparse.Namespace, cfg: dict[str, Any]) -> int:
    eff_default = ns.default_project or cfg.get("default_project")
    print(json.dumps(_local_status_payload(eff_default), indent=2))
    return 0


def cmd_fleet(ns: argparse.Namespace, cfg: dict[str, Any]) -> int:
    hosts = _parse_hosts_csv(ns.hosts) if ns.hosts else list(cfg["hosts"])
    eff_default = cfg.get("default_project")
    with ThreadPoolExecutor(max_workers=max(1, min(8, len(hosts)))) as pool:
        results = list(
            pool.map(
                lambda h: _probe_host_status(h, eff_default, cfg["ssh_timeout"]),
                hosts,
            )
        )
    print(
        json.dumps(
            {
                "defaultProject": eff_default,
                "hosts": results,
            },
            indent=2,
        )
    )
    return 0 if any(r["ok"] for r in results) else 1


def cmd_config(ns: argparse.Namespace, cfg: dict[str, Any]) -> int:
    updates: dict[str, Any] = {}
    if ns.set_default_project is not None:
        cleaned = ns.set_default_project.strip()
        updates["default_project"] = cleaned or None
    if ns.set_hosts is not None:
        hosts = _parse_hosts_csv(ns.set_hosts)
        if not hosts:
            raise RuntimeError("--set-hosts must specify at least one host (e.g. local).")
        for h in hosts:
            if not _is_local_host(h):
                _validate_host(h)
        updates["hosts"] = hosts
    if ns.set_ssh_timeout is not None:
        if ns.set_ssh_timeout <= 0:
            raise RuntimeError("--set-ssh-timeout must be a positive integer.")
        updates["ssh_timeout"] = ns.set_ssh_timeout

    effective = save_config(updates, ns.config) if updates else cfg
    print(json.dumps(effective, indent=2))
    return 0


def cmd_rpc(ns: argparse.Namespace, _cfg: dict[str, Any]) -> int:
    payload = json.loads(ns.payload) if ns.payload else {}
    res = call_rpc(ns.method, payload, timeout=ns.timeout)
    print(json.dumps(res, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--host",
        default=None,
        help="Target SSH host alias (or 'local') to run this command on remotely",
    )
    p.add_argument(
        "--config",
        default=None,
        help="Path to agy-session config.json (default: ~/.config/agy-session/config.json)",
    )

    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--host",
        default=argparse.SUPPRESS,
        help="Target SSH host alias (or 'local') to run this command on remotely",
    )
    shared.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="Path to agy-session config.json (default: ~/.config/agy-session/config.json)",
    )

    sub = p.add_subparsers(dest="command", required=True)

    p_new = sub.add_parser(
        "new",
        parents=[shared],
        help="Start a new top-level sidebar conversation (supports --wait for 1-call handoff)",
    )
    p_new.add_argument(
        "--project",
        help=(
            "Project name, folder basename, UUID, or 'auto' for current env project "
            "(defaults to configured default_project or ANTIGRAVITY_PROJECT_ID)"
        ),
    )
    p_new.add_argument("--title", help="Sidebar title for the new conversation")
    p_new.add_argument(
        "--model",
        help=(
            "Model tier (flash_lite|flash|pro), alias "
            "(orchestrator-neon/neon/hydrogen/carbon/argon/opus/sonnet), or exact ID"
        ),
    )
    p_new.add_argument("--profile", help="Agent profile name")
    p_new.add_argument("--prompt", help="Initial prompt for the new session")
    p_new.add_argument(
        "--prompt-file", help="Read initial prompt from file path (or '-' for stdin)"
    )
    p_new.add_argument(
        "--swarm-tiered",
        action="store_true",
        help=(
            "Launch a 3-tier /swarm session: Orchestrator (Neon) coordinator, "
            "Hydrogen authors, Neon verifiers, and in-place escalation policy"
        ),
    )
    p_new.add_argument(
        "--swarm-xhigh",
        action="store_true",
        help=(
            "Implies --swarm-tiered and defaults the coordinator model to "
            "gemini-4-neon-xhigh (unless --model is explicitly passed)"
        ),
    )
    p_new.add_argument(
        "--swarm-author-model",
        default=None,
        help=(
            "Override author/scout worker model for --swarm-tiered "
            f"(default: {SWARM_DEFAULT_AUTHOR_MODEL}; accepts aliases)"
        ),
    )
    p_new.add_argument(
        "--swarm-verifier-model",
        default=None,
        help=(
            "Override verifier & escalation target model for --swarm-tiered "
            f"(default: {SWARM_DEFAULT_VERIFIER_MODEL}; accepts aliases)"
        ),
    )
    p_new.add_argument(
        "--dry-run",
        action="store_true",
        help="Print resolved model, rendered prompt, and command args without launching or SSH",
    )
    p_new.add_argument(
        "--wait",
        action="store_true",
        help="Wait until the turn becomes idle and return the planner reply in one call",
    )
    p_new.add_argument(
        "--timeout-seconds",
        type=int,
        default=120,
        help="Timeout in seconds when --wait is set (default: 120)",
    )
    p_new.add_argument(
        "--markdown",
        action="store_true",
        help="Implies --wait and includes the full exported Markdown transcript",
    )
    p_new.set_defaults(func=cmd_new)

    p_send = sub.add_parser(
        "send",
        parents=[shared],
        help="Send a message to any sidebar conversation (supports --wait)",
    )
    p_send.add_argument(
        "--conversation", "-c", required=True, help="Recipient conversation UUID"
    )
    p_send.add_argument("--title", help="Optional updated title")
    p_send.add_argument("--project", help="Optional project override")
    p_send.add_argument("--message", "-m", help="Message content")
    p_send.add_argument(
        "--message-file", help="Read message content from file path (or '-' for stdin)"
    )
    p_send.add_argument(
        "--wait",
        action="store_true",
        help="Wait until the turn becomes idle and return the planner reply in one call",
    )
    p_send.add_argument(
        "--timeout-seconds",
        type=int,
        default=120,
        help="Timeout in seconds when --wait is set (default: 120)",
    )
    p_send.add_argument(
        "--markdown",
        action="store_true",
        help="Implies --wait and includes the full exported Markdown transcript",
    )
    p_send.set_defaults(func=cmd_send)

    p_meta = sub.add_parser(
        "metadata", parents=[shared], help="Get live metadata for a conversation"
    )
    p_meta.add_argument("conversation", help="Conversation UUID")
    p_meta.set_defaults(func=cmd_metadata)

    p_proj = sub.add_parser(
        "projects", parents=[shared], help="List all registered sidebar projects"
    )
    p_proj.set_defaults(func=cmd_projects)

    p_list = sub.add_parser(
        "list",
        parents=[shared],
        help="List recent sidebar conversations from local SQLite",
    )
    p_list.add_argument("--project", help="Filter by project name, folder, or UUID")
    p_list.add_argument("--limit", type=int, default=15, help="Max rows (default: 15)")
    p_list.add_argument(
        "--include-subagents", action="store_true", help="Include nested subagents"
    )
    p_list.set_defaults(func=cmd_list)

    p_exp = sub.add_parser(
        "export-md", parents=[shared], help="Export conversation trajectory as Markdown"
    )
    p_exp.add_argument("conversation", help="Conversation UUID")
    p_exp.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON wrapper instead of raw Markdown",
    )
    p_exp.set_defaults(func=cmd_export_md)

    p_fork = sub.add_parser(
        "fork", parents=[shared], help="Fork an existing conversation"
    )
    p_fork.add_argument("conversation", help="Source conversation UUID")
    p_fork.add_argument("--step-index", type=int, help="Optional step index to fork at")
    p_fork.set_defaults(func=cmd_fork)

    p_wait = sub.add_parser(
        "wait", parents=[shared], help="Wait for a conversation to become fully idle"
    )
    p_wait.add_argument("conversation", help="Conversation UUID")
    p_wait.add_argument(
        "--timeout-seconds", type=int, default=120, help="Wait timeout in seconds"
    )
    p_wait.set_defaults(func=cmd_wait)

    p_stop = sub.add_parser(
        "stop", parents=[shared], help="Cancel an active conversation invocation"
    )
    p_stop.add_argument("conversation", help="Conversation UUID")
    p_stop.set_defaults(func=cmd_stop)

    p_models = sub.add_parser(
        "models", parents=[shared], help="List advertised models and per-model quota"
    )
    p_models.set_defaults(func=cmd_models)

    p_quota = sub.add_parser(
        "quota", parents=[shared], help="Show user quota summary (local, --host, or --fleet)"
    )
    p_quota.add_argument(
        "--summary",
        action="store_true",
        help="Emit compact remaining-percentage bucket summary",
    )
    p_quota.add_argument(
        "--fleet",
        action="store_true",
        help="Query quota across all configured fleet hosts in parallel",
    )
    p_quota.add_argument(
        "--hosts",
        help="Comma-separated SSH hosts to query in parallel (implies --fleet)",
    )
    p_quota.set_defaults(func=cmd_quota)

    p_status = sub.add_parser(
        "status",
        parents=[shared],
        help="Show single-host daemon status, projects, and compact quota",
    )
    p_status.add_argument(
        "--default-project",
        default=None,
        help="Optional project name to verify presence of",
    )
    p_status.set_defaults(func=cmd_status)

    p_fleet = sub.add_parser(
        "fleet",
        parents=[shared],
        help="Probe all configured Antigravity hosts in parallel (status, projects, quota)",
    )
    p_fleet.add_argument(
        "--hosts",
        help="Comma-separated host list overriding configured hosts (e.g. local,host-a,host-b)",
    )
    p_fleet.set_defaults(func=cmd_fleet)

    p_cfg = sub.add_parser(
        "config",
        parents=[shared],
        help="Show or update per-user defaults (~/.config/agy-session/config.json)",
    )
    p_cfg.add_argument(
        "--set-default-project",
        default=None,
        help="Set default project name/UUID for 'new' (pass '' to clear)",
    )
    p_cfg.add_argument(
        "--set-hosts",
        default=None,
        help="Set comma-separated default fleet hosts (e.g. local,host-a,host-b)",
    )
    p_cfg.add_argument(
        "--set-ssh-timeout",
        type=int,
        default=None,
        help="Set SSH ConnectTimeout in seconds",
    )
    p_cfg.set_defaults(func=cmd_config)

    p_rpc = sub.add_parser(
        "rpc", parents=[shared], help="Call any LanguageServerService ConnectRPC method"
    )
    p_rpc.add_argument("method", help="RPC method name (e.g. ListBackgroundTasks)")
    p_rpc.add_argument("payload", nargs="?", default="{}", help="JSON request object")
    p_rpc.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds")
    p_rpc.set_defaults(func=cmd_rpc)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    cfg = load_config(ns.config)

    if ns.host and not _is_local_host(ns.host):
        if ns.command in ("fleet", "config"):
            raise RuntimeError(
                f"Command '{ns.command}' runs locally and cannot be combined with --host."
            )
        if ns.command == "quota" and (ns.fleet or ns.hosts):
            raise RuntimeError(
                "Use either --host or --fleet/--hosts with 'quota', not both."
            )
        if ns.command == "new" and getattr(ns, "dry_run", False):
            validated_host = _validate_host(ns.host)
            prepared = prepare_new_request(ns)
            remote_args, _ = _build_remote_args(
                ns, cfg.get("default_project"), prepared_new=prepared
            )
            return _emit_new_dry_run(
                host=validated_host,
                project=_resolve_remote_project_selector(
                    ns.project, cfg.get("default_project")
                ),
                ns=ns,
                prepared=prepared,
                args_key="remoteArgs",
                args_value=remote_args,
            )
        remote_args, proc_timeout = _build_remote_args(ns, cfg.get("default_project"))
        proc = run_remote(
            ns.host,
            remote_args,
            ssh_timeout=cfg["ssh_timeout"],
            proc_timeout=proc_timeout,
        )
        if proc.stdout:
            sys.stdout.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        return proc.returncode

    return ns.func(ns, cfg)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
