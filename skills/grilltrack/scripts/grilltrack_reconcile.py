"""Lossless, explicitly applied fork reconciliation within one Git repository."""
from __future__ import annotations

import copy
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import grilltrack_retention as retention

V1 = "grilltrack/reconcile/v1"
V2 = "grilltrack/reconcile/v2"
RETAINED_V2 = "grilltrack/retained/v2"
INDEX_V2 = "grilltrack/lineage-index/v2"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(data):
    return (json.dumps(data, indent=2, sort_keys=True) + "\n").encode()


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def load_adjudication(path, refs, api):
    try:
        value = json.loads(
            Path(path).read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read adjudication file: {exc}") from exc
    return validate_adjudication(value, refs, api)


def validate_adjudication(value, refs, api):
    if not isinstance(value, dict):
        raise ValueError("adjudication file must be a JSON object")
    if set(value) != {"schema", "refs", "decisions"}:
        raise ValueError("adjudication file has unknown or missing fields")
    if value["schema"] != "grilltrack/adjudication/v1":
        raise ValueError("unsupported adjudication schema")
    supplied_refs = value["refs"]
    if not isinstance(supplied_refs, dict) or set(supplied_refs) != set(refs):
        raise ValueError("adjudication refs must contain exactly base, current, incoming")
    if any(not isinstance(supplied_refs[role], str) for role in refs):
        raise ValueError("adjudication refs must be strings")
    if supplied_refs != refs:
        raise ValueError("adjudication refs do not match the exact reconcile inputs")
    selections = value["decisions"]
    if not isinstance(selections, dict):
        raise ValueError("adjudication decisions must be an object")
    parsed = {}
    for decision_id, selection in selections.items():
        api.validate_id(decision_id, "adjudication decision id")
        if not isinstance(selection, dict) or set(selection) != {"role", "reason"}:
            raise ValueError(
                f"adjudication for {decision_id} has unknown or missing fields"
            )
        role = selection["role"]
        if not isinstance(role, str) or role not in {"base", "current", "incoming"}:
            raise ValueError(f"adjudication for {decision_id} has invalid role")
        parsed[decision_id] = {
            "role": role,
            "reason": api.require_text(
                selection["reason"], f"adjudication reason for {decision_id}"
            ),
        }
    return {
        "schema": value["schema"],
        "refs": dict(supplied_refs),
        "decisions": parsed,
    }


def decision_candidates(snapshots, parsed, base_id, nested_roles=()):
    occurrences = {}
    for role in ("base", "current", "incoming"):
        live = json.loads(snapshots[role]["ledger.json"])
        sources = [("live", live)]
        if live["track_id"] != base_id and role not in nested_roles:
            sources.append(("archive/base-track", parsed[role][0][base_id][0]))
        for source, ledger in sources:
            for decision in ledger["decisions"]:
                occurrences.setdefault(decision["id"], []).append(
                    {"role": role, "source": source, "body": decision}
                )
    return occurrences


def choose_decisions(occurrences, adjudication):
    conflicts = {
        decision_id: items
        for decision_id, items in occurrences.items()
        if any(item["body"] != items[0]["body"] for item in items[1:])
    }
    if adjudication is None:
        if conflicts:
            decision_id = sorted(conflicts)[0]
            raise ValueError(
                f"conflicting decision {decision_id}; adjudicate before reconciliation"
            )
    else:
        selected_ids = set(adjudication["decisions"])
        conflict_ids = set(conflicts)
        if not conflict_ids:
            raise ValueError("adjudication supplied but no decision requires selection")
        unknown = selected_ids - set(occurrences)
        if unknown:
            raise ValueError(
                "adjudication selects unknown decision(s): "
                + ", ".join(sorted(unknown))
            )
        unnecessary = selected_ids - conflict_ids
        if unnecessary:
            raise ValueError(
                "adjudication selects non-conflicting decision(s): "
                + ", ".join(sorted(unnecessary))
            )
        missing = conflict_ids - selected_ids
        if missing:
            raise ValueError(
                "adjudication is missing conflicting decision(s): "
                + ", ".join(sorted(missing))
            )

    chosen = {}
    for decision_id, items in occurrences.items():
        if decision_id not in conflicts:
            chosen[decision_id] = copy.deepcopy(items[0]["body"])
            continue
        selection = adjudication["decisions"][decision_id]
        role_items = [item for item in items if item["role"] == selection["role"]]
        if not role_items:
            raise ValueError(
                f"adjudication for {decision_id} selects an absent role: "
                f"{selection['role']}"
            )
        bodies = {encoded(item["body"]) for item in role_items}
        if len(bodies) != 1:
            raise ValueError(
                f"adjudication for {decision_id} selects an ambiguous role: "
                f"{selection['role']}"
            )
        chosen[decision_id] = copy.deepcopy(role_items[0]["body"])
    return chosen, conflicts


def git(project, *args):
    result = subprocess.run(["git", "-C", str(project), *args], capture_output=True)
    if result.returncode:
        raise ValueError("Git input unavailable or incompatible: " + " ".join(args[:2]))
    return result.stdout


def read_blobs(project, selected):
    """One bounded Git batch, reading each immutable blob only once."""
    if not selected:
        return {}
    identities = list(dict.fromkeys(selected.values()))
    if any(not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", key) for key in identities):
        raise ValueError("invalid source blob identity")
    result = subprocess.run(["git", "-C", str(project), "cat-file", "--batch"],
                            input=("\n".join(identities) + "\n").encode(), capture_output=True)
    if result.returncode:
        raise ValueError("Git source blobs unavailable")
    blobs = {}
    offset = 0
    for key in identities:
        end = result.stdout.find(b"\n", offset)
        header = result.stdout[offset:end].split()
        if end < 0 or len(header) != 3 or header[:2] != [key.encode(), b"blob"]:
            raise ValueError("Git source blob response differs from its identity")
        size = int(header[2])
        start = end + 1
        raw = result.stdout[start:start + size]
        if len(raw) != size or result.stdout[start + size:start + size + 1] != b"\n":
            raise ValueError("incomplete Git source blob")
        blobs[key] = raw
        offset = start + size + 1
    if offset != len(result.stdout):
        raise ValueError("unexpected Git source blob data")
    return {name: blobs[key] for name, key in selected.items()}


def paths(ref, project):
    names = git(project, "ls-tree", "-rz", ref, "--", ".grilltrack").split(b"\0")
    found = {}
    for entry in names:
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        name = name.decode()
        selected = name in {".grilltrack/ledger.json", ".grilltrack/events.jsonl"} or bool(
            re.fullmatch(r"\.grilltrack/archive/[a-z0-9][a-z0-9._-]{0,63}/(?:ledger\.json|events\.jsonl)", name))
        if name.startswith(".grilltrack/archive/") and not selected:
            raise ValueError("unsupported file in snapshot archive")
        if selected:
            if meta.split()[0] not in {b"100644", b"100755"}:
                raise ValueError("snapshot state must contain ordinary files")
            found[name.removeprefix(".grilltrack/")] = meta.split()[2].decode()
    return read_blobs(project, found)


def physical_lineage_paths(ref, project):
    """Read immutable physical artifacts, including the shared object store."""
    entries = git(project, "ls-tree", "-rz", ref, "--", ".grilltrack/lineage").split(b"\0")
    found = {}
    for entry in entries:
        if not entry:
            continue
        meta, raw_name = entry.split(b"\t", 1)
        name = raw_name.decode().removeprefix(".grilltrack/lineage/")
        if Path(name).name.startswith(".reconcile-immutable-"):
            continue
        object_path = bool(re.fullmatch(r"objects/sha256/[0-9a-f]{64}", name))
        artifact = (bool(re.match(r"[0-9a-f]{64}/", name)) and Path(name).name in {
            "ledger.json", "events.jsonl", "plan.json", "applied.json"}
            or bool(re.fullmatch(r"[0-9a-f]{64}/retention.json", name)))
        if (not (object_path or artifact)
                or meta.split()[0] not in {b"100644", b"100755"}):
            raise ValueError("unsupported file in immutable lineage")
        found[name] = meta.split()[2].decode()
    return read_blobs(project, found)


def reference(raw, schema, field):
    value = json.loads(raw, object_pairs_hook=reject_duplicate_keys)
    if (not isinstance(value, dict) or set(value) != {"schema", field}
            or value["schema"] != schema
            or not isinstance(value[field], str)
            or not re.fullmatch(r"[0-9a-f]{64}", value[field])):
        raise ValueError("invalid immutable lineage reference")
    return value[field]


def applied_reference(plan_id, root):
    return encoded({"schema": "grilltrack/applied-ref/v2", "plan_id": plan_id, "root": root})


def decode_lineage(physical):
    """Reconstruct root definitions once, following compact source references."""
    objects = {name.split("/")[-1]: content for name, content in physical.items()
               if name.startswith("objects/sha256/")}
    if any(digest(content) != key for key, content in objects.items()):
        raise ValueError("immutable lineage object hash mismatch")
    expanded = {name: content for name, content in physical.items()
                if not name.startswith("objects/") and not name.endswith("/retention.json")}
    pending = []
    for name, raw in physical.items():
        if name.endswith("/retention.json"):
            plan_id = name.split("/", 1)[0]
            root = reference(raw, RETAINED_V2, "root")
            if physical.get(plan_id + "/applied.json") != applied_reference(plan_id, root):
                raise ValueError("lineage receipt is missing or differs from its root reference")
            expanded.pop(plan_id + "/applied.json", None)
            if any(key.startswith(plan_id + "/") for key in expanded):
                raise ValueError("competing legacy and referenced immutable lineage")
            pending.append((root, plan_id))
    seen = set()
    while pending:
        root, plan_id = pending.pop()
        key = (root, plan_id)
        if key in seen:
            continue
        seen.add(key)
        files = retention.unpack(root, objects)
        if plan_id is not None:
            files = {plan_id + "/" + name: raw for name, raw in files.items()}
        for name, raw in files.items():
            if (not re.match(r"[0-9a-f]{64}/", name)
                    or Path(name).name not in {"ledger.json", "events.jsonl", "plan.json", "applied.json", "lineage.json"}):
                raise ValueError("unsupported referenced immutable lineage artifact")
            if name in expanded and expanded[name] != raw:
                raise ValueError("competing immutable lineage identities")
            expanded[name] = raw
            if name.endswith("/lineage.json"):
                pending.append((reference(raw, INDEX_V2, "tree"), None))
    return expanded


def lineage_paths(ref, project):
    try:
        return decode_lineage(physical_lineage_paths(ref, project))
    except ValueError as exc:
        raise ValueError("immutable lineage: " + str(exc)) from exc


def expected_retention(plan, sources, decisions, prior_lineage, api):
    """Logical root bytes; v2 links prior roots instead of copying their bodies."""
    projection = projected_files(plan, sources, decisions, api)
    files = {"plan.json": encoded(plan),
             "applied.json": encoded({"plan_id": plan["plan_id"], "track_id": plan["joined_track_id"]})}
    files.update({"projection/" + name: content for name, content in projection.items()})
    for role, snapshot in sources.items():
        files.update({"snapshots/" + role + "/" + name: content for name, content in snapshot.items()})
    for role, prior in prior_lineage.items():
        if plan["schema"] == V1:
            files.update({"snapshots/" + role + "/lineage/" + name: content for name, content in prior.items()})
        elif prior:
            root, _ = retention.pack(prior)
            files["snapshots/" + role + "/lineage.json"] = encoded({"schema": INDEX_V2, "tree": root})
    return files


def object_closure(root, objects):
    """Validate and select only reachable data, including source-index edges."""
    selected = {}
    pending = [("tree", root)]
    seen = set()
    while pending:
        kind, key = pending.pop()
        if (kind, key) in seen:
            continue
        seen.add((kind, key))
        raw = objects.get(key)
        if raw is None or digest(raw) != key:
            raise ValueError("retained reconciliation source object missing or changed")
        selected[key] = raw
        if kind == "tree":
            # The codec checks canonical descriptors, containment and closure.
            retention.unpack(key, objects)
            for name, item in json.loads(raw)["entries"].items():
                pending.append((item["kind"], item["sha256"]))
                if item["kind"] == "file" and name == "lineage.json":
                    pending.append(("tree", reference(objects[item["sha256"]], INDEX_V2, "tree")))
    return selected


def packed_retention(plan, sources, decisions, prior_lineage, store, api):
    objects = {}
    for ref in plan["refs"].values():
        for name, raw in physical_lineage_paths(ref, store.project).items():
            if name.startswith("objects/sha256/"):
                key = name.split("/")[-1]
                if key in objects and objects[key] != raw:
                    raise ValueError("competing immutable object identities")
                objects[key] = raw
    for prior in prior_lineage.values():
        _, new_objects = retention.pack(prior)
        objects.update(new_objects)
    root, new_objects = retention.pack(expected_retention(plan, sources, decisions, prior_lineage, api))
    objects.update(new_objects)
    return root, object_closure(root, objects)


def cached_paths(ref, project, context, *, lineage=False):
    cache, _ = context
    key = ("lineage" if lineage else "snapshot", str(project), ref)
    if key not in cache:
        cache[key] = (lineage_paths if lineage else paths)(ref, project)
    return cache[key]


def validate_join_descendant(ledger, events, plan, projection, api=None):
    expected_record = {"plan_id": plan["plan_id"], "snapshot_ref": plan["snapshot_ref"], "refs": plan["refs"]}
    if (ledger["track_id"] != plan["joined_track_id"]
            or ledger.get("reconciliation") != expected_record
            or not events.startswith(projection["events.jsonl"])
            or not events.endswith(b"\n")):
        raise ValueError("descendant does not match its immutable lineage")
    expected_ledger = json.loads(projection["ledger.json"])
    if events == projection["events.jsonl"]:
        if ledger != expected_ledger:
            raise ValueError("descendant does not match its immutable lineage")
        return
    if api is None:
        import grilltrack_ledger as api
    try:
        api.validate_ledger(ledger)
    except Exception as exc:
        raise ValueError("descendant does not match its immutable lineage") from exc
    seen_event_ids = event_stream_ids(projection["events.jsonl"])
    if seen_event_ids is None:
        raise ValueError("descendant does not match its immutable lineage")
    suffix = events[len(projection["events.jsonl"]):]
    parsed_events = []
    fixture_count = 0
    for raw_line in suffix[:-1].split(b"\n"):
        event = parse_suffix_event_envelope(raw_line, plan, seen_event_ids, allow_fixture=True)
        if event is None:
            raise ValueError("descendant does not match its immutable lineage")
        if event["action"] == "fixture_transition":
            fixture_count += 1
        parsed_events.append(event)
    if not fixture_count:
        if not pair_matches_receipt(encoded(ledger), events, plan, projection, api=api):
            raise ValueError("descendant does not match its immutable lineage")
        return
    # Synthetic test histories may append fixture_transition events alongside new
    # decisions (at most one added decision per fixture_transition), while all
    # track-level state and real post-reconcile transitions remain strictly bound.
    ledger_by_id = {item["id"]: item for item in ledger.get("decisions", [])}
    state = initial_ledger_state(expected_ledger, ledger_by_id=ledger_by_id)
    seen_fixture = False
    for event in parsed_events:
        if event["action"] == "fixture_transition":
            seen_fixture = True
            continue
        if seen_fixture or event["action"] in {
            "decision_reopened",
            "decision_superseded",
            "track_closed",
            "ledger_compacted",
        }:
            raise ValueError("descendant does not match its immutable lineage")
        if not apply_suffix_event_to_state(event, state, api=api):
            raise ValueError("descendant does not match its immutable lineage")
    if not verify_ledger_matches_state(ledger, expected_ledger, plan, state, fixture_decision_budget=fixture_count):
        raise ValueError("descendant does not match its immutable lineage")


def validate_nested_lineage(ref, evidence, store, api, context, inherited, anchor_ref):
    """Recompute every retained join from its exact Git inputs and check bytes."""
    cache, visiting = context
    if any(evidence.get(name) != content for name, content in inherited.items()):
        raise ValueError("inherited immutable lineage changed or disappeared from the common base")
    if not evidence:
        return {}
    key = (ref, anchor_ref, digest(encoded({name: digest(value) for name, value in evidence.items()})),
           digest(encoded({name: digest(value) for name, value in inherited.items()})))
    if key in cache:
        return cache[key]
    if key in visiting or len(visiting) >= 32:
        raise ValueError("cyclic or excessively deep immutable lineage")
    visiting.add(key)
    try:
        plans = {}
        roots = {name.split("/", 1)[0] for name in evidence}
        for plan_id in sorted(roots):
            prefix = plan_id + "/"
            raw = evidence.get(prefix + "plan.json")
            if raw is None:
                raise ValueError("lineage plan is missing")
            plan = json.loads(raw, object_pairs_hook=reject_duplicate_keys)
            if (not isinstance(plan, dict) or plan.get("plan_id") != plan_id
                    or not isinstance(plan.get("schema"), str) or plan["schema"] not in {V1, V2}):
                raise ValueError("lineage plan identity mismatch")
            retained = {name.removeprefix(prefix): value for name, value in evidence.items() if name.startswith(prefix)}
            anchored = {name.removeprefix(prefix): value for name, value in inherited.items() if name.startswith(prefix)}
            if anchored and retained != anchored:
                raise ValueError("inherited immutable lineage changed from the common base")
            refs = plan.get("refs")
            if not isinstance(refs, dict) or set(refs) != {"base", "current", "incoming"}:
                raise ValueError("lineage refs are incomplete")
            for source_ref in refs.values():
                if not isinstance(source_ref, str) or not re.fullmatch(r"[0-9a-f]{40}", source_ref):
                    raise ValueError("lineage ref is not an immutable commit")
                if source_ref == ref:
                    raise ValueError("lineage source cannot be its retaining commit")
                # Existing base artifacts can predate a squash/rebase. Their
                # exact bytes are anchored by the already-proven Git base;
                # newly introduced joins still require source ancestry.
                if not anchored:
                    try:
                        git(store.project, "merge-base", "--is-ancestor", source_ref, ref)
                    except ValueError as exc:
                        raise ValueError("foreign lineage source is not an ancestor of its retaining commit") from exc
            args = SimpleNamespace(**{role + "_ref": value for role, value in refs.items()},
                                   title=plan.get("title"), adjudication_file=None)
            approved = plan.get("adjudication")
            expected_plan, sources, decisions, prior_lineage = build_plan(
                store, args, api, context=context, adjudication=approved, schema=plan["schema"])
            if raw != encoded(expected_plan):
                raise ValueError("lineage plan differs from its exact source plan")
            projection = projected_files(expected_plan, sources, decisions, api)
            expected = expected_retention(expected_plan, sources, decisions, prior_lineage, api)
            if retained != expected:
                raise ValueError("lineage receipt, projection or snapshots are missing or differ from their exact sources")
            # Prior roots can be retained only inside a source-lineage
            # snapshot after another join. Reuse their recursively validated
            # definitions rather than requiring duplicate top-level artifacts.
            for role, prior in prior_lineage.items():
                previous_plans = validate_nested_lineage(
                    refs[role], prior, store, api, context,
                    cached_paths(refs["base"], store.project, context, lineage=True), refs["base"])
                for previous_id, previous in previous_plans.items():
                    if previous_id in plans and plans[previous_id] != previous:
                        raise ValueError("competing immutable lineage identities")
                    plans[previous_id] = previous
            plans[plan_id] = (expected_plan, sources, projection)
        # New roots must belong to the live join's source chain. Historical
        # roots can be seeded only from validated common-base ledger records,
        # whose exact artifacts were inherited above; an arbitrary fork archive
        # cannot introduce a new root merely by naming its plan id.
        reachable = set()
        current = cached_paths(ref, store.project, context)
        pending = [(json.loads(current["ledger.json"]), current["events.jsonl"])]
        anchors = {name.split("/", 1)[0] for name in inherited}
        base_files = cached_paths(anchor_ref, store.project, context)
        for name, content in base_files.items():
            if not name.endswith("ledger.json"):
                continue
            ledger = json.loads(content)
            record = ledger.get("reconciliation")
            if record is None:
                continue
            if not isinstance(record, dict) or not isinstance(record.get("plan_id"), str):
                raise ValueError("lineage metadata requires an immutable plan id")
            if record["plan_id"] not in anchors:
                raise ValueError("common base historical join requires its immutable lineage")
            pending.append((ledger, base_files[name.removesuffix("ledger.json") + "events.jsonl"]))
        while pending:
            ledger, events = pending.pop()
            record = ledger.get("reconciliation")
            if record is None:
                continue
            if not isinstance(record, dict) or not isinstance(record.get("plan_id"), str):
                raise ValueError("lineage metadata requires an immutable plan id")
            plan_id = record["plan_id"]
            if plan_id not in plans:
                raise ValueError("source join requires its applied immutable lineage")
            plan, sources, projection = plans[plan_id]
            validate_join_descendant(ledger, events, plan, projection, api=api)
            if plan_id in reachable:
                continue
            reachable.add(plan_id)
            pending.extend((json.loads(files["ledger.json"]), files["events.jsonl"])
                           for files in sources.values() if "ledger.json" in files)
        if roots - reachable:
            raise ValueError("lineage contains an unrelated join")
        cache[key] = plans
        return plans
    finally:
        visiting.remove(key)


def nested_base_proof(live, events, plans, base_files, api=None):
    record = live.get("reconciliation")
    if (not isinstance(record, dict) or not isinstance(record.get("plan_id"), str)
            or record["plan_id"] not in plans):
        raise ValueError("nested descendant requires its applied immutable lineage")
    plan, sources, projection = plans[record["plan_id"]]
    validate_join_descendant(live, events, plan, projection, api=api)
    # Walk only source joins reachable from the live join, never an arbitrary
    # same-track archive or an orphaned retained plan.
    pending = [sources]
    visited = set()
    while pending:
        source_group = pending.pop()
        for files in source_group.values():
            if (files.get("ledger.json") == base_files["ledger.json"]
                    and files.get("events.jsonl") == base_files["events.jsonl"]):
                return
            if "ledger.json" in files:
                source = json.loads(files["ledger.json"])
                record = source.get("reconciliation")
                previous = record.get("plan_id") if isinstance(record, dict) else None
                if isinstance(previous, str) and previous in plans and previous not in visited:
                    visited.add(previous)
                    prior_plan, prior_sources, prior_projection = plans[previous]
                    validate_join_descendant(source, files["events.jsonl"], prior_plan, prior_projection, api=api)
                    if all(prior_projection[name] == base_files[name]
                           for name in ("ledger.json", "events.jsonl")):
                        return
                    pending.append(prior_sources)
    raise ValueError("nested lineage does not retain the exact common base")


def validate_complete_event_stream(content):
    if not content or not content.endswith(b"\n"):
        raise ValueError("event stream must be nonempty and newline terminated")


def validate_snapshot(files, api):
    ledgers = {}
    event_ids = {}
    if not {"ledger.json", "events.jsonl"}.issubset(files):
        raise ValueError("snapshot requires ledger and events")
    for name, content in files.items():
        if not name.endswith("ledger.json"):
            continue
        ledger = json.loads(content)
        api.validate_ledger(ledger)
        events_name = name.removesuffix("ledger.json") + "events.jsonl"
        if events_name not in files:
            raise ValueError("snapshot archive missing its event stream")
        if name.startswith("archive/"):
            if ledger["status"] != "closed" or ledger["track_id"] != name.split("/")[1]:
                raise ValueError("archive must be closed and match its directory id")
        if ledger["track_id"] in ledgers:
            raise ValueError("one snapshot contains competing versions of a track")
        ledgers[ledger["track_id"]] = (ledger, files[events_name])
        for line in files[events_name].splitlines():
            event = json.loads(line)
            if not isinstance(event, dict) or not all(isinstance(event.get(k), str) and event[k] for k in ("event_id", "at", "action")) or not isinstance(event.get("data"), dict):
                raise ValueError("malformed event")
            key = event["event_id"]
            if key in event_ids:
                raise ValueError("duplicate event id within a snapshot")
            event_ids[key] = event
    if any(name.endswith("events.jsonl") and name.removesuffix("events.jsonl") + "ledger.json" not in files for name in files):
        raise ValueError("event stream without ledger")
    return ledgers, event_ids


def target_files(store):
    state = store.state_dir
    store.guard_state_dir()
    result = {}
    for name in ("ledger.json", "events.jsonl"):
        p = state / name
        if p.is_symlink() or not p.is_file():
            raise ValueError("target canonical state must contain ordinary files")
        result[name] = p.read_bytes()
    archive = state / "archive"
    if archive.exists():
        if archive.is_symlink():
            raise ValueError("target archive cannot be a symlink")
        for directory in sorted(archive.iterdir()):
            if directory.is_symlink() or not directory.is_dir():
                raise ValueError("invalid target archive directory")
            for name in ("ledger.json", "events.jsonl"):
                p = directory / name
                if p.is_symlink() or not p.is_file():
                    raise ValueError("incomplete target archive")
                result[f"archive/{directory.name}/{name}"] = p.read_bytes()
    return result


def atomic(path, data):
    fd, temporary = tempfile.mkstemp(prefix=".reconcile-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def ordinary_path(path):
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("reconciliation artifact must not be a symlink")


def immutable(path, data):
    ordinary_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError("immutable reconciliation artifact differs")
        return
    # Publish only complete bytes. Linking a flushed sibling is atomic and
    # cannot replace an existing artifact, unlike renaming over the final path.
    fd, temporary = tempfile.mkstemp(prefix=".reconcile-immutable-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            ordinary_path(path)
            if path.read_bytes() != data:
                raise ValueError("immutable reconciliation artifact differs")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def build_plan(store, args, api, context=None, adjudication=None, schema=V2):
    if schema not in {V1, V2}:
        raise ValueError("unsupported reconciliation schema")
    if context is None:
        context = ({}, set())
    refs = {role: getattr(args, role + "_ref") for role in ("base", "current", "incoming")}
    for ref in refs.values():
        if not re.fullmatch(r"[0-9a-f]{40}", ref):
            raise ValueError("use full immutable commit ids")
        if git(store.project, "cat-file", "-t", ref).strip() != b"commit":
            raise ValueError("input identity must be a commit")
    for role in ("current", "incoming"):
        git(store.project, "merge-base", "--is-ancestor", refs["base"], refs[role])
    snapshots = {role: cached_paths(ref, store.project, context) for role, ref in refs.items()}
    lineage = ({role: cached_paths(ref, store.project, context, lineage=True) for role, ref in refs.items()}
               if schema == V2 else {})
    base_files = snapshots["base"]
    base_canonical = {name for name in base_files if name in {"ledger.json", "events.jsonl"}}
    if base_canonical and base_canonical != {"ledger.json", "events.jsonl"}:
        raise ValueError("base canonical state must contain ledger and events together")
    if not base_files:
        base_provenance = "no-ledger-base"
        for role in ("current", "incoming"):
            for name, content in snapshots[role].items():
                if name.endswith("events.jsonl"):
                    validate_complete_event_stream(content)
        parsed = {
            role: validate_snapshot(files, api)
            for role, files in snapshots.items()
            if role != "base"
        }
        base = None
        base_id = None
        base_events = None
    else:
        if base_canonical != {"ledger.json", "events.jsonl"}:
            raise ValueError("base without canonical state may not contain other state")
        parsed = {role: validate_snapshot(files, api) for role, files in snapshots.items()}
        base = json.loads(snapshots["base"]["ledger.json"])
        base_provenance = "shared-ledger-base"
        base_id = base["track_id"]
        base_events = snapshots["base"]["events.jsonl"]
        if not base_events or not base_events.endswith(b"\n"):
            raise ValueError("common event stream must be nonempty and newline terminated")
    nested_base_roles = set()
    for role in ("current", "incoming"):
        tracks = parsed[role][0]
        live = json.loads(snapshots[role]["ledger.json"])
        if base_id is not None:
            direct = (base_id in tracks and tracks[base_id][1].startswith(base_events)
                      and (live["track_id"] == base_id or live.get("predecessor_track_id") == base_id))
            if not direct:
                if not isinstance(live.get("reconciliation"), dict):
                    if base_id not in tracks or not tracks[base_id][1].startswith(base_events):
                        raise ValueError("fork does not preserve the exact common event prefix")
                    raise ValueError("only the base continuation or its direct successor is supported")
                if not lineage:
                    lineage = {source_role: cached_paths(source_ref, store.project, context, lineage=True)
                               for source_role, source_ref in refs.items()}
                plans = validate_nested_lineage(refs[role], lineage[role], store, api, context, lineage["base"], refs["base"])
                nested_base_proof(live, snapshots[role]["events.jsonl"], plans, base_files, api=api)
                nested_base_roles.add(role)
            # A nested role contributes its current live decisions; its retained
            # base is ancestry evidence, never a competing current-role body.
            for name, content in snapshots["base"].items():
                if name.startswith("archive/") and snapshots[role].get(name) != content:
                    raise ValueError("common historical archive changed or disappeared")
    if base_id is None:
        historical_decisions = {}
        for role in ("current", "incoming"):
            by_decision_id = {}
            for ledger, _ in parsed[role][0].values():
                for decision in ledger["decisions"]:
                    by_decision_id.setdefault(decision["id"], []).append(decision)
            historical_decisions[role] = by_decision_id
        for decision_id in sorted(
            set(historical_decisions["current"]) & set(historical_decisions["incoming"])
        ):
            for current_decision in historical_decisions["current"][decision_id]:
                for incoming_decision in historical_decisions["incoming"][decision_id]:
                    if current_decision != incoming_decision:
                        raise ValueError(
                            f"conflicting decision {decision_id}; adjudicate before reconciliation"
                        )
    if lineage:
        for role in refs:
            validate_nested_lineage(refs[role], lineage[role], store, api, context, lineage["base"], refs["base"])
    all_events = {}
    event_groups = [events.values() for _, events in parsed.values()]
    event_groups.extend(
        [json.loads(line) for line in content.splitlines()]
        for files in lineage.values() for name, content in files.items()
        if name.endswith("events.jsonl")
    )
    for events in event_groups:
        for event in events:
            event_id = event["event_id"]
            if event_id in all_events and all_events[event_id] != event:
                raise ValueError("conflicting event identity across forks")
            all_events[event_id] = event
    if args.adjudication_file:
        adjudication = load_adjudication(args.adjudication_file, refs, api)
    elif adjudication is not None:
        adjudication = validate_adjudication(adjudication, refs, api)
    if base_id is None:
        if adjudication is not None:
            raise ValueError("adjudication is unsupported for no-ledger-base reconciliation")
        # With no ledger at the Git base, each fork is authoritative for its
        # own complete history; no synthetic base ledger is fabricated.
        by_id = {}
        conflicts = {}
        for role in ("current", "incoming"):
            live = json.loads(snapshots[role]["ledger.json"])
            for decision in live["decisions"]:
                key = decision["id"]
                if key in by_id and by_id[key] != decision:
                    raise ValueError(
                        f"conflicting decision {key}; adjudicate before reconciliation"
                    )
                by_id[key] = copy.deepcopy(decision)
    else:
        # Base-track decisions plus each fork's current decisions. Other
        # historical archives remain history, never reactivated as composition
        # decisions.
        occurrences = decision_candidates(snapshots, parsed, base_id, nested_base_roles)
        by_id, conflicts = choose_decisions(occurrences, adjudication)
    provenance = {}
    roles = ("current", "incoming") if base_id is None else ("base", "current", "incoming")
    for role in roles:
        live = json.loads(snapshots[role]["ledger.json"])
        candidates = [live]
        if base_id is not None and live["track_id"] != base_id and role not in nested_base_roles:
            candidates.append(parsed[role][0][base_id][0])
        for ledger in candidates:
            for decision in ledger["decisions"]:
                key = decision["id"]
                provenance.setdefault(key, []).append({"role": role, "track_id": ledger["track_id"], "source_identity": "git:" + refs[role]})
    # Validate the exact decision projection during planning. Applying the
    # plan validates the same decisions again after adding reconciliation
    # metadata, so dependency and supersession constraints cannot first fail
    # after publication begins.
    projection = copy.deepcopy(json.loads(snapshots["current"]["ledger.json"]))
    projection["track_id"] = "gt-plan-projection"
    projection.pop("predecessor_track_id", None)
    projection["status"] = "active"
    projection["current_focus"] = None
    projection["pause"] = None
    projection["closeout"] = None
    projection["decisions"] = [copy.deepcopy(by_id[key]) for key in sorted(by_id)]
    api.validate_ledger(projection)
    manifest = {"schema": schema, "refs": refs, "title": api.require_text(args.title, "title"),
                "snapshots": {role: {name: digest(content) for name, content in sorted(files.items())} for role, files in snapshots.items()}}
    if schema == V2:
        manifest["retention"] = {"schema": RETAINED_V2, "lineage": {
            role: retention.pack(files)[0] for role, files in lineage.items() if files}}
    elif any(lineage.values()):
        manifest["lineage"] = {
            role: {name: digest(content) for name, content in sorted(files.items())}
            for role, files in lineage.items()
            if files
        }
    if adjudication is not None:
        manifest["adjudication"] = adjudication
    if base_id is None:
        manifest["base_provenance"] = base_provenance
    plan_id = digest(encoded(manifest))
    joined_id = "gt-join-" + plan_id[:32]
    plan = {**manifest, "plan_id": plan_id, "joined_track_id": joined_id,
            "decision_ids": sorted(by_id), "decision_provenance": provenance,
            "needs_reverification": sorted(key for key, d in by_id.items() if d["status"] not in {"superseded", "deferred", "proposed", "reopened"}),
            "composed_verification": False, "composed_review": False,
            "snapshot_ref": f".grilltrack/lineage/{plan_id}"}
    if adjudication is not None:
        plan["adjudication"] = adjudication
        plan["adjudicated_decisions"] = {
            decision_id: adjudication["decisions"][decision_id]
            for decision_id in sorted(conflicts)
        }
    return plan, snapshots, by_id, lineage


def projected_files(plan, snapshots, decisions, api):
    # Timestamp is fixed by immutable inputs so staged publication/retry is
    # byte-identical. Original histories remain in the source snapshots.
    now = max(
        json.loads(files["ledger.json"])["updated_at"]
        for files in snapshots.values()
        if "ledger.json" in files
    )
    joined = {"schema_version": api.SCHEMA_VERSION, "track_id": plan["joined_track_id"], "title": plan["title"],
              "status": "active", "created_at": now, "updated_at": now, "current_focus": None,
              "decisions": [], "recommendation": None, "closeout": None, "pause": None, "last_pause": None,
              "last_activation": {"mechanism": "implicit", "at": now},
              "reconciliation": {"plan_id": plan["plan_id"], "snapshot_ref": plan["snapshot_ref"], "refs": plan["refs"]}}
    for key in plan["decision_ids"]:
        decision = copy.deepcopy(decisions[key])
        decision["reconciliation_sources"] = plan["decision_provenance"][key]
        if key in plan["needs_reverification"]:
            decision["history"].append({"at": now, "from": decision["status"], "to": "needs_reverification",
                "note": "fork composition invalidates prior current proof", "source_snapshot_ref": plan["snapshot_ref"]})
            decision["status"] = "needs_reverification"
            for field in ("verification_ref", "review_ref", "review_source_identity", "review_result"):
                decision[field] = None
            decision["review_classifications"] = []
            decision["updated_at"] = now
        joined["decisions"].append(decision)
    api.validate_ledger(joined)
    event = {"event_id": plan["plan_id"], "at": now, "action": "track_reconciled", "data": {"track_id": joined["track_id"], "snapshot_ref": plan["snapshot_ref"], "plan_id": plan["plan_id"]}}
    new = {"ledger.json": encoded(joined), "events.jsonl": encoded(event).replace(b"\n", b" ").strip() + b"\n"}
    return new


@contextmanager
def exclusive_commit_lock(state_dir):
    """Serialize apply, recovery, and rollback for one target state directory."""
    ordinary_path(state_dir)
    descriptor = os.open(state_dir, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def canonical_hashes(files):
    return {name: digest(files[name]) for name in ("ledger.json", "events.jsonl") if name in files}


def assert_unchanged_target(store, expected, message):
    current = target_files(store)
    if canonical_hashes(current) != canonical_hashes(expected) or current != expected:
        raise ValueError(message)


def assert_retained(retained):
    for path, content in retained.items():
        ordinary_path(path)
        if not path.is_file() or path.read_bytes() != content:
            raise ValueError("retained reconciliation source missing or changed")


def event_stream_initializes_predecessor(events_bytes, track_id, pred_id):
    if not isinstance(events_bytes, (bytes, bytearray)) or not events_bytes or not events_bytes.endswith(b"\n"):
        return False
    first_line = bytes(events_bytes).split(b"\n", 1)[0]
    if not first_line or b"\r" in first_line:
        return False
    try:
        event = json.loads(first_line.decode("utf-8"), object_pairs_hook=reject_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return False
    if not isinstance(event, dict) or set(event) != {"event_id", "at", "action", "data"}:
        return False
    for key in ("event_id", "at"):
        value = event.get(key)
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            return False
    try:
        dt.datetime.fromisoformat(event["at"])
    except ValueError:
        return False
    if event.get("action") != "track_initialized":
        return False
    data = event.get("data")
    if not isinstance(data, dict):
        return False
    return (
        data.get("track_id") == track_id
        and data.get("predecessor_track_id") == pred_id
        and data.get("archive_ref") == f".grilltrack/archive/{pred_id}"
    )


def recorded_pair(current, plan, api=None):
    """Ledger and events that must form one snapshot for this plan."""
    try:
        canonical = json.loads(bytes(current["ledger.json"]).decode("utf-8"), object_pairs_hook=reject_duplicate_keys)
    except (KeyError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None, None
    if not isinstance(canonical, dict):
        return None, None
    if canonical.get("track_id") == plan["joined_track_id"]:
        return current.get("ledger.json"), current.get("events.jsonl")
    if api is None:
        import grilltrack_ledger as api
    try:
        api.validate_ledger(canonical)
    except Exception:
        return None, None
    cursor = canonical
    cursor_events = current.get("events.jsonl")
    visited = {canonical["track_id"]}
    descends = False
    while cursor.get("predecessor_track_id"):
        pred_id = cursor["predecessor_track_id"]
        if pred_id in visited:
            return None, None
        visited.add(pred_id)
        if not event_stream_initializes_predecessor(cursor_events, cursor["track_id"], pred_id):
            return None, None
        pred_bytes = current.get(f"archive/{pred_id}/ledger.json")
        pred_events = current.get(f"archive/{pred_id}/events.jsonl")
        if not isinstance(pred_bytes, (bytes, bytearray)):
            return None, None
        try:
            pred = json.loads(
                bytes(pred_bytes).decode("utf-8"),
                object_pairs_hook=reject_duplicate_keys,
            )
            api.validate_ledger(pred)
        except Exception:
            return None, None
        if pred.get("track_id") != pred_id or pred.get("status") != "closed":
            return None, None
        if pred_id == plan["joined_track_id"]:
            descends = True
            break
        cursor = pred
        cursor_events = pred_events
    if not descends:
        return None, None
    folder = f"archive/{plan['joined_track_id']}/"
    return current.get(folder + "ledger.json"), current.get(folder + "events.jsonl")


POST_RECONCILE_ACTIONS = {
    "focus_started",
    "shared_understanding_confirmed",
    "decision_proposed",
    "decision_deferred",
    "decision_locked",
    "ledger_compacted",
    "decision_implemented",
    "decision_verified",
    "decision_reviewed",
    "decision_reopened",
    "decision_superseded",
    "next_grill_recommended",
    "track_paused",
    "track_resumed",
    "track_closed",
}


def event_stream_ids(events_bytes):
    if not events_bytes or not events_bytes.endswith(b"\n"):
        return None
    seen = set()
    for raw_line in events_bytes[:-1].split(b"\n"):
        if not raw_line:
            return None
        try:
            event = json.loads(
                raw_line.decode("utf-8"),
                object_pairs_hook=reject_duplicate_keys,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            return None
        if not isinstance(event, dict) or not isinstance(event.get("event_id"), str):
            return None
        seen.add(event["event_id"])
    return seen


def parse_suffix_event_envelope(raw_line, plan, seen_event_ids, *, allow_fixture=False):
    if not raw_line or b"\r" in raw_line:
        return None
    try:
        event = json.loads(
            raw_line.decode("utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(event, dict) or set(event) != {"event_id", "at", "action", "data"}:
        return None
    for key in ("event_id", "at", "action"):
        value = event.get(key)
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            return None
    try:
        dt.datetime.fromisoformat(event["at"])
    except ValueError:
        return None
    event_id = event["event_id"]
    if event_id in seen_event_ids:
        return None
    seen_event_ids.add(event_id)
    action = event["action"]
    allowed = POST_RECONCILE_ACTIONS | ({"fixture_transition"} if allow_fixture else set())
    if action not in allowed:
        return None
    data = event["data"]
    if not isinstance(data, dict):
        return None
    if "track_id" in data and data["track_id"] != plan["joined_track_id"]:
        return None
    if "plan_id" in data and data["plan_id"] != plan["plan_id"]:
        return None
    if "snapshot_ref" in data and data["snapshot_ref"] != plan["snapshot_ref"]:
        return None
    if "predecessor_track_id" in data:
        return None
    return event


def _optional_nonempty_str(value):
    return value is None or (isinstance(value, str) and bool(value.strip()))


def _valid_claimed_files(values, api=None):
    if not isinstance(values, list):
        return False
    if not all(isinstance(item, str) and bool(item.strip()) for item in values):
        return False
    if len(values) != len(set(values)) or values != sorted(values):
        return False
    if api is None:
        import grilltrack_ledger as api
    normalizer = getattr(api, "normalize_claimed_file", None)
    if normalizer is not None:
        for item in values:
            try:
                if normalizer(item) != item:
                    return False
            except Exception:
                return False
    return True


def initial_ledger_state(expected_ledger_obj, ledger_by_id=None):
    return {
        "track_id": expected_ledger_obj["track_id"],
        "title": expected_ledger_obj.get("title"),
        "status": expected_ledger_obj["status"],
        "focus": copy.deepcopy(expected_ledger_obj.get("current_focus")),
        "decisions": {
            item["id"]: {
                "domain": item["domain"],
                "question": item["question"],
                "choice": item["choice"],
                "rationale": item.get("rationale", ""),
                "scope": item.get("scope", "durable"),
                "revisit_when": item.get("revisit_when"),
                "dependencies": list(item["dependencies"]),
                "context_ref": item.get("context_ref"),
                "baseline_ref": item.get("baseline_ref"),
                "candidate_refs": copy.deepcopy(item.get("candidate_refs")),
                "delivery_ref": item.get("delivery_ref"),
                "created_at": item.get("created_at"),
                "status": item["status"],
                "repair_required": bool(item.get("repair_required", False)),
                "superseded_by": item.get("superseded_by"),
                "implementation_ref": item.get("implementation_ref"),
                "verification_ref": item.get("verification_ref"),
                "deferred_reason": item.get("deferred_reason"),
                "review_ref": item.get("review_ref"),
                "review_source_identity": item.get("review_source_identity"),
                "review_result": item.get("review_result"),
                "review_classifications": list(item.get("review_classifications", [])),
                "review_history": copy.deepcopy(item.get("review_history", [])),
                "history": copy.deepcopy(item.get("history", [])),
                "expected_history_adds": 0,
                "expected_history_transitions": [],
                "reconciliation_sources": copy.deepcopy(item.get("reconciliation_sources")),
                "proposed_only": False,
                "lock_mutable": False,
                "revisit_when_from_event": True,
                "impl_mutable": False,
                "verify_mutable": False,
                "defer_mutable": False,
            }
            for item in expected_ledger_obj["decisions"]
        },
        "ledger_by_id": ledger_by_id or {},
        "compacted_ids": set(expected_ledger_obj.get("compacted_decision_ids") or []),
        "compacted_occurred": False,
        "compaction_archive_ref": expected_ledger_obj.get("compaction_archive_ref"),
        "recommendation": copy.deepcopy(expected_ledger_obj.get("recommendation")),
        "pause_record": copy.deepcopy(expected_ledger_obj.get("pause")),
        "last_pause_record": copy.deepcopy(expected_ledger_obj.get("last_pause")),
        "last_pause_from_event": False,
        "has_claimed_files": "claimed_files" in expected_ledger_obj,
        "claimed_files": list(expected_ledger_obj.get("claimed_files") or []),
        "has_worktree": "worktree" in expected_ledger_obj,
        "worktree": copy.deepcopy(expected_ledger_obj.get("worktree")),
        "worktree_base_ref_exact": True,
        "closeout": copy.deepcopy(expected_ledger_obj.get("closeout")),
    }


def _record_transition(info, new_status):
    old_status = info["status"]
    info["status"] = new_status
    info["expected_history_adds"] += 1
    info["expected_history_transitions"].append((old_status, new_status))


def active_decision_dependents(decisions, compacted_ids, root_id):
    affected = set()
    frontier = {root_id}
    seen = {root_id}
    while frontier:
        next_frontier = set()
        for decision_id, info in decisions.items():
            if decision_id in compacted_ids or decision_id in seen:
                continue
            if frontier.intersection(info.get("dependencies", [])):
                affected.add(decision_id)
                seen.add(decision_id)
                next_frontier.add(decision_id)
        frontier = next_frontier
    return {
        decision_id
        for decision_id in affected
        if decisions[decision_id]["status"] in {"locked", "implemented", "verified"}
    }


def apply_suffix_event_to_state(event, state, api=None):
    action = event["action"]
    data = event["data"]
    status = state["status"]
    focus = state["focus"]
    decisions = state["decisions"]
    compacted_ids = state["compacted_ids"]

    if action == "focus_started":
        if status != "active" or set(data) not in ({"domain", "cadence"}, {"domain", "cadence", "claimed_files"}):
            return False
        domain = data["domain"]
        cadence = data["cadence"]
        if (not isinstance(domain, str) or not domain.strip()
                or not isinstance(cadence, str) or cadence not in {"sequential", "frontier-batch"}):
            return False
        if "claimed_files" in data:
            claimed_files = data["claimed_files"]
            if not _valid_claimed_files(claimed_files, api=api):
                return False
            if not set(state["claimed_files"]).issubset(set(claimed_files)):
                return False
            state["has_claimed_files"] = True
            state["claimed_files"] = list(claimed_files)
        state["focus"] = {"domain": domain.strip(), "cadence": cadence, "confirmed": False, "status": "grilling"}
    elif action == "shared_understanding_confirmed":
        if status != "active" or focus is None or set(data) != {"summary"}:
            return False
        summary = data["summary"]
        if not isinstance(summary, str) or not summary.strip():
            return False
        focus["confirmed"] = True
        focus["status"] = "confirmed"
        focus["summary"] = summary.strip()
    elif action == "decision_proposed":
        if status != "active" or focus is None or set(data) != {"decision_id", "scope", "revisit_when"}:
            return False
        decision_id = data["decision_id"]
        if (not isinstance(decision_id, str)
                or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", decision_id)
                or decision_id in decisions or decision_id in compacted_ids):
            return False
        scope = data["scope"]
        revisit_when = data["revisit_when"]
        if not isinstance(scope, str) or scope not in {"durable", "slice", "deferral"}:
            return False
        if scope == "deferral":
            if not isinstance(revisit_when, str) or not revisit_when.strip():
                return False
            normalized_revisit = revisit_when.strip()
        elif revisit_when is not None:
            if not isinstance(revisit_when, str) or not revisit_when.strip():
                return False
            normalized_revisit = revisit_when.strip()
        else:
            normalized_revisit = None
        actual = state["ledger_by_id"].get(decision_id, {})
        decisions[decision_id] = {
            "domain": focus["domain"],
            "scope": scope,
            "revisit_when": normalized_revisit,
            "dependencies": list(actual.get("dependencies", [])),
            "status": "proposed",
            "repair_required": False,
            "superseded_by": None,
            "review_ref": None,
            "review_source_identity": None,
            "review_result": None,
            "review_classifications": [],
            "review_history": [],
            "history": [],
            "expected_history_adds": 0,
            "expected_history_transitions": [],
            "proposed_only": True,
            "lock_mutable": False,
            "revisit_when_from_event": True,
            "impl_mutable": False,
            "verify_mutable": False,
            "defer_mutable": False,
        }
    elif action == "decision_deferred":
        did = data.get("decision_id")
        if status != "active" or not isinstance(did, str) or did not in decisions or did in compacted_ids:
            return False
        if set(data) not in ({"decision_id"}, {"decision_id", "scope", "revisit_when"}) or decisions[did]["status"] == "superseded":
            return False
        if "scope" in data:
            if (decisions[did]["status"] not in {"proposed", "reopened"}
                    or not isinstance(data["scope"], str)
                    or data["scope"] != "deferral"
                    or not isinstance(data.get("revisit_when"), str)
                    or not data["revisit_when"].strip()):
                return False
            decisions[did]["scope"] = "deferral"
            decisions[did]["revisit_when"] = data["revisit_when"].strip()
            decisions[did]["lock_mutable"] = True
            decisions[did]["revisit_when_from_event"] = True
        _record_transition(decisions[did], "deferred")
        decisions[did]["defer_mutable"] = True
    elif action == "decision_locked":
        did = data.get("decision_id")
        if status != "active" or not isinstance(did, str) or did not in decisions or did in compacted_ids:
            return False
        if set(data) != {"decision_id", "scope", "gate_provider", "gate_overlock_risk"}:
            return False
        scope = data["scope"]
        gate_provider = data["gate_provider"]
        gate_overlock_risk = data["gate_overlock_risk"]
        if (not isinstance(scope, str) or scope not in {"durable", "slice"}
                or not isinstance(gate_provider, str) or not gate_provider.strip()
                or not isinstance(gate_overlock_risk, str) or not gate_overlock_risk.strip()):
            return False
        if decisions[did]["status"] not in {"proposed", "reopened"}:
            return False
        _record_transition(decisions[did], "locked")
        decisions[did]["scope"] = scope
        decisions[did]["lock_mutable"] = True
        decisions[did]["revisit_when_from_event"] = False
    elif action == "ledger_compacted":
        if status not in {"active", "paused"} or set(data) != {"archived_decision_ids", "trimmed_history_entries", "archive_ref"}:
            return False
        archived = data["archived_decision_ids"]
        trimmed = data["trimmed_history_entries"]
        if (not isinstance(archived, list) or len(archived) != len(set(archived))
                or not all(isinstance(item, str) and item in decisions and item not in compacted_ids for item in archived)):
            return False
        if isinstance(trimmed, bool) or not isinstance(trimmed, int) or trimmed < 0:
            return False
        for item in archived:
            info = decisions[item]
            if not (info["status"] == "superseded" or (info["status"] == "verified" and info["scope"] == "slice")):
                return False
        if not isinstance(data["archive_ref"], str) or not data["archive_ref"].strip():
            return False
        compacted_ids.update(archived)
        state["compacted_occurred"] = True
        state["compaction_archive_ref"] = data["archive_ref"]
    elif action == "decision_implemented":
        if status != "active" or focus is None or not focus.get("confirmed") or set(data) != {"decision_id"}:
            return False
        did = data["decision_id"]
        if not isinstance(did, str) or did not in decisions or did in compacted_ids:
            return False
        if decisions[did]["status"] not in {"locked", "needs_reverification"}:
            return False
        _record_transition(decisions[did], "implemented")
        decisions[did]["repair_required"] = False
        decisions[did]["impl_mutable"] = True
        decisions[did]["review_ref"] = None
        decisions[did]["review_source_identity"] = None
        decisions[did]["review_result"] = None
        decisions[did]["review_classifications"] = []
    elif action == "decision_verified":
        did = data.get("decision_id")
        if status != "active" or not isinstance(did, str) or did not in decisions or did in compacted_ids or set(data) != {"decision_id"}:
            return False
        if decisions[did]["repair_required"] or decisions[did]["status"] not in {"implemented", "needs_reverification"}:
            return False
        _record_transition(decisions[did], "verified")
        decisions[did]["verify_mutable"] = True
    elif action == "decision_reviewed":
        did = data.get("decision_id")
        if status != "active" or not isinstance(did, str) or did not in decisions or did in compacted_ids:
            return False
        if set(data) != {"decision_id", "reviewed_at", "source_identity", "ref", "result", "classifications"}:
            return False
        if decisions[did]["status"] != "verified":
            return False
        result = data.get("result")
        classifications = data.get("classifications")
        reviewed_at = data.get("reviewed_at")
        source_identity = data.get("source_identity")
        ref = data.get("ref")
        if (not isinstance(ref, str) or not ref.strip()
                or not isinstance(source_identity, str)
                or not (re.fullmatch(r"git:[0-9a-f]{40}", source_identity)
                        or re.fullmatch(r"sha256:[0-9a-f]{64}", source_identity))
                or not isinstance(reviewed_at, str) or not reviewed_at.strip()):
            return False
        try:
            dt.datetime.fromisoformat(reviewed_at)
        except ValueError:
            return False
        if not isinstance(result, str) or result not in {"clean", "findings"} or not isinstance(classifications, list):
            return False
        if (not all(isinstance(c, str) and c in {"required_fix", "reject_false_positive", "defer", "human_gate"} for c in classifications)
                or len(classifications) != len(set(classifications))):
            return False
        if (result == "clean" and classifications) or (result == "findings" and not classifications):
            return False
        review_record = {
            "reviewed_at": reviewed_at,
            "source_identity": source_identity,
            "ref": ref,
            "result": result,
            "classifications": list(classifications),
        }
        decisions[did]["review_history"].append(review_record)
        decisions[did]["review_ref"] = ref
        decisions[did]["review_source_identity"] = source_identity
        decisions[did]["review_result"] = result
        decisions[did]["review_classifications"] = list(classifications)
        if "required_fix" in classifications:
            _record_transition(decisions[did], "needs_reverification")
            decisions[did]["repair_required"] = True
        else:
            decisions[did]["repair_required"] = False
    elif action == "decision_reopened":
        if status not in {"active", "paused"} or set(data) != {"decision_id", "affected", "reason"}:
            return False
        did = data["decision_id"]
        affected = data["affected"]
        reason = data["reason"]
        if (not isinstance(did, str) or did not in decisions or did in compacted_ids
                or not isinstance(reason, str) or not reason.strip()
                or decisions[did]["status"] in {"reopened", "superseded"}):
            return False
        if (not isinstance(affected, list)
                or not all(isinstance(item, str) for item in affected)
                or len(affected) != len(set(affected))):
            return False
        expected_affected = active_decision_dependents(decisions, compacted_ids, did)
        if set(affected) != expected_affected:
            return False
        if status == "paused":
            state["last_pause_record"] = copy.deepcopy(state["pause_record"])
            state["last_pause_from_event"] = True
            state["pause_record"] = None
        _record_transition(decisions[did], "reopened")
        for aff_id in affected:
            _record_transition(decisions[aff_id], "needs_reverification")
            decisions[aff_id]["repair_required"] = False
            decisions[aff_id]["review_ref"] = None
            decisions[aff_id]["review_source_identity"] = None
            decisions[aff_id]["review_result"] = None
            decisions[aff_id]["review_classifications"] = []
        state["status"] = "active"
        state["focus"] = {"domain": decisions[did]["domain"], "cadence": "sequential", "confirmed": False, "status": "grilling"}
    elif action == "decision_superseded":
        if status != "active" or set(data) != {"decision_id", "replacement_id", "affected"}:
            return False
        did = data["decision_id"]
        rid = data["replacement_id"]
        affected = data["affected"]
        if (not isinstance(did, str) or not isinstance(rid, str) or did == rid
                or did not in decisions or rid not in decisions
                or did in compacted_ids or rid in compacted_ids
                or decisions[did]["status"] == "superseded"):
            return False
        if (not isinstance(affected, list)
                or not all(isinstance(item, str) for item in affected)
                or len(affected) != len(set(affected))):
            return False
        expected_affected = active_decision_dependents(decisions, compacted_ids, did)
        if set(affected) != expected_affected:
            return False
        _record_transition(decisions[did], "superseded")
        decisions[did]["superseded_by"] = rid
        for aff_id in affected:
            _record_transition(decisions[aff_id], "needs_reverification")
            decisions[aff_id]["repair_required"] = False
            decisions[aff_id]["review_ref"] = None
            decisions[aff_id]["review_source_identity"] = None
            decisions[aff_id]["review_result"] = None
            decisions[aff_id]["review_classifications"] = []
    elif action == "next_grill_recommended":
        if status != "active" or set(data) != {"recommended", "alternatives", "reason", "recorded_at"}:
            return False
        recommended = data["recommended"]
        alternatives = data["alternatives"]
        reason = data["reason"]
        recorded_at = data["recorded_at"]
        if (not isinstance(recommended, str) or not recommended.strip()
                or not isinstance(reason, str) or not reason.strip()
                or not isinstance(recorded_at, str) or not recorded_at.strip()
                or not isinstance(alternatives, list)
                or not all(isinstance(item, str) and item.strip() for item in alternatives)
                or len(alternatives) > 2
                or recommended in alternatives
                or len(alternatives) != len(set(alternatives))):
            return False
        try:
            dt.datetime.fromisoformat(recorded_at)
        except ValueError:
            return False
        if focus is not None:
            focus["status"] = "inspected"
        state["recommendation"] = copy.deepcopy(data)
    elif action == "track_paused":
        legacy_pause_keys = {"reason", "next_safe_action", "artifact_refs", "paused_at"}
        worktree_pause_keys = legacy_pause_keys | {"worktree_path", "worktree_branch", "pr_ref", "base_ref"}
        if status != "active" or set(data) not in (legacy_pause_keys, worktree_pause_keys):
            return False
        if (not isinstance(data["reason"], str) or not data["reason"].strip()
                or not isinstance(data["next_safe_action"], str) or not data["next_safe_action"].strip()
                or not isinstance(data["paused_at"], str) or not data["paused_at"].strip()
                or not isinstance(data["artifact_refs"], list)
                or not all(isinstance(item, str) and item.strip() for item in data["artifact_refs"])):
            return False
        try:
            dt.datetime.fromisoformat(data["paused_at"])
        except ValueError:
            return False
        if "worktree_path" in data:
            if (not isinstance(data["worktree_path"], str) or not data["worktree_path"].strip()
                    or not _optional_nonempty_str(data["worktree_branch"])
                    or not _optional_nonempty_str(data["pr_ref"])
                    or not _optional_nonempty_str(data["base_ref"])):
                return False
            state["has_worktree"] = True
            state["worktree"] = {
                "path": data["worktree_path"],
                "branch": data["worktree_branch"],
                "base_ref": data["base_ref"],
            }
            state["worktree_base_ref_exact"] = True
        state["status"] = "paused"
        state["pause_record"] = copy.deepcopy(data)
    elif action == "track_resumed":
        if status != "paused" or set(data) not in ({"activation"}, {"activation", "resume"}):
            return False
        activation = data["activation"]
        if not isinstance(activation, str) or activation not in {"implicit", "$grilltrack"}:
            return False
        if "resume" in data:
            resume = data["resume"]
            expected_resume_keys = {
                "track_id",
                "track_title",
                "recorded_worktree",
                "recorded_branch",
                "recorded_pr_ref",
                "recorded_base_ref",
                "next_safe_action",
                "current_worktree",
                "current_branch",
                "worktree_matches_recorded",
                "branch_matches_recorded",
            }
            if not isinstance(resume, dict) or set(resume) != expected_resume_keys:
                return False
            pause_rec = state["pause_record"] if isinstance(state["pause_record"], dict) else {}
            wt_obj = state["worktree"] if isinstance(state["worktree"], dict) else {}
            expected_recorded_worktree = pause_rec.get("worktree_path") or wt_obj.get("path")
            expected_recorded_branch = pause_rec.get("worktree_branch", wt_obj.get("branch"))
            expected_recorded_pr = pause_rec.get("pr_ref")
            expected_next_action = pause_rec.get("next_safe_action")
            if (resume["track_id"] != state["track_id"]
                    or resume["track_title"] != state["title"]
                    or resume["recorded_worktree"] != expected_recorded_worktree
                    or resume["recorded_branch"] != expected_recorded_branch
                    or resume["recorded_pr_ref"] != expected_recorded_pr
                    or resume["next_safe_action"] != expected_next_action):
                return False
            pause_base = pause_rec.get("base_ref")
            if pause_base is not None:
                if resume["recorded_base_ref"] != pause_base:
                    return False
                recorded_base = pause_base
            elif state["worktree_base_ref_exact"]:
                expected_recorded_base = wt_obj.get("base_ref")
                if resume["recorded_base_ref"] != expected_recorded_base:
                    return False
                recorded_base = expected_recorded_base
            else:
                if not _optional_nonempty_str(resume["recorded_base_ref"]):
                    return False
                recorded_base = resume["recorded_base_ref"]
            current_worktree = resume["current_worktree"]
            current_branch = resume["current_branch"]
            if (not isinstance(current_worktree, str) or not current_worktree.strip()
                    or not _optional_nonempty_str(current_branch)):
                return False
            if (not isinstance(resume["worktree_matches_recorded"], bool)
                    or not isinstance(resume["branch_matches_recorded"], bool)):
                return False
            if (expected_recorded_worktree is None or expected_recorded_worktree == current_worktree) and not resume["worktree_matches_recorded"]:
                return False
            expected_branch_matches = (
                expected_recorded_branch is None
                or current_branch is None
                or str(expected_recorded_branch) == str(current_branch)
            )
            if resume["branch_matches_recorded"] is not expected_branch_matches:
                return False
            state["has_worktree"] = True
            state["worktree"] = {
                "path": current_worktree,
                "branch": current_branch,
                "base_ref": recorded_base,
            }
            state["worktree_base_ref_exact"] = recorded_base is not None
        state["status"] = "active"
        state["last_pause_record"] = copy.deepcopy(state["pause_record"])
        state["last_pause_from_event"] = True
        state["pause_record"] = None
    elif action == "track_closed":
        expected_keys = {
            "confirmed_by", "closed_at", "reason", "summary", "proof_refs",
            "reviews", "verified_decisions", "superseded_decisions", "deferred_decisions",
        }
        if status != "active" or not expected_keys.issubset(data):
            return False
        if (data.get("confirmed_by") != "user"
                or not isinstance(data.get("reason"), str) or not data["reason"].strip()
                or not isinstance(data.get("summary"), str) or not data["summary"].strip()
                or not isinstance(data.get("closed_at"), str) or not data["closed_at"].strip()
                or not isinstance(data.get("proof_refs"), list)
                or not all(isinstance(item, str) for item in data["proof_refs"])
                or not isinstance(data.get("reviews"), list)
                or not isinstance(data.get("verified_decisions"), list)
                or not all(isinstance(item, str) for item in data["verified_decisions"])
                or not isinstance(data.get("superseded_decisions"), list)
                or not all(isinstance(item, str) for item in data["superseded_decisions"])
                or not isinstance(data.get("deferred_decisions"), list)
                or not all(isinstance(item, str) for item in data["deferred_decisions"])):
            return False
        try:
            dt.datetime.fromisoformat(data["closed_at"])
        except ValueError:
            return False
        active_ids = [did for did in decisions if did not in compacted_ids]
        expected_verified = sorted(did for did in active_ids if decisions[did]["status"] == "verified")
        expected_superseded = sorted(did for did in active_ids if decisions[did]["status"] == "superseded")
        expected_deferred = sorted(did for did in active_ids if decisions[did]["status"] == "deferred")
        expected_reviews = [
            {
                "decision_id": did,
                "ref": decisions[did]["review_ref"],
                "source_identity": decisions[did]["review_source_identity"],
                "result": decisions[did]["review_result"],
                "classifications": list(decisions[did]["review_classifications"]),
            }
            for did in active_ids
            if decisions[did]["review_ref"] is not None
        ]
        if (sorted(data["verified_decisions"]) != expected_verified
                or sorted(data["superseded_decisions"]) != expected_superseded
                or sorted(data["deferred_decisions"]) != expected_deferred
                or data["reviews"] != expected_reviews):
            return False
        if focus is not None:
            focus["status"] = "closed"
        state["status"] = "closed"
        state["closeout"] = copy.deepcopy(data)
    return True


def valid_suffix_event(raw_line, plan, seen_event_ids, state, api=None):
    """Validate and apply one appended post-reconcile event to expected state."""
    event = parse_suffix_event_envelope(raw_line, plan, seen_event_ids)
    if event is None:
        return False
    return apply_suffix_event_to_state(event, state, api=api)


def verify_ledger_matches_state(ledger, expected_ledger_obj, plan, state, *, fixture_decision_budget=0):
    record = {
        "plan_id": plan["plan_id"],
        "snapshot_ref": plan["snapshot_ref"],
        "refs": plan["refs"],
    }
    if (
        ledger.get("track_id") != plan["joined_track_id"]
        or ledger.get("reconciliation") != record
        or ledger.get("schema_version") != expected_ledger_obj.get("schema_version")
        or ledger.get("created_at") != expected_ledger_obj.get("created_at")
        or ledger.get("title") != expected_ledger_obj.get("title")
        or ledger.get("status") != state["status"]
    ):
        return False
    focus = ledger.get("current_focus")
    expected_focus = state["focus"]
    if expected_focus is None:
        if focus is not None:
            return False
    else:
        if not isinstance(focus, dict):
            return False
        if (focus.get("domain") != expected_focus.get("domain")
                or focus.get("cadence") != expected_focus.get("cadence")
                or focus.get("confirmed") is not expected_focus.get("confirmed")):
            return False
        if "status" in expected_focus and focus.get("status") != expected_focus["status"]:
            return False
        if "summary" in expected_focus and focus.get("summary") != expected_focus["summary"]:
            return False
    by_id = {item["id"]: item for item in ledger["decisions"]}
    compacted_ids = set(ledger.get("compacted_decision_ids") or [])
    if compacted_ids != state["compacted_ids"]:
        return False
    expected_active_ids = set(state["decisions"]) - compacted_ids
    if fixture_decision_budget == 0:
        if set(by_id) != expected_active_ids:
            return False
    else:
        if not expected_active_ids.issubset(set(by_id)):
            return False
        if len(set(by_id) - expected_active_ids) > fixture_decision_budget:
            return False
    for did in expected_active_ids:
        actual = by_id[did]
        expected_info = state["decisions"][did]
        if (actual.get("domain") != expected_info["domain"]
                or actual.get("scope", "durable") != expected_info["scope"]
                or actual.get("status") != expected_info["status"]
                or bool(actual.get("repair_required", False)) is not expected_info["repair_required"]
                or actual.get("superseded_by") != expected_info["superseded_by"]
                or actual.get("review_ref") != expected_info["review_ref"]
                or actual.get("review_source_identity") != expected_info["review_source_identity"]
                or actual.get("review_result") != expected_info["review_result"]
                or list(actual.get("review_classifications", [])) != expected_info["review_classifications"]
                or list(actual.get("review_history", [])) != expected_info["review_history"]):
            return False
        if expected_info["revisit_when_from_event"] and actual.get("revisit_when") != expected_info["revisit_when"]:
            return False
        if not expected_info["proposed_only"]:
            if (actual.get("question") != expected_info["question"]
                    or list(actual.get("dependencies", [])) != expected_info["dependencies"]
                    or actual.get("reconciliation_sources") != expected_info["reconciliation_sources"]
                    or actual.get("context_ref") != expected_info["context_ref"]
                    or actual.get("baseline_ref") != expected_info["baseline_ref"]
                    or actual.get("candidate_refs") != expected_info["candidate_refs"]
                    or actual.get("delivery_ref") != expected_info["delivery_ref"]
                    or actual.get("created_at") != expected_info["created_at"]):
                return False
            if not expected_info["lock_mutable"]:
                if (actual.get("choice") != expected_info["choice"]
                        or actual.get("rationale", "") != expected_info["rationale"]
                        or actual.get("revisit_when") != expected_info["revisit_when"]):
                    return False
            if not expected_info["impl_mutable"] and actual.get("implementation_ref") != expected_info["implementation_ref"]:
                return False
            if not expected_info["verify_mutable"] and actual.get("verification_ref") != expected_info["verification_ref"]:
                return False
            if not expected_info["defer_mutable"] and actual.get("deferred_reason") != expected_info["deferred_reason"]:
                return False
            actual_history = list(actual.get("history", []))
            inherited_history = expected_info["history"]
            expected_adds = expected_info["expected_history_adds"]
            expected_transitions = expected_info["expected_history_transitions"]
            if not state["compacted_occurred"]:
                if (len(actual_history) != len(inherited_history) + expected_adds
                        or actual_history[:len(inherited_history)] != inherited_history):
                    return False
                for idx, (exp_from, exp_to) in enumerate(expected_transitions):
                    entry = actual_history[len(inherited_history) + idx]
                    if not isinstance(entry, dict) or entry.get("from") != exp_from or entry.get("to") != exp_to:
                        return False
            elif expected_transitions:
                if not actual_history or not isinstance(actual_history[-1], dict):
                    return False
                exp_from, exp_to = expected_transitions[-1]
                if actual_history[-1].get("from") != exp_from or actual_history[-1].get("to") != exp_to:
                    return False
            elif len(inherited_history) <= 1:
                if actual_history != inherited_history:
                    return False
            elif actual_history not in (inherited_history, [inherited_history[-1]]):
                return False
    if state["compaction_archive_ref"] is not None and ledger.get("compaction_archive_ref") != state["compaction_archive_ref"]:
        return False
    if ledger.get("recommendation") != state["recommendation"]:
        return False
    if ledger.get("pause") != state["pause_record"]:
        return False
    actual_last_pause = ledger.get("last_pause")
    if state["last_pause_from_event"]:
        if state["last_pause_record"] is None:
            if actual_last_pause is not None:
                return False
        else:
            if not isinstance(actual_last_pause, dict) or "resumed_at" not in actual_last_pause:
                return False
            resumed_at = actual_last_pause.get("resumed_at")
            if not isinstance(resumed_at, str) or not resumed_at.strip():
                return False
            try:
                dt.datetime.fromisoformat(resumed_at)
            except ValueError:
                return False
            stripped_last_pause = {k: v for k, v in actual_last_pause.items() if k != "resumed_at"}
            if stripped_last_pause != state["last_pause_record"]:
                return False
    elif actual_last_pause != state["last_pause_record"]:
        return False
    if ledger.get("closeout") != state["closeout"]:
        return False
    if state["has_claimed_files"]:
        if "claimed_files" not in ledger or ledger.get("claimed_files") != state["claimed_files"]:
            return False
    elif "claimed_files" in ledger:
        return False
    if state["has_worktree"]:
        if "worktree" not in ledger:
            return False
        actual_worktree = ledger.get("worktree")
        expected_worktree = state["worktree"]
        if state["worktree_base_ref_exact"]:
            if actual_worktree != expected_worktree:
                return False
        else:
            if (not isinstance(actual_worktree, dict)
                    or set(actual_worktree) != {"path", "branch", "base_ref"}
                    or actual_worktree.get("path") != expected_worktree.get("path")
                    or actual_worktree.get("branch") != expected_worktree.get("branch")
                    or not _optional_nonempty_str(actual_worktree.get("base_ref"))):
                return False
    elif "worktree" in ledger:
        return False
    return True


def pair_matches_receipt(ledger_bytes, events_bytes, plan, expected, api=None):
    """Both sides of the committed pair must match the receipt projection.

    Later progress may extend that pair. A ledger from this plan paired with
    another plan's events, an unchanged event stream paired with a mutated
    ledger, or a ledger whose state disagrees with the event suffix does not.
    """
    if not isinstance(ledger_bytes, (bytes, bytearray)) or not isinstance(events_bytes, (bytes, bytearray)):
        return False
    ledger_bytes = bytes(ledger_bytes)
    events_bytes = bytes(events_bytes)
    expected_ledger = expected["ledger.json"]
    expected_events = expected["events.jsonl"]
    if (
        digest(ledger_bytes) == digest(expected_ledger)
        and digest(events_bytes) == digest(expected_events)
        and ledger_bytes == expected_ledger
        and events_bytes == expected_events
    ):
        return True
    if not expected_events or not expected_events.endswith(b"\n"):
        return False
    if len(events_bytes) <= len(expected_events):
        return False
    if digest(events_bytes[:len(expected_events)]) != digest(expected_events) or not events_bytes.startswith(expected_events):
        return False
    if not events_bytes.endswith(b"\n"):
        return False
    try:
        ledger = json.loads(ledger_bytes.decode("utf-8"), object_pairs_hook=reject_duplicate_keys)
        expected_ledger_obj = json.loads(expected_ledger.decode("utf-8"), object_pairs_hook=reject_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return False
    if not isinstance(ledger, dict) or not isinstance(expected_ledger_obj, dict):
        return False
    if ledger == expected_ledger_obj:
        return False
    if api is None:
        import grilltrack_ledger as api
    try:
        api.validate_ledger(ledger)
    except Exception:
        return False
    seen_event_ids = event_stream_ids(expected_events)
    if seen_event_ids is None:
        return False
    ledger_by_id = {item["id"]: item for item in ledger["decisions"]}
    state = initial_ledger_state(expected_ledger_obj, ledger_by_id=ledger_by_id)
    suffix = events_bytes[len(expected_events):]
    for raw_line in suffix[:-1].split(b"\n"):
        if not valid_suffix_event(raw_line, plan, seen_event_ids, state, api=api):
            return False
    return verify_ledger_matches_state(ledger, expected_ledger_obj, plan, state)


def assert_completed_replay(current, plan, expected, api=None):
    ledger_bytes, events_bytes = recorded_pair(current, plan, api=api)
    if pair_matches_receipt(ledger_bytes, events_bytes, plan, expected, api=api):
        return
    try:
        recorded = json.loads(ledger_bytes) if isinstance(ledger_bytes, (bytes, bytearray)) else {}
    except (json.JSONDecodeError, UnicodeError):
        recorded = {}
    if not isinstance(recorded, dict) or recorded.get("reconciliation", {}).get("plan_id") != plan["plan_id"]:
        raise ValueError("applied track absent from current target history")
    raise ValueError("applied ledger and events do not match the receipt snapshot")


def matching_receipt(applied, expected_receipt):
    ordinary_path(applied)
    return applied.is_file() and applied.read_bytes() == expected_receipt


def assert_retained_archives(current, expected_snapshot):
    for name, content in expected_snapshot.items():
        if name.startswith("archive/") and current.get(name) != content:
            raise ValueError("historical archive missing or changed")


def assert_unchanged_archives(store, expected, message):
    current = target_files(store)
    current_archives = {k: v for k, v in current.items() if k not in {"ledger.json", "events.jsonl"}}
    expected_archives = {k: v for k, v in expected.items() if k not in {"ledger.json", "events.jsonl"}}
    if current_archives != expected_archives:
        raise ValueError(message)


def rollback(store, journal, old, new, *, plan_id=None, unlink_journal=True):
    # The caller holds the exclusive commit lock. Validate journal, archives,
    # and both target files before writing either so foreign state never
    # causes a partial rollback or deletes another plan's journal.
    ordinary_path(journal)
    if journal.is_symlink() or not journal.is_file():
        raise ValueError("interrupted journal changed; refusing rollback")
    try:
        journal_obj = json.loads(journal.read_bytes(), object_pairs_hook=reject_duplicate_keys)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("interrupted journal changed; refusing rollback") from exc
    if not isinstance(journal_obj, dict) or not isinstance(journal_obj.get("plan_id"), str):
        raise ValueError("interrupted journal changed; refusing rollback")
    if plan_id is not None and journal_obj.get("plan_id") != plan_id:
        raise ValueError("interrupted journal changed; refusing rollback")
    assert_unchanged_archives(store, old, "interrupted target archive changed; refusing rollback over foreign state")
    targets = []
    for name in ("ledger.json", "events.jsonl"):
        path = store.state_dir / name
        ordinary_path(path)
        if path.is_symlink() or not path.is_file():
            raise ValueError("interrupted target changed; refusing rollback over foreign state")
        current = path.read_bytes()
        if digest(current) not in {digest(old[name]), digest(new[name])} or current not in (old[name], new[name]):
            raise ValueError("interrupted target changed; refusing rollback over foreign state")
        targets.append((path, old[name]))
    for path, content in targets:
        atomic(path, content)
    if unlink_journal:
        journal.unlink()


def reconcile_command(store, args, api):
    try:
        state = store.state_dir
        journal = state / "work" / "reconcile-transaction.json"
        ordinary_path(journal)
        schema = V2
        # Compatibility is confined to completed or interrupted legacy applies;
        # an old approval cannot silently authorize a new storage representation.
        if args.apply and re.fullmatch(r"[0-9a-f]{64}", args.apply):
            old_plan = state / "lineage" / args.apply / "plan.json"
            old_receipt = old_plan.with_name("applied.json")
            ordinary_path(old_plan)
            ordinary_path(old_receipt)
            if old_plan.is_file() and (old_receipt.is_file() or journal.is_file()):
                candidate = json.loads(old_plan.read_bytes(), object_pairs_hook=reject_duplicate_keys)
                if not isinstance(candidate, dict):
                    raise ValueError("invalid legacy reconciliation plan")
                if candidate.get("schema") == V1:
                    schema = V1
        plan, snapshots, decisions, lineage_sources = build_plan(store, args, api, schema=schema)
        lineage = state / "lineage" / plan["plan_id"]
        applied = lineage / "applied.json"
        ordinary_path(journal)
        ordinary_path(applied)
        if args.apply and args.apply != plan["plan_id"]:
            raise ValueError("approved plan digest does not match these exact inputs")
        if journal.exists() and (not args.apply or args.apply != plan["plan_id"]):
            raise ValueError("interrupted reconciliation requires its exact approved apply")
        if schema == V2 and lineage.exists():
            ordinary_path(lineage)
            for artifact in lineage.rglob("*"):
                ordinary_path(artifact)
                if artifact.is_file() and (artifact.parent != lineage or artifact.name not in {"retention.json", "applied.json"}):
                    if not artifact.name.startswith(".reconcile-immutable-"):
                        raise ValueError("immutable reconciliation artifact differs from the referenced format")
        logical = expected_retention(plan, snapshots, decisions, lineage_sources, api)
        if schema == V2:
            root, objects = packed_retention(plan, snapshots, decisions, lineage_sources, store, api)
            retained = {state / "lineage/objects/sha256" / key: raw for key, raw in objects.items()}
            retained[lineage / "retention.json"] = encoded({"schema": RETAINED_V2, "root": root})
            expected_receipt = applied_reference(plan["plan_id"], root)
        else:
            retained = {lineage / name: raw for name, raw in logical.items() if name != "applied.json"}
            expected_receipt = logical["applied.json"]
        new = projected_files(plan, snapshots, decisions, api)
        for name, content in physical_lineage_paths(plan["refs"]["current"], store.project).items():
            original = state / "lineage" / name
            ordinary_path(original)
            if not original.is_file() or original.read_bytes() != content:
                raise ValueError("target immutable lineage differs from the current commit")
        if not args.apply:
            current = target_files(store)
            if applied.exists() and not journal.exists():
                if applied.read_bytes() != expected_receipt:
                    raise ValueError("reconciliation receipt mismatch")
                assert_retained(retained)
                assert_retained_archives(current, snapshots["current"])
                assert_completed_replay(current, plan, new, api=api)
                api.output({**plan, "already_applied": True, "applied": True})
                return
            if not journal.exists() and current != snapshots["current"]:
                raise ValueError("target state differs from the exact current commit snapshot")
            api.output({**plan, "already_applied": False, "applied": False})
            return
        with exclusive_commit_lock(state):
            ordinary_path(journal)
            ordinary_path(applied)
            if journal.is_file():
                journal_obj = json.loads(journal.read_bytes(), object_pairs_hook=reject_duplicate_keys)
                if not isinstance(journal_obj, dict) or journal_obj.get("plan_id") != plan["plan_id"]:
                    raise ValueError("another reconciliation is interrupted")
            if schema == V1:
                old_receipt = state / "lineage" / plan["plan_id"] / "applied.json"
                if not (old_receipt.is_file() or journal.is_file()):
                    raise ValueError("approved plan digest does not match these exact inputs")
            if matching_receipt(applied, expected_receipt) and not journal.is_file():
                assert_retained(retained)
                fresh = target_files(store)
                assert_retained_archives(fresh, snapshots["current"])
                assert_completed_replay(fresh, plan, new, api=api)
                api.output({**plan, "already_applied": True, "applied": True})
                return
            if journal.is_file() and applied.is_file():
                if applied.read_bytes() != expected_receipt:
                    raise ValueError("reconciliation receipt mismatch")
                assert_retained(retained)
                fresh = target_files(store)
                assert_retained_archives(fresh, snapshots["current"])
                ledger_bytes, events_bytes = recorded_pair(fresh, plan, api=api)
                if pair_matches_receipt(ledger_bytes, events_bytes, plan, new, api=api):
                    journal.unlink()
                    api.output({**plan, "already_applied": True, "applied": True})
                    return
                raise ValueError("receipted reconciliation does not match the target; refusing rollback")
            if applied.exists() or applied.is_symlink():
                raise ValueError("reconciliation receipt mismatch")
            if journal.is_file():
                assert_unchanged_archives(store, snapshots["current"], "target changed before publication")
                rollback(store, journal, snapshots["current"], new, plan_id=plan["plan_id"], unlink_journal=False)
            assert_unchanged_target(store, snapshots["current"], "target changed before publication")
            for path, content in retained.items():
                immutable(path, content)
            assert_unchanged_target(store, snapshots["current"], "target changed while staging reconciliation")
            if matching_receipt(applied, expected_receipt):
                assert_retained(retained)
                fresh = target_files(store)
                assert_retained_archives(fresh, snapshots["current"])
                assert_completed_replay(fresh, plan, new, api=api)
                api.output({**plan, "already_applied": True, "applied": True})
                return
            if applied.exists() or applied.is_symlink():
                raise ValueError("reconciliation receipt mismatch")
            state.joinpath("work").mkdir(exist_ok=True)
            assert_unchanged_target(store, snapshots["current"], "target changed before publication")
            atomic(journal, encoded({"plan_id": plan["plan_id"]}))
            committed = False
            try:
                if os.environ.get("GRILLTRACK_TEST_FAILPOINT") == "reconcile_before_publish":
                    raise ValueError("injected failure before publication")
                assert_unchanged_target(store, snapshots["current"], "target changed before publication")
                atomic(store.ledger_path, new["ledger.json"])
                failpoint = os.environ.get("GRILLTRACK_TEST_FAILPOINT")
                if failpoint == "reconcile_crash_after_ledger":
                    os._exit(86)
                if failpoint == "reconcile_after_ledger":
                    raise ValueError("injected failure after ledger")
                inflight = target_files(store)
                old_events = snapshots["current"]["events.jsonl"]
                if (digest(inflight["ledger.json"]) != digest(new["ledger.json"])
                        or digest(inflight["events.jsonl"]) != digest(old_events)
                        or any(inflight.get(name) != content
                                for name, content in snapshots["current"].items()
                                if name not in {"ledger.json", "events.jsonl"})):
                    raise ValueError("target changed before publication")
                atomic(store.events_path, new["events.jsonl"])
                if failpoint == "reconcile_after_events":
                    raise ValueError("injected failure after events")
                immutable(applied, expected_receipt)
                committed = True
                journal.unlink()
            except Exception:
                receipt_visible = (
                    not applied.is_symlink()
                    and applied.is_file()
                    and applied.read_bytes() == expected_receipt
                )
                if not committed and not receipt_visible:
                    rollback(store, journal, snapshots["current"], new, plan_id=plan["plan_id"], unlink_journal=(schema != V1))
                raise
            api.output({**plan, "already_applied": False, "applied": True})
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        raise api.LedgerError(str(exc)) from exc
