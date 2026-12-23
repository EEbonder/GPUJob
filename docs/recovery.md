# Troubleshooting

[中文环境排错与恢复](environments.zh-CN.md#遇到错误)

Use `gpujob show ID --json` and `gpujob logs ID --stderr` for new jobs. Inspect `exit_code`, `failure_stage`, workspace and delivery independently. A process traceback alone is not proof of an environment error. Check the chosen executable, selected devices, paths and transfer manifest before attributing a failure. Never restart training in response to a nonzero exit.

## Preparation failures

- **PORTABILITY / SOURCE_ENV**. Inspect the active Python with `gpujob env inspect`. Use `gpujob env check NAME` or map a verified target. Keep binary-only dependencies on a compatible platform.
- **DEPENDENCY / LOCK / BUILD**. Supply a complete exact requirements.lock and a trusted directory of target wheels. Verify with `gpujob env sync worker --env-mode rebuild --wheelhouse ./gpujob-wheels`. A modified lock or interpreter calls for a new request.
- **DOCKER**. Check `docker info` for existing rootless access and local images. Use an approved mapped interpreter instead if appropriate. Never grant the daemon socket to a job.
- **BUDGET / VIEW**. Review `gpujob map list` and narrow the manifest. Use a file path or GPUJOB_PATHS when a directory cannot represent the exact input. Check origin and target permissions. Do not treat a missing mount as an absent file.

First run `gpujob show 7 --json` and `gpujob logs 7`. Use the actual numeric ID. `wait` and `collect` default to 120 seconds of client waiting. A client timeout leaves execution untouched.

| Symptom | Meaning and action |
|---|---|
| Busy | `gpujob status -v`. A pinned request stays on that node. Cancel with `gpujob cancel 7` if it should no longer wait. |
| No progress | `gpujob service status`, then `gpujob recover` to start a stopped scheduler. Inspect the controller's service.log under the configuration directory. |
| MOUNT / IDENTITY | Check `findmnt -T /your/data/path` and the registered worker identity. Wait for the original volume to return. Do not create a replacement marker. |
| LINK / TRANSFER | Check `gpujob doctor worker` and `ssh -o BatchMode=yes worker hostname`. After connectivity returns use `gpujob collect 7`. Repeated failures leave work held for inspection. |
| SPACE | Check free bytes and inodes on both hosts. Increase available space outside the job, then `gpujob recover 7`. If staging partially completed, leave it in place. |
| ENV / missing module | `gpujob env list`. Verify the Python path, required modules and any external launchers on the chosen machine. A completed failed process needs a new authorized run after correction. |
| EXTRA | Review files named by `gpujob show 7`. Collect additional project-relative files with `gpujob recover 7 --add unexpected.pt`. Repeat --add as needed. |
| EMPTY | Check exit status, logs, cwd and actual artifact locations. Recover undeclared files first. Use `gpujob recover 7 --accept-empty` only after confirming no missing output. Required artifacts and checksums still apply. |
| CHECKSUM / MISSING_OUTPUT | Preserve originals. Check manifest, missing shards and any pre-existing archive. Use `gpujob rescue 7 files/outputs --to ./rescue-7` to export selected retained files independently. |
| INTERRUPTED | Check the remote process and identity. The supervisor cannot be proved alive. No automatic re-execution or training resume. Export only after the job is quiescent. |
| EXTRA_ROOT / scratch artifacts | Use workspace-relative paths with `gpujob rescue 7 tmp/model.pt --to ./rescue-7`. Inspect other retained contents. There is no force-delete command. |

`rescue` requires a held or interrupted job and a new destination outside the controller workspace. It verifies copies and retains the source. Metadata is excluded. Manual confirmation of an empty directory does not waive unknown files. A normal returned job has a receipt, a project path and `clean.state=absent`. A verified failed or cancelled job can have recoverable outputs. A cancelled queued job that never launched has no execution receipt.

For a real training resume, check the training code's own checkpoint protocol, the selected checkpoint and the scientific parameters. Request a new run with explicit resume arguments only when authorized. Never restart a job only because SSH failed.

For output conflicts, preserve the workspace and inspect the original project file. Resolve ownership before moving anything. Retry with `gpujob recover ID` after the collision is resolved. The verified return location is recorded in delivery.json. A local script executes directly and may overwrite its own outputs. Choose a new run directory before starting it.
