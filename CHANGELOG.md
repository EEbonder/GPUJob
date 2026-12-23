# Changelog

## 5.3.0rc3

- Skip an inaccessible optional source-system probe in ordinary mode. Report the unavailable comparison. Keep strict mode and target ownership checks in force.

## 5.3.0rc2

- Recognize a submission made inside a same-path sandbox bind during collection by the host. Require the same volume and filesystem subpath. Surface retained delivery errors separately from program exits.

## 5.3.0rc1

- Resolve node-local Python by name, explicit alias or absolute path. Add scoped choices, read-only plans, structured ambiguity and terminal selection.
- Prefer reuse. Preparation needs an explicit mode and consent. Existing `env sync` scripts that build must now include `--apply`. Review old profiles with pack, rebuild or docker before submitting.
- Recheck identity before execution. Report dependency drift, add opt-in strict checks, split process streams and preserve the program exit status with `run --wait`. No automatic retries of business programs.
- Update each worker before resuming submissions. Drain the queue before either upgrade or rollback. See [upgrade notes](docs/upgrade.md).

## 5.2.0rc1

- Source installs use one configurable root and one replaceable app. The installer checks active processes and preserves one rollback copy.
- Native local jobs run in place. Remote delivery verifies declared files directly in the originating project without overwriting different content. Job metadata no longer owns completed outputs.
- Added namespaced historical queries, per-node GPU pools and verified live markers and checkpoint acknowledgements.

## 5.1.0rc1

- A clean user can discover SSH aliases, register the first server and start a CPU job without editing configuration. The original node and project commands remain available.
- Directory mappings use file-level SHA-256 decisions. Direct files stay in place. Changed and missing files get private copies. The application can consume a path table or use supported path parameters.
- Plans report interpreter origin, target ABI, preparation, cached code, transfer estimates, budgets and reservations. The queue prepares an environment before committing GPU reservations.
- Added isolated pure-Python venv transfer, offline target-native venv rebuilds, explicit mappings, private cache management and an experimental rootless Docker adapter.
- Local wheel and source installation, lifecycle scripts, a standalone optional Skill, synthetic scale tests and recovery regressions are included.

This is a release candidate. Direct Conda binary relocation, arbitrary private package servers, general environment conversion and transparent remapping of arbitrary programs are outside the verified matrix. See [the guide](docs/guide.zh-CN.md).

## 5.0.0rc2

Initial import of the validated single-node SSH scheduler, script and argv launch, versioned resources, verified return receipts and protected cleanup. Historical V4 conversion remains a separate offline tool.
