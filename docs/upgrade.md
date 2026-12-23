# Side-by-side upgrade and rollback

## 5.1 source lifecycle

Prefer an independent name, for example `python3.11 install.py --user --name gpujob51`, and fresh work roots. There is no production database conversion. The target host gets a separate worker. Do not mix GPU allocations across installations.

For a managed source installation with no outstanding jobs, stop only this instance. Keep an offline backup of the launcher, installation, registry, worker, SQLite backup and any state needed for rollback. The following sequence is for an approved upgrade of a **test** installation.

```bash
gpujob51 service status
gpujob51 service stop
python3.11 scripts/manage.py upgrade --name gpujob51
python3.11 scripts/manage.py upgrade --name gpujob51 --apply
gpujob51 node update worker
gpujob51 service start
gpujob51 doctor
```

Update each remote worker before running new commands. If the new service fails, drain it first. Run `python3.11 scripts/manage.py rollback --name gpujob51 --apply` then repeat the node update with the restored controller. The pointer and previous launcher are retained by the installer. Scripts refuse unmanaged paths or active services. Prior versions cannot consume new requests. Never downgrade across pending, retained or recovering work.

For reversible removal run `python3.11 scripts/manage.py uninstall --name gpujob51`, review the path, then add `--apply`. This retires only the launcher and keeps the private release for recovery. Move its uninstalled-launcher back to its original entry path only if that path remains unoccupied. For pip installations use the same Python and `python -m pip uninstall gpujob` after verifying `python -m pip show gpujob`. Neither approach removes project files, work roots, caches or remote installations. Keep private settings and results for as long as necessary. For map or node deregistration use map remove / remove.

## From a previous major version

1. Keep the old command, remote executable, registry, work roots and result history. Back up the old installation, config, manifests, user Skill, launcher and active state. Use SQLite's online backup API for the ledger. Verify integrity and archive digests. Let active jobs finish under their original version.
2. Install with `python3.11 install.py --user --name gpujob5`. Initialize new work roots and register nodes under the same aliases with `gpujob5 init` and `gpujob5 node add` as in the README. A remote worker has a unique per-installation path. Never reuse an old work root. Keep an existing trusted SSH profile if appropriate.
3. For the supported V4 profile schema, run the importer from this source directory. It reads a consistent old configuration snapshot, a ledger backup, and referenced source manifests and result pointers in place. It validates mapped remote paths over SSH. It never starts training or imports an active queue.

```bash
export GPUJOB_PROGRAM=gpujob5
python3.11 -I -B migrations/from_v4.py --config /path/to/v4-config-copy --ledger /path/to/ledger-backup.sqlite
cat "$HOME/.config/gpujob5/migration-draft/report.json"
python3.11 -I -B migrations/from_v4.py --apply
gpujob5 history --json
```

The input configuration must include machines.json, environments.json, resources.json and projects/*.json. Keep the referenced paths available. Only completed ledger states are accepted. Unrecognized schemas require an offline adaptation. Review the draft and compare commands, env, outputs, working directories, input versions, physical GPU masks and busy policy before running any migrated task. The importer refuses a duplicate draft or conflicting destination. Applying identical files again is safe. Registrations use TOML. Large manifests and history remain machine-readable sidecars. Old history remains separate from numeric IDs.

Legacy checkpoint streaming, publishing and unsupported special protocols are flagged for review. Keep these tasks under their original version until validated equivalents exist. Do not clear review just to allow a run. Legacy paths that were previously reviewed produce an advisory note. Recheck hard-coded absolute paths independently. Validate on synthetic CPU jobs before a production cutover.

4. To preview a cutover after acceptance in one shell, use `alias gpujob=gpujob5`. Reverse with `unalias gpujob`. Automation should call the exact entry point. Keep the old command for old IDs. Avoid having both releases allocate the same GPUs. Do not change a global default until operators choose a migration window.

## Within V5

Drain active work and resolve held jobs. Back up the controller config and work state first. Stop only the matching V5 service. Install with the same name and `--upgrade`, update each node and run tests before resuming submissions.

```bash
gpujob5 service status
gpujob5 service stop
python3.11 install.py --user --name gpujob5 --upgrade
gpujob5 node update worker
gpujob5 service start
gpujob5 doctor
```

The installer retains the previous launcher in the new release directory. Roll back using the previously verified source and the same upgrade commands, including the corresponding node update. If data formats changed, use matching isolated state and preserve newer results. To fall back to V4, stop submitting to V5 and explicitly use the old command. Do not delete either work tree or overwrite history.

## Optional Codex Skill

Copy `skills/gpujob-training` to `~/.agents/skills/gpujob-training` on the controller only. Save any existing Skill first. Check any global instructions for a pinned older command. Confirm the version explicitly during coexistence. Open new sessions in two different projects and test explicit invocation, natural-language GPU status and a read-only plan. Compare job counts before and after. For updates, replace the Skill and references together after CLI verification. For rollback, move the new directory outside the discovery path, restore the previous copy and only restore any related instruction block if you changed it. No model service or Codex login is required to operate GPUJob.
