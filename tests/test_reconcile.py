from __future__ import annotations

import copy
import errno
import fcntl
import json
import hashlib
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

CLI = Path(__file__).resolve().parents[1] / "skills/grilltrack/scripts/grilltrack_ledger.py"
ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-09-01T00:00:00+00:00"


def retention_modules():
    sys.path.insert(0, str(CLI.parent))
    import grilltrack_retention
    import grilltrack_reconcile
    return grilltrack_retention, grilltrack_reconcile


def retained(project, plan_id):
    """Read logical bytes in assertions, independent of physical layout."""
    root = project / '.grilltrack/lineage'
    pointer = root / plan_id / 'retention.json'
    if not pointer.exists():
        if (root / plan_id / 'plan.json').is_file():
            return {str(p.relative_to(root / plan_id)): p.read_bytes()
                    for p in (root / plan_id).rglob('*') if p.is_file()}
        _, reconcile = retention_modules()
        physical = {str(p.relative_to(root)): p.read_bytes()
                    for p in root.rglob('*') if p.is_file() and not p.name.startswith('.reconcile-')}
        prefix = plan_id + '/'
        return {name.removeprefix(prefix): raw for name, raw in reconcile.decode_lineage(physical).items()
                if name.startswith(prefix)}
    codec, _ = retention_modules()
    objects = {p.name: p.read_bytes() for p in (root / 'objects/sha256').iterdir()
               if not p.name.startswith('.reconcile-')}
    return codec.unpack(json.loads(pointer.read_text())['root'], objects)


def retained_leaf_path(project, plan_id, name):
    root = project / '.grilltrack/lineage'
    if (root / plan_id / 'plan.json').is_file():
        return root / plan_id / name
    data = retained(project, plan_id)[name]
    return root / 'objects/sha256' / hashlib.sha256(data).hexdigest()


def rewrite_retained(project, plan_id, name, mutate):
    """A neutral fixture can forge valid addresses to test source provenance."""
    codec, _ = retention_modules()
    files = retained(project, plan_id)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'artifact'
        path.write_bytes(files[name])
        mutate(path)
        files[name] = path.read_bytes()
    root, objects = codec.pack(files)
    lineage = project / '.grilltrack/lineage'
    for key, data in objects.items():
        (lineage / 'objects/sha256' / key).write_bytes(data)
    (lineage / plan_id / 'retention.json').write_text(json.dumps({'schema': 'grilltrack/retained/v2', 'root': root}, sort_keys=True, indent=2) + '\n')
    (lineage / plan_id / 'applied.json').write_text(json.dumps({'schema': 'grilltrack/applied-ref/v2', 'plan_id': plan_id, 'root': root}, sort_keys=True, indent=2) + '\n')


def decision(key):
    return {"id": key, "domain": "fixture", "question": "Choose " + key,
            "choice": "value-" + key, "status": "verified", "dependencies": [],
            "history": [], "review_history": [], "implementation_ref": "fixture:source",
            "verification_ref": "fixture:proof", "review_ref": "fixture:review",
            "review_source_identity": "git:" + "1" * 40, "review_result": "clean",
            "review_classifications": [], "repair_required": False}


def ledger(track, decisions, status="active", predecessor=None):
    value = {"schema_version": "grilltrack/v0.1", "track_id": track, "title": "Synthetic fork",
             "status": status, "created_at": NOW, "updated_at": NOW, "current_focus": None,
             "decisions": decisions, "closeout": {} if status == "closed" else None,
             "recommendation": None, "pause": None, "last_pause": None}
    if predecessor:
        value["predecessor_track_id"] = predecessor
    if status == "paused":
        value["pause"] = {"reason": "fixture pause", "next_safe_action": "reconcile",
                          "paused_at": NOW, "artifact_refs": []}
    return value


def events(start, count, last_action=None):
    return b"".join((json.dumps({"event_id": f"fixture-event-{i}", "at": NOW,
                                "action": last_action if i == start + count - 1 and last_action else "fixture_transition",
                                "data": {"sequence": i}}, sort_keys=True) + "\n").encode()
                    for i in range(start, start + count))


class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.project = self.root / "repo"
        self.project.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        state = self.project / ".grilltrack"
        (state / "work").mkdir(parents=True)
        (state / ".gitignore").write_text("work/\n")
        self.shared = [decision(f"shared-{i}") for i in range(8)]
        self.write_state(state, ledger("base-track", self.shared), events(0, 35))
        for i in range(20):
            self.write_state(state / "archive" / f"historical-{i}", ledger(f"historical-{i}", [], "closed"), events(200 + i, 1))
        self.base = self.commit("base")
        continuation = ledger("base-track", self.shared + [decision(f"checkout-{i}") for i in range(4)], "paused")
        self.write_state(state, continuation, events(0, 35) + events(35, 35, "track_paused"))
        self.incoming = self.commit("continuation")
        # Each continuation descends independently from the same base.
        self.git("checkout", "--detach", self.base)
        self.write_state(state / "archive/base-track", ledger("base-track", self.shared, "closed"), events(0, 35) + events(100, 1, "track_closed"))
        self.write_state(state, ledger("successor-track", [decision(f"native-{i}") for i in range(4)], predecessor="base-track"), events(101, 33))
        self.current = self.commit("successor")

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.project), *args], stderr=subprocess.PIPE).decode().strip()

    def commit(self, message):
        self.git("add", ".grilltrack")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def write_state(self, directory, data, log):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "ledger.json").write_text(json.dumps(data, indent=2) + "\n")
        (directory / "events.jsonl").write_bytes(log)

    def cli(self, *args, failpoint=None):
        env = os.environ.copy()
        env.pop("GRILLTRACK_TEST_FAILPOINT", None)
        if failpoint:
            env["GRILLTRACK_TEST_FAILPOINT"] = failpoint
        return subprocess.run([sys.executable, str(CLI), "--project", str(self.project), *args], capture_output=True, text=True, env=env)

    def reconcile(self, *extra, failpoint=None):
        return self.cli("reconcile", "--base-ref", self.base, "--current-ref", self.current,
                        "--incoming-ref", self.incoming, "--title", "Composed fixture", *extra, failpoint=failpoint)

    def state_bytes(self):
        state = self.project / ".grilltrack"
        return {str(p.relative_to(state)): p.read_bytes() for p in state.rglob("*") if p.is_file()}

    def plan(self):
        result = self.reconcile()
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def plan_with_adjudication(self, path):
        result = self.reconcile("--adjudication-file", str(path))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def write_adjudication(self, decisions, **refs):
        data = {
            "schema": "grilltrack/adjudication/v1",
            "refs": {
                "base": refs.get("base", self.base),
                "current": refs.get("current", self.current),
                "incoming": refs.get("incoming", self.incoming),
            },
            "decisions": decisions,
        }
        path = self.root / "adjudication.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_exact_fork_preservation_and_honest_projection(self):
        before = self.state_bytes()
        plan = self.plan()
        self.assertNotIn("base_provenance", plan)
        self.assertEqual(
            plan["plan_id"],
            hashlib.sha256(
                (json.dumps(
                    {key: plan[key] for key in ("schema", "refs", "title", "snapshots", "retention")},
                    indent=2,
                    sort_keys=True,
                ) + "\n").encode()
            ).hexdigest(),
        )
        self.assertEqual(plan, self.plan())
        self.assertEqual(before, self.state_bytes(), "planning must not write")
        self.assertEqual(len(plan["decision_ids"]), 16)
        result = self.reconcile("--apply", plan["plan_id"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["applied"])
        state = self.project / ".grilltrack"
        for role, ref in (("base", self.base), ("current", self.current), ("incoming", self.incoming)):
            names = self.git("ls-tree", "-r", "--name-only", ref, "--", ".grilltrack").splitlines()
            for name in names:
                if name.endswith("ledger.json") or name.endswith("events.jsonl"):
                    original = subprocess.check_output(["git", "-C", str(self.project), "show", ref + ":" + name])
                    saved = retained(self.project, plan["plan_id"])["snapshots/" + role + "/" + name.removeprefix(".grilltrack/")]
                    self.assertEqual(saved, original)
        for i in range(20):
            for name in ("ledger.json", "events.jsonl"):
                path = f"archive/historical-{i}/{name}"
                self.assertEqual((state / path).read_bytes(), before[path])
        joined = json.loads((state / "ledger.json").read_text())
        self.assertEqual(set(plan["decision_ids"]), {d["id"] for d in joined["decisions"]})
        self.assertTrue(all(d["status"] == "needs_reverification" for d in joined["decisions"]))
        self.assertTrue(all(d["review_ref"] is None for d in joined["decisions"]))
        self.assertIsNone(joined["current_focus"])
        self.assertEqual(self.cli("validate").returncode, 0)
        self.assertNotEqual(self.cli("close", "--confirmed-by", "user", "--reason", "fixture", "--summary", "fixture").returncode, 0)
        # The ordinary CLI still operates; repeat must not erase later progress.
        self.assertEqual(self.cli("focus", "--domain", "integration", "--cadence", "sequential").returncode, 0)
        progressed = self.state_bytes()
        again = self.reconcile("--apply", plan["plan_id"])
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertTrue(json.loads(again.stdout)["already_applied"])
        self.assertEqual(progressed, self.state_bytes())
        self.assertNotEqual(self.reconcile("--apply", "0" * 64).returncode, 0)
        self.assertEqual(progressed, self.state_bytes())

    def test_no_adjudication_plan_keeps_decisions_and_binds_new_format(self):
        first = self.plan()
        second = self.plan()
        self.assertEqual(first, second)
        self.assertEqual(
            set(first),
            {
                "schema", "refs", "title", "snapshots", "retention", "plan_id",
                "joined_track_id", "decision_ids", "decision_provenance",
                "needs_reverification", "composed_verification",
                "composed_review", "snapshot_ref", "already_applied",
                "applied",
            },
        )
        self.assertEqual(first["schema"], "grilltrack/reconcile/v2")
        self.assertEqual(first["refs"], {
            "base": self.base, "current": self.current, "incoming": self.incoming,
        })
        self.assertEqual(first["title"], "Composed fixture")
        self.assertEqual(len(first["decision_ids"]), 16)
        self.assertEqual(first["decision_ids"], sorted(first["decision_ids"]))
        self.assertEqual(first["needs_reverification"], first["decision_ids"])
        self.assertFalse(first["composed_verification"])
        self.assertFalse(first["composed_review"])
        self.assertFalse(first["already_applied"])
        self.assertFalse(first["applied"])
        self.assertNotIn("adjudication", first)
        self.assertEqual(len(first["snapshots"]), 3)
        before = self.state_bytes()
        applied = self.reconcile("--apply", first["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        output = json.loads(applied.stdout)
        self.assertTrue(output["applied"])
        joined = json.loads(
            (self.project / ".grilltrack/ledger.json").read_text()
        )
        self.assertEqual(joined["track_id"], first["joined_track_id"])
        self.assertEqual(
            {item["id"] for item in joined["decisions"]},
            set(first["decision_ids"]),
        )
        self.assertTrue(
            all(item["status"] == "needs_reverification"
                for item in joined["decisions"])
        )
        self.assertEqual(
            joined["reconciliation"]["plan_id"], first["plan_id"]
        )
        self.assertNotEqual(before, self.state_bytes())

    def test_invalid_digest_and_changed_target_refused(self):
        plan = self.plan()
        before = self.state_bytes()
        self.assertNotEqual(self.reconcile("--apply", "0" * 64).returncode, 0)
        self.assertEqual(before, self.state_bytes())
        self.cli("focus", "--domain", "different", "--cadence", "sequential")
        changed = self.state_bytes()
        self.assertNotEqual(self.reconcile("--apply", plan["plan_id"]).returncode, 0)
        self.assertEqual(changed, self.state_bytes())

    def test_failures_restore_canonical_and_interruption_is_guarded(self):
        plan = self.plan()
        before = self.state_bytes()
        for point in ("reconcile_before_publish", "reconcile_after_ledger", "reconcile_after_events"):
            result = self.reconcile("--apply", plan["plan_id"], failpoint=point)
            self.assertNotEqual(result.returncode, 0)
            after = self.state_bytes()
            for name in ("ledger.json", "events.jsonl"):
                self.assertEqual(before[name], after[name])
            self.assertEqual(self.cli("validate").returncode, 0)
        crash = self.reconcile("--apply", plan["plan_id"], failpoint="reconcile_crash_after_ledger")
        self.assertEqual(crash.returncode, 86)
        self.assertNotEqual(self.cli("show").returncode, 0)
        self.assertNotEqual(self.cli("new", "--title", "Bypass recovery").returncode, 0)
        self.assertNotEqual(self.cli("pause", "--reason", "unsafe", "--next-safe-action", "wait").returncode, 0)
        repaired = self.reconcile("--apply", plan["plan_id"])
        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        self.assertEqual(self.cli("validate").returncode, 0)

    def test_contradictory_locks_and_malformed_events_refused(self):
        state = self.project / ".grilltrack"
        old_current = self.current
        data = json.loads((state / "archive/base-track/ledger.json").read_text())
        data["decisions"][0]["choice"] = "contradictory"
        (state / "archive/base-track/ledger.json").write_text(json.dumps(data))
        self.current = self.commit("conflict")
        before = self.state_bytes()
        result = self.reconcile()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conflicting decision", result.stderr)
        self.assertEqual(before, self.state_bytes())
        self.git("restore", "--source", old_current, "--", ".grilltrack")
        (state / "events.jsonl").write_text('{"bad":"event"}\n')
        self.current = self.commit("malformed")
        before = self.state_bytes()
        self.assertNotEqual(self.reconcile().returncode, 0)
        self.assertEqual(before, self.state_bytes())

    def test_explicit_adjudication_selects_incoming_and_preserves_lineage(self):
        state = self.project / ".grilltrack"
        before_events = (state / "events.jsonl").read_bytes()
        before_archives = {
            path.relative_to(state): path.read_bytes()
            for path in (state / "archive").rglob("*")
            if path.is_file()
        }
        data = json.loads((state / "ledger.json").read_text())
        older = copy.deepcopy(self.shared[0])
        older["status"] = "locked"
        older["history"] = [{
            "at": NOW, "from": "proposed", "to": "locked",
            "note": "older lifecycle", "choice": older["choice"],
        }]
        older["implementation_ref"] = "fixture:older-implementation"
        older["verification_ref"] = None
        older["review_ref"] = None
        older["review_source_identity"] = None
        older["review_result"] = None
        older["review_classifications"] = []
        data["decisions"].append(older)
        (state / "ledger.json").write_text(json.dumps(data))
        self.current = self.commit("same choice, older current lifecycle")
        decision_id = self.shared[0]["id"]
        adjudication = self.write_adjudication({
            decision_id: {
                "role": "incoming",
                "reason": "Incoming is the completed record with the newer lifecycle.",
            }
        })
        result = self.reconcile("--adjudication-file", str(adjudication))
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = json.loads(result.stdout)
        self.assertEqual(plan["adjudication"]["decisions"][decision_id]["role"], "incoming")
        self.assertEqual(
            plan["adjudicated_decisions"][decision_id]["reason"],
            "Incoming is the completed record with the newer lifecycle.",
        )
        self.assertEqual(self.plan_with_adjudication(adjudication), plan)
        self.assertEqual(before_events, (state / "events.jsonl").read_bytes())
        self.assertEqual(self.reconcile("--apply", plan["plan_id"], "--adjudication-file", str(adjudication)).returncode, 0)
        joined = json.loads((state / "ledger.json").read_text())
        decisions = {item["id"]: item for item in joined["decisions"]}
        self.assertEqual(decisions[decision_id]["choice"], self.shared[0]["choice"])
        self.assertEqual(decisions[decision_id]["status"], "needs_reverification")
        incoming = json.loads(
            subprocess.check_output(
                ["git", "-C", str(self.project), "show",
                 f"{self.incoming}:.grilltrack/ledger.json"]
            )
        )["decisions"][0]
        self.assertEqual(
            decisions[decision_id]["history"],
            incoming["history"] + [{
                "at": NOW, "from": "verified", "to": "needs_reverification",
                "note": "fork composition invalidates prior current proof",
                "source_snapshot_ref": plan["snapshot_ref"],
            }],
        )
        self.assertEqual(
            decisions[decision_id]["implementation_ref"],
            incoming["implementation_ref"],
        )
        self.assertIsNone(decisions[decision_id]["verification_ref"])
        self.assertIsNone(decisions[decision_id]["review_ref"])
        self.assertIsNone(decisions[decision_id]["review_source_identity"])
        self.assertIsNone(decisions[decision_id]["review_result"])
        self.assertEqual(decisions[decision_id]["review_classifications"], [])
        self.assertTrue(
            all(item["status"] == "needs_reverification" for item in decisions.values())
        )
        self.assertEqual(
            set(plan["decision_ids"]),
            {item["id"] for item in decisions.values()},
        )
        self.assertTrue(
            "snapshots/current/archive/base-track/ledger.json" in retained(self.project, plan["plan_id"])
        )
        lineage = state / "lineage" / plan["plan_id"] / "snapshots"
        self.assertEqual(
            retained(self.project, plan["plan_id"])["snapshots/current/events.jsonl"],
            before_events,
        )
        self.assertEqual(
            retained(self.project, plan["plan_id"])["snapshots/current/ledger.json"],
            subprocess.check_output(
                ["git", "-C", str(self.project), "show",
                 f"{self.current}:.grilltrack/ledger.json"]
            ),
        )
        for path, content in before_archives.items():
            retained_archive = state / path
            if not str(path).startswith("archive/base-track/"):
                self.assertEqual(retained_archive.read_bytes(), content)
        self.assertEqual(self.cli("validate").returncode, 0)

    def test_adjudication_validation_is_fail_closed(self):
        state = self.project / ".grilltrack"
        data = json.loads((state / "archive/base-track/ledger.json").read_text())
        data["decisions"][0]["choice"] = "conflicting-choice"
        (state / "archive/base-track/ledger.json").write_text(json.dumps(data))
        self.current = self.commit("conflicting current")
        decision_id = self.shared[0]["id"]
        cases = [
            ({}, "missing"),
            ({decision_id: {"role": "base", "reason": " "}}, "blank"),
            ({"unknown": {"role": "incoming", "reason": "not bound"}}, "unknown"),
            ({decision_id: {"role": "archive", "reason": "bad role"}}, "role"),
        ]
        for decisions, _label in cases:
            with self.subTest(_label):
                path = self.write_adjudication(decisions)
                self.assertNotEqual(
                    self.reconcile("--adjudication-file", str(path)).returncode,
                    0,
                )
        path = self.root / "duplicate.json"
        path.write_text(
            json.dumps({
                "schema": "grilltrack/adjudication/v1",
                "refs": {"base": self.base, "current": self.current, "incoming": self.incoming},
                "decisions": {decision_id: {"role": "incoming", "reason": "one"}},
            }).replace('"reason": "one"', '"reason": "one", "role": "incoming"'),
            encoding="utf-8",
        )
        self.assertNotEqual(self.reconcile("--adjudication-file", str(path)).returncode, 0)

    def test_adjudication_rejects_schema_types_and_ref_binding(self):
        state = self.project / ".grilltrack"
        data = json.loads((state / "archive/base-track/ledger.json").read_text())
        data["decisions"][0]["choice"] = "conflicting-choice"
        (state / "archive/base-track/ledger.json").write_text(json.dumps(data))
        self.current = self.commit("adjudication contract failures")
        decision_id = self.shared[0]["id"]
        valid = {
            "schema": "grilltrack/adjudication/v1",
            "refs": {"base": self.base, "current": self.current, "incoming": self.incoming},
            "decisions": {decision_id: {"role": "incoming", "reason": "select"}},
        }
        cases = [
            ({**valid, "schema": "wrong"}, "schema"),
            ({**valid, "unexpected": True}, "unknown top-level"),
            ({**valid, "refs": {**valid["refs"], "extra": self.base}}, "extra ref"),
            ({**valid, "decisions": {decision_id: {"role": 1, "reason": "select"}}}, "role type"),
            ({**valid, "decisions": {decision_id: {"role": "incoming", "reason": 1}}}, "reason type"),
            ({**valid, "refs": {**valid["refs"], "incoming": self.base}}, "ref binding"),
        ]
        for payload, label in cases:
            with self.subTest(label):
                path = self.root / f"invalid-{label.replace(' ', '-')}.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                self.assertNotEqual(
                    self.reconcile("--adjudication-file", str(path)).returncode,
                    0,
                )

    def test_adjudication_rejects_extra_missing_and_role_ambiguity(self):
        state = self.project / ".grilltrack"
        data = json.loads((state / "archive/base-track/ledger.json").read_text())
        data["decisions"][0]["choice"] = "conflicting-choice"
        (state / "archive/base-track/ledger.json").write_text(json.dumps(data))
        self.current = self.commit("adjudication selector failures")
        decision_id = self.shared[0]["id"]
        other_id = self.shared[1]["id"]
        fork_only = decision("fork-only")
        fork_only["choice"] = "incoming-fork-choice"
        self.git("checkout", "--detach", self.incoming)
        incoming_live = json.loads((state / "ledger.json").read_text())
        incoming_live["decisions"].append(copy.deepcopy(fork_only))
        (state / "ledger.json").write_text(json.dumps(incoming_live))
        self.incoming = self.commit("incoming-only conflict")
        self.git("checkout", "--detach", self.current)
        current_live = json.loads((state / "ledger.json").read_text())
        current_live["decisions"].append(copy.deepcopy(self.shared[0]))
        current_fork = copy.deepcopy(fork_only)
        current_fork["choice"] = "current-fork-choice"
        current_live["decisions"].append(current_fork)
        (state / "ledger.json").write_text(json.dumps(current_live))
        self.current = self.commit("current-only conflict")
        cases = [
            ({other_id: {"role": "incoming", "reason": "nonconflict"}}, "nonconflict"),
            ({}, "missing"),
            ({"bad": {"role": "incoming", "reason": "unknown"}}, "unknown"),
            ({
                decision_id: {"role": "incoming", "reason": "shared"},
                "fork-only": {"role": "base", "reason": "absent"},
            }, "absent"),
        ]
        for selections, label in cases:
            with self.subTest(label):
                path = self.write_adjudication(selections)
                self.assertNotEqual(
                    self.reconcile("--adjudication-file", str(path)).returncode,
                    0,
                )
        path = self.write_adjudication({
            decision_id: {"role": "current", "reason": "ambiguous"},
            "fork-only": {"role": "incoming", "reason": "fork"},
        })
        self.assertNotEqual(
            self.reconcile("--adjudication-file", str(path)).returncode,
            0,
        )

    def test_adjudication_selection_reason_and_refs_bind_plan_digest(self):
        state = self.project / ".grilltrack"
        data = json.loads((state / "archive/base-track/ledger.json").read_text())
        data["decisions"][0]["choice"] = "conflicting-choice"
        (state / "archive/base-track/ledger.json").write_text(json.dumps(data))
        self.current = self.commit("conflicting current")
        decision_id = self.shared[0]["id"]
        path = self.write_adjudication({
            decision_id: {"role": "incoming", "reason": "newer completed lifecycle"}
        })
        first = json.loads(self.reconcile("--adjudication-file", str(path)).stdout)
        changed = json.loads(path.read_text())
        changed["decisions"][decision_id]["reason"] = "different human reason"
        path.write_text(json.dumps(changed), encoding="utf-8")
        second = json.loads(self.reconcile("--adjudication-file", str(path)).stdout)
        self.assertNotEqual(first["plan_id"], second["plan_id"])
        changed["refs"]["incoming"] = self.base
        path.write_text(json.dumps(changed), encoding="utf-8")
        self.assertNotEqual(self.reconcile("--adjudication-file", str(path)).returncode, 0)

    def test_adjudication_changed_role_or_reason_rejects_prior_apply_digest(self):
        state = self.project / ".grilltrack"
        data = json.loads((state / "archive/base-track/ledger.json").read_text())
        data["decisions"][0]["choice"] = "conflicting-choice"
        (state / "archive/base-track/ledger.json").write_text(json.dumps(data))
        self.current = self.commit("adjudication digest binding")
        decision_id = self.shared[0]["id"]
        path = self.write_adjudication({
            decision_id: {"role": "incoming", "reason": "approved selection"}
        })
        plan = self.plan_with_adjudication(path)
        self.assertEqual(
            self.reconcile("--apply", plan["plan_id"],
                           "--adjudication-file", str(path)).returncode,
            0,
        )
        changed = json.loads(path.read_text())
        changed["decisions"][decision_id]["role"] = "base"
        path.write_text(json.dumps(changed), encoding="utf-8")
        self.assertNotEqual(
            self.reconcile("--apply", plan["plan_id"],
                           "--adjudication-file", str(path)).returncode,
            0,
        )
        changed["decisions"][decision_id]["role"] = "incoming"
        changed["decisions"][decision_id]["reason"] = "different reason"
        path.write_text(json.dumps(changed), encoding="utf-8")
        self.assertNotEqual(
            self.reconcile("--apply", plan["plan_id"],
                           "--adjudication-file", str(path)).returncode,
            0,
        )

    def test_adjudication_interruption_retries_after_progress(self):
        state = self.project / ".grilltrack"
        data = json.loads((state / "archive/base-track/ledger.json").read_text())
        data["decisions"][0]["choice"] = "conflicting-choice"
        (state / "archive/base-track/ledger.json").write_text(json.dumps(data))
        self.current = self.commit("adjudication interruption")
        decision_id = self.shared[0]["id"]
        path = self.write_adjudication({
            decision_id: {"role": "incoming", "reason": "retry approved"}
        })
        plan = self.plan_with_adjudication(path)
        crashed = self.reconcile(
            "--apply", plan["plan_id"], "--adjudication-file", str(path),
            failpoint="reconcile_crash_after_ledger",
        )
        self.assertEqual(crashed.returncode, 86)
        self.assertNotEqual(self.cli("show").returncode, 0)
        retry = self.reconcile(
            "--apply", plan["plan_id"], "--adjudication-file", str(path)
        )
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(self.cli("focus", "--domain", "retry-progress",
                                  "--cadence", "sequential").returncode, 0)
        repeated = self.reconcile(
            "--apply", plan["plan_id"], "--adjudication-file", str(path)
        )
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertTrue(json.loads(repeated.stdout)["already_applied"])
        self.assertEqual(self.cli("validate").returncode, 0)

    def test_adjudication_rejects_composed_dependency_cycle_during_planning(self):
        state = self.project / ".grilltrack"
        self.git("checkout", "--detach", self.incoming)
        incoming_ledger = json.loads((state / "ledger.json").read_text())
        incoming_ledger["decisions"][0]["dependencies"] = ["shared-1"]
        (state / "ledger.json").write_text(json.dumps(incoming_ledger, indent=2) + "\n")
        self.incoming = self.commit("incoming dependency choice")
        self.assertEqual(self.cli("validate").returncode, 0)

        self.git("checkout", "--detach", self.current)
        current_ledger = json.loads(
            (state / "archive/base-track/ledger.json").read_text()
        )
        current_ledger["decisions"][1]["dependencies"] = ["shared-0"]
        (state / "archive/base-track/ledger.json").write_text(
            json.dumps(current_ledger, indent=2) + "\n"
        )
        self.current = self.commit("current dependency choice")
        self.assertEqual(self.cli("validate").returncode, 0)

        adjudication = self.write_adjudication(
            {
                "shared-0": {
                    "role": "incoming",
                    "reason": "retain incoming dependency",
                },
                "shared-1": {
                    "role": "current",
                    "reason": "retain current dependency",
                },
            }
        )
        before = self.state_bytes()
        result = self.reconcile("--adjudication-file", str(adjudication))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dependency cycle includes", result.stderr)
        self.assertEqual(before, self.state_bytes())

    def test_adjudication_accepts_valid_mixed_role_projection(self):
        state = self.project / ".grilltrack"
        self.git("checkout", "--detach", self.incoming)
        incoming_ledger = json.loads((state / "ledger.json").read_text())
        incoming_ledger["decisions"][0]["choice"] = "incoming-choice"
        (state / "ledger.json").write_text(json.dumps(incoming_ledger, indent=2) + "\n")
        self.incoming = self.commit("incoming mixed-role choice")

        self.git("checkout", "--detach", self.current)
        current_ledger = json.loads(
            (state / "archive/base-track/ledger.json").read_text()
        )
        current_ledger["decisions"][1]["choice"] = "current-choice"
        (state / "archive/base-track/ledger.json").write_text(
            json.dumps(current_ledger, indent=2) + "\n"
        )
        self.current = self.commit("current mixed-role choice")

        adjudication = self.write_adjudication(
            {
                "shared-0": {
                    "role": "incoming",
                    "reason": "retain incoming choice",
                },
                "shared-1": {
                    "role": "current",
                    "reason": "retain current choice",
                },
            }
        )
        plan = self.plan_with_adjudication(adjudication)
        applied = self.reconcile(
            "--adjudication-file",
            str(adjudication),
            "--apply",
            plan["plan_id"],
        )
        self.assertEqual(applied.returncode, 0, applied.stderr)
        joined = json.loads((state / "ledger.json").read_text())
        choices = {item["id"]: item["choice"] for item in joined["decisions"]}
        self.assertEqual(choices["shared-0"], "incoming-choice")
        self.assertEqual(choices["shared-1"], "current-choice")
        logical = retained(self.project, plan['plan_id'])
        self.assertIn('snapshots/incoming/ledger.json', logical)
        self.assertIn('snapshots/current/archive/base-track/ledger.json', logical)
        self.assertEqual(self.cli("validate").returncode, 0)

    def test_common_prefix_and_archive_incompatibility_refused(self):
        state = self.project / ".grilltrack"
        (state / "archive/base-track/events.jsonl").write_bytes(events(1000, 36))
        self.current = self.commit("wrong prefix")
        before = self.state_bytes()
        result = self.reconcile()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("common event prefix", result.stderr)
        self.assertEqual(before, self.state_bytes())

    def test_changed_archive_and_unrelated_base_refused(self):
        state = self.project / ".grilltrack"
        (state / "archive/historical-0/events.jsonl").write_bytes(events(2000, 1))
        self.current = self.commit("changed archive")
        before = self.state_bytes()
        result = self.reconcile()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("common historical archive", result.stderr)
        self.assertEqual(before, self.state_bytes())
        self.base = self.incoming
        result = self.reconcile()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("incompatible", result.stderr)
        self.assertEqual(before, self.state_bytes())

    def test_symlink_receipt_and_missing_retained_snapshot_refused(self):
        plan = self.plan()
        self.assertEqual(self.reconcile("--apply", plan["plan_id"]).returncode, 0)
        lineage = self.project / ".grilltrack/lineage" / plan["plan_id"]
        receipt = lineage / "applied.json"
        saved = receipt.read_bytes()
        receipt.unlink()
        outside = self.root / "outside.json"
        outside.write_bytes(saved)
        receipt.symlink_to(outside)
        self.assertNotEqual(self.reconcile("--apply", plan["plan_id"]).returncode, 0)
        self.assertEqual(outside.read_bytes(), saved)
        receipt.unlink()
        receipt.write_bytes(saved)
        retained_leaf_path(self.project, plan["plan_id"], "snapshots/base/events.jsonl").unlink()
        self.assertNotEqual(self.reconcile("--apply", plan["plan_id"]).returncode, 0)

    def test_immutable_publication_interruption_recovers_exactly(self):
        for kind in ("snapshot", "receipt"):
            for boundary in ("before", "after"):
                with self.subTest(kind=kind, boundary=boundary):
                    case = ReconcileTests()
                    case.setUp()
                    try:
                        plan = case.plan()
                        before = case.state_bytes()
                        script = '''
import os, runpy, sys
from pathlib import Path
kind, boundary, cli = sys.argv[1:4]
def selected(path):
    return Path(path).name == 'applied.json' if kind == 'receipt' else '/objects/sha256/' in str(path)
original_open, original_link = Path.open, os.link
def interrupted_open(self, mode='r', *args, **kwargs):
    stream = original_open(self, mode, *args, **kwargs)
    if mode == 'xb' and selected(self):
        os._exit(86)  # Original bug: incomplete final path already visible.
    return stream
def interrupted_link(source, target, *args, **kwargs):
    if selected(target) and boundary == 'before':
        os._exit(86)
    result = original_link(source, target, *args, **kwargs)
    if selected(target) and boundary == 'after':
        os._exit(86)
    return result
Path.open, os.link = interrupted_open, interrupted_link
sys.argv = [cli] + sys.argv[4:]
sys.path.insert(0, str(Path(cli).parent))
runpy.run_path(cli, run_name='__main__')
'''
                        args = ["--project", str(case.project), "reconcile", "--base-ref", case.base,
                                "--current-ref", case.current, "--incoming-ref", case.incoming,
                                "--title", "Composed fixture", "--apply", plan["plan_id"]]
                        crash = subprocess.run([sys.executable, "-c", script, kind, boundary, str(CLI), *args], capture_output=True, text=True)
                        self.assertEqual(crash.returncode, 86, crash.stderr)
                        state = case.project / ".grilltrack"
                        lineage = state / "lineage" / plan["plan_id"]
                        # Every published object is complete and hash-addressed.
                        objects = state / 'lineage/objects/sha256'
                        if objects.exists():
                            for path in objects.iterdir():
                                if not path.name.startswith('.reconcile-'):
                                    self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)
                        if kind == "receipt":
                            self.assertTrue((state / "work/reconcile-transaction.json").exists())
                            self.assertNotEqual(case.cli("show").returncode, 0)
                            self.assertNotEqual(case.cli("pause", "--reason", "mixed", "--next-safe-action", "retry").returncode, 0)
                        else:
                            for name in ("ledger.json", "events.jsonl"):
                                self.assertEqual((state / name).read_bytes(), before[name])
                        retried = case.reconcile("--apply", plan["plan_id"])
                        self.assertEqual(retried.returncode, 0, retried.stderr)
                        self.assertEqual(case.cli("validate").returncode, 0)
                        self.assertFalse((state / "work/reconcile-transaction.json").exists())
                        for role, files in plan["snapshots"].items():
                            for name, expected in files.items():
                                data = retained(case.project, plan['plan_id'])['snapshots/' + role + '/' + name]
                                self.assertEqual(hashlib.sha256(data).hexdigest(), expected)
                        completed = case.state_bytes()
                        self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)
                        self.assertEqual(case.state_bytes(), completed)
                    finally:
                        case.tearDown()

    def test_foreign_immutable_artifact_is_never_replaced(self):
        plan = self.plan()
        before = self.state_bytes()
        foreign = self.project / ".grilltrack/lineage/objects/sha256" / plan["snapshots"]["base"]["ledger.json"]
        foreign.parent.mkdir(parents=True)
        foreign.write_bytes(b"foreign retained history")
        result = self.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("immutable reconciliation artifact differs", result.stderr)
        self.assertEqual(foreign.read_bytes(), b"foreign retained history")
        for name in ("ledger.json", "events.jsonl"):
            self.assertEqual((self.project / ".grilltrack" / name).read_bytes(), before[name])


class IndependentHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.project = Path(self.temp.name).resolve() / "repo"
        self.project.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        (self.project / "README").write_text("shared Git root\n")
        self.base = self.commit("shared root without GrillTrack state")

        self.git("checkout", "-qb", "current", self.base)
        state = self.project / ".grilltrack"
        state.mkdir()
        self.write_state(state, ledger("current-track", [decision("current-only")]), events(0, 2))
        self.write_state(
            state / "archive" / "current-history",
            ledger("current-history", [], "closed"),
            events(100, 1),
        )
        self.current = self.commit("independent current history")

        self.git("checkout", "-qb", "incoming", self.base)
        state = self.project / ".grilltrack"
        state.mkdir()
        self.write_state(state, ledger("incoming-track", [decision("incoming-only")]), events(10, 2))
        self.write_state(
            state / "archive" / "incoming-history",
            ledger("incoming-history", [], "closed"),
            events(110, 1),
        )
        self.incoming = self.commit("independent incoming history")
        self.git("checkout", "--detach", self.current)

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.project), *args], stderr=subprocess.PIPE
        ).decode().strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def write_state(self, directory, data, log):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "ledger.json").write_text(json.dumps(data, indent=2) + "\n")
        (directory / "events.jsonl").write_bytes(log)

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI), "--project", str(self.project), *args],
            capture_output=True,
            text=True,
        )

    def reconcile(self, *extra, failpoint=None, base=None, current=None, incoming=None, title="Independent histories"):
        env = os.environ.copy()
        env.pop("GRILLTRACK_TEST_FAILPOINT", None)
        if failpoint:
            env["GRILLTRACK_TEST_FAILPOINT"] = failpoint
        return subprocess.run(
            [sys.executable, str(CLI), "--project", str(self.project), "reconcile",
            "--base-ref",
            base or self.base,
            "--current-ref",
            current or self.current,
            "--incoming-ref",
            incoming or self.incoming,
            "--title",
            title,
            *extra],
            capture_output=True,
            text=True,
            env=env,
        )

    def test_no_ledger_base_unions_and_retains_independent_histories(self):
        before = {
            str(path.relative_to(self.project)): path.read_bytes()
            for path in self.project.rglob("*")
            if path.is_file() and ".git" not in path.parts
        }
        plan_result = self.reconcile()
        self.assertEqual(plan_result.returncode, 0, plan_result.stderr)
        plan = json.loads(plan_result.stdout)
        self.assertEqual(
            before,
            {
                str(path.relative_to(self.project)): path.read_bytes()
                for path in self.project.rglob("*")
                if path.is_file() and ".git" not in path.parts
            },
        )
        self.assertEqual(plan["base_provenance"], "no-ledger-base")
        self.assertEqual(plan["decision_ids"], ["current-only", "incoming-only"])
        self.assertEqual(
            plan["plan_id"],
            hashlib.sha256(
                (json.dumps(
                    {key: plan[key] for key in ("schema", "refs", "title", "base_provenance", "snapshots", "retention")},
                    indent=2,
                    sort_keys=True,
                ) + "\n").encode()
            ).hexdigest(),
        )
        self.assertEqual(
            {item["role"] for values in plan["decision_provenance"].values() for item in values},
            {"current", "incoming"},
        )

        applied = self.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        lineage = self.project / ".grilltrack" / "lineage" / plan["plan_id"]
        for role, ref in (("current", self.current), ("incoming", self.incoming)):
            for name in ("ledger.json", "events.jsonl"):
                expected = subprocess.check_output(
                    ["git", "-C", str(self.project), "show", f"{ref}:.grilltrack/{name}"]
                )
                self.assertEqual(
                    retained(self.project, plan["plan_id"])["snapshots/" + role + "/" + name], expected
                )
        for role, archive_name in (
            ("current", "current-history"),
            ("incoming", "incoming-history"),
        ):
            for name in ("ledger.json", "events.jsonl"):
                expected = subprocess.check_output(
                    [
                        "git",
                        "-C",
                        str(self.project),
                        "show",
                        f"{getattr(self, role)}:.grilltrack/archive/{archive_name}/{name}",
                    ]
                )
                self.assertEqual(
                    retained(self.project, plan["plan_id"])[f"snapshots/{role}/archive/{archive_name}/{name}"],
                    expected,
                )
        joined = json.loads((self.project / ".grilltrack" / "ledger.json").read_text())
        self.assertEqual(
            {item["id"] for item in joined["decisions"]},
            {"current-only", "incoming-only"},
        )
        self.assertTrue(all(d["status"] == "needs_reverification" for d in joined["decisions"]))
        self.assertTrue(all(d["review_ref"] is None for d in joined["decisions"]))
        self.assertEqual(self.cli("validate").returncode, 0)

    def test_independent_title_binding_and_no_dry_run_mutation(self):
        first = json.loads(self.reconcile().stdout)
        second = json.loads(self.reconcile().stdout)
        self.assertEqual(first, second)
        renamed = self.reconcile(title="Different independent title")
        self.assertEqual(renamed.returncode, 0, renamed.stderr)
        self.assertNotEqual(json.loads(renamed.stdout)["plan_id"], first["plan_id"])

    def test_independent_interruption_recovery_and_idempotent_progress(self):
        plan = json.loads(self.reconcile().stdout)
        crashed = self.reconcile("--apply", plan["plan_id"], failpoint="reconcile_crash_after_ledger")
        self.assertEqual(crashed.returncode, 86)
        self.assertNotEqual(self.cli("show").returncode, 0)
        repaired = self.reconcile("--apply", plan["plan_id"])
        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        self.assertEqual(self.cli("focus", "--domain", "post-compose", "--cadence", "sequential").returncode, 0)
        progressed = {
            str(path.relative_to(self.project / ".grilltrack")): path.read_bytes()
            for path in (self.project / ".grilltrack").rglob("*")
            if path.is_file()
        }
        repeated = self.reconcile("--apply", plan["plan_id"])
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertTrue(json.loads(repeated.stdout)["already_applied"])
        self.assertEqual(
            progressed,
            {
                str(path.relative_to(self.project / ".grilltrack")): path.read_bytes()
                for path in (self.project / ".grilltrack").rglob("*")
                if path.is_file()
            },
        )

    def test_independent_conflicting_decision_id_requires_adjudication(self):
        self.git("checkout", "--detach", self.base)
        state = self.project / ".grilltrack"
        state.mkdir()
        conflicting = decision("current-only")
        conflicting["choice"] = "different-independent-choice"
        self.write_state(
            state, ledger("incoming-track", [conflicting]), events(20, 2)
        )
        self.incoming = self.commit("conflicting independent history")
        self.git("checkout", "--detach", self.current)

        result = self.reconcile()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conflicting decision current-only", result.stderr)

    def test_independent_live_vs_archived_conflict_requires_adjudication(self):
        self.git("checkout", "--detach", self.incoming)
        archived = decision("current-only")
        archived["choice"] = "different-archived-choice"
        self.write_state(
            self.project / ".grilltrack/archive/incoming-history",
            ledger("incoming-history", [archived], "closed"),
            events(110, 1),
        )
        self.incoming = self.commit("archived conflict with current live decision")
        self.git("checkout", "--detach", self.current)

        result = self.reconcile()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conflicting decision current-only", result.stderr)

    def test_independent_archived_vs_archived_conflict_requires_adjudication(self):
        for role, source, other_choice in (
            ("current", self.current, "current-archived-choice"),
            ("incoming", self.incoming, "incoming-archived-choice"),
        ):
            self.git("checkout", "--detach", source)
            archived = decision("archived-only")
            archived["choice"] = other_choice
            self.write_state(
                self.project / f".grilltrack/archive/{role}-history",
                ledger(f"{role}-history", [archived], "closed"),
                events(120 if role == "current" else 130, 1),
            )
            new_ref = self.commit(f"{role} archived conflict history")
            setattr(self, role, new_ref)
        self.git("checkout", "--detach", self.current)

        result = self.reconcile()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conflicting decision archived-only", result.stderr)

    def test_independent_nonconflicting_archived_decisions_stay_historical(self):
        for role, source, key in (
            ("current", self.current, "current-archived-only"),
            ("incoming", self.incoming, "incoming-archived-only"),
        ):
            self.git("checkout", "--detach", source)
            archived = decision(key)
            self.write_state(
                self.project / f".grilltrack/archive/{role}-history",
                ledger(f"{role}-history", [archived], "closed"),
                events(140 if role == "current" else 150, 1),
            )
            new_ref = self.commit(f"{role} nonconflicting archive history")
            setattr(self, role, new_ref)
        self.git("checkout", "--detach", self.current)

        plan_result = self.reconcile()
        self.assertEqual(plan_result.returncode, 0, plan_result.stderr)
        plan = json.loads(plan_result.stdout)
        self.assertNotIn("current-archived-only", plan["decision_ids"])
        self.assertNotIn("incoming-archived-only", plan["decision_ids"])
        applied = self.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        joined = json.loads((self.project / ".grilltrack/ledger.json").read_text())
        self.assertNotIn(
            "current-archived-only",
            {item["id"] for item in joined["decisions"]},
        )
        self.assertNotIn(
            "incoming-archived-only",
            {item["id"] for item in joined["decisions"]},
        )
        lineage = self.project / ".grilltrack/lineage" / plan["plan_id"]
        for role, key in (
            ("current", "current-archived-only"),
            ("incoming", "incoming-archived-only"),
        ):
            archived = json.loads(
                retained(self.project, plan['plan_id'])[f"snapshots/{role}/archive/{role}-history/ledger.json"]
            )
            self.assertEqual(archived["decisions"][0]["id"], key)

    def test_independent_identical_archived_decision_bodies_are_accepted(self):
        for role, source in (("current", self.current), ("incoming", self.incoming)):
            self.git("checkout", "--detach", source)
            archived = decision("shared-archived")
            self.write_state(
                self.project / f".grilltrack/archive/{role}-history",
                ledger(f"{role}-history", [archived], "closed"),
                events(160 if role == "current" else 170, 1),
            )
            new_ref = self.commit(f"{role} identical archive history")
            setattr(self, role, new_ref)
        self.git("checkout", "--detach", self.current)

        result = self.reconcile()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_independent_one_sided_canonical_pair_fails_closed(self):
        self.git("checkout", "--detach", self.current)
        (self.project / ".grilltrack" / "events.jsonl").unlink()
        self.current = self.commit("one-sided current history")
        result = self.reconcile()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("snapshot requires ledger and events", result.stderr)

    def test_independent_incomplete_current_and_archive_streams_fail_closed(self):
        cases = []
        for role in ("current", "incoming"):
            cases.extend(
                [
                    (role, "events.jsonl", b""),
                    (role, "events.jsonl", events(0, 1)[:-1]),
                    (role, f"archive/{role}-history/events.jsonl", b""),
                    (role, f"archive/{role}-history/events.jsonl", events(0, 1)[:-1]),
                ]
            )
        for role, relative, content in cases:
            with self.subTest(role=role, relative=relative, content=content):
                try:
                    source = getattr(self, role)
                    self.git("checkout", "--detach", source)
                    path = self.project / ".grilltrack" / relative
                    path.write_bytes(content)
                    malformed = self.commit(f"incomplete {role} {relative}")
                    refs = {role: malformed}
                    result = self.reconcile(**refs)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("event stream must be nonempty and newline terminated", result.stderr)
                finally:
                    self.git("checkout", "--detach", self.current)

    def test_independent_malformed_incoming_and_unrelated_history_fail_closed(self):
        self.git("checkout", "--detach", self.base)
        state = self.project / ".grilltrack"
        state.mkdir()
        (state / "ledger.json").write_text("{malformed\n")
        (state / "events.jsonl").write_bytes(events(20, 1))
        malformed = self.commit("malformed incoming history")
        self.git("checkout", "--detach", self.current)
        result = self.reconcile(incoming=malformed)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Expecting", result.stderr)

        self.git("checkout", "--detach", self.incoming)
        (self.project / ".grilltrack" / "ledger.json").unlink()
        one_sided_incoming = self.commit("one-sided incoming history")
        self.git("checkout", "--detach", self.current)
        result = self.reconcile(incoming=one_sided_incoming)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("snapshot requires ledger and events", result.stderr)

        self.git("checkout", "--detach", self.base)
        state = self.project / ".grilltrack"
        state.mkdir()
        (state / "ledger.json").write_text(
            json.dumps(ledger("bad-base", []), indent=2) + "\n"
        )
        one_sided_base = self.commit("one-sided base history")
        self.git("checkout", "--detach", one_sided_base)
        self.write_state(
            state,
            ledger("base-current", [decision("base-current-only")]),
            events(30, 1),
        )
        current_from_one_sided_base = self.commit("current from one-sided base")
        self.git("checkout", "--detach", one_sided_base)
        self.write_state(
            state,
            ledger("base-incoming", [decision("base-incoming-only")]),
            events(40, 1),
        )
        incoming_from_one_sided_base = self.commit("incoming from one-sided base")
        self.git("checkout", "--detach", self.current)
        result = self.reconcile(
            base=one_sided_base,
            current=current_from_one_sided_base,
            incoming=incoming_from_one_sided_base,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("base canonical state must contain ledger and events together", result.stderr)

        self.git("checkout", "--orphan", "unrelated")
        self.git("rm", "-rf", ".")
        (self.project / "README").write_text("unrelated root\n")
        unrelated = self.commit("unrelated root")
        self.git("checkout", "--detach", self.current)
        result = self.reconcile(base=unrelated)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("incompatible", result.stderr)


PAUSE_APPLY = """
import os, runpy, sys, time
from pathlib import Path
mode, ready, release, sentinel, cli = sys.argv[1:6]
needle = None if sentinel == "-" else Path(sentinel).read_bytes()
original = os.replace
state = {"paused": False}
def wrapped(src, dst, *args, **kwargs):
    if not state["paused"]:
        data = Path(src).read_bytes()
        name = Path(dst).name
        hit = (
            (mode == "before-journal" and name == "reconcile-transaction.json")
            or (mode == "during-publish" and name == "events.jsonl" and data != needle)
            or (mode == "during-rollback" and name == "ledger.json" and needle is not None and data == needle)
        )
        if hit:
            state["paused"] = True
            Path(ready).write_text("ready")
            while not Path(release).exists():
                time.sleep(0.01)
    return original(src, dst, *args, **kwargs)
os.replace = wrapped
sys.argv = [cli, *sys.argv[6:]]
sys.path.insert(0, str(Path(cli).parent))
runpy.run_path(cli, run_name="__main__")
"""


LOG_REPLACE = """
import os, runpy, sys
from pathlib import Path
log, old_path, cli = sys.argv[1:4]
old = Path(old_path).read_bytes()
original = os.replace
def wrapped(src, dst, *args, **kwargs):
    data = Path(src).read_bytes()
    if Path(dst).name == "ledger.json" and data == old:
        Path(log).write_text("rolled-back-old-ledger\\n")
    return original(src, dst, *args, **kwargs)
os.replace = wrapped
sys.argv = [cli, *sys.argv[4:]]
sys.path.insert(0, str(Path(cli).parent))
runpy.run_path(cli, run_name="__main__")
"""


class CommitSerializationTests(unittest.TestCase):
    def setUp(self):
        self.case = ReconcileTests()
        self.case.setUp()
        self.handles = []

    def tearDown(self):
        for handle in self.handles:
            handle.close()
        self.case.tearDown()

    def approved(self, title):
        case = self.case
        result = case.cli(
            "reconcile", "--base-ref", case.base, "--current-ref", case.current,
            "--incoming-ref", case.incoming, "--title", title,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def signals(self):
        root = self.case.root
        ready = root / "ready"
        release = root / "release"
        sentinel = root / "sentinel"
        return ready, release, sentinel

    def spawn(self, argv):
        root = self.case.root
        stamp = str(time.time_ns())
        stdout = open(root / f"stdout-{stamp}.log", "w", encoding="utf-8")
        stderr = open(root / f"stderr-{stamp}.log", "w", encoding="utf-8")
        self.handles.extend((stdout, stderr))
        proc = subprocess.Popen(argv, stdout=stdout, stderr=stderr)
        proc.stdout_path = Path(stdout.name)
        proc.stderr_path = Path(stderr.name)
        return proc

    def apply_argv(self, plan, title):
        case = self.case
        return [
            sys.executable, str(CLI), "--project", str(case.project), "reconcile",
            "--base-ref", case.base, "--current-ref", case.current,
            "--incoming-ref", case.incoming, "--title", title, "--apply", plan["plan_id"],
        ]

    def paused_argv(self, mode, ready, release, sentinel, plan, title):
        case = self.case
        return [
            sys.executable, "-c", PAUSE_APPLY, mode, str(ready), str(release), str(sentinel), str(CLI),
            "--project", str(case.project), "reconcile",
            "--base-ref", case.base, "--current-ref", case.current,
            "--incoming-ref", case.incoming, "--title", title, "--apply", plan["plan_id"],
        ]

    def await_ready(self, ready, proc):
        deadline = time.time() + 30
        while time.time() < deadline:
            if ready.exists():
                return
            if proc.poll() is not None:
                detail = proc.stderr_path.read_text(encoding="utf-8")
                raise AssertionError(detail[-1000:] or f"paused apply exited {proc.returncode}")
            time.sleep(0.02)
        raise AssertionError("timed out waiting for the commit section")

    def finish(self, proc):
        try:
            proc.wait(timeout=40)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)

    def release_all(self, release, procs):
        release.write_text("go", encoding="utf-8")
        for proc in procs:
            if proc is not None:
                self.finish(proc)

    def lock_held(self):
        descriptor = os.open(self.case.project / ".grilltrack", os.O_RDONLY)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    return True
                raise
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
                return False
        finally:
            os.close(descriptor)

    def still_running(self, proc, seconds):
        try:
            proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            return True
        return False

    def git_file(self, name):
        return subprocess.check_output(
            ["git", "-C", str(self.case.project), "show", f"{self.case.current}:.grilltrack/{name}"]
        )

    def test_two_plans_cannot_commit_from_the_same_target(self):
        first = self.approved("First approved plan")
        second = self.approved("Second approved plan")
        self.assertNotEqual(first["plan_id"], second["plan_id"])
        ready, release, sentinel = self.signals()
        paused = other = None
        try:
            paused = self.spawn(self.paused_argv(
                "before-journal", ready, release, "-", first, "First approved plan"))
            self.await_ready(ready, paused)
            other = self.spawn(self.apply_argv(second, "Second approved plan"))
            blocked = self.still_running(other, 10)
            self.assertTrue(blocked, "second plan committed while the first plan was publishing the same target")
            self.assertTrue(self.lock_held(), "exclusive commit lock was not held across publication")
        finally:
            self.release_all(release, (paused, other))
        self.assertEqual(paused.returncode, 0, paused.stderr_path.read_text(encoding="utf-8")[-1500:])
        self.assertNotEqual(other.returncode, 0)
        ledger = json.loads((self.case.project / ".grilltrack/ledger.json").read_text())
        self.assertEqual(ledger["reconciliation"]["plan_id"], first["plan_id"])
        self.assertFalse((self.case.project / ".grilltrack/work/reconcile-transaction.json").exists())

    def test_retry_cannot_roll_back_an_active_publisher(self):
        plan = self.approved("Composed fixture")
        ready, release, sentinel = self.signals()
        sentinel.write_bytes(self.git_file("events.jsonl"))
        paused = retry = None
        try:
            paused = self.spawn(self.paused_argv(
                "during-publish", ready, release, sentinel, plan, "Composed fixture"))
            self.await_ready(ready, paused)
            inflight = (self.case.project / ".grilltrack/ledger.json").read_bytes()
            self.assertNotEqual(inflight, self.git_file("ledger.json"))
            retry = self.spawn(self.apply_argv(plan, "Composed fixture"))
            deadline = time.time() + 10
            rolled_back = False
            while time.time() < deadline:
                if (self.case.project / ".grilltrack/ledger.json").read_bytes() != inflight:
                    rolled_back = True
                    break
                if retry.poll() is not None:
                    break
                time.sleep(0.05)
            self.assertFalse(rolled_back, "retry rolled back a publisher that was still committing")
            self.assertIsNone(retry.poll(), "retry entered recovery while the publisher held the commit lock")
            self.assertTrue(self.lock_held(), "publisher does not hold the exclusive commit lock")
        finally:
            self.release_all(release, (paused, retry))
        self.assertEqual(paused.returncode, 0, paused.stderr_path.read_text(encoding="utf-8")[-1500:])
        self.assertEqual(retry.returncode, 0, retry.stderr_path.read_text(encoding="utf-8")[-1500:])
        self.assertTrue(json.loads(retry.stdout_path.read_text(encoding="utf-8"))["already_applied"])
        self.assertFalse((self.case.project / ".grilltrack/work/reconcile-transaction.json").exists())
        self.assertEqual((self.case.project / ".grilltrack/ledger.json").read_bytes(), inflight)

    def test_rollback_holds_the_lock_across_replacement(self):
        plan = self.approved("Composed fixture")
        foreign_plan = self.approved("Foreign plan")
        crash = self.case.reconcile("--apply", plan["plan_id"], failpoint="reconcile_crash_after_ledger")
        self.assertEqual(crash.returncode, 86)
        ready, release, sentinel = self.signals()
        sentinel.write_bytes(self.git_file("ledger.json"))
        before = (self.case.project / ".grilltrack/ledger.json").read_bytes()
        paused = foreign = None
        try:
            paused = self.spawn(self.paused_argv(
                "during-rollback", ready, release, sentinel, plan, "Composed fixture"))
            self.await_ready(ready, paused)
            self.assertTrue(
                self.lock_held(),
                "rollback does not hold the exclusive commit lock across verification and replacement",
            )
            foreign = self.spawn(self.apply_argv(foreign_plan, "Foreign plan"))
            self.assertTrue(self.still_running(foreign, 10), "foreign plan entered commit during rollback")
            self.assertEqual((self.case.project / ".grilltrack/ledger.json").read_bytes(), before)
        finally:
            self.release_all(release, (paused, foreign))
        self.assertEqual(paused.returncode, 0, paused.stderr_path.read_text(encoding="utf-8")[-1500:])
        self.assertNotEqual(foreign.returncode, 0)
        ledger = json.loads((self.case.project / ".grilltrack/ledger.json").read_text())
        self.assertEqual(ledger["reconciliation"]["plan_id"], plan["plan_id"])
        self.assertFalse((self.case.project / ".grilltrack/work/reconcile-transaction.json").exists())

    def forward_recovery(self, case, plan, old_ledger):
        state = case.project / ".grilltrack"
        committed = {name: (state / name).read_bytes() for name in ("ledger.json", "events.jsonl")}
        receipt_path = state / "lineage" / plan["plan_id"] / "applied.json"
        receipt = receipt_path.read_bytes()
        _, reconcile = retention_modules()
        journal = state / "work" / "reconcile-transaction.json"
        journal.write_bytes(reconcile.encoded({"plan_id": plan["plan_id"]}))
        log = case.root / "rollback.log"
        old_path = case.root / "old-ledger.bin"
        old_path.write_bytes(old_ledger)
        args = [
            "--project", str(case.project), "reconcile",
            "--base-ref", case.base, "--current-ref", case.current,
            "--incoming-ref", case.incoming, "--title", "Composed fixture",
            "--apply", plan["plan_id"],
        ]
        result = subprocess.run(
            [sys.executable, "-c", LOG_REPLACE, str(log), str(old_path), str(CLI), *args],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(log.exists(), "recovery rolled back a receipted commit")
        self.assertEqual((state / "ledger.json").read_bytes(), committed["ledger.json"])
        self.assertEqual((state / "events.jsonl").read_bytes(), committed["events.jsonl"])
        self.assertEqual(receipt_path.read_bytes(), receipt)
        self.assertFalse(journal.exists())
        again = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertTrue(json.loads(again.stdout)["already_applied"])
        self.assertEqual((state / "ledger.json").read_bytes(), committed["ledger.json"])

    def test_receipted_commit_with_stale_journal_recovers_forward(self):
        plan = self.case.plan()
        applied = self.case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.forward_recovery(self.case, plan, self.git_file("ledger.json"))

    def test_legacy_receipt_with_stale_journal_recovers_forward(self):
        case = self.case
        plan = self.legacy_applied(case)
        old_ledger = self.git_file("ledger.json")
        self.forward_recovery(case, plan, old_ledger)

    def test_replay_refuses_ledger_paired_with_another_plans_events(self):
        case = self.case
        plan = case.plan()
        other = self.approved("Another plan")
        self.assertNotEqual(plan["plan_id"], other["plan_id"])
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        exact = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(exact.returncode, 0, exact.stderr)
        self.assertTrue(json.loads(exact.stdout)["already_applied"])
        focus = case.cli("focus", "--domain", "integration", "--cadence", "sequential")
        self.assertEqual(focus.returncode, 0, focus.stderr)
        progressed_ledger = (case.project / ".grilltrack/ledger.json").read_bytes()
        continued = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(continued.returncode, 0, continued.stderr)
        self.assertTrue(json.loads(continued.stdout)["already_applied"])
        self.assertEqual((case.project / ".grilltrack/ledger.json").read_bytes(), progressed_ledger)
        foreign = (json.dumps({
            "action": "track_reconciled",
            "at": NOW,
            "data": {
                "plan_id": other["plan_id"],
                "snapshot_ref": other["snapshot_ref"],
                "track_id": other["joined_track_id"],
            },
            "event_id": other["plan_id"],
        }, sort_keys=True) + "\n").encode()
        events = case.project / ".grilltrack/events.jsonl"
        events.write_bytes(foreign)
        refused = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("applied ledger and events do not match the receipt snapshot", refused.stderr)
        self.assertEqual((case.project / ".grilltrack/ledger.json").read_bytes(), progressed_ledger)
        self.assertEqual(events.read_bytes(), foreign)

    def test_rollback_refuses_mixed_foreign_state_without_mutating_ledger(self):
        case = self.case
        plan = case.plan()
        crash = case.reconcile("--apply", plan["plan_id"], failpoint="reconcile_crash_after_ledger")
        self.assertEqual(crash.returncode, 86)
        state = case.project / ".grilltrack"
        journal = state / "work/reconcile-transaction.json"
        self.assertTrue(journal.is_file())
        new_ledger = (state / "ledger.json").read_bytes()
        self.assertNotEqual(new_ledger, self.git_file("ledger.json"))
        foreign_events = b'{"action":"foreign","at":"2026-09-01T00:00:00+00:00","data":{},"event_id":"foreign-1"}\n'
        (state / "events.jsonl").write_bytes(foreign_events)
        before_journal = journal.read_bytes()
        refused = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("refusing rollback over foreign state", refused.stderr)
        self.assertEqual((state / "ledger.json").read_bytes(), new_ledger)
        self.assertEqual((state / "events.jsonl").read_bytes(), foreign_events)
        self.assertTrue(journal.is_file())
        self.assertEqual(journal.read_bytes(), before_journal)

    def test_replay_refuses_changed_ledger_with_unchanged_events(self):
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        initial_events = (state / "events.jsonl").read_bytes()
        focus = case.cli("focus", "--domain", "integration", "--cadence", "sequential")
        self.assertEqual(focus.returncode, 0, focus.stderr)
        progressed_ledger = (state / "ledger.json").read_bytes()
        (state / "events.jsonl").write_bytes(initial_events)
        refused = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("applied ledger and events do not match the receipt snapshot", refused.stderr)
        self.assertEqual((state / "ledger.json").read_bytes(), progressed_ledger)
        self.assertEqual((state / "events.jsonl").read_bytes(), initial_events)

        _, reconcile = retention_modules()
        journal = state / "work/reconcile-transaction.json"
        journal_bytes = reconcile.encoded({"plan_id": plan["plan_id"]})
        journal.write_bytes(journal_bytes)
        refused_recovery = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused_recovery.returncode, 0)
        self.assertIn("receipted reconciliation does not match the target; refusing rollback", refused_recovery.stderr)
        self.assertEqual((state / "ledger.json").read_bytes(), progressed_ledger)
        self.assertEqual((state / "events.jsonl").read_bytes(), initial_events)
        self.assertEqual(journal.read_bytes(), journal_bytes)

    def test_replay_refuses_corrupt_or_non_json_event_suffix(self):
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        initial_events = (state / "events.jsonl").read_bytes()
        focus = case.cli("focus", "--domain", "integration", "--cadence", "sequential")
        self.assertEqual(focus.returncode, 0, focus.stderr)
        progressed_ledger = (state / "ledger.json").read_bytes()
        progressed_events = (state / "events.jsonl").read_bytes()

        replay_ok = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(replay_ok.returncode, 0, replay_ok.stderr)
        self.assertTrue(json.loads(replay_ok.stdout)["already_applied"])

        bad_suffixes = [
            b"not-json\n",
            b'{"action":"focus_started"\n',
            b'{"action":"focus_started","at":"2026-09-01T00:00:00+00:00","data":{},"event_id":"truncated"',
            b'["not","a","dict"]\n',
            b'{"action":"focus_started","at":"2026-09-01T00:00:00+00:00","data":{}}\n',
            b'\xff\xfe\n',
            b'\n',
        ]
        for suffix in bad_suffixes:
            corrupted = initial_events + suffix
            (state / "events.jsonl").write_bytes(corrupted)
            refused = case.reconcile("--apply", plan["plan_id"])
            self.assertNotEqual(refused.returncode, 0, f"expected refusal for suffix {suffix!r}")
            self.assertIn("applied ledger and events do not match the receipt snapshot", refused.stderr)
            self.assertEqual((state / "ledger.json").read_bytes(), progressed_ledger)
            self.assertEqual((state / "events.jsonl").read_bytes(), corrupted)

        (state / "events.jsonl").write_bytes(progressed_events)
        restored_ok = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(restored_ok.returncode, 0, restored_ok.stderr)
        self.assertTrue(json.loads(restored_ok.stdout)["already_applied"])

    def test_replay_refuses_foreign_track_or_conflicting_reconcile_suffix(self):
        case = self.case
        plan = case.plan()
        other = self.approved("Other plan for suffix check")
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        focus = case.cli("focus", "--domain", "integration", "--cadence", "sequential")
        self.assertEqual(focus.returncode, 0, focus.stderr)
        progressed_ledger = (state / "ledger.json").read_bytes()
        progressed_events = (state / "events.jsonl").read_bytes()

        valid_replay = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(valid_replay.returncode, 0, valid_replay.stderr)
        self.assertTrue(json.loads(valid_replay.stdout)["already_applied"])

        foreign_track_event = (json.dumps({
            "action": "focus_started",
            "at": NOW,
            "data": {"cadence": "sequential", "domain": "other", "track_id": other["joined_track_id"]},
            "event_id": "foreign-track-suffix-1",
        }, sort_keys=True) + "\n").encode()
        conflicting_reconcile_event = (json.dumps({
            "action": "track_reconciled",
            "at": NOW,
            "data": {
                "plan_id": other["plan_id"],
                "snapshot_ref": other["snapshot_ref"],
                "track_id": plan["joined_track_id"],
            },
            "event_id": "conflicting-reconcile-suffix-1",
        }, sort_keys=True) + "\n").encode()

        for suffix in (foreign_track_event, conflicting_reconcile_event):
            mutated_events = progressed_events + suffix
            (state / "events.jsonl").write_bytes(mutated_events)
            refused = case.reconcile("--apply", plan["plan_id"])
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("applied ledger and events do not match the receipt snapshot", refused.stderr)
            self.assertEqual((state / "ledger.json").read_bytes(), progressed_ledger)
            self.assertEqual((state / "events.jsonl").read_bytes(), mutated_events)

    def test_replay_refuses_ledger_inconsistent_with_valid_suffix(self):
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        initial_ledger = (state / "ledger.json").read_bytes()
        focus = case.cli("focus", "--domain", "integration", "--cadence", "sequential")
        self.assertEqual(focus.returncode, 0, focus.stderr)
        progressed_ledger = json.loads((state / "ledger.json").read_text())
        progressed_events = (state / "events.jsonl").read_bytes()

        missing_decision = copy.deepcopy(progressed_ledger)
        missing_decision["decisions"] = missing_decision["decisions"][:-1]
        closed_without_closeout = copy.deepcopy(progressed_ledger)
        closed_without_closeout["status"] = "closed"
        wrong_domain = copy.deepcopy(progressed_ledger)
        wrong_domain["current_focus"]["domain"] = "different"

        bad_ledgers = [
            initial_ledger,
            (json.dumps(missing_decision, indent=2, sort_keys=True) + "\n").encode(),
            (json.dumps(closed_without_closeout, indent=2, sort_keys=True) + "\n").encode(),
            (json.dumps(wrong_domain, indent=2, sort_keys=True) + "\n").encode(),
        ]
        for candidate in bad_ledgers:
            (state / "ledger.json").write_bytes(candidate)
            refused = case.reconcile("--apply", plan["plan_id"])
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("applied ledger and events do not match the receipt snapshot", refused.stderr)
            self.assertEqual((state / "ledger.json").read_bytes(), candidate)
            self.assertEqual((state / "events.jsonl").read_bytes(), progressed_events)

    def test_replay_refuses_active_projection_in_archive(self):
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        joined_ledger = (state / "ledger.json").read_bytes()
        joined_events = (state / "events.jsonl").read_bytes()
        archive_dir = state / "archive" / plan["joined_track_id"]
        archive_dir.mkdir(parents=True)
        (archive_dir / "ledger.json").write_bytes(joined_ledger)
        (archive_dir / "events.jsonl").write_bytes(joined_events)
        (state / "ledger.json").write_bytes(self.git_file("ledger.json"))
        (state / "events.jsonl").write_bytes(self.git_file("events.jsonl"))
        refused = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("applied track absent from current target history", refused.stderr)

    def test_rollback_refuses_archive_drift_before_mutating_canonical(self):
        case = self.case
        plan = case.plan()
        crash = case.reconcile("--apply", plan["plan_id"], failpoint="reconcile_crash_after_ledger")
        self.assertEqual(crash.returncode, 86)
        state = case.project / ".grilltrack"
        journal = state / "work/reconcile-transaction.json"
        new_ledger = (state / "ledger.json").read_bytes()
        old_events = (state / "events.jsonl").read_bytes()
        before_journal = journal.read_bytes()
        archive_events = state / "archive/historical-0/events.jsonl"
        drifted_archive = events(999, 1)
        archive_events.write_bytes(drifted_archive)
        refused = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("target changed before publication", refused.stderr)
        self.assertEqual((state / "ledger.json").read_bytes(), new_ledger)
        self.assertEqual((state / "events.jsonl").read_bytes(), old_events)
        self.assertTrue(journal.is_file())
        self.assertEqual(journal.read_bytes(), before_journal)
        self.assertEqual(archive_events.read_bytes(), drifted_archive)

    def test_post_receipt_link_cleanup_failure_preserves_forward_recovery(self):
        from unittest.mock import patch
        _, reconcile = retention_modules()
        import grilltrack_ledger as api

        case = self.case
        plan = case.plan()
        state = case.project / ".grilltrack"
        receipt = state / "lineage" / plan["plan_id"] / "applied.json"
        journal = state / "work" / "reconcile-transaction.json"
        real_immutable = reconcile.immutable

        def fail_after_receipt_link(path, data):
            real_immutable(path, data)
            if path == receipt:
                raise OSError("injected cleanup failure after linking receipt")

        args = SimpleNamespace(
            base_ref=case.base,
            current_ref=case.current,
            incoming_ref=case.incoming,
            title="Composed fixture",
            adjudication_file=None,
            apply=plan["plan_id"],
        )
        store = api.Store(str(case.project))
        with patch.object(reconcile, "immutable", fail_after_receipt_link):
            with self.assertRaises(api.LedgerError):
                reconcile.reconcile_command(store, args, api)
        self.assertTrue(receipt.is_file())
        self.assertTrue(journal.is_file())
        joined = json.loads((state / "ledger.json").read_text())
        self.assertEqual(joined["track_id"], plan["joined_track_id"])

        recovered = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertTrue(json.loads(recovered.stdout)["already_applied"])
        self.assertFalse(journal.exists())
        self.assertEqual(case.cli("validate").returncode, 0)

    def test_v1_recovery_interrupted_before_republication_keeps_marker(self):
        from unittest.mock import patch
        _, reconcile = retention_modules()
        import grilltrack_ledger as api

        case = self.case
        old = self.legacy_applied(case)
        state = case.project / ".grilltrack"
        projection = {name: (state / name).read_bytes() for name in ("ledger.json", "events.jsonl")}
        (state / "lineage" / old["plan_id"] / "applied.json").unlink()
        (state / "ledger.json").write_bytes(self.git_file("ledger.json"))
        journal = state / "work/reconcile-transaction.json"
        journal.write_text(json.dumps({"plan_id": old["plan_id"]}), encoding="utf-8")

        class Interrupted(BaseException):
            pass

        args = SimpleNamespace(
            base_ref=case.base,
            current_ref=case.current,
            incoming_ref=case.incoming,
            title="Composed fixture",
            adjudication_file=None,
            apply=old["plan_id"],
        )
        store = api.Store(str(case.project))
        with patch.object(reconcile, "assert_unchanged_target", side_effect=Interrupted):
            with self.assertRaises(Interrupted):
                reconcile.reconcile_command(store, args, api)
        self.assertTrue(journal.is_file())
        self.assertEqual((state / "ledger.json").read_bytes(), self.git_file("ledger.json"))

        recovered = case.reconcile("--apply", old["plan_id"])
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(json.loads(recovered.stdout)["schema"], "grilltrack/reconcile/v1")
        self.assertFalse(journal.exists())
        self.assertEqual((state / "ledger.json").read_bytes(), projection["ledger.json"])
        self.assertEqual((state / "events.jsonl").read_bytes(), projection["events.jsonl"])

    def test_v1_recovery_caught_failure_preserves_marker_and_recovers(self):
        case = self.case
        old = self.legacy_applied(case)
        state = case.project / ".grilltrack"
        projection = {name: (state / name).read_bytes() for name in ("ledger.json", "events.jsonl")}
        (state / "lineage" / old["plan_id"] / "applied.json").unlink()
        (state / "ledger.json").write_bytes(self.git_file("ledger.json"))
        journal = state / "work/reconcile-transaction.json"
        journal.write_text(json.dumps({"plan_id": old["plan_id"]}), encoding="utf-8")

        failed = case.reconcile("--apply", old["plan_id"], failpoint="reconcile_after_events")
        self.assertNotEqual(failed.returncode, 0)
        self.assertTrue(journal.is_file())
        self.assertEqual((state / "ledger.json").read_bytes(), self.git_file("ledger.json"))
        self.assertEqual((state / "events.jsonl").read_bytes(), self.git_file("events.jsonl"))

        recovered = case.reconcile("--apply", old["plan_id"])
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(json.loads(recovered.stdout)["schema"], "grilltrack/reconcile/v1")
        self.assertFalse(journal.exists())
        self.assertEqual((state / "ledger.json").read_bytes(), projection["ledger.json"])
        self.assertEqual((state / "events.jsonl").read_bytes(), projection["events.jsonl"])

    def test_replay_refuses_mismatched_decision_status_in_both_directions(self):
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        decision_id = plan["decision_ids"][0]
        self.assertEqual(case.cli("focus", "--domain", "integration", "--cadence", "sequential").returncode, 0)
        focus_only_ledger = (state / "ledger.json").read_bytes()
        focus_only_events = (state / "events.jsonl").read_bytes()
        self.assertEqual(case.cli("confirm", "--summary", "confirmed").returncode, 0)
        self.assertEqual(case.cli("implement", "--id", decision_id, "--ref", "fixture:impl").returncode, 0)
        self.assertEqual(case.cli("verify", "--id", decision_id, "--ref", "fixture:verify").returncode, 0)
        verified_ledger = (state / "ledger.json").read_bytes()
        verified_events = (state / "events.jsonl").read_bytes()

        ok = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertTrue(json.loads(ok.stdout)["already_applied"])

        (state / "events.jsonl").write_bytes(focus_only_events)
        refused_missing_verify = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused_missing_verify.returncode, 0)
        self.assertIn("applied ledger and events do not match the receipt snapshot", refused_missing_verify.stderr)

        (state / "ledger.json").write_bytes(focus_only_ledger)
        (state / "events.jsonl").write_bytes(verified_events)
        refused_unverified_ledger = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused_unverified_ledger.returncode, 0)
        self.assertIn("applied ledger and events do not match the receipt snapshot", refused_unverified_ledger.stderr)

    def test_forward_recovery_refuses_missing_historical_archive(self):
        import shutil
        _, reconcile = retention_modules()
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        journal = state / "work/reconcile-transaction.json"
        journal_bytes = reconcile.encoded({"plan_id": plan["plan_id"]})
        journal.write_bytes(journal_bytes)
        shutil.rmtree(state / "archive/historical-0")

        refused = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("historical archive missing or changed", refused.stderr)
        self.assertTrue(journal.is_file())
        self.assertEqual(journal.read_bytes(), journal_bytes)

    def test_replay_refuses_closed_archive_with_unrelated_or_invalid_canonical(self):
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        for did in plan["decision_ids"]:
            self.assertEqual(case.cli("defer", "--id", did, "--reason", "deferred for closeout").returncode, 0)
        self.assertEqual(
            case.cli("close", "--confirmed-by", "user", "--reason", "done", "--summary", "done").returncode,
            0,
        )
        self.assertEqual(case.cli("new", "--title", "Post-join successor").returncode, 0)

        state = case.project / ".grilltrack"
        successor_ledger = (state / "ledger.json").read_bytes()
        valid_archived_replay = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(valid_archived_replay.returncode, 0, valid_archived_replay.stderr)
        self.assertTrue(json.loads(valid_archived_replay.stdout)["already_applied"])

        for bad_canonical in (self.git_file("ledger.json"), b"{}\n"):
            (state / "ledger.json").write_bytes(bad_canonical)
            refused = case.reconcile("--apply", plan["plan_id"])
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("applied track absent from current target history", refused.stderr)
        (state / "ledger.json").write_bytes(successor_ledger)

    def test_nested_join_descendant_refuses_unextended_stream_with_modified_ledger(self):
        _, reconcile = retention_modules()
        import grilltrack_ledger as api

        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        initial_events = (state / "events.jsonl").read_bytes()
        decision_id = plan["decision_ids"][0]
        self.assertEqual(case.cli("focus", "--domain", "integration", "--cadence", "sequential").returncode, 0)
        focus_events = (state / "events.jsonl").read_bytes()
        self.assertEqual(case.cli("confirm", "--summary", "confirmed").returncode, 0)
        self.assertEqual(case.cli("implement", "--id", decision_id, "--ref", "fixture:impl").returncode, 0)
        self.assertEqual(case.cli("verify", "--id", decision_id, "--ref", "fixture:verify").returncode, 0)
        verified_ledger = json.loads((state / "ledger.json").read_text())
        projection = {
            "ledger.json": json.dumps({**verified_ledger, "current_focus": None}, indent=2, sort_keys=True).encode(),
            "events.jsonl": initial_events,
        }
        args = SimpleNamespace(
            base_ref=case.base,
            current_ref=case.current,
            incoming_ref=case.incoming,
            title="Composed fixture",
            adjudication_file=None,
        )
        built_plan, sources, decisions, _ = reconcile.build_plan(
            api.Store(str(case.project)), args, api, schema=reconcile.V2,
        )
        projection = reconcile.projected_files(built_plan, sources, decisions, api)
        for bad_events in (initial_events, focus_events):
            with self.assertRaises(ValueError):
                reconcile.validate_join_descendant(verified_ledger, bad_events, built_plan, projection, api=api)

        paused_ledger = copy.deepcopy(verified_ledger)
        paused_ledger["status"] = "paused"
        paused_ledger["pause"] = {"reason": "r", "next_safe_action": "n", "paused_at": NOW, "artifact_refs": []}
        paused_ledger["decisions"].append(decision("extra-fixture"))
        with self.assertRaises(ValueError):
            reconcile.validate_join_descendant(paused_ledger, focus_events + events(900, 1), built_plan, projection, api=api)

    def test_mismatched_preexisting_receipt_fails_before_canonical_writes(self):
        case = self.case
        plan = case.plan()
        state = case.project / ".grilltrack"
        receipt = state / "lineage" / plan["plan_id"] / "applied.json"
        receipt.parent.mkdir(parents=True, exist_ok=True)
        wrong_receipt = b'{"wrong":"receipt"}\n'
        receipt.write_bytes(wrong_receipt)
        before_ledger = (state / "ledger.json").read_bytes()
        before_events = (state / "events.jsonl").read_bytes()
        refused = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("reconciliation receipt mismatch", refused.stderr)
        self.assertEqual((state / "ledger.json").read_bytes(), before_ledger)
        self.assertEqual((state / "events.jsonl").read_bytes(), before_events)
        self.assertEqual(receipt.read_bytes(), wrong_receipt)
        self.assertFalse((state / "work/reconcile-transaction.json").exists())

    def test_replay_enforces_compaction_inherited_fields_dependents_closeout_and_ancestry(self):
        _, reconcile = retention_modules()
        import grilltrack_ledger as api

        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        self.assertEqual(case.cli("focus", "--domain", "integration", "--cadence", "sequential").returncode, 0)
        focus_ledger = json.loads((state / "ledger.json").read_text())
        focus_events = (state / "events.jsonl").read_bytes()

        # 1. Moving a decision into compacted_decision_ids without ledger_compacted is refused.
        silently_compacted = copy.deepcopy(focus_ledger)
        dropped = silently_compacted["decisions"].pop()
        silently_compacted["compacted_decision_ids"] = [dropped["id"]]
        (state / "ledger.json").write_bytes(reconcile.encoded(silently_compacted))
        self.assertNotEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)

        # 2. Mutating an inherited decision's choice untouched by suffix is refused.
        mutated_choice = copy.deepcopy(focus_ledger)
        mutated_choice["decisions"][0]["choice"] = "tampered-choice"
        (state / "ledger.json").write_bytes(reconcile.encoded(mutated_choice))
        self.assertNotEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)

        # 3. Closeout={} paired with empty track_closed data={} is refused.
        empty_close = copy.deepcopy(focus_ledger)
        empty_close["decisions"] = [
            {**d, "status": "deferred", "deferred_reason": "done"} for d in empty_close["decisions"]
        ]
        empty_close["status"] = "closed"
        empty_close["closeout"] = {}
        empty_close_event = (json.dumps({
            "action": "track_closed",
            "at": NOW,
            "data": {},
            "event_id": "empty-closeout-1",
        }, sort_keys=True) + "\n").encode()
        (state / "ledger.json").write_bytes(reconcile.encoded(empty_close))
        (state / "events.jsonl").write_bytes(focus_events + empty_close_event)
        self.assertNotEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)

        # 4. Reopen with affected=[] while a dependent is verified is refused.
        (state / "ledger.json").write_bytes(reconcile.encoded(focus_ledger))
        (state / "events.jsonl").write_bytes(focus_events)
        self.assertEqual(case.cli("confirm", "--summary", "ok").returncode, 0)
        parent_id = plan["decision_ids"][0]
        self.assertEqual(case.cli("propose", "--id", "dep-child", "--question", "q", "--choice", "c", "--depends-on", parent_id).returncode, 0)
        self.assertEqual(case.cli("lock", "--id", "dep-child", "--force-lock", "--override-reason", "fixture").returncode, 0)
        self.assertEqual(case.cli("implement", "--id", "dep-child", "--ref", "fixture:impl").returncode, 0)
        self.assertEqual(case.cli("verify", "--id", "dep-child", "--ref", "fixture:verify").returncode, 0)
        self.assertEqual(case.cli("implement", "--id", parent_id, "--ref", "fixture:impl").returncode, 0)
        self.assertEqual(case.cli("verify", "--id", parent_id, "--ref", "fixture:verify").returncode, 0)
        before_reopen_events = (state / "events.jsonl").read_bytes()
        self.assertEqual(case.cli("reopen", "--id", parent_id, "--reason", "recheck").returncode, 0)
        reopen_lines = (state / "events.jsonl").read_bytes()[len(before_reopen_events):].splitlines()
        reopen_event = json.loads(reopen_lines[0])
        self.assertEqual(reopen_event["data"]["affected"], ["dep-child"])
        forged_reopen = copy.deepcopy(reopen_event)
        forged_reopen["data"]["affected"] = []
        (state / "events.jsonl").write_bytes(before_reopen_events + (json.dumps(forged_reopen, sort_keys=True) + "\n").encode())
        self.assertNotEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)

        # 5. Intermediate archive ledger with mismatched track_id cannot forge ancestry.
        joined_closed = copy.deepcopy(focus_ledger)
        joined_closed["status"] = "closed"
        joined_closed["decisions"] = [{**d, "status": "deferred", "deferred_reason": "done"} for d in joined_closed["decisions"]]
        joined_closed["closeout"] = {"confirmed_by": "user", "closed_at": NOW, "reason": "r", "summary": "s", "proof_refs": [], "reviews": [], "verified_decisions": [], "superseded_decisions": [], "deferred_decisions": [d["id"] for d in joined_closed["decisions"]]}
        mid_wrong_id = ledger("other-id", [], status="closed", predecessor=plan["joined_track_id"])
        successor = ledger("succ-2", [], status="active", predecessor="mid")
        fake_current = {
            "ledger.json": reconcile.encoded(successor),
            "events.jsonl": events(1, 1),
            f"archive/{plan['joined_track_id']}/ledger.json": reconcile.encoded(joined_closed),
            f"archive/{plan['joined_track_id']}/events.jsonl": focus_events,
            "archive/mid/ledger.json": reconcile.encoded(mid_wrong_id),
            "archive/mid/events.jsonl": events(2, 1),
        }
        self.assertEqual(reconcile.recorded_pair(fake_current, plan, api=api), (None, None))

    def test_v1_plan_cannot_publish_via_other_plans_transient_journal(self):
        from unittest.mock import patch
        _, reconcile = retention_modules()
        import grilltrack_ledger as api

        case = self.case
        args_v1 = SimpleNamespace(
            base_ref=case.base,
            current_ref=case.current,
            incoming_ref=case.incoming,
            title="Composed fixture",
            adjudication_file=None,
            apply=None,
        )
        store = api.Store(str(case.project))
        plan_v1, sources, decisions, prior = reconcile.build_plan(store, args_v1, api, schema=reconcile.V1)
        state = case.project / ".grilltrack"
        root = state / "lineage" / plan_v1["plan_id"]
        for name, data in reconcile.expected_retention(plan_v1, sources, decisions, prior, api).items():
            if name != "applied.json":
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)

        journal = state / "work/reconcile-transaction.json"
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_bytes(reconcile.encoded({"plan_id": "f" * 64}))

        real_lock = reconcile.exclusive_commit_lock
        from contextlib import contextmanager

        @contextmanager
        def clear_foreign_journal_on_lock(state_dir):
            if journal.exists():
                journal.unlink()
            with real_lock(state_dir):
                yield

        args_v1.apply = plan_v1["plan_id"]
        with patch.object(reconcile, "exclusive_commit_lock", clear_foreign_journal_on_lock):
            with self.assertRaises(api.LedgerError) as ctx:
                reconcile.reconcile_command(store, args_v1, api)
        self.assertIn("approved plan digest", str(ctx.exception))

    def test_replay_accepts_pause_resume_and_lock_options_and_rejects_proof_or_review_tamper(self):
        _, reconcile = retention_modules()
        import grilltrack_ledger as api

        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        first_id = plan["decision_ids"][0]
        second_id = plan["decision_ids"][1]

        # Pause + resume cycle must replay cleanly.
        self.assertEqual(case.cli("pause", "--reason", "wait", "--next-safe-action", "resume").returncode, 0)
        self.assertEqual(case.cli("resume").returncode, 0)
        resumed_replay = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(resumed_replay.returncode, 0, resumed_replay.stderr)
        self.assertTrue(json.loads(resumed_replay.stdout)["already_applied"])

        # Reopen -> lock with --revisit-when, and reopen -> lock --scope deferral --rationale must replay cleanly.
        self.assertEqual(case.cli("reopen", "--id", first_id, "--reason", "adjust").returncode, 0)
        self.assertEqual(case.cli("lock", "--id", first_id, "--revisit-when", "next quarter", "--force-lock", "--override-reason", "fixture").returncode, 0)
        self.assertEqual(case.cli("reopen", "--id", second_id, "--reason", "defer").returncode, 0)
        self.assertEqual(case.cli("lock", "--id", second_id, "--scope", "deferral", "--revisit-when", "later", "--rationale", "rescheduled").returncode, 0)
        lock_replay = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(lock_replay.returncode, 0, lock_replay.stderr)
        self.assertTrue(json.loads(lock_replay.stdout)["already_applied"])

        # Mutating inherited implementation_ref or reconciliation_sources after focus_started is refused.
        self.assertEqual(case.cli("focus", "--domain", "check", "--cadence", "sequential").returncode, 0)
        good_ledger = json.loads((state / "ledger.json").read_text())
        for field, value in (("implementation_ref", "fixture:tampered"), ("reconciliation_sources", [])):
            tampered = copy.deepcopy(good_ledger)
            tampered["decisions"][2][field] = value
            (state / "ledger.json").write_bytes(reconcile.encoded(tampered))
            self.assertNotEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)
        (state / "ledger.json").write_bytes(reconcile.encoded(good_ledger))

        # Closeout omitting a recorded review from closeout.reviews is refused.
        self.assertEqual(case.cli("confirm", "--summary", "ready").returncode, 0)
        self.assertEqual(case.cli("implement", "--id", first_id, "--ref", "fixture:impl").returncode, 0)
        self.assertEqual(case.cli("verify", "--id", first_id, "--ref", "fixture:verify").returncode, 0)
        self.assertEqual(case.cli("review", "--id", first_id, "--ref", "fixture:rev", "--source-identity", "git:" + "1" * 40, "--result", "clean").returncode, 0)
        for did in plan["decision_ids"]:
            if did not in {first_id, second_id}:
                self.assertEqual(case.cli("defer", "--id", did, "--reason", "done").returncode, 0)
        before_close_events = (state / "events.jsonl").read_bytes()
        self.assertEqual(case.cli("close", "--confirmed-by", "user", "--reason", "done", "--summary", "done").returncode, 0)
        closed_ok = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(closed_ok.returncode, 0, closed_ok.stderr)
        self.assertTrue(json.loads(closed_ok.stdout)["already_applied"])

        closed_ledger = json.loads((state / "ledger.json").read_text())
        close_event = json.loads((state / "events.jsonl").read_bytes()[len(before_close_events):].splitlines()[0])
        self.assertTrue(closed_ledger["closeout"]["reviews"])
        closed_ledger["closeout"]["reviews"] = []
        close_event["data"]["reviews"] = []
        (state / "ledger.json").write_bytes(reconcile.encoded(closed_ledger))
        (state / "events.jsonl").write_bytes(before_close_events + (json.dumps(close_event, sort_keys=True) + "\n").encode())
        self.assertNotEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)

        # Successor ledger naming joined_track_id whose track_initialized event contradicts predecessor is refused.
        bad_succ = ledger("succ-contradict", [], status="active", predecessor=plan["joined_track_id"])
        bad_init = (json.dumps({
            "action": "track_initialized",
            "at": NOW,
            "data": {"track_id": "succ-contradict", "predecessor_track_id": "other-track", "archive_ref": ".grilltrack/archive/other-track"},
            "event_id": "bad-init-1",
        }, sort_keys=True) + "\n").encode()
        self.assertEqual(
            reconcile.recorded_pair({
                "ledger.json": reconcile.encoded(bad_succ),
                "events.jsonl": bad_init,
                f"archive/{plan['joined_track_id']}/ledger.json": reconcile.encoded(closed_ledger),
                f"archive/{plan['joined_track_id']}/events.jsonl": before_close_events,
            }, plan, api=api),
            (None, None),
        )
        malformed_init = (json.dumps({
            "action": "track_initialized",
            "data": {"track_id": "succ-contradict", "predecessor_track_id": plan["joined_track_id"], "archive_ref": f".grilltrack/archive/{plan['joined_track_id']}"},
        }, sort_keys=True) + "\n").encode()
        self.assertEqual(
            reconcile.recorded_pair({
                "ledger.json": reconcile.encoded({**bad_succ, "predecessor_track_id": plan["joined_track_id"]}),
                "events.jsonl": malformed_init,
                f"archive/{plan['joined_track_id']}/ledger.json": reconcile.encoded(closed_ledger),
                f"archive/{plan['joined_track_id']}/events.jsonl": before_close_events,
            }, plan, api=api),
            (None, None),
        )

    def test_exception_rollback_refuses_archive_drift_and_foreign_journal(self):
        from unittest.mock import patch
        _, reconcile = retention_modules()
        import grilltrack_ledger as api

        for mode in ("archive_drift", "foreign_journal"):
            with self.subTest(mode=mode):
                extra = ReconcileTests()
                extra.setUp()
                try:
                    plan = extra.plan()
                    state = extra.project / ".grilltrack"
                    journal = state / "work/reconcile-transaction.json"
                    archive_events = state / "archive/historical-0/events.jsonl"
                    real_atomic = reconcile.atomic
                    injected = {"done": False}
                    foreign_journal = reconcile.encoded({"plan_id": "e" * 64})
                    drifted_archive = events(999, 1)

                    def tamper_after_ledger(path, data):
                        real_atomic(path, data)
                        if path == state / "ledger.json" and not injected["done"]:
                            injected["done"] = True
                            if mode == "archive_drift":
                                archive_events.write_bytes(drifted_archive)
                            else:
                                journal.write_bytes(foreign_journal)

                    args = SimpleNamespace(
                        base_ref=extra.base,
                        current_ref=extra.current,
                        incoming_ref=extra.incoming,
                        title="Composed fixture",
                        adjudication_file=None,
                        apply=plan["plan_id"],
                    )
                    store = api.Store(str(extra.project))
                    env_patch = {"GRILLTRACK_TEST_FAILPOINT": "reconcile_after_ledger"} if mode == "foreign_journal" else {}
                    with patch.object(reconcile, "atomic", tamper_after_ledger), patch.dict(os.environ, env_patch):
                        with self.assertRaises(api.LedgerError) as ctx:
                            reconcile.reconcile_command(store, args, api)
                    self.assertIn("refusing rollback", str(ctx.exception))
                    new_ledger = (state / "ledger.json").read_bytes()
                    old_ledger = subprocess.check_output(
                        ["git", "-C", str(extra.project), "show", f"{extra.current}:.grilltrack/ledger.json"]
                    )
                    self.assertNotEqual(new_ledger, old_ledger)
                    self.assertEqual(json.loads(new_ledger)["track_id"], plan["joined_track_id"])
                    self.assertTrue(journal.is_file())
                    if mode == "foreign_journal":
                        self.assertEqual(journal.read_bytes(), foreign_journal)
                    else:
                        self.assertEqual(archive_events.read_bytes(), drifted_archive)
                finally:
                    extra.tearDown()

    def test_replay_refuses_inherited_ref_or_spurious_history_mutation(self):
        _, reconcile = retention_modules()
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        self.assertEqual(case.cli("focus", "--domain", "integration", "--cadence", "sequential").returncode, 0)
        good_ledger = json.loads((state / "ledger.json").read_text())

        for field, value in (
            ("context_ref", "forged:context"),
            ("baseline_ref", "forged:baseline"),
            ("candidate_refs", ["forged:candidate"]),
            ("delivery_ref", "forged:delivery"),
        ):
            tampered = copy.deepcopy(good_ledger)
            tampered["decisions"][0][field] = value
            (state / "ledger.json").write_bytes(reconcile.encoded(tampered))
            refused = case.reconcile("--apply", plan["plan_id"])
            self.assertNotEqual(refused.returncode, 0, f"expected refusal for {field}")

        spurious_history = copy.deepcopy(good_ledger)
        spurious_history["decisions"][0]["history"].append({
            "at": NOW,
            "from": "needs_reverification",
            "to": "needs_reverification",
            "note": "spurious",
        })
        (state / "ledger.json").write_bytes(reconcile.encoded(spurious_history))
        refused_hist = case.reconcile("--apply", plan["plan_id"])
        self.assertNotEqual(refused_hist.returncode, 0)

    def test_replay_refuses_invalid_suffix_payload_shapes_without_typeerror(self):
        _, reconcile = retention_modules()
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"
        initial_ledger = (state / "ledger.json").read_bytes()
        initial_events = (state / "events.jsonl").read_bytes()

        # Array-valued cadence must fail cleanly with LedgerError (exit 2), never TypeError.
        self.assertEqual(case.cli("focus", "--domain", "integration", "--cadence", "sequential").returncode, 0)
        bad_cadence_event = (json.dumps({
            "action": "focus_started",
            "at": NOW,
            "data": {"cadence": ["sequential"], "domain": "integration"},
            "event_id": "bad-cadence-1",
        }, sort_keys=True) + "\n").encode()
        (state / "events.jsonl").write_bytes(initial_events + bad_cadence_event)
        bad_cadence = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(bad_cadence.returncode, 2)
        self.assertNotIn("TypeError", bad_cadence.stderr)

        # Invalid track_resumed activation: {} must be refused.
        (state / "ledger.json").write_bytes(initial_ledger)
        (state / "events.jsonl").write_bytes(initial_events)
        self.assertEqual(case.cli("pause", "--reason", "r", "--next-safe-action", "n").returncode, 0)
        pause_events = (state / "events.jsonl").read_bytes()
        self.assertEqual(case.cli("resume").returncode, 0)
        self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)
        bad_resume_event = (json.dumps({
            "action": "track_resumed",
            "at": NOW,
            "data": {"activation": {}},
            "event_id": "bad-resume-1",
        }, sort_keys=True) + "\n").encode()
        (state / "events.jsonl").write_bytes(pause_events + bad_resume_event)
        self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 2)

        # Invalid decision_locked gate_provider/gate_overlock_risk types must be refused.
        (state / "ledger.json").write_bytes(initial_ledger)
        (state / "events.jsonl").write_bytes(initial_events)
        did = plan["decision_ids"][0]
        self.assertEqual(case.cli("reopen", "--id", did, "--reason", "lock check").returncode, 0)
        reopen_events = (state / "events.jsonl").read_bytes()
        self.assertEqual(case.cli("lock", "--id", did, "--force-lock", "--override-reason", "fixture").returncode, 0)
        self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)
        bad_lock_event = (json.dumps({
            "action": "decision_locked",
            "at": NOW,
            "data": {"decision_id": did, "scope": "durable", "gate_provider": None, "gate_overlock_risk": {}},
            "event_id": "bad-lock-1",
        }, sort_keys=True) + "\n").encode()
        (state / "events.jsonl").write_bytes(reopen_events + bad_lock_event)
        self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 2)

        # Deferral lock revisit_when mismatch in ledger vs event must be refused.
        (state / "ledger.json").write_bytes(initial_ledger)
        (state / "events.jsonl").write_bytes(initial_events)
        self.assertEqual(case.cli("reopen", "--id", did, "--reason", "deferral check").returncode, 0)
        self.assertEqual(case.cli("lock", "--id", did, "--scope", "deferral", "--revisit-when", "later", "--rationale", "ok").returncode, 0)
        self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)
        defer_ledger = json.loads((state / "ledger.json").read_text())
        for item in defer_ledger["decisions"]:
            if item["id"] == did:
                item["revisit_when"] = "never"
        (state / "ledger.json").write_bytes(reconcile.encoded(defer_ledger))
        self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 2)

        # Invalid track_closed deferred_decisions: "" (non-list) must be refused, while valid close with --proof-ref ' ' replays.
        extra = ReconcileTests()
        extra.setUp()
        try:
            p2 = extra.plan()
            self.assertEqual(extra.reconcile("--apply", p2["plan_id"]).returncode, 0)
            for item_id in p2["decision_ids"]:
                self.assertEqual(extra.cli("defer", "--id", item_id, "--reason", "done").returncode, 0)
            s2 = extra.project / ".grilltrack"
            pre_close = (s2 / "events.jsonl").read_bytes()
            self.assertEqual(
                extra.cli("close", "--confirmed-by", "user", "--reason", "done", "--summary", "done", "--proof-ref", " ").returncode,
                0,
            )
            ok_close = extra.reconcile("--apply", p2["plan_id"])
            self.assertEqual(ok_close.returncode, 0, ok_close.stderr)
            self.assertTrue(json.loads(ok_close.stdout)["already_applied"])

            closed_l = json.loads((s2 / "ledger.json").read_text())
            closed_l["decisions"] = [{**d, "status": "verified", "implementation_ref": "i", "verification_ref": "v"} for d in closed_l["decisions"]]
            closed_l["closeout"]["verified_decisions"] = [d["id"] for d in closed_l["decisions"]]
            closed_l["closeout"]["deferred_decisions"] = ""
            bad_close_ev = (json.dumps({
                "action": "track_closed",
                "at": NOW,
                "data": closed_l["closeout"],
                "event_id": "bad-close-1",
            }, sort_keys=True) + "\n").encode()
            (s2 / "ledger.json").write_bytes(reconcile.encoded(closed_l))
            (s2 / "events.jsonl").write_bytes(pre_close + bad_close_ev)
            self.assertEqual(extra.reconcile("--apply", p2["plan_id"]).returncode, 2)
        finally:
            extra.tearDown()

    def legacy_applied(self, case):
        _, reconcile = retention_modules()
        import grilltrack_ledger as api
        args = SimpleNamespace(
            base_ref=case.base, current_ref=case.current, incoming_ref=case.incoming,
            title="Composed fixture", adjudication_file=None,
        )
        plan, sources, decisions, prior = reconcile.build_plan(
            api.Store(str(case.project)), args, api, schema=reconcile.V1)
        files = reconcile.expected_retention(plan, sources, decisions, prior, api)
        root = case.project / ".grilltrack/lineage" / plan["plan_id"]
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for name, data in reconcile.projected_files(plan, sources, decisions, api).items():
            (case.project / ".grilltrack" / name).write_bytes(data)
        return plan

    def test_legacy_receipt_and_journal_remain_compatible(self):
        case = self.case
        plan = self.legacy_applied(case)
        focus = case.cli("focus", "--domain", "legacy", "--cadence", "sequential")
        self.assertEqual(focus.returncode, 0, focus.stderr)
        progressed = case.state_bytes()
        replay = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertTrue(json.loads(replay.stdout)["already_applied"])
        self.assertEqual(replay.stdout and json.loads(replay.stdout)["schema"], "grilltrack/reconcile/v1")
        self.assertEqual(case.state_bytes(), progressed)

        extra = ReconcileTests()
        extra.setUp()
        try:
            _, reconcile = retention_modules()
            old = self.legacy_applied(extra)
            state = extra.project / ".grilltrack"
            projection = {name: (state / name).read_bytes() for name in ("ledger.json", "events.jsonl")}
            (state / "lineage" / old["plan_id"] / "applied.json").unlink()
            (state / "ledger.json").write_bytes(subprocess.check_output(
                ["git", "-C", str(extra.project), "show", f"{extra.current}:.grilltrack/ledger.json"]
            ))
            (state / "work/reconcile-transaction.json").write_text(
                json.dumps({"plan_id": old["plan_id"]}), encoding="utf-8")
            recovered = extra.reconcile("--apply", old["plan_id"])
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertEqual(json.loads(recovered.stdout)["schema"], "grilltrack/reconcile/v1")
            self.assertFalse((state / "work/reconcile-transaction.json").exists())
            self.assertEqual((state / "ledger.json").read_bytes(), projection["ledger.json"])
            self.assertEqual((state / "events.jsonl").read_bytes(), projection["events.jsonl"])
            self.assertEqual(extra.reconcile("--apply", old["plan_id"]).returncode, 0)
        finally:
            extra.tearDown()

    def test_replay_accepts_worktree_metadata_and_rejects_claimed_or_worktree_tamper(self):
        _, reconcile = retention_modules()
        case = self.case
        plan = case.plan()
        applied = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        state = case.project / ".grilltrack"

        # Repeated focus with --target-file accumulates claimed_files and replays cleanly.
        self.assertEqual(
            case.cli("focus", "--domain", "auth", "--cadence", "sequential", "--target-file", "src/auth.py").returncode,
            0,
        )
        after_first_focus_events = (state / "events.jsonl").read_bytes()
        self.assertEqual(
            case.cli("focus", "--domain", "billing", "--cadence", "sequential", "--target-file", "src/billing.py").returncode,
            0,
        )
        focus_replay = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(focus_replay.returncode, 0, focus_replay.stderr)
        self.assertTrue(json.loads(focus_replay.stdout)["already_applied"])

        good_focus_ledger = json.loads((state / "ledger.json").read_text())
        good_focus_events = (state / "events.jsonl").read_bytes()
        self.assertEqual(good_focus_ledger["claimed_files"], ["src/auth.py", "src/billing.py"])

        # Tampering with ledger claimed_files or injecting an unrecorded worktree is refused.
        for mutate in (
            lambda d: d.__setitem__("claimed_files", ["src/auth.py"]),
            lambda d: d.__setitem__("claimed_files", ["src/auth.py", "src/billing.py", "src/forged.py"]),
            lambda d: d.pop("claimed_files"),
            lambda d: d.__setitem__("worktree", {"path": "/forged", "branch": "main", "base_ref": "origin/main"}),
        ):
            tampered = copy.deepcopy(good_focus_ledger)
            mutate(tampered)
            (state / "ledger.json").write_bytes(reconcile.encoded(tampered))
            self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 2)
        (state / "ledger.json").write_bytes(reconcile.encoded(good_focus_ledger))

        # Forged focus_started events with invalid or shrinking claimed_files are refused without TypeError.
        for bad_claims in (["src/billing.py"], ["../escape.py"], "src/auth.py", [123]):
            bad_focus_event = (json.dumps({
                "action": "focus_started",
                "at": NOW,
                "data": {"cadence": "sequential", "claimed_files": bad_claims, "domain": "billing"},
                "event_id": "bad-claims-1",
            }, sort_keys=True) + "\n").encode()
            (state / "events.jsonl").write_bytes(after_first_focus_events + bad_focus_event)
            refused = case.reconcile("--apply", plan["plan_id"])
            self.assertEqual(refused.returncode, 2)
            self.assertNotIn("TypeError", refused.stderr)
        (state / "events.jsonl").write_bytes(good_focus_events)

        # Pause with worktree/PR/base metadata replays cleanly and rejects ledger worktree tamper.
        self.assertEqual(
            case.cli(
                "pause",
                "--reason", "handoff",
                "--next-safe-action", "resume after CI",
                "--pr-ref", "PR#99",
                "--base-ref", "origin/main",
            ).returncode,
            0,
        )
        paused_replay = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(paused_replay.returncode, 0, paused_replay.stderr)
        self.assertTrue(json.loads(paused_replay.stdout)["already_applied"])

        good_paused_ledger = json.loads((state / "ledger.json").read_text())
        good_paused_events = (state / "events.jsonl").read_bytes()
        for field, value in (("path", "/forged/worktree"), ("branch", "forged-branch"), ("base_ref", "origin/other")):
            tampered = copy.deepcopy(good_paused_ledger)
            tampered["worktree"][field] = value
            (state / "ledger.json").write_bytes(reconcile.encoded(tampered))
            self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 2)
        (state / "ledger.json").write_bytes(reconcile.encoded(good_paused_ledger))

        # Resume replays cleanly and rejects tampered worktree or forged resume payload shapes.
        self.assertEqual(case.cli("resume").returncode, 0)
        resumed_replay = case.reconcile("--apply", plan["plan_id"])
        self.assertEqual(resumed_replay.returncode, 0, resumed_replay.stderr)
        self.assertTrue(json.loads(resumed_replay.stdout)["already_applied"])

        good_resumed_ledger = json.loads((state / "ledger.json").read_text())
        good_resumed_events = (state / "events.jsonl").read_bytes()
        tampered_wt = copy.deepcopy(good_resumed_ledger)
        tampered_wt["worktree"]["base_ref"] = "origin/forged"
        (state / "ledger.json").write_bytes(reconcile.encoded(tampered_wt))
        self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 2)
        (state / "ledger.json").write_bytes(reconcile.encoded(good_resumed_ledger))

        real_resume_event = json.loads(good_resumed_events[len(good_paused_events):].splitlines()[0])
        for bad_resume_data in (
            {"activation": "implicit", "resume": []},
            {"activation": "implicit", "resume": {**real_resume_event["data"]["resume"], "track_id": "foreign-track"}},
            {"activation": "implicit", "resume": {**real_resume_event["data"]["resume"], "recorded_pr_ref": "PR#999"}},
            {"activation": "implicit", "resume": {**real_resume_event["data"]["resume"], "branch_matches_recorded": "yes"}},
        ):
            bad_ev = (json.dumps({
                "action": "track_resumed",
                "at": NOW,
                "data": bad_resume_data,
                "event_id": "bad-resume-wt-1",
            }, sort_keys=True) + "\n").encode()
            (state / "events.jsonl").write_bytes(good_paused_events + bad_ev)
            refused = case.reconcile("--apply", plan["plan_id"])
            self.assertEqual(refused.returncode, 2)
            self.assertNotIn("TypeError", refused.stderr)
        (state / "events.jsonl").write_bytes(good_resumed_events)
        self.assertEqual(case.reconcile("--apply", plan["plan_id"]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
