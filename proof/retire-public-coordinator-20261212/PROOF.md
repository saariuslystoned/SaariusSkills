# Public coordinator retirement

Assigned scope: remove `smoky-coordinator` from the public distribution and
active discovery/documentation, preserving remaining skills and historical proof.
Sole assigned source writer on `ridge/retire-public-coordinator-20261212` in the
assigned isolated repository workspace. Fetched `origin/main` and verified clean
base `b81ce047a790b422389ff2fba1e197882f5fb0e0` before edits.

No installed files, settings, runtime, fleet, deployment, merge, secret access,
or unrelated cleanup is authorized or claimed. Existing overlapping PR #229 and
its branch remain untouched. Historical proof is not current availability.

Packaging coverage: Codex and Claude directory discovery, Cursor explicit paths,
marketplace routing, AGY/path installs and remaining skill metadata/references.

## Verification and simplification

- `python3 -m unittest discover -s tests -q`: PASS, 258 tests (see `tests.log`).
- GrillTrack ledger `--help` and fixture picker validation: PASS.
- All Codex/Claude roots, Cursor paths, marketplace and AGY/path discovery remain
  covered by packaging tests. The retired coordinator is absent; remaining roots
  and marketplace routing are unchanged.
- Full skill audit: 37 root skills; no duplicate names. Sanitized summary in
  `skill-audit.json`. It reports the existing `dinkus-sweep` missing
  `references/sweep-protocol.md` and metadata/size advisories in unchanged skills;
  those are outside this retirement, not new regressions or claimed fixes.
- Simplification pass: only retire the package and active recommendations;
  replace the old positive coordinator test with absence/discovery coverage.
  Preserve history and avoid version bumps, new runtime code or replacement
  public instructions. Existing manifests that discover directories need no
  redundant edits once the directory is gone.
- Source/privacy walkthrough: no private content, private source identities or
  repository pointers, machine topology or local paths added to source, tests or this proof.
  Historical proof remains untouched. No installed availability is asserted.

PR CI/review results are tracked by the PR surface. Native review wiring is not
present in this repository's tracked workflows; do not add or bypass an intake
as part of this task. Stop at maintainer merge or a concrete review blocker.
