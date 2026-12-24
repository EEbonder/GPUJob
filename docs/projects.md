# Projects and common inputs

## Set up without writing TOML

Install the verified source with `python3.11 install.py --user`. Put `~/.local/bin` on PATH. Run `gpujob init`, confirm a dedicated work directory, select a trusted SSH alias and confirm the remote directory. Review the summary. Choose an existing writable parent on a mounted volume. System disks require explicit opt-in. Run init again to continue with missing steps. Do not reinitialize an existing node.

From your project run `gpujob config`. Choose Current project, a node, and CPU or GPUs. Set the timeout, output paths and optional model binding. A previous Python choice can be reused. Press `?` for context. Preview the draft, check a plan, then save. Only an explicit run may submit. Quick setup during run defaults to save only. If disconnected after continuing, query `gpujob jobs --key KEY` before retrying.

```bash
gpujob config apply --on worker:auto:1 --busy queue --timeout 20m --plan train.py --json
gpujob config apply --on worker:auto:1 --busy queue --timeout 20m
gpujob config apply --entry infer.py --on worker:cpu
gpujob config get --entry train.py --json
gpujob plan train.py --on worker:0,2 --json
```

`--plan SCRIPT` and `--preview` leave the profile unchanged. To bind a registered model, add `--bind MODEL=weights`. For programs that accept a flag, add `--arg=--model-dir --arg='{resource.MODEL}'`. An existing directory mapping can be bound with `--bind DATA=map:samples`. Directory reachability alone says nothing about identical contents. Check the plan and use strict manifest validation where needed.

Overrides are private to the canonical project path. Existing external project registration selects the base ahead of a project file. Each field uses CLI, then entry, then project, then applicable memory or user defaults. Within a scope private overrides win. Lists and binding tables replace previous values. Inspect `sources`, `field_files`, `revision` and `shadowed`. Use `--expect REV` when saving after review. `config apply --clear timeout` restores inheritance. `config reset --entry infer.py` removes that script's overrides. Without an entry, reset removes all private profile overrides for this project. Use `--write-project` only for initial export to a new project file. Handwritten files stay intact.

## Mapped files

Use `gpujob map add samples /local/data worker:/peer/data` once. File arguments such as `--image /local/data/a.jpg` can then be translated by hash. See [the subset example](../examples/subset/README.md) for mixed direct and private inputs. The versioned resource mechanism below remains available for named, immutable manifests. Environment variables or project profiles can select a registered interpreter. A project without a mapping can use an active portable virtual environment or an offline target rebuild.

Run from a project root. GPUJob searches upward for a registered source or a single gpujob.toml (also .gpujob.toml), stopping at the Git boundary. With no match the current directory is the root. Pass the script path relative to the current directory. The default execution directory is the snapshot root.

## Share existing files or send once

On the controller, start from the repository root. This exercise creates one small local directory per input. First arrange an existing directory on the worker containing exactly the same sample.txt. The optional setup below creates a new temporary fixture in the remote home. It never overwrites another directory. The new fixture stays in place for future jobs.

```bash
fixtures=$(mktemp -d "$HOME/gpujob-fixtures.XXXXXXXX")
mkdir "$fixtures/samples" "$fixtures/weights"
printf 'example\n' > "$fixtures/samples/sample.txt"
printf 'weight\n' > "$fixtures/weights/weight.txt"
remote=$(ssh worker 'd=$(mktemp -d "$HOME/gpujob-fixture.XXXXXXXX") && printf "example\n" > "$d/sample.txt" && printf "%s" "$d"')
gpujob resource add samples --local "$fixtures/samples" --node "worker=$remote"
gpujob resource add weights --local "$fixtures/weights"
gpujob resource push weights --to worker
cd examples/shared
gpujob plan read.py --on worker:cpu --verify strict
gpujob run read.py --on worker:cpu --wait
cat "$(gpujob result --last --path)/metrics.json"
```

`resource add` records a versioned SHA-256 manifest and verifies all listed paths. For large directories supply `--manifest /path/to/manifest.json` with a JSON object mapping each relative file name to `[size_in_bytes, sha256_hex]`. This limits verification to the selected files. A resource reference exposes a directory, not a filesystem access boundary. Use read-only permissions when required. A changed version needs a new resource name. A push goes into GPUJob's own content directory. No push overwrites an existing node mapping.

## Example external TOML

```toml
name = "example"
env = "torch"
on = "worker:auto:2"
on_busy = "queue"
outputs = ["exp_v2"]
required = ["exp_v2/metrics.json"]
requires = ["torch"]
timeout = 3600
peak_mib = 2048
reserve_gib = 10

[resources]
DATA_ROOT = "samples"
MODEL_ROOT = "weights"

[scripts."train.py"]
launcher = "torchrun"

[tasks.evaluate]
command = ["python", "-m", "package.eval", "--input", "{resource.DATA_ROOT}", "--output", "{output}"]

[tasks.evaluate.inputs.extra]
path = "/absolute/path/to/single-file"
```

Each task can replace project fields. Arrays and mappings are replaced as units. An explicit `--out` replaces the output directories. Keep required files aligned with those directories. Use `include = ["checkpoints/best.pt"]` for a persistent input exception, or `only = ["src", "train.py"]` to narrow discovery. Exclusions still apply to `only`. `--include` adds to the profile, even for an ignored directory. Inputs and outputs must be disjoint. A task's external file maps to `{input.extra}`. For a directory, all its regular files are staged. Prefer shared resources for repeated use. Use `[vars]` for nonsecret string variables.

```bash
gpujob project list
gpujob project add example --config "$HOME/profiles/example.toml" --source "$PWD"
gpujob project show example
gpujob plan example/evaluate --on worker:0
gpujob run example/evaluate --on worker:0
```

`project remove example` moves the external registration into the controller's removed directory. It leaves the project and its results intact. Do not duplicate the same source across registrations.

## Synchronization and launchers

Ignore common outputs, datasets, caches, virtual environments and heavyweight file extensions by default. Additional `.gpujobignore` lines use case-sensitive shell patterns against a basename or a root-relative path if the line contains a slash. Blank lines and lines starting with # are ignored. There are no Git negation rules. Directory matches prune the subtree. Examples

```text
experiments/
*.tmp
artifacts/*.txt
```

GPUJob skips symlinks by default and rejects explicit links, escapes and common secret filenames. Text inside ordinary files is not scanned for credentials. Never put secrets into arguments or config. Small non-explicit code files may be cached by content. Explicit weights are sent for each job. Registration or a managed resource version avoids that cost.

```bash
gpujob run train.py --on worker:0,2 --launcher torchrun --env torch -- --steps 10
gpujob run --on worker:0,2 --env torch -- accelerate launch --num_processes '{gpus}' --main_process_port '{port}' train.py
gpujob run --on worker:0,2 --env torch -- deepspeed --master_port '{port}' train.py
gpujob run --on worker:cpu -- bash -c 'printf "%s\n" "$MASTER_PORT" > "$GPUJOB_OUTPUT/port.txt"'
```

Install and configure third-party launchers on the target first. Verify that their own single-node configuration honors CUDA visibility. These are argv examples. GPUJob never auto-selects a launcher based on a previous job. Plain `python` and `python3` in argv resolve to the selected interpreter. Placeholder substitution supports `{python}`, `{gpus}`, `{port}`, `{code}`, `{output}`, `{tmp}`, `{cache}`, `{job_id}`, `{resource.NAME}` and `{input.name}`. Use a shell explicitly for shell syntax. Keep arguments quoted at the submitting shell.

Physical IDs are mapped to CUDA UUIDs. A job on devices 2 and 5 typically sees logical 0 and 1. The environment includes `CUDA_VISIBLE_DEVICES`, `GPUJOB_NGPUS`, `GPUJOB_CARDS`, `MASTER_PORT`, `MASTER_ADDR`, `GPUJOB_OUTPUT` and `GPUJOB_ID` (internal workspace identifier). HOME and caches are private to the job. Credentials, the submitting shell and its active Python environment are not copied. Set needed nonsecret variables explicitly.
