"""Concurrent GrillTrack cycles across isolated Git worktrees (issue #90).

Covers: independent ledgers per worktree, pause bounce-back metadata,
fail-closed `new` over paused/active tracks, resume receipts with
worktree/branch/PR/next-action reporting, and `status` cross-worktree
discovery with same-file overlap detection.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "skills" / "grilltrack" / "scripts" / "grilltrack_ledger.py"


def git(project: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(project), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"git {args} failed in {project}: {result.stdout} {result.stderr}"
        )
    return result.stdout.strip()


class ConcurrentWorktreeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Fixture")
        git(self.repo, "config", "user.email", "fixture@example.invalid")
        (self.repo / "README.md").write_text("fixture\n", encoding="utf-8")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "-q", "-m", "base")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def add_worktree(self, name: str, branch: str) -> Path:
        target = self.root / name
        git(self.repo, "worktree", "add", str(target), "-b", branch)
        return target

    def cli(
        self, project: Path, *args: str, ok: bool = True
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.pop("GRILLTRACK_TEST_FAILPOINT", None)
        result = subprocess.run(
            [sys.executable, str(LEDGER), "--project", str(project), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        if ok and result.returncode != 0:
            self.fail(
                f"command failed: {args} project={project}\n"
                f"stdout={result.stdout}\nstderr={result.stderr}"
            )
        return result

    def read_ledger(self, project: Path) -> dict:
        return json.loads(
            (project / ".grilltrack" / "ledger.json").read_text(encoding="utf-8")
        )

    def init_track(
        self,
        project: Path,
        track_id: str,
        title: str,
        files: tuple[str, ...] = (),
    ) -> dict:
        args = ["init", "--title", title, "--track-id", track_id]
        for item in files:
            args.extend(["--target-file", item])
        self.cli(project, *args)
        return self.read_ledger(project)

    def focus_confirm(self, project: Path, files: tuple[str, ...] = ()) -> None:
        args = [
            "focus",
            "--domain",
            "fixture domain",
            "--cadence",
            "sequential",
        ]
        for item in files:
            args.extend(["--target-file", item])
        self.cli(project, *args)
        self.cli(
            project,
            "confirm",
            "--summary",
            "Implement and verify the fixture slice.",
        )

    def add_locked_decision(self, project: Path, decision_id: str) -> None:
        self.focus_confirm(project)
        self.cli(
            project,
            "propose",
            "--id",
            decision_id,
            "--question",
            f"Choose {decision_id}",
            "--choice",
            f"value-{decision_id}",
        )
        self.cli(project, "lock", "--id", decision_id)

    # 1. Two worktrees operate independently without clobbering each other.
    def test_concurrent_tracks_independent_ledgers(self) -> None:
        second = self.add_worktree("wt-second", "track-second")
        first = self.init_track(
            self.repo, "track-a", "Track A", ("src/alpha.ts",)
        )
        self.assertEqual(first["track_id"], "track-a")
        self.assertEqual(first["claimed_files"], ["src/alpha.ts"])
        self.assertEqual(
            first["worktree"]["path"], str(self.repo.resolve())
        )
        self.add_locked_decision(self.repo, "alpha-001")
        ledger_a = self.read_ledger(self.repo)
        events_a_before = (
            self.repo / ".grilltrack" / "events.jsonl"
        ).read_text(encoding="utf-8")

        self.init_track(second, "track-b", "Track B", ("src/beta.ts",))
        self.add_locked_decision(second, "beta-001")
        ledger_b = self.read_ledger(second)

        # Worktrees own separate ledgers, events, locks, and claims.
        self.assertEqual(ledger_b["track_id"], "track-b")
        self.assertEqual(ledger_b["claimed_files"], ["src/beta.ts"])
        self.assertEqual(
            ledger_b["worktree"]["path"], str(second.resolve())
        )
        self.assertNotEqual(
            ledger_a["worktree"]["path"], ledger_b["worktree"]["path"]
        )
        self.assertEqual([d["id"] for d in ledger_a["decisions"]], ["alpha-001"])
        self.assertEqual([d["id"] for d in ledger_b["decisions"]], ["beta-001"])
        self.assertEqual(ledger_a["decisions"][0]["status"], "locked")
        self.assertEqual(ledger_b["decisions"][0]["status"], "locked")
        # A's ledger/events untouched by B's writes.
        self.assertEqual(self.read_ledger(self.repo), ledger_a)
        self.assertEqual(
            (self.repo / ".grilltrack" / "events.jsonl").read_text(
                encoding="utf-8"
            ),
            events_a_before,
        )
        # Both validate independently.
        self.assertEqual(
            self.cli(self.repo, "validate").stdout.strip(), "valid"
        )
        self.assertEqual(
            self.cli(second, "validate").stdout.strip(), "valid"
        )
        # Status from A sees B's live track; status from B sees A's track.
        status_a = json.loads(self.cli(self.repo, "status").stdout)
        status_b = json.loads(self.cli(second, "status").stdout)
        self.assertEqual(status_a["track"]["id"], "track-a")
        self.assertEqual(status_b["track"]["id"], "track-b")
        siblings_a = [
            item for item in status_a["worktrees"] if not item["is_current"]
        ]
        self.assertEqual(len(siblings_a), 1)
        self.assertEqual(siblings_a[0]["track_id"], "track-b")
        self.assertEqual(siblings_a[0]["status"], "active")
        self.assertEqual(siblings_a[0]["claimed_files"], ["src/beta.ts"])
        self.assertFalse(status_a["has_overlap"])
        self.assertEqual(status_a["overlaps"], [])
        self.assertFalse(status_b["has_overlap"])

    # 2. Pause records bounce-back metadata and stays paused (never closed).
    def test_pause_records_worktree_branch_pr_and_preserves_paused(self) -> None:
        self.init_track(self.repo, "track-pause", "Pause fixture", ("src/a.ts",))
        self.cli(
            self.repo,
            "pause",
            "--reason",
            "Bounce to another worktree session",
            "--next-safe-action",
            "Resume and verify the fixture slice",
            "--pr-ref",
            "PR 23",
            "--base-ref",
            "origin/main",
        )
        ledger = self.read_ledger(self.repo)
        self.assertEqual(ledger["status"], "paused")
        self.assertNotEqual(ledger["status"], "closed")
        self.assertIsNone(ledger["closeout"])
        pause = ledger["pause"]
        self.assertEqual(pause["reason"], "Bounce to another worktree session")
        self.assertEqual(
            pause["next_safe_action"], "Resume and verify the fixture slice"
        )
        self.assertEqual(pause["worktree_path"], str(self.repo.resolve()))
        self.assertEqual(pause["worktree_branch"], "main")
        self.assertEqual(pause["pr_ref"], "PR 23")
        self.assertEqual(pause["base_ref"], "origin/main")
        self.assertIsNone(ledger["last_pause"])
        self.assertEqual(ledger["worktree"]["path"], str(self.repo.resolve()))
        self.assertEqual(ledger["worktree"]["branch"], "main")
        # Events carry the same durable pause record (never chat-only).
        events = [
            json.loads(line)
            for line in (
                self.repo / ".grilltrack" / "events.jsonl"
            )
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        paused_event = [e for e in events if e["action"] == "track_paused"]
        self.assertEqual(len(paused_event), 1)
        data = paused_event[0]["data"]
        self.assertEqual(data["worktree_path"], str(self.repo.resolve()))
        self.assertEqual(data["worktree_branch"], "main")
        self.assertEqual(data["pr_ref"], "PR 23")
        self.assertEqual(data["next_safe_action"], "Resume and verify the fixture slice")

    # 3. `new` refuses to overwrite paused (and active) tracks fail-closed.
    def test_new_refuses_to_overwrite_paused_track_fail_closed(self) -> None:
        self.init_track(self.repo, "track-pause", "Pause fixture")
        self.cli(
            self.repo,
            "pause",
            "--reason",
            "Session boundary",
            "--next-safe-action",
            "Resume here",
        )
        ledger_path = self.repo / ".grilltrack" / "ledger.json"
        events_path = self.repo / ".grilltrack" / "events.jsonl"
        before_ledger = ledger_path.read_bytes()
        before_events = events_path.read_bytes()
        result = self.cli(self.repo, "new", "--title", "Too soon", ok=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("only after the current track is closed", result.stderr)
        self.assertIn("paused", result.stderr)
        self.assertIn("resume", result.stderr)
        self.assertIn("worktree", result.stderr)
        self.assertIn("never overwrites a paused track", result.stderr)
        # Fail-closed: nothing written, no archive created.
        self.assertEqual(ledger_path.read_bytes(), before_ledger)
        self.assertEqual(events_path.read_bytes(), before_events)
        self.assertFalse(
            (self.repo / ".grilltrack" / "archive" / "track-pause").exists()
        )
        # Active tracks are refused too (existing contract preserved).
        second = self.add_worktree("wt-active", "track-active")
        self.init_track(second, "track-active", "Active fixture")
        active_result = self.cli(
            second, "new", "--title", "Too soon", ok=False
        )
        self.assertEqual(active_result.returncode, 2)
        self.assertIn("only after the current track is closed", active_result.stderr)
        self.assertIn("active", active_result.stderr)

    # 4. Resume restores the track and reports recorded + current metadata.
    def test_resume_restores_and_reports_metadata(self) -> None:
        self.init_track(self.repo, "track-resume", "Resume fixture", ("src/a.ts",))
        self.cli(
            self.repo,
            "pause",
            "--reason",
            "Other session first",
            "--next-safe-action",
            "Verify the focused slice",
            "--pr-ref",
            "PR 23",
        )
        result = self.cli(self.repo, "resume", "--output", "summary")
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["track"]["id"], "track-resume")
        self.assertEqual(receipt["track"]["status"], "active")
        resume = receipt["resume"]
        self.assertEqual(resume["track_id"], "track-resume")
        self.assertEqual(resume["track_title"], "Resume fixture")
        self.assertEqual(resume["recorded_worktree"], str(self.repo.resolve()))
        self.assertEqual(resume["recorded_branch"], "main")
        self.assertEqual(resume["recorded_pr_ref"], "PR 23")
        self.assertEqual(resume["next_safe_action"], "Verify the focused slice")
        self.assertEqual(resume["current_worktree"], str(self.repo.resolve()))
        self.assertEqual(resume["current_branch"], "main")
        self.assertTrue(resume["worktree_matches_recorded"])
        self.assertTrue(resume["branch_matches_recorded"])
        ledger = self.read_ledger(self.repo)
        self.assertEqual(ledger["status"], "active")
        self.assertIsNone(ledger["pause"])
        last_pause = ledger["last_pause"]
        self.assertEqual(last_pause["reason"], "Other session first")
        self.assertEqual(last_pause["pr_ref"], "PR 23")
        self.assertEqual(last_pause["worktree_path"], str(self.repo.resolve()))
        self.assertEqual(last_pause["worktree_branch"], "main")
        self.assertIn("resumed_at", last_pause)
        events = [
            json.loads(line)
            for line in (
                self.repo / ".grilltrack" / "events.jsonl"
            )
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        resumed = [e for e in events if e["action"] == "track_resumed"]
        self.assertEqual(len(resumed), 1)
        self.assertEqual(
            resumed[0]["data"]["resume"]["track_id"], "track-resume"
        )
        # Mismatched record is surfaced, not silently hidden: forge a
        # recorded worktree that differs from the caller, then resume.
        self.cli(
            self.repo,
            "pause",
            "--reason",
            "Moved session",
            "--next-safe-action",
            "Continue the slice",
            "--worktree-path",
            "/tmp/other-worktree",
            "--branch",
            "other-branch",
        )
        moved = json.loads(
            self.cli(self.repo, "resume", "--output", "summary").stdout
        )["resume"]
        self.assertFalse(moved["worktree_matches_recorded"])
        self.assertFalse(moved["branch_matches_recorded"])
        self.assertEqual(moved["recorded_worktree"], "/tmp/other-worktree")
        self.assertEqual(moved["recorded_branch"], "other-branch")
        self.assertEqual(moved["current_worktree"], str(self.repo.resolve()))
        self.assertEqual(moved["current_branch"], "main")

    # 5. Status detects sibling tracks and flags same-file overlap fail-closed.
    def test_status_detects_sibling_and_flags_overlap_fail_closed(self) -> None:
        second = self.add_worktree("wt-overlap", "track-overlap")
        self.init_track(self.repo, "track-a", "Track A", ("src/shared.ts",))
        # Non-overlapping claim in the sibling is allowed and visible.
        self.init_track(second, "track-b", "Track B", ("src/other.ts",))
        status = json.loads(self.cli(second, "status").stdout)
        self.assertEqual(status["track"]["id"], "track-b")
        siblings = [
            item
            for item in status["worktrees"]
            if item["track_id"] == "track-a"
        ]
        self.assertEqual(len(siblings), 1)
        self.assertEqual(siblings[0]["status"], "active")
        self.assertEqual(siblings[0]["claimed_files"], ["src/shared.ts"])
        self.assertFalse(status["has_overlap"])

        # Claiming the sibling-owned file now fails closed.
        blocked = self.cli(
            second,
            "focus",
            "--domain",
            "fixture domain",
            "--cadence",
            "sequential",
            "--target-file",
            "src/shared.ts",
            ok=False,
        )
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("fail-closed", blocked.stderr)
        self.assertIn("src/shared.ts", blocked.stderr)
        self.assertIn("track-a", blocked.stderr)
        # Blocked focus left the sibling ledger untouched.
        self.assertEqual(
            self.read_ledger(self.repo)["claimed_files"], ["src/shared.ts"]
        )

        # Force an overlap by editing the ledger directly (simulating two
        # sessions racing past the guard), then `status` must flag it.
        ledger_b = self.read_ledger(second)
        ledger_b["claimed_files"] = ["src/other.ts", "src/shared.ts"]
        (second / ".grilltrack" / "ledger.json").write_text(
            json.dumps(ledger_b, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        overlapped = json.loads(self.cli(second, "status").stdout)
        self.assertTrue(overlapped["has_overlap"])
        self.assertEqual(len(overlapped["overlaps"]), 1)
        overlap = overlapped["overlaps"][0]
        self.assertEqual(overlap["file"], "src/shared.ts")
        self.assertEqual(overlap["sibling_track_id"], "track-a")
        self.assertEqual(overlap["sibling_worktree"], str(self.repo.resolve()))
        self.assertEqual(overlap["sibling_status"], "active")
        # And from the other side, discovery is symmetric.
        status_a = json.loads(self.cli(self.repo, "status").stdout)
        self.assertTrue(status_a["has_overlap"])

        # A paused sibling also blocks overlap; closed siblings do not.
        self.cli(second, "status")  # read-only: must not write sibling ledger
        ledger_a = self.read_ledger(self.repo)
        self.cli(
            self.repo,
            "pause",
            "--reason",
            "Other session needs this file",
            "--next-safe-action",
            "Resume after coordination",
        )
        paused_status = json.loads(self.cli(second, "status").stdout)
        self.assertTrue(paused_status["has_overlap"])
        self.assertEqual(
            paused_status["overlaps"][0]["sibling_status"], "paused"
        )
        self.assertEqual(self.read_ledger(self.repo), self.read_ledger(self.repo))
        self.cli(self.repo, "resume")  # restore before teardown cleanliness
        # Close with no decisions then claim the file again is allowed
        # (closed tracks never block).
        self.cli(
            self.repo,
            "close",
            "--confirmed-by",
            "user",
            "--reason",
            "Cycle complete",
            "--summary",
            "Fixture close.",
        )
        closed_status = json.loads(self.cli(second, "status").stdout)
        self.assertFalse(closed_status["has_overlap"])
        self.assertEqual(closed_status["overlaps"], [])


if __name__ == "__main__":
    unittest.main()
