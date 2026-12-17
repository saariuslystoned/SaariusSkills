#!/usr/bin/env python3
"""Create and evolve a durable, non-destructive GrillTrack ledger."""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "grilltrack/v0.1"
NEW_TRACK_ROLLOVER_FILE = "new_track_rollover.json"
NEW_TRACK_ROLLOVER_SCHEMA = "grilltrack/new-track-rollover/v1"
ACTIVATIONS = {"implicit", "$grilltrack"}
DECISION_STATES = {
    "proposed",
    "locked",
    "implemented",
    "verified",
    "reopened",
    "superseded",
    "needs_reverification",
    "deferred",
}
DECISION_SCOPES = {"durable", "slice", "deferral"}
TRACK_STATES = {"active", "paused", "closed"}
CADENCES = {"sequential", "frontier-batch"}
REVIEW_RESULTS = {"clean", "findings"}
REVIEW_CLASSIFICATIONS = {
    "required_fix",
    "reject_false_positive",
    "defer",
    "human_gate",
}
BLOCKING_CLOSE_STATES = {
    "proposed",
    "locked",
    "implemented",
    "reopened",
    "needs_reverification",
}
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
GIT_SOURCE_IDENTITY_PATTERN = re.compile(r"^git:[0-9a-f]{40}$")
SHA256_SOURCE_IDENTITY_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
NEW_TRACK_FAILPOINTS = {"after_archive", "after_ledger", "after_rollover_stage"}


class LedgerError(RuntimeError):
    """A user-correctable ledger or transition error."""


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def require_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LedgerError(f"{label} must be a non-empty string")
    return value.strip()


def normalize_activation(value: str | None) -> str:
    mechanism = (value or "implicit").strip() or "implicit"
    if mechanism not in ACTIVATIONS:
        raise LedgerError(
            "activation must be implicit or $grilltrack"
        )
    return mechanism


def validate_id(value: str, label: str) -> str:
    value = require_text(value, label)
    if not ID_PATTERN.fullmatch(value):
        raise LedgerError(
            f"{label} must match {ID_PATTERN.pattern} (lower-case, max 64 chars)"
        )
    return value


def validate_source_identity(value: str) -> str:
    value = require_text(value, "review source identity")
    if not (
        GIT_SOURCE_IDENTITY_PATTERN.fullmatch(value)
        or SHA256_SOURCE_IDENTITY_PATTERN.fullmatch(value)
    ):
        raise LedgerError(
            "review source identity must be git:<40-lowercase-hex> or "
            "sha256:<64-lowercase-hex>"
        )
    return value


def normalize_claimed_file(value: Any) -> str:
    """Normalize a declared target file to a project-relative POSIX path."""
    text = require_text(value, "target file")
    text = text.replace("\\", "/").strip()
    if text.startswith("/") or re.match(r"^[A-Za-z]:/", text):
        raise LedgerError(
            "target files must be project-relative paths, got: " + text
        )
    normalized = posixpath.normpath(text)
    if normalized in (".", ""):
        raise LedgerError("target file must name a file, got: " + text)
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise LedgerError(
            "target files must not contain '..', got: " + text
        )
    if parts and parts[0] == ".grilltrack":
        raise LedgerError(
            "target files must not claim .grilltrack state, got: " + text
        )
    return "/".join(parts)


def normalize_claimed_files(values: Any) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise LedgerError("claimed_files must be an array")
    return sorted({normalize_claimed_file(item) for item in values})


def _git_text(project: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(project), *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _git_branch(project: Path) -> str | None:
    branch = _git_text(project, "branch", "--show-current")
    if branch:
        return branch
    ref = _git_text(project, "rev-parse", "--abbrev-ref", "HEAD")
    if ref and ref != "HEAD":
        return ref
    return None


def detect_worktree_context(project: Path, base_ref: str | None = None) -> dict[str, Any]:
    """Best-effort worktree/branch/base detection; never fails hard."""
    path = Path(project).expanduser().resolve()
    branch = _git_branch(path)
    is_git = _git_text(path, "rev-parse", "--show-toplevel") is not None
    resolved_base: str | None = None
    if base_ref is not None and str(base_ref).strip():
        resolved_base = str(base_ref).strip()
    elif is_git and _git_text(path, "rev-parse", "--verify", "refs/remotes/origin/main") is not None:
        resolved_base = "origin/main"
    return {"path": str(path), "branch": branch, "base_ref": resolved_base, "is_git": is_git}


def _paths_equal(left: str | None, right: str | None) -> bool:
    if left is None or right is None:
        return True
    try:
        return str(Path(left).expanduser().resolve()) == str(
            Path(right).expanduser().resolve()
        )
    except OSError:
        return left == right


def read_sibling_ledger(worktree: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Read a sibling worktree ledger read-only; never writes or raises."""
    ledger_path = Path(worktree) / ".grilltrack" / "ledger.json"
    if not ledger_path.is_file():
        return None, None
    try:
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"unreadable ledger: {exc}"
    if not isinstance(data, dict):
        return None, "ledger must be a JSON object"
    return data, None


def discover_sibling_tracks(project: Path) -> list[dict[str, Any]]:
    """List git worktrees and their GrillTrack ledgers, read-only.

    Falls back to the current directory alone when git worktrees are
    unavailable (not a Git repo, old git, or timeout).
    """
    project = Path(project).expanduser().resolve()
    current_branch = _git_branch(project)
    entries: list[dict[str, Any]] = []
    raw = _git_text(project, "worktree", "list", "--porcelain")
    if raw is not None and raw.strip():
        current: dict[str, Any] = {}
        for line in raw.splitlines() + [""]:
            if line.startswith("worktree "):
                if current:
                    entries.append(current)
                current = {"worktree": line.split(" ", 1)[1].strip(), "branch": None}
            elif line.startswith("branch "):
                ref = line.split(" ", 1)[1].strip()
                if ref.startswith("refs/heads/"):
                    current["branch"] = ref[len("refs/heads/"):]
            elif line == "":
                if current:
                    entries.append(current)
                    current = {}
            elif line == "detached" and current:
                current["branch"] = None
        if current:
            entries.append(current)
    if not entries:
        entries = [{"worktree": str(project), "branch": current_branch}]
    siblings: list[dict[str, Any]] = []
    for entry in entries:
        worktree = Path(entry["worktree"])
        try:
            resolved = str(worktree.expanduser().resolve())
        except OSError:
            resolved = str(worktree)
        is_current = _paths_equal(resolved, str(project))
        branch = entry.get("branch")
        track_id: str | None = None
        status: str | None = None
        title: str | None = None
        claimed_files: list[str] = []
        ledger_error: str | None = None
        data, error = read_sibling_ledger(worktree)
        if error is not None:
            ledger_error = error
        elif data is not None:
            track_id = data.get("track_id") if isinstance(data.get("track_id"), str) else None
            status = data.get("status") if isinstance(data.get("status"), str) else None
            title = data.get("title") if isinstance(data.get("title"), str) else None
            raw_claims = data.get("claimed_files", [])
            if isinstance(raw_claims, list):
                claimed_files = sorted(
                    {item for item in raw_claims if isinstance(item, str) and item.strip()}
                )
        siblings.append(
            {
                "worktree": resolved,
                "branch": branch,
                "is_current": is_current,
                "track_id": track_id,
                "status": status,
                "title": title,
                "claimed_files": claimed_files,
                "ledger_error": ledger_error,
            }
        )
    return siblings


def find_overlaps(
    claimed_files: list[str], siblings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Deterministic same-file overlap between claims and live siblings."""
    claims = set(claimed_files)
    if not claims:
        return []
    overlaps: list[dict[str, Any]] = []
    for sibling in siblings:
        if sibling.get("is_current"):
            continue
        if sibling.get("status") not in {"active", "paused"}:
            continue
        if sibling.get("track_id") is None:
            continue
        for item in sibling.get("claimed_files", []):
            if item in claims:
                overlaps.append(
                    {
                        "file": item,
                        "sibling_track_id": sibling["track_id"],
                        "sibling_worktree": sibling["worktree"],
                        "sibling_branch": sibling.get("branch"),
                        "sibling_status": sibling.get("status"),
                    }
                )
    overlaps.sort(key=lambda item: (item["file"], item["sibling_track_id"]))
    return overlaps


def check_overlap_or_fail(
    project: Path, claimed_files: list[str]
) -> None:
    overlaps = find_overlaps(claimed_files, discover_sibling_tracks(project))
    if overlaps:
        detail = "; ".join(
            f"{item['file']} claimed by track {item['sibling_track_id']!r} "
            f"({item['sibling_status']} in {item['sibling_worktree']})"
            for item in overlaps
        )
        raise LedgerError(
            "concurrent worktree overlap (fail-closed; do not claim the same "
            "file from two worktrees): " + detail + ". Choose a different "
            "file, consolidate into one worktree, or coordinate with the "
            "owning session."
        )


class Store:
    def __init__(self, project: str) -> None:
        self.project = Path(project).expanduser().resolve()
        if not self.project.is_dir():
            raise LedgerError(f"project directory does not exist: {self.project}")
        self.state_dir = self.project / ".grilltrack"
        self.ledger_path = self.state_dir / "ledger.json"
        self.events_path = self.state_dir / "events.jsonl"
        self.archive_root = self.state_dir / "archive"
        self.rollover_state_path = self.state_dir / "work" / NEW_TRACK_ROLLOVER_FILE

    def guard_state_dir(self) -> None:
        if self.state_dir.is_symlink():
            raise LedgerError(".grilltrack must not be a symlink")

    def initialize_dirs(self) -> None:
        self.guard_state_dir()
        self.state_dir.mkdir(mode=0o755, exist_ok=False)
        (self.state_dir / "proof").mkdir()
        (self.state_dir / "work").mkdir()
        (self.state_dir / ".gitignore").write_text("work/\n", encoding="utf-8")

    def guard_reconciliation(self) -> None:
        journal = self.state_dir / "work" / "reconcile-transaction.json"
        if journal.exists() or journal.is_symlink():
            raise LedgerError("reconciliation interrupted; rerun the exact reconcile --apply command")

    def load(self) -> dict[str, Any]:
        self.guard_state_dir()
        self.guard_reconciliation()
        if not self.ledger_path.is_file():
            raise LedgerError(
                f"no ledger found at {self.ledger_path}; initialize a track first"
            )
        try:
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LedgerError(f"cannot read ledger: {exc}") from exc
        validate_ledger(data)
        return data

    def write_projection(self, ledger: dict[str, Any]) -> None:
        validate_ledger(ledger)
        payload = json.dumps(ledger, indent=2, sort_keys=True) + "\n"
        self.state_dir.mkdir(mode=0o755, exist_ok=True)
        fd, temporary = tempfile.mkstemp(
            prefix=".ledger-", suffix=".json", dir=self.state_dir
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.ledger_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def append_event(self, action: str, data: dict[str, Any]) -> None:
        line = self.event_line(action, data)
        with self.events_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def event_line(self, action: str, data: dict[str, Any]) -> str:
        event = {
            "event_id": str(uuid.uuid4()),
            "at": utc_now(),
            "action": action,
            "data": data,
        }
        return json.dumps(event, sort_keys=True) + "\n"

    def replace_events(self, action: str, data: dict[str, Any]) -> None:
        line = self.event_line(action, data)
        fd, temporary = tempfile.mkstemp(
            prefix=".events-", suffix=".jsonl", dir=self.state_dir
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.events_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def write_rollover_state(self, data: dict[str, Any]) -> None:
        self.rollover_state_path.parent.mkdir(mode=0o755, exist_ok=True)
        payload = json.dumps(data, sort_keys=True, indent=2) + "\n"
        fd, temporary = tempfile.mkstemp(
            prefix=".rollover-", suffix=".json", dir=self.rollover_state_path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.rollover_state_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def read_rollover_state(self) -> dict[str, Any] | None:
        if not self.rollover_state_path.is_file():
            return None
        try:
            data = json.loads(self.rollover_state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LedgerError(f"cannot read rollover state: {exc}") from exc
        if not isinstance(data, dict):
            raise LedgerError("rollover state must be an object")
        expected = {
            "schema_version",
            "predecessor_track_id",
            "successor_track_id",
            "title",
            "mechanism",
            "stage",
        }
        if not expected.issubset(data):
            raise LedgerError("rollover state missing required fields")
        if data["schema_version"] != NEW_TRACK_ROLLOVER_SCHEMA:
            raise LedgerError("unsupported rollover state schema")
        if data["stage"] not in {"started", "archived", "ledger_written"}:
            raise LedgerError(f"unknown rollover state stage: {data['stage']}")
        validate_id(data["predecessor_track_id"], "predecessor_track_id")
        validate_id(data["successor_track_id"], "successor_track_id")
        data["title"] = require_text(data["title"], "rollover title")
        if data["mechanism"] not in ACTIVATIONS:
            raise LedgerError("rollover mechanism must be implicit or $grilltrack")
        return data

    def clear_rollover_state(self) -> None:
        if self.rollover_state_path.exists():
            self.rollover_state_path.unlink()

    def archive_closed(self, ledger: dict[str, Any]) -> str:
        if ledger["status"] != "closed":
            raise LedgerError("only a closed track can be archived")
        validate_ledger(ledger)
        if self.archive_root.is_symlink():
            raise LedgerError(".grilltrack/archive must not be a symlink")
        self.archive_root.mkdir(mode=0o755, exist_ok=True)
        archive_dir = self.archive_root / ledger["track_id"]
        archive_ref = f".grilltrack/archive/{ledger['track_id']}"

        if archive_dir.exists():
            if archive_dir.is_symlink():
                raise LedgerError(f"track archive must not be a symlink: {archive_ref}")
            archived_ledger = archive_dir / "ledger.json"
            archived_events = archive_dir / "events.jsonl"
            if (
                archived_ledger.is_file()
                and archived_events.is_file()
                and archived_ledger.read_bytes() == self.ledger_path.read_bytes()
                and archived_events.read_bytes() == self.events_path.read_bytes()
            ):
                return archive_ref
            raise LedgerError(f"track archive already exists: {archive_ref}")

        temporary = Path(
            tempfile.mkdtemp(prefix=".archive-", dir=self.archive_root)
        )
        try:
            shutil.copy2(self.ledger_path, temporary / "ledger.json")
            shutil.copy2(self.events_path, temporary / "events.jsonl")
            os.replace(temporary, archive_dir)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
        return archive_ref

    def archived_track_ids(self) -> set[str]:
        if not self.archive_root.is_dir():
            return set()
        return {item.name for item in self.archive_root.iterdir()}

    def persist(
        self, ledger: dict[str, Any], action: str, data: dict[str, Any]
    ) -> None:
        ledger["updated_at"] = utc_now()
        validate_ledger(ledger)
        self.write_projection(ledger)
        self.append_event(action, data)


def decision_map(ledger: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {decision["id"]: decision for decision in ledger["decisions"]}


def transition(
    decision: dict[str, Any],
    new_status: str,
    note: str,
    changes: dict[str, Any] | None = None,
) -> None:
    old_status = decision["status"]
    snapshot = {
        "at": utc_now(),
        "from": old_status,
        "to": new_status,
        "note": note,
        "choice": decision.get("choice"),
        "implementation_ref": decision.get("implementation_ref"),
        "verification_ref": decision.get("verification_ref"),
        "review_ref": decision.get("review_ref"),
        "review_source_identity": decision.get("review_source_identity"),
        "review_result": decision.get("review_result"),
        "review_classifications": decision.get("review_classifications"),
        "repair_required": decision.get("repair_required", False),
    }
    decision.setdefault("history", []).append(snapshot)
    if changes:
        decision.update(changes)
    decision["status"] = new_status
    decision["updated_at"] = utc_now()


def transitive_dependents(
    decisions: dict[str, dict[str, Any]], root_id: str
) -> list[dict[str, Any]]:
    affected: list[dict[str, Any]] = []
    frontier = {root_id}
    seen = {root_id}
    while frontier:
        next_frontier: set[str] = set()
        for decision in decisions.values():
            if decision["id"] in seen:
                continue
            if frontier.intersection(decision["dependencies"]):
                affected.append(decision)
                seen.add(decision["id"])
                next_frontier.add(decision["id"])
        frontier = next_frontier
    return affected


def mark_dependents_for_reverification(
    ledger: dict[str, Any], root_id: str, reason: str
) -> list[str]:
    decisions = decision_map(ledger)
    affected_ids: list[str] = []
    for dependent in transitive_dependents(decisions, root_id):
        if dependent["status"] not in {"locked", "implemented", "verified"}:
            continue
        transition(
            dependent,
            "needs_reverification",
            f"dependency {root_id} changed: {reason}",
            {
                "review_ref": None,
                "review_source_identity": None,
                "review_result": None,
                "review_classifications": [],
                "repair_required": False,
            },
        )
        affected_ids.append(dependent["id"])
    return affected_ids


def validate_ledger(ledger: Any) -> None:
    if not isinstance(ledger, dict):
        raise LedgerError("ledger must be a JSON object")
    if ledger.get("schema_version") != SCHEMA_VERSION:
        raise LedgerError(f"schema_version must be {SCHEMA_VERSION}")
    validate_id(ledger.get("track_id"), "track_id")
    predecessor = ledger.get("predecessor_track_id")
    if predecessor is not None:
        predecessor = validate_id(predecessor, "predecessor_track_id")
        if predecessor == ledger["track_id"]:
            raise LedgerError("a track cannot be its own predecessor")
    require_text(ledger.get("title"), "title")
    if ledger.get("status") not in TRACK_STATES:
        raise LedgerError(f"track status must be one of {sorted(TRACK_STATES)}")
    require_text(ledger.get("created_at"), "created_at")
    require_text(ledger.get("updated_at"), "updated_at")

    def validate_pause_record(record: Any, label: str) -> None:
        if record is None:
            return
        if not isinstance(record, dict):
            raise LedgerError(f"{label} must be an object or null")
        require_text(record.get("reason"), f"{label}.reason")
        require_text(record.get("next_safe_action"), f"{label}.next_safe_action")
        require_text(record.get("paused_at"), f"{label}.paused_at")
        artifact_refs = record.get("artifact_refs")
        if not isinstance(artifact_refs, list) or not all(
            isinstance(item, str) and item.strip() for item in artifact_refs
        ):
            raise LedgerError(f"{label}.artifact_refs must be strings")
        for optional_text in ("worktree_path", "pr_ref", "base_ref"):
            value = record.get(optional_text)
            if value is not None:
                require_text(value, f"{label}.{optional_text}")
        for optional_branch in ("worktree_branch",):
            value = record.get(optional_branch)
            if value is not None:
                require_text(value, f"{label}.{optional_branch}")

    pause = ledger.get("pause")
    last_pause = ledger.get("last_pause")
    validate_pause_record(pause, "pause")
    validate_pause_record(last_pause, "last_pause")
    if ledger["status"] == "paused" and "pause" in ledger and pause is None:
        raise LedgerError("paused track requires an active pause record")
    if ledger["status"] != "paused" and pause is not None:
        raise LedgerError("only a paused track may have an active pause record")

    worktree = ledger.get("worktree")
    if worktree is not None:
        if not isinstance(worktree, dict):
            raise LedgerError("worktree must be an object or null")
        require_text(worktree.get("path"), "worktree.path")
        if worktree.get("branch") is not None:
            require_text(worktree.get("branch"), "worktree.branch")
        if worktree.get("base_ref") is not None:
            require_text(worktree.get("base_ref"), "worktree.base_ref")
    if "claimed_files" in ledger:
        claims = ledger.get("claimed_files")
        if not isinstance(claims, list) or not all(
            isinstance(item, str) and item.strip() for item in claims
        ):
            raise LedgerError("claimed_files must be an array of strings")
        if len(claims) != len(set(claims)):
            raise LedgerError("claimed_files contains duplicates")

    focus = ledger.get("current_focus")
    if focus is not None:
        if not isinstance(focus, dict):
            raise LedgerError("current_focus must be an object or null")
        require_text(focus.get("domain"), "current_focus.domain")
        if focus.get("cadence") not in CADENCES:
            raise LedgerError(
                f"current_focus.cadence must be one of {sorted(CADENCES)}"
            )
        if not isinstance(focus.get("confirmed"), bool):
            raise LedgerError("current_focus.confirmed must be boolean")

    decisions = ledger.get("decisions")
    if not isinstance(decisions, list):
        raise LedgerError("decisions must be an array")
    by_id: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        if not isinstance(decision, dict):
            raise LedgerError("every decision must be an object")
        decision_id = validate_id(decision.get("id"), "decision.id")
        if decision_id in by_id:
            raise LedgerError(f"duplicate decision id: {decision_id}")
        by_id[decision_id] = decision
        require_text(decision.get("domain"), f"{decision_id}.domain")
        require_text(decision.get("question"), f"{decision_id}.question")
        require_text(decision.get("choice"), f"{decision_id}.choice")
        if decision.get("status") not in DECISION_STATES:
            raise LedgerError(
                f"{decision_id}.status must be one of {sorted(DECISION_STATES)}"
            )
        scope = decision.get("scope", "durable")
        if scope not in DECISION_SCOPES:
            raise LedgerError(
                f"{decision_id}.scope must be one of {sorted(DECISION_SCOPES)}"
            )
        revisit_when = decision.get("revisit_when")
        if scope == "deferral":
            require_text(revisit_when, f"{decision_id}.revisit_when")
        elif revisit_when is not None:
            require_text(revisit_when, f"{decision_id}.revisit_when")
        dependencies = decision.get("dependencies")
        if not isinstance(dependencies, list) or not all(
            isinstance(item, str) for item in dependencies
        ):
            raise LedgerError(f"{decision_id}.dependencies must be an array of ids")
        if len(dependencies) != len(set(dependencies)):
            raise LedgerError(f"{decision_id}.dependencies contains duplicates")
        if decision_id in dependencies:
            raise LedgerError(f"{decision_id} cannot depend on itself")
        if not isinstance(decision.get("history"), list):
            raise LedgerError(f"{decision_id}.history must be an array")
        if not isinstance(decision.get("review_history", []), list):
            raise LedgerError(f"{decision_id}.review_history must be an array")
        if not isinstance(decision.get("repair_required", False), bool):
            raise LedgerError(f"{decision_id}.repair_required must be boolean")
        if decision["status"] in {"implemented", "verified"}:
            require_text(
                decision.get("implementation_ref"),
                f"{decision_id}.implementation_ref",
            )
        if decision["status"] == "verified":
            require_text(
                decision.get("verification_ref"),
                f"{decision_id}.verification_ref",
            )

        review_ref = decision.get("review_ref")
        review_source_identity = decision.get("review_source_identity")
        review_result = decision.get("review_result")
        review_classifications = decision.get("review_classifications", [])
        review_values = (review_ref, review_source_identity, review_result)
        if any(item is not None for item in review_values):
            require_text(review_ref, f"{decision_id}.review_ref")
            validate_source_identity(review_source_identity)
            if review_result not in REVIEW_RESULTS:
                raise LedgerError(
                    f"{decision_id}.review_result must be one of "
                    f"{sorted(REVIEW_RESULTS)}"
                )
            if not isinstance(review_classifications, list) or not all(
                item in REVIEW_CLASSIFICATIONS for item in review_classifications
            ):
                raise LedgerError(
                    f"{decision_id}.review_classifications must use "
                    f"{sorted(REVIEW_CLASSIFICATIONS)}"
                )
            if len(review_classifications) != len(set(review_classifications)):
                raise LedgerError(
                    f"{decision_id}.review_classifications contains duplicates"
                )
            if review_result == "clean" and review_classifications:
                raise LedgerError(
                    f"{decision_id} clean review cannot have classifications"
                )
            if review_result == "findings" and not review_classifications:
                raise LedgerError(
                    f"{decision_id} findings review requires classifications"
                )
        elif review_classifications:
            raise LedgerError(
                f"{decision_id}.review_classifications requires a review"
            )

    compacted_ids: set[str] = set()
    raw_compacted = ledger.get("compacted_decision_ids")
    if raw_compacted is not None:
        if not isinstance(raw_compacted, list) or not all(
            isinstance(item, str) for item in raw_compacted
        ):
            raise LedgerError("compacted_decision_ids must be an array of ids")
        for item in raw_compacted:
            compacted_ids.add(validate_id(item, "compacted_decision_id"))
        overlap = compacted_ids.intersection(by_id)
        if overlap:
            raise LedgerError(
                "compacted_decision_ids overlaps active decisions: "
                + ", ".join(sorted(overlap))
            )

    known_ids = set(by_id).union(compacted_ids)
    for decision_id, decision in by_id.items():
        missing = [
            item for item in decision["dependencies"] if item not in known_ids
        ]
        if missing:
            raise LedgerError(
                f"{decision_id} has missing dependencies: {', '.join(missing)}"
            )
        superseded_by = decision.get("superseded_by")
        if decision["status"] == "superseded":
            if superseded_by not in known_ids or superseded_by == decision_id:
                raise LedgerError(
                    f"{decision_id}.superseded_by must name another decision"
                )

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(decision_id: str) -> None:
        if decision_id in visiting:
            raise LedgerError(f"dependency cycle includes {decision_id}")
        if decision_id in visited:
            return
        visiting.add(decision_id)
        for dependency in by_id[decision_id]["dependencies"]:
            if dependency in by_id:
                visit(dependency)
        visiting.remove(decision_id)
        visited.add(decision_id)

    for decision_id in by_id:
        visit(decision_id)

    recommendation = ledger.get("recommendation")
    if recommendation is not None:
        if not isinstance(recommendation, dict):
            raise LedgerError("recommendation must be an object or null")
        recommended = require_text(
            recommendation.get("recommended"), "recommendation.recommended"
        )
        alternatives = recommendation.get("alternatives")
        if not isinstance(alternatives, list) or not all(
            isinstance(item, str) and item.strip() for item in alternatives
        ):
            raise LedgerError("recommendation.alternatives must be strings")
        if len(alternatives) > 2:
            raise LedgerError("recommendation allows at most two alternatives")
        if recommended in alternatives or len(alternatives) != len(set(alternatives)):
            raise LedgerError("recommendation choices must be distinct")

    if ledger["status"] == "closed":
        if not isinstance(ledger.get("closeout"), dict):
            raise LedgerError("closed ledger requires closeout")
        blocking = [
            item["id"]
            for item in decisions
            if item["status"] in BLOCKING_CLOSE_STATES
        ]
        if blocking:
            raise LedgerError(
                "closed ledger has unresolved decisions: " + ", ".join(blocking)
            )


def fail_if_requested(point: str) -> None:
    requested = os.environ.get("GRILLTRACK_TEST_FAILPOINT")
    if requested is None:
        return
    if requested == point:
        raise LedgerError(f"simulated failure at {point}")
    if requested not in NEW_TRACK_FAILPOINTS:
        raise LedgerError(f"unknown failure point: {requested}")


def require_mutable(ledger: dict[str, Any]) -> None:
    if ledger["status"] == "closed":
        raise LedgerError("closed tracks are immutable")


def require_active(ledger: dict[str, Any]) -> None:
    require_mutable(ledger)
    if ledger["status"] != "active":
        raise LedgerError("track must be active")


def complete_active_pause(ledger: dict[str, Any]) -> None:
    if ledger.get("pause") is not None:
        completed_pause = copy.deepcopy(ledger["pause"])
        completed_pause["resumed_at"] = utc_now()
        ledger["last_pause"] = completed_pause
    ledger["pause"] = None


def get_decision(ledger: dict[str, Any], decision_id: str) -> dict[str, Any]:
    decision_id = validate_id(decision_id, "decision id")
    try:
        return decision_map(ledger)[decision_id]
    except KeyError as exc:
        raise LedgerError(f"unknown decision: {decision_id}") from exc


def output(
    ledger: dict[str, Any],
    *,
    store: Store | None = None,
    args: argparse.Namespace | None = None,
    decision_id: str | None = None,
    affected_count: int | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    if args is None or getattr(args, "output", "full") == "full":
        print(json.dumps(ledger, indent=2, sort_keys=True))
        return

    receipt: dict[str, Any] = {
        "command": args.command,
        "track": {
            "id": ledger["track_id"],
            "status": ledger["status"],
        },
        "updated_at": ledger["updated_at"],
        "durable_paths": {
            "ledger": str(store.ledger_path) if store is not None else None,
            "events": str(store.events_path) if store is not None else None,
        },
    }
    if decision_id is not None:
        decision = get_decision(ledger, decision_id)
        receipt["decision"] = {
            "id": decision["id"],
            "status": decision["status"],
        }
    if affected_count is not None:
        receipt["affected_decision_count"] = affected_count
    if extra:
        receipt.update(extra)
    print(json.dumps(receipt, sort_keys=True))


def validate_rollover_successor_ledger(
    ledger: dict[str, Any],
    *,
    predecessor_track_id: str,
    successor_track_id: str,
    title: str,
    mechanism: str,
) -> None:
    if ledger["status"] != "active":
        raise LedgerError(
            "in-progress track rollover expects an active successor ledger"
        )
    if ledger["track_id"] != successor_track_id:
        raise LedgerError(
            "in-progress track rollover has mismatched successor track id"
        )
    if ledger.get("predecessor_track_id") != predecessor_track_id:
        raise LedgerError(
            "in-progress track rollover predecessor mismatch"
        )
    if ledger["title"] != title:
        raise LedgerError("in-progress track rollover successor title mismatch")
    activation = ledger.get("last_activation")
    if (
        not isinstance(activation, dict)
        or activation.get("mechanism") != mechanism
    ):
        raise LedgerError(
            "in-progress track rollover expects an active successor ledger"
        )
    if ledger.get("decisions") != []:
        raise LedgerError(
            "in-progress track rollover successor has unexpected decisions"
        )
    if ledger.get("current_focus") is not None:
        raise LedgerError(
            "in-progress track rollover successor must not have current focus"
        )
    if ledger.get("recommendation") is not None:
        raise LedgerError(
            "in-progress track rollover successor must not have recommendation"
        )
    if ledger.get("closeout") is not None:
        raise LedgerError(
            "in-progress track rollover successor must not have closeout"
        )


def new_ledger(
    args: argparse.Namespace,
    mechanism: str,
    predecessor_track_id: str | None = None,
    *,
    worktree_context: dict[str, Any] | None = None,
    claimed_files: list[str] | None = None,
) -> dict[str, Any]:
    track_id = (
        validate_id(args.track_id, "track_id")
        if args.track_id
        else f"gt-{dt.datetime.now(dt.timezone.utc):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"
    )
    now = utc_now()
    if worktree_context is None or not str(worktree_context.get("path") or "").strip():
        worktree_context = detect_worktree_context(Path.cwd())
    worktree = {
        "path": str(worktree_context.get("path") or os.getcwd()),
        "branch": worktree_context.get("branch"),
        "base_ref": worktree_context.get("base_ref"),
    }
    ledger = {
        "schema_version": SCHEMA_VERSION,
        "track_id": track_id,
        "title": require_text(args.title, "title"),
        "status": "active",
        "created_at": now,
        "updated_at": now,
        "current_focus": None,
        "decisions": [],
        "recommendation": None,
        "closeout": None,
        "pause": None,
        "last_pause": None,
        "claimed_files": sorted(set(claimed_files or [])),
        "worktree": worktree,
        "last_activation": {"mechanism": mechanism, "at": now},
    }
    if predecessor_track_id:
        ledger["predecessor_track_id"] = predecessor_track_id
    return ledger


def _new_target_files(args: argparse.Namespace) -> list[str]:
    return normalize_claimed_files(getattr(args, "target_file", None) or [])


def command_init(store: Store, args: argparse.Namespace) -> None:
    mechanism = normalize_activation(args.activation)
    if store.state_dir.exists():
        raise LedgerError(f"state already exists: {store.state_dir}")
    claimed_files = _new_target_files(args)
    check_overlap_or_fail(store.project, claimed_files)
    context = detect_worktree_context(store.project, getattr(args, "base_ref", None))
    ledger = new_ledger(
        args, mechanism, worktree_context=context, claimed_files=claimed_files
    )
    store.initialize_dirs()
    store.write_projection(ledger)
    store.replace_events(
        "track_initialized",
        {
            "track_id": ledger["track_id"],
            "claimed_files": claimed_files,
            "worktree": context["path"],
            "branch": context.get("branch"),
        },
    )
    output(ledger, store=store, args=args)


def _new_closed_only_error(previous: dict[str, Any]) -> LedgerError:
    status = previous.get("status")
    track_id = previous.get("track_id", "<unknown>")
    if status == "paused":
        return LedgerError(
            "start a next track only after the current track is closed: "
            f"current track {track_id!r} is paused in this worktree "
            f"({store_worktree_hint(previous)}); run `resume` to continue "
            "the paused track, close it only when the cycle is done, or "
            "create a separate isolated worktree/branch for a concurrent "
            "track — `new` never overwrites a paused track"
        )
    if status == "active":
        return LedgerError(
            "start a next track only after the current track is closed: "
            f"current track {track_id!r} is active in this worktree "
            f"({store_worktree_hint(previous)}); pause it for bounce-back, "
            "close it only when done, or use a separate isolated "
            "worktree/branch for a concurrent track — `new` never overwrites "
            "an active track"
        )
    return LedgerError("start a next track only after the current track is closed")


def store_worktree_hint(previous: dict[str, Any]) -> str:
    worktree = previous.get("worktree") if isinstance(previous.get("worktree"), dict) else {}
    path = worktree.get("path")
    branch = worktree.get("branch")
    if path and branch:
        return f"worktree {path}, branch {branch}"
    if path:
        return f"worktree {path}"
    if branch:
        return f"branch {branch}"
    return "this worktree"


def command_new(store: Store, args: argparse.Namespace) -> None:
    mechanism = normalize_activation(args.activation)
    previous = store.load()
    rollover = store.read_rollover_state()
    if rollover is not None:
        predecessor_track_id = rollover["predecessor_track_id"]
        successor_track_id = rollover["successor_track_id"]
        mechanism = rollover["mechanism"]
        if previous["status"] == "active":
            if previous["track_id"] != successor_track_id:
                raise LedgerError(
                    "track rollover recovery is in progress for "
                    f'{rollover["predecessor_track_id"]}'
                )
            if rollover["stage"] == "archived":
                validate_rollover_successor_ledger(
                    previous,
                    predecessor_track_id=predecessor_track_id,
                    successor_track_id=successor_track_id,
                    title=rollover["title"],
                    mechanism=mechanism,
                )
            elif rollover["stage"] != "ledger_written":
                raise LedgerError(
                    "cannot recover a new track rollover from this stage"
                )
        elif previous["status"] != "closed":
            raise _new_closed_only_error(previous)
        elif previous["track_id"] != rollover["predecessor_track_id"]:
            raise LedgerError(
                "unmatched rollover state for current track"
            )
    else:
        if previous["status"] != "closed":
            raise _new_closed_only_error(previous)
        claimed_files = _new_target_files(args)
        check_overlap_or_fail(store.project, claimed_files)
        predecessor_track_id = previous["track_id"]
        if args.track_id:
            successor_track_id = validate_id(args.track_id, "track_id")
            if successor_track_id == predecessor_track_id:
                raise LedgerError("new track id must not equal predecessor track id")
            if successor_track_id in store.archived_track_ids():
                raise LedgerError(
                    f"new track id already archived: {successor_track_id}"
                )
        else:
            archived_ids = store.archived_track_ids()
            while True:
                successor_track_id = (
                    f"gt-{dt.datetime.now(dt.timezone.utc):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"
                )
                if (
                    successor_track_id != predecessor_track_id
                    and successor_track_id not in archived_ids
                ):
                    break
        rollover = {
            "schema_version": NEW_TRACK_ROLLOVER_SCHEMA,
            "predecessor_track_id": predecessor_track_id,
            "successor_track_id": successor_track_id,
            "title": require_text(args.title, "title"),
            "mechanism": mechanism,
            "stage": "started",
        }
        store.write_rollover_state(rollover)

    if rollover["stage"] == "started":
        archive_ref = store.archive_closed(previous)
        rollover["archive_ref"] = archive_ref
        rollover["stage"] = "archived"
        store.write_rollover_state(rollover)
        fail_if_requested("after_archive")

    if rollover["stage"] in {"started", "archived"}:
        if rollover["stage"] == "archived" and previous["status"] == "active":
            ledger = previous
            validate_rollover_successor_ledger(
                ledger,
                predecessor_track_id=predecessor_track_id,
                successor_track_id=successor_track_id,
                title=rollover["title"],
                mechanism=mechanism,
            )
        else:
            if previous["status"] != "closed":
                raise LedgerError("cannot recover a new track rollover from this state")
            successor_context = detect_worktree_context(
                store.project, getattr(args, "base_ref", None)
            )
            ledger = new_ledger(
                argparse.Namespace(
                    track_id=successor_track_id,
                    title=rollover["title"],
                ),
                mechanism,
                predecessor_track_id,
                worktree_context=successor_context,
                claimed_files=_new_target_files(args),
            )
            store.write_projection(ledger)
            fail_if_requested("after_ledger")
            rollover["stage"] = "ledger_written"
            store.write_rollover_state(rollover)
            fail_if_requested("after_rollover_stage")
    elif rollover["stage"] == "ledger_written":
        ledger = store.load()
        validate_rollover_successor_ledger(
            ledger,
            predecessor_track_id=predecessor_track_id,
            successor_track_id=successor_track_id,
            title=rollover["title"],
            mechanism=mechanism,
        )

    store.replace_events(
        "track_initialized",
        {
            "track_id": successor_track_id,
            "predecessor_track_id": predecessor_track_id,
            "archive_ref": rollover["archive_ref"],
        },
    )
    store.clear_rollover_state()
    output(ledger, store=store, args=args)


def command_focus(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    claimed = _new_target_files(args)
    existing = list(ledger.get("claimed_files") or [])
    merged = sorted(set(existing).union(claimed))
    check_overlap_or_fail(store.project, claimed)
    ledger["claimed_files"] = merged
    ledger["current_focus"] = {
        "domain": require_text(args.domain, "domain"),
        "cadence": args.cadence,
        "confirmed": False,
        "status": "grilling",
        "summary": args.summary.strip(),
        "started_at": utc_now(),
    }
    store.persist(
        ledger,
        "focus_started",
        {
            "domain": args.domain,
            "cadence": args.cadence,
            "claimed_files": merged,
        },
    )
    output(ledger, store=store, args=args)


def command_confirm(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    focus = ledger.get("current_focus")
    if not focus:
        raise LedgerError("start a focused grill before confirmation")
    focus["confirmed"] = True
    focus["status"] = "confirmed"
    focus["summary"] = require_text(args.summary, "summary")
    focus["confirmed_at"] = utc_now()
    store.persist(ledger, "shared_understanding_confirmed", {"summary": args.summary})
    output(ledger, store=store, args=args)


def command_propose(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    focus = ledger.get("current_focus")
    if not focus:
        raise LedgerError("start a focused grill before proposing a decision")
    decision_id = validate_id(args.id, "decision id")
    existing = decision_map(ledger)
    compacted_ids = set(ledger.get("compacted_decision_ids") or [])
    if decision_id in existing or decision_id in compacted_ids:
        raise LedgerError(f"decision already exists: {decision_id}")
    dependencies = [validate_id(item, "dependency id") for item in args.depends_on]
    known = set(existing).union(compacted_ids)
    missing = [item for item in dependencies if item not in known]
    if missing:
        raise LedgerError("missing dependencies: " + ", ".join(missing))
    scope = (args.scope or "durable").strip()
    if scope not in DECISION_SCOPES:
        raise LedgerError(f"scope must be one of {sorted(DECISION_SCOPES)}")
    revisit_when: str | None = None
    if scope == "deferral":
        revisit_when = require_text(
            args.revisit_when, "revisit_when (--revisit-when required for --scope deferral)"
        )
    elif args.revisit_when is not None:
        revisit_when = require_text(args.revisit_when, "revisit_when")
    now = utc_now()
    ledger["decisions"].append(
        {
            "id": decision_id,
            "domain": focus["domain"],
            "scope": scope,
            "revisit_when": revisit_when,
            "question": require_text(args.question, "question"),
            "choice": require_text(args.choice, "choice"),
            "rationale": args.rationale.strip(),
            "dependencies": dependencies,
            "context_ref": args.context_ref,
            "baseline_ref": args.baseline_ref,
            "candidate_refs": args.candidate_ref,
            "implementation_ref": None,
            "verification_ref": None,
            "review_ref": None,
            "review_source_identity": None,
            "review_result": None,
            "review_classifications": [],
            "review_history": [],
            "repair_required": False,
            "delivery_ref": None,
            "superseded_by": None,
            "deferred_reason": None,
            "status": "proposed",
            "created_at": now,
            "updated_at": now,
            "history": [],
        }
    )
    store.persist(
        ledger,
        "decision_proposed",
        {"decision_id": decision_id, "scope": scope, "revisit_when": revisit_when},
    )
    output(ledger, store=store, args=args, decision_id=decision_id)


def command_lock(store: Store, args: argparse.Namespace) -> None:
    from grilltrack_gatekeeper import evaluate_decision_lock

    ledger = store.load()
    require_active(ledger)
    decision = get_decision(ledger, args.id)
    if decision["status"] not in {"proposed", "reopened"}:
        raise LedgerError("only proposed or reopened decisions can be locked")
    changes: dict[str, Any] = {}
    if args.choice:
        changes["choice"] = require_text(args.choice, "choice")
    if args.rationale is not None:
        changes["rationale"] = args.rationale.strip()

    effective_scope = args.scope or decision.get("scope") or "durable"
    if effective_scope not in DECISION_SCOPES:
        raise LedgerError(f"scope must be one of {sorted(DECISION_SCOPES)}")
    changes["scope"] = effective_scope

    effective_revisit = (
        args.revisit_when
        if args.revisit_when is not None
        else decision.get("revisit_when")
    )
    if effective_scope == "deferral":
        effective_revisit = require_text(
            effective_revisit,
            "revisit_when (--revisit-when required when locking --scope deferral)",
        )
        changes["revisit_when"] = effective_revisit
        effective_rationale = changes.get("rationale", decision.get("rationale", ""))
        deferred_reason = (
            f"{effective_revisit} ({effective_rationale})"
            if effective_rationale
            else effective_revisit
        )
        changes["deferred_reason"] = deferred_reason
        transition(
            decision,
            "deferred",
            "deferral recorded with explicit revisit trigger",
            changes,
        )
        store.persist(
            ledger,
            "decision_deferred",
            {
                "decision_id": decision["id"],
                "scope": "deferral",
                "revisit_when": effective_revisit,
            },
        )
        output(ledger, store=store, args=args, decision_id=decision["id"])
        return

    if effective_revisit is not None:
        changes["revisit_when"] = require_text(effective_revisit, "revisit_when")

    effective_choice = changes.get("choice", decision["choice"])
    effective_rationale = changes.get("rationale", decision.get("rationale", ""))
    gate_mode = args.gate
    if gate_mode is None:
        gate_mode = "auto" if args.user_reply else "heuristic"

    verdict = evaluate_decision_lock(
        decision_id=decision["id"],
        domain=decision["domain"],
        question=decision["question"],
        choice=effective_choice,
        rationale=effective_rationale,
        declared_scope=effective_scope,
        revisit_when=effective_revisit,
        user_reply=args.user_reply,
        mode=gate_mode,
    )
    if not verdict["passed"]:
        if not args.force_lock:
            raise LedgerError(verdict["reason"])
        override_reason = require_text(
            args.override_reason,
            "override_reason (--override-reason required with --force-lock)",
        )
        verdict = dict(verdict)
        verdict["overridden"] = True
        verdict["override_reason"] = override_reason

    changes["gate_evaluation"] = verdict
    transition(decision, "locked", "user accepted the scoped decision", changes)
    store.persist(
        ledger,
        "decision_locked",
        {
            "decision_id": decision["id"],
            "scope": effective_scope,
            "gate_provider": verdict["provider"],
            "gate_overlock_risk": verdict["overlock_risk"],
        },
    )
    output(ledger, store=store, args=args, decision_id=decision["id"])


def command_gate(store: Store, args: argparse.Namespace) -> None:
    from grilltrack_gatekeeper import evaluate_decision_lock

    if args.id:
        ledger = store.load()
        decision = get_decision(ledger, args.id)
        decision_id = decision["id"]
        domain = decision["domain"]
        question = args.question or decision["question"]
        choice = args.choice or decision["choice"]
        rationale = (
            args.rationale
            if args.rationale is not None
            else decision.get("rationale", "")
        )
        scope = args.scope or decision.get("scope") or "durable"
        revisit_when = args.revisit_when or decision.get("revisit_when")
    else:
        decision_id = "candidate"
        domain = args.domain or "general"
        question = require_text(args.question, "question")
        choice = require_text(args.choice, "choice")
        rationale = (args.rationale or "").strip()
        scope = args.scope or "durable"
        revisit_when = args.revisit_when

    verdict = evaluate_decision_lock(
        decision_id=decision_id,
        domain=domain,
        question=question,
        choice=choice,
        rationale=rationale,
        declared_scope=scope,
        revisit_when=revisit_when,
        user_reply=args.user_reply,
        mode=args.gate or "auto",
    )
    print(json.dumps(verdict, indent=2, sort_keys=True))
    if not verdict["passed"]:
        raise LedgerError(verdict["reason"])


def command_compact(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_mutable(ledger)
    store.archive_root.mkdir(mode=0o755, exist_ok=True)
    archive_path = store.archive_root / f"compacted-{ledger['track_id']}.json"
    archive_ref = f".grilltrack/archive/compacted-{ledger['track_id']}.json"

    existing_archive: dict[str, Any] = {
        "schema_version": "grilltrack/compacted-archive/v1",
        "track_id": ledger["track_id"],
        "decisions": {},
        "history_by_decision": {},
        "updated_at": utc_now(),
    }
    if archive_path.is_file():
        try:
            loaded_arch = json.loads(archive_path.read_text(encoding="utf-8"))
            if isinstance(loaded_arch, dict):
                existing_archive.update(loaded_arch)
        except (OSError, json.JSONDecodeError) as exc:
            raise LedgerError(f"cannot read compaction archive: {exc}") from exc

    active_decisions: list[dict[str, Any]] = []
    newly_archived_ids: list[str] = []
    trimmed_history_count = 0

    for decision in ledger["decisions"]:
        did = decision["id"]
        status = decision["status"]
        scope = decision.get("scope", "durable")
        should_archive = status == "superseded" or (
            status == "verified" and scope == "slice"
        )
        if should_archive:
            existing_archive.setdefault("decisions", {})[did] = copy.deepcopy(
                decision
            )
            newly_archived_ids.append(did)
        else:
            history = decision.get("history") or []
            if len(history) > 1:
                prior_history = existing_archive.setdefault(
                    "history_by_decision", {}
                ).setdefault(did, [])
                prior_history.extend(copy.deepcopy(history[:-1]))
                decision["history"] = [history[-1]]
                trimmed_history_count += len(history) - 1
            active_decisions.append(decision)

    compacted_ids = sorted(
        set(ledger.get("compacted_decision_ids") or []).union(newly_archived_ids)
    )
    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "archived_decision_ids": newly_archived_ids,
                    "total_compacted_decision_ids": len(compacted_ids),
                    "active_decision_count_after": len(active_decisions),
                    "trimmed_history_entries": trimmed_history_count,
                    "archive_ref": archive_ref,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return

    existing_archive["updated_at"] = utc_now()
    fd, temporary = tempfile.mkstemp(
        prefix=".compact-", suffix=".json", dir=store.archive_root
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(
                json.dumps(existing_archive, indent=2, sort_keys=True) + "\n"
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, archive_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

    ledger["decisions"] = active_decisions
    ledger["compacted_decision_ids"] = compacted_ids
    ledger["compaction_archive_ref"] = archive_ref
    store.persist(
        ledger,
        "ledger_compacted",
        {
            "archived_decision_ids": newly_archived_ids,
            "trimmed_history_entries": trimmed_history_count,
            "archive_ref": archive_ref,
        },
    )
    output(ledger, store=store, args=args)


def command_implement(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    focus = ledger.get("current_focus")
    if not focus or not focus.get("confirmed"):
        raise LedgerError("shared understanding must be confirmed before implementation")
    decision = get_decision(ledger, args.id)
    if decision["status"] not in {"locked", "needs_reverification"}:
        raise LedgerError(
            "implementation requires a locked or re-verification-needed decision"
        )
    transition(
        decision,
        "implemented",
        "bounded implementation recorded",
        {
            "implementation_ref": require_text(args.ref, "implementation ref"),
            "review_ref": None,
            "review_source_identity": None,
            "review_result": None,
            "review_classifications": [],
            "repair_required": False,
        },
    )
    store.persist(ledger, "decision_implemented", {"decision_id": decision["id"]})
    output(ledger, store=store, args=args, decision_id=decision["id"])


def command_verify(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    decision = get_decision(ledger, args.id)
    if decision.get("repair_required", False):
        raise LedgerError(
            "accepted review fix must be implemented before re-verification"
        )
    if decision["status"] not in {"implemented", "needs_reverification"}:
        raise LedgerError(
            "verification requires an implemented or re-verification-needed decision"
        )
    transition(
        decision,
        "verified",
        "verification recorded in cumulative context",
        {"verification_ref": require_text(args.ref, "verification ref")},
    )
    store.persist(ledger, "decision_verified", {"decision_id": decision["id"]})
    output(ledger, store=store, args=args, decision_id=decision["id"])


def command_review(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    decision = get_decision(ledger, args.id)
    if decision["status"] != "verified":
        raise LedgerError("review requires a verified decision")

    classifications = list(args.classification)
    if len(classifications) != len(set(classifications)):
        raise LedgerError("review classifications must be unique")
    if args.result == "clean" and classifications:
        raise LedgerError("clean review cannot have classifications")
    if args.result == "findings" and not classifications:
        raise LedgerError("findings review requires at least one classification")

    review_record = {
        "reviewed_at": utc_now(),
        "source_identity": validate_source_identity(args.source_identity),
        "ref": require_text(args.ref, "review ref"),
        "result": args.result,
        "classifications": classifications,
    }
    decision.setdefault("review_history", []).append(review_record)
    changes = {
        "review_ref": review_record["ref"],
        "review_source_identity": review_record["source_identity"],
        "review_result": review_record["result"],
        "review_classifications": classifications,
    }
    if "required_fix" in classifications:
        changes["repair_required"] = True
        transition(
            decision,
            "needs_reverification",
            "adjudicated review requires a fix",
            changes,
        )
    else:
        changes["repair_required"] = False
        decision.update(changes)
        decision["updated_at"] = utc_now()

    store.persist(
        ledger,
        "decision_reviewed",
        {"decision_id": decision["id"], **copy.deepcopy(review_record)},
    )
    output(ledger, store=store, args=args, decision_id=decision["id"])


def command_reopen(store: Store, args: argparse.Namespace) -> None:
    mechanism = normalize_activation(args.activation)
    ledger = store.load()
    require_mutable(ledger)
    if ledger["status"] == "paused":
        complete_active_pause(ledger)
        ledger["status"] = "active"
    decision = get_decision(ledger, args.id)
    if decision["status"] in {"reopened", "superseded"}:
        raise LedgerError("decision is already reopened or superseded")
    reason = require_text(args.reason, "reason")
    transition(decision, "reopened", reason)
    affected = mark_dependents_for_reverification(ledger, decision["id"], reason)
    ledger["current_focus"] = {
        "domain": decision["domain"],
        "cadence": "sequential",
        "confirmed": False,
        "status": "grilling",
        "summary": f"Reopen {decision['id']}: {reason}",
        "started_at": utc_now(),
    }
    ledger["last_activation"] = {"mechanism": mechanism, "at": utc_now()}
    store.persist(
        ledger,
        "decision_reopened",
        {"decision_id": decision["id"], "affected": affected, "reason": reason},
    )
    output(
        ledger,
        store=store,
        args=args,
        decision_id=decision["id"],
        affected_count=len(affected),
    )


def command_supersede(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    decision = get_decision(ledger, args.id)
    replacement = get_decision(ledger, args.by)
    if decision["id"] == replacement["id"]:
        raise LedgerError("a decision cannot supersede itself")
    if decision["status"] == "superseded":
        raise LedgerError("decision is already superseded")
    reason = require_text(args.reason, "reason")
    transition(
        decision,
        "superseded",
        reason,
        {"superseded_by": replacement["id"]},
    )
    affected = mark_dependents_for_reverification(ledger, decision["id"], reason)
    store.persist(
        ledger,
        "decision_superseded",
        {
            "decision_id": decision["id"],
            "replacement_id": replacement["id"],
            "affected": affected,
        },
    )
    output(
        ledger,
        store=store,
        args=args,
        decision_id=decision["id"],
        affected_count=len(affected),
    )


def command_defer(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    decision = get_decision(ledger, args.id)
    if decision["status"] == "superseded":
        raise LedgerError("superseded decisions cannot be deferred")
    reason = require_text(args.reason, "reason")
    transition(
        decision,
        "deferred",
        reason,
        {"deferred_reason": reason},
    )
    store.persist(ledger, "decision_deferred", {"decision_id": decision["id"]})
    output(ledger, store=store, args=args, decision_id=decision["id"])


def command_recommend(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    if len(args.alternative) > 2:
        raise LedgerError("provide at most two alternatives")
    ledger["recommendation"] = {
        "recommended": require_text(args.recommended, "recommended next grill"),
        "alternatives": [
            require_text(item, "alternative") for item in args.alternative
        ],
        "reason": require_text(args.reason, "reason"),
        "recorded_at": utc_now(),
    }
    if ledger.get("current_focus"):
        ledger["current_focus"]["status"] = "inspected"
    store.persist(ledger, "next_grill_recommended", ledger["recommendation"])
    output(ledger, store=store, args=args)


def command_pause(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    context = detect_worktree_context(
        store.project, getattr(args, "base_ref", None)
    )
    worktree_path = (
        str(getattr(args, "worktree_path", "") or "").strip() or context["path"]
    )
    branch = (
        str(getattr(args, "branch", "") or "").strip()
        or context.get("branch")
    )
    pr_ref = str(getattr(args, "pr_ref", "") or "").strip() or None
    base_ref = str(getattr(args, "base_ref", "") or "").strip() or context.get(
        "base_ref"
    )
    pause_record = {
        "reason": require_text(args.reason, "reason"),
        "next_safe_action": require_text(
            args.next_safe_action, "next safe action"
        ),
        "artifact_refs": [
            require_text(item, "artifact ref") for item in args.artifact_ref
        ],
        "paused_at": utc_now(),
        "worktree_path": worktree_path,
        "worktree_branch": branch,
        "pr_ref": pr_ref,
        "base_ref": base_ref,
    }
    ledger["status"] = "paused"
    ledger["pause"] = pause_record
    # Refresh the live worktree projection so resume/status detect drift.
    ledger["worktree"] = {
        "path": worktree_path,
        "branch": branch,
        "base_ref": base_ref,
    }
    store.persist(ledger, "track_paused", copy.deepcopy(pause_record))
    output(ledger, store=store, args=args)


def command_resume(store: Store, args: argparse.Namespace) -> None:
    mechanism = normalize_activation(args.activation)
    ledger = store.load()
    require_mutable(ledger)
    if ledger["status"] != "paused":
        raise LedgerError("only a paused track can be resumed")
    pause_record = ledger.get("pause") if isinstance(ledger.get("pause"), dict) else {}
    worktree_obj = ledger.get("worktree") if isinstance(ledger.get("worktree"), dict) else {}
    recorded_worktree = pause_record.get("worktree_path") or worktree_obj.get("path")
    recorded_branch = pause_record.get("worktree_branch", worktree_obj.get("branch"))
    recorded_pr = pause_record.get("pr_ref")
    recorded_base = pause_record.get("base_ref") or worktree_obj.get("base_ref")
    next_action = pause_record.get("next_safe_action")
    context = detect_worktree_context(store.project, None)
    current_worktree = context["path"]
    current_branch = context.get("branch")
    worktree_matches = _paths_equal(recorded_worktree, current_worktree)
    branch_matches = (
        recorded_branch is None
        or current_branch is None
        or str(recorded_branch) == str(current_branch)
    )
    resume_report = {
        "track_id": ledger["track_id"],
        "track_title": ledger.get("title"),
        "recorded_worktree": recorded_worktree,
        "recorded_branch": recorded_branch,
        "recorded_pr_ref": recorded_pr,
        "recorded_base_ref": recorded_base,
        "next_safe_action": next_action,
        "current_worktree": current_worktree,
        "current_branch": current_branch,
        "worktree_matches_recorded": worktree_matches,
        "branch_matches_recorded": branch_matches,
    }
    complete_active_pause(ledger)
    ledger["status"] = "active"
    ledger["last_activation"] = {"mechanism": mechanism, "at": utc_now()}
    ledger["worktree"] = {
        "path": current_worktree,
        "branch": current_branch,
        "base_ref": recorded_base or context.get("base_ref"),
    }
    store.persist(
        ledger,
        "track_resumed",
        {"activation": mechanism, "resume": resume_report},
    )
    output(ledger, store=store, args=args, extra={"resume": resume_report})


def command_close(store: Store, args: argparse.Namespace) -> None:
    ledger = store.load()
    require_active(ledger)
    if args.confirmed_by.strip().lower() != "user":
        raise LedgerError("closeout requires --confirmed-by user")
    blocking = [
        decision["id"]
        for decision in ledger["decisions"]
        if decision["status"] in BLOCKING_CLOSE_STATES
    ]
    if blocking:
        raise LedgerError(
            "resolve, verify, supersede, or defer before closeout: "
            + ", ".join(blocking)
        )
    ledger["status"] = "closed"
    if ledger.get("current_focus"):
        ledger["current_focus"]["status"] = "closed"
    ledger["closeout"] = {
        "confirmed_by": "user",
        "closed_at": utc_now(),
        "reason": require_text(args.reason, "reason"),
        "summary": require_text(args.summary, "summary"),
        "proof_refs": args.proof_ref,
        "reviews": [
            {
                "decision_id": item["id"],
                "ref": item["review_ref"],
                "source_identity": item["review_source_identity"],
                "result": item["review_result"],
                "classifications": item.get("review_classifications", []),
            }
            for item in ledger["decisions"]
            if item.get("review_ref") is not None
        ],
        "verified_decisions": [
            item["id"] for item in ledger["decisions"] if item["status"] == "verified"
        ],
        "superseded_decisions": [
            item["id"]
            for item in ledger["decisions"]
            if item["status"] == "superseded"
        ],
        "deferred_decisions": [
            item["id"] for item in ledger["decisions"] if item["status"] == "deferred"
        ],
    }
    store.persist(ledger, "track_closed", copy.deepcopy(ledger["closeout"]))
    output(ledger, store=store, args=args)


def command_status(store: Store, args: argparse.Namespace) -> None:
    """Cross-worktree discovery: current track + siblings + overlaps."""
    context = detect_worktree_context(store.project, None)
    siblings = discover_sibling_tracks(store.project)
    ledger: dict[str, Any] | None = None
    ledger_error: str | None = None
    if store.ledger_path.is_file():
        try:
            ledger = store.load()
        except LedgerError as exc:
            ledger_error = str(exc)
    elif store.ledger_path.is_symlink():
        ledger_error = "ledger path is a symlink"
    current_claims: list[str] = []
    if ledger is not None:
        raw_claims = ledger.get("claimed_files", [])
        if isinstance(raw_claims, list):
            current_claims = sorted(
                {item for item in raw_claims if isinstance(item, str)}
            )
    overlaps = find_overlaps(current_claims, siblings)
    status_payload: dict[str, Any] = {
        "project": str(store.project),
        "current_worktree": context["path"],
        "current_branch": context.get("branch"),
        "current_base_ref": context.get("base_ref"),
        "track": None,
        "worktrees": siblings,
        "overlaps": overlaps,
        "has_overlap": bool(overlaps),
    }
    if ledger is not None:
        status_payload["track"] = {
            "id": ledger.get("track_id"),
            "status": ledger.get("status"),
            "title": ledger.get("title"),
            "worktree": ledger.get("worktree"),
            "claimed_files": current_claims,
            "pause": ledger.get("pause"),
            "last_pause": ledger.get("last_pause"),
            "decision_count": len(ledger.get("decisions") or []),
        }
    if ledger_error is not None:
        status_payload["ledger_error"] = ledger_error
    print(json.dumps(status_payload, indent=2, sort_keys=True))


def add_output_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--output",
        choices=("full", "summary"),
        default="full",
        help="output full ledger (default) or a bounded JSON receipt",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project",
        default=".",
        help="project root that owns .grilltrack/ (default: current directory)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="initialize the first track")
    init.add_argument("--activation", default="implicit")
    init.add_argument("--title", required=True)
    init.add_argument("--track-id")
    init.add_argument(
        "--target-file",
        action="append",
        default=[],
        help="declared target file owned by this track (project-relative; repeatable)",
    )
    init.add_argument(
        "--base-ref",
        help="intended base ref for this worktree (e.g. origin/main or a stacked PR branch)",
    )
    add_output_option(init)
    init.set_defaults(handler=command_init)

    new = subparsers.add_parser(
        "new", help="preserve a closed track and initialize the next track"
    )
    new.add_argument("--activation", default="implicit")
    new.add_argument("--title", required=True)
    new.add_argument("--track-id")
    new.add_argument(
        "--target-file",
        action="append",
        default=[],
        help="declared target file owned by this track (project-relative; repeatable)",
    )
    new.add_argument(
        "--base-ref",
        help="intended base ref for this worktree (e.g. origin/main or a stacked PR branch)",
    )
    add_output_option(new)
    new.set_defaults(handler=command_new)

    status = subparsers.add_parser(
        "status",
        help="show current track plus sibling worktree tracks and same-file overlaps",
    )
    status.set_defaults(handler=command_status)

    show = subparsers.add_parser("show", help="print the current ledger")
    show.set_defaults(handler=lambda store, args: output(store.load()))

    validate = subparsers.add_parser("validate", help="validate the current ledger")
    validate.set_defaults(
        handler=lambda store, args: (
            validate_ledger(store.load()),
            print("valid"),
        )
    )

    focus = subparsers.add_parser("focus", help="start a focused grill")
    focus.add_argument("--domain", required=True)
    focus.add_argument("--cadence", choices=sorted(CADENCES), required=True)
    focus.add_argument("--summary", default="")
    focus.add_argument(
        "--target-file",
        action="append",
        default=[],
        help="declared target file owned by the focused grill (repeatable)",
    )
    add_output_option(focus)
    focus.set_defaults(handler=command_focus)

    confirm = subparsers.add_parser(
        "confirm", help="record explicit shared-understanding confirmation"
    )
    confirm.add_argument("--summary", required=True)
    add_output_option(confirm)
    confirm.set_defaults(handler=command_confirm)

    propose = subparsers.add_parser("propose", help="record a proposed decision")
    propose.add_argument("--id", required=True)
    propose.add_argument("--question", required=True)
    propose.add_argument("--choice", required=True)
    propose.add_argument("--rationale", default="")
    propose.add_argument(
        "--scope",
        choices=sorted(DECISION_SCOPES),
        default="durable",
        help="decision lifetime scope: durable (default), slice (PR/milestone), or deferral (requires --revisit-when)",
    )
    propose.add_argument(
        "--revisit-when",
        help="explicit trigger condition to revisit a deferred decision (required when --scope deferral)",
    )
    propose.add_argument("--depends-on", action="append", default=[])
    propose.add_argument("--context-ref")
    propose.add_argument("--baseline-ref")
    propose.add_argument("--candidate-ref", action="append", default=[])
    add_output_option(propose)
    propose.set_defaults(handler=command_propose)

    lock = subparsers.add_parser("lock", help="lock a proposed or reopened decision")
    lock.add_argument("--id", required=True)
    lock.add_argument("--choice")
    lock.add_argument("--rationale")
    lock.add_argument(
        "--scope",
        choices=sorted(DECISION_SCOPES),
        help="override decision scope when locking (durable, slice, or deferral)",
    )
    lock.add_argument(
        "--revisit-when",
        help="revisit condition when locking a deferral decision",
    )
    lock.add_argument(
        "--user-reply",
        help="verbatim user reply endorsing this lock (enables live Jev / OpenAI gpt-6.1-sol gatekeeper check)",
    )
    lock.add_argument(
        "--gate",
        choices=("auto", "jev", "openai", "heuristic", "off"),
        default=None,
        help="lock gatekeeper mode (default: auto when --user-reply is supplied, else heuristic)",
    )
    lock.add_argument(
        "--force-lock",
        action="store_true",
        help="override a gatekeeper overlock rejection (requires --override-reason)",
    )
    lock.add_argument(
        "--override-reason",
        help="explicit reason for overriding a gatekeeper rejection",
    )
    add_output_option(lock)
    lock.set_defaults(handler=command_lock)

    gate = subparsers.add_parser(
        "gate",
        help="evaluate a proposed decision or candidate choice against the Jev / OpenAI gpt-6.1-sol lock gatekeeper",
    )
    gate.add_argument("--id", help="existing decision id in ledger")
    gate.add_argument("--domain", help="domain name when evaluating without --id")
    gate.add_argument("--question", help="question text")
    gate.add_argument("--choice", help="proposed choice text")
    gate.add_argument("--rationale", help="proposed rationale text")
    gate.add_argument(
        "--scope",
        choices=sorted(DECISION_SCOPES),
        default=None,
    )
    gate.add_argument("--revisit-when")
    gate.add_argument("--user-reply", help="verbatim user reply")
    gate.add_argument(
        "--gate",
        choices=("auto", "jev", "openai", "heuristic"),
        default="auto",
    )
    gate.set_defaults(handler=command_gate)

    compact = subparsers.add_parser(
        "compact",
        help="archive superseded decisions, verified slice decisions, and verbose per-decision history into .grilltrack/archive/",
    )
    compact.add_argument(
        "--dry-run",
        action="store_true",
        help="preview compaction counts without modifying the ledger",
    )
    add_output_option(compact)
    compact.set_defaults(handler=command_compact)

    implement = subparsers.add_parser(
        "implement", help="record bounded implementation"
    )
    implement.add_argument("--id", required=True)
    implement.add_argument("--ref", required=True)
    add_output_option(implement)
    implement.set_defaults(handler=command_implement)

    verify = subparsers.add_parser("verify", help="record cumulative verification")
    verify.add_argument("--id", required=True)
    verify.add_argument("--ref", required=True)
    add_output_option(verify)
    verify.set_defaults(handler=command_verify)

    review = subparsers.add_parser(
        "review", help="record exact-source review and adjudication"
    )
    review.add_argument("--id", required=True)
    review.add_argument("--source-identity", required=True)
    review.add_argument("--ref", required=True)
    review.add_argument("--result", choices=sorted(REVIEW_RESULTS), required=True)
    review.add_argument(
        "--classification",
        choices=sorted(REVIEW_CLASSIFICATIONS),
        action="append",
        default=[],
    )
    add_output_option(review)
    review.set_defaults(handler=command_review)

    reopen = subparsers.add_parser("reopen", help="reopen a prior decision")
    reopen.add_argument("--activation", default="implicit")
    reopen.add_argument("--id", required=True)
    reopen.add_argument("--reason", required=True)
    add_output_option(reopen)
    reopen.set_defaults(handler=command_reopen)

    supersede = subparsers.add_parser(
        "supersede", help="supersede one decision with another"
    )
    supersede.add_argument("--id", required=True)
    supersede.add_argument("--by", required=True)
    supersede.add_argument("--reason", required=True)
    add_output_option(supersede)
    supersede.set_defaults(handler=command_supersede)

    defer = subparsers.add_parser("defer", help="defer a decision with risk")
    defer.add_argument("--id", required=True)
    defer.add_argument("--reason", required=True)
    add_output_option(defer)
    defer.set_defaults(handler=command_defer)

    recommend = subparsers.add_parser(
        "recommend", help="record the next-grill recommendation"
    )
    recommend.add_argument("--recommended", required=True)
    recommend.add_argument("--alternative", action="append", default=[])
    recommend.add_argument("--reason", required=True)
    add_output_option(recommend)
    recommend.set_defaults(handler=command_recommend)

    pause = subparsers.add_parser("pause", help="pause a track")
    pause.add_argument("--reason", required=True)
    pause.add_argument("--next-safe-action", required=True)
    pause.add_argument("--artifact-ref", action="append", default=[])
    pause.add_argument("--worktree-path", help="worktree path to record (default: detected)")
    pause.add_argument("--branch", help="branch to record (default: detected)")
    pause.add_argument("--pr-ref", help="PR ref to record (e.g. PR url or number)")
    pause.add_argument("--base-ref", help="intended base ref (default: origin/main when present)")
    add_output_option(pause)
    pause.set_defaults(handler=command_pause)

    resume = subparsers.add_parser("resume", help="resume a paused track")
    resume.add_argument("--activation", default="implicit")
    add_output_option(resume)
    resume.set_defaults(handler=command_resume)

    close = subparsers.add_parser("close", help="close after user confirmation")
    close.add_argument("--confirmed-by", required=True)
    close.add_argument("--reason", required=True)
    close.add_argument("--summary", required=True)
    close.add_argument("--proof-ref", action="append", default=[])
    add_output_option(close)
    close.set_defaults(handler=command_close)

    reconcile = subparsers.add_parser("reconcile", help="plan or explicitly apply a same-repository fork join")
    reconcile.add_argument("--base-ref", required=True)
    reconcile.add_argument("--current-ref", required=True)
    reconcile.add_argument("--incoming-ref", required=True)
    reconcile.add_argument("--title", required=True)
    reconcile.add_argument("--adjudication-file")
    reconcile.add_argument("--apply", metavar="PLAN_SHA256")
    def reconcile_handler(store, args):
        from grilltrack_reconcile import reconcile_command
        reconcile_command(store, args, sys.modules[__name__])
    reconcile.set_defaults(handler=reconcile_handler)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        store = Store(args.project)
        if args.command != "reconcile":
            store.guard_reconciliation()
        if args.command != "new":
            rollover = store.read_rollover_state()
            if rollover is not None:
                raise LedgerError(
                    "track rollover recovery in progress for "
                    f'{rollover["predecessor_track_id"]}; '
                    "rerun `new` to finish recovery"
                )
        result = args.handler(store, args)
        if isinstance(result, tuple):
            _ = result
        return 0
    except LedgerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
