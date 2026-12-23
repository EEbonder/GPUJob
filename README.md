# GPUJob

Run a script on one Linux GPU server from another. Pick exact devices or wait for any N free GPUs on one node. A per-user scheduler handles SSH, transfer, logs, result verification and cleanup. No root access, external database or AI assistant is required.

**Release candidate · single-node execution · trusted machines and programs.** [中文使用手册](docs/guide.zh-CN.md) · [Recovery](docs/recovery.md) · [Design](docs/design.md) · [Upgrades](docs/upgrade.md)

```bash
gpujob status
gpujob run train.py --on worker:auto:4
gpujob logs 1 -f
gpujob result 1
```

The example above exposes four GPUs. Add `--launcher torchrun` if the script expects one process per GPU. A Python program must implement multi-GPU training itself. GPUJob never edits your program.

## First run on two machines

Use a Linux controller with Python 3.11+, tmux, SQLite support, SSH and rsync. Both hosts need `/usr/bin/python3` (3.7+), `/usr/bin/rsync`, findmnt and a normal Linux /proc. GPU jobs need nvidia-smi and the correct training environment on that node. Your controller's Python environment is never copied between architectures.

1. Configure an SSH alias named `worker` that logs into the intended account, verify its host key independently and enable non-interactive authentication. Check that the intended data disks are mounted.
2. Unpack the project. Run these commands from its top-level directory. They use new directories under each user's home. For real workloads choose a new private directory on a data volume with an existing parent. Default free-space reserve is 8 GiB plus the job budget and inputs.

```bash
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes worker 'hostname; command -v python3 rsync findmnt'
python3.11 install.py --user
export PATH="$HOME/.local/bin:$PATH"
gpujob init --name main --work "$HOME/gpujob-work"
gpujob node add worker --work '~/gpujob-work'
gpujob doctor
cd examples/hello
gpujob run --on worker:cpu --wait
cat "$(gpujob result --last --path)/metrics.json"
```

The CPU smoke test uses the same remote execution and return path as a GPU job. Expect a message, a remote hostname, zero GPUs and a rendezvous port. If a node has no GPU runtime, use `:cpu`. With a separately configured SSH alias, pass `--ssh my-alias` to `node add`. A dedicated SSH config can be passed as `--ssh-config "$HOME/.ssh/config"`.

## Real GPU smoke test

Run only on permitted devices. Replace both Python paths with existing compatible PyTorch environments. From `examples/hello` continue with

```bash
gpujob env add torch --local /path/to/local/python --node worker=/path/to/remote/python
cd ../pytorch-ddp
gpujob plan train.py --on worker:auto:2
gpujob run train.py --on worker:auto:2 --busy fail --wait
cat "$(gpujob result --last --path)"/rank-*.json
```

This example declares torchrun for train.py only. It checks gradient averaging, parameter equality and NCCL collectives for five tiny SGD steps. The timeout is 90 seconds. Ordinary submissions return a numeric ID immediately. `--wait` follows until completion. Exiting the client leaves the scheduler in charge.

## Everyday commands

| Goal | Command |
|---|---|
| Specific physical GPUs | `gpujob run train.py --on worker:0-3` |
| Any four on worker, queue if busy | `gpujob run train.py --on worker:auto:4` |
| Any one node, four GPUs | `gpujob run train.py --on auto:4 --prefer worker` |
| Local GPUs | `gpujob run train.py --on main:0,2` |
| One ignored input and a custom output | `gpujob run infer.py --on worker:2 --include checkpoints/best.pt --out exp_v2 -- --weights checkpoints/best.pt --output exp_v2` |
| Full command | `gpujob run --on worker:1 --env torch -- python -m my_package.infer --batch 8` |
| Inspect / cancel | `gpujob jobs`, `gpujob show 1`, `gpujob cancel 1` |
| Export to a new directory | `gpujob result 1 --to ./export-1` |
| Read-only automation | `gpujob plan train.py --on worker:auto:4 --json` |

The working directory is an isolated snapshot. Write results under `outputs/` or `$GPUJOB_OUTPUT`. `--out` changes the collection contract and first-output variable. It cannot change a script's hard-coded destination. Empty or undeclared work files stop automatic cleanup. Read [recovery](docs/recovery.md) before accepting an empty result.

## Configuration in three steps

1. Use a direct script with no project file. Default target is local CPU and default Python is the node's system interpreter. A `.sh` script uses Bash. Options after `--` go to your program.
2. Add `gpujob.toml` for per-project settings or register an external profile with `gpujob project add demo --source "$PWD" --config /path/to/profile.toml`. The controller stores a copy under `~/.config/gpujob/projects`. External profiles take precedence at the same root.
3. Add named commands and shared resources as needed. See [resources, inputs and launchers](docs/projects.md). Environment variables and argv placeholders avoid hard-coded host paths.

```toml
env = "torch"
outputs = ["outputs"]

[scripts."train.py"]
launcher = "torchrun"
```

The controller uses user-level reservations. Other users, scripts that override device visibility, and host shutdowns remain outside its control. Use the site's scheduler if required. Review the source list and secrets before submitting trusted code. No filesystem sandbox is supplied.

## Verification

From the repository root, `python3.11 -I -B tests/test_core.py` runs isolated tests. After setup, `python3.11 -I -B tests/smoke.py worker` creates five synthetic CPU jobs including an intentional failure and two retained outputs that it recovers. Set `--bin` for a side-by-side install. Keep the job records for inspection. The [optional Skill](skills/gpujob-training/SKILL.md) is separate from execution. See [release preparation](docs/release.md) for licensing and publication checks.
