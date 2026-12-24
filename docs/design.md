# Architecture and limits

## 5.1 additions

The controller now separates alias enumeration (cluster.py), SHA-256 file resolution (mappings.py) and environment policy (environments.py). A worker companion (agentops.py) probes native interpreters, prepares private venvs and checks remote files. Both the controller and the worker support ordinary users. No separate dispatcher is added. A queued request may pass through preparing without GPU reservations. Environment publications have a verified content marker. Tool-owned cache removal checks references. Plans include schema 1, estimated logical payloads and unknowns. See [the current manual](guide.zh-CN.md) for caveats.

- `cli.py` exposes human and JSON responses. `project.py` resolves a script, raw argv or a named task, freezes selection rules and chooses a node.
- `config.py` manages the private TOML registry and uses OpenSSH with pinned host keys, no agent forwarding and no interactive fallback. A Python worker is installed under the remote user's home. Transfer uses rsync over SSH with explicit NUL-separated file lists and partial files.
- `scheduler.py` records requests in a single SQLite ledger and atomic per-job files. It serializes allocation with flock and polls at most five operations concurrently. A dedicated tmux session survives a disconnected client. `worker.py` runs independently of SSH, checks the mount, marker, host, UID, file digests and GPU UUIDs. A detached supervisor monitors children and releases file locks on process exit. No worker database or permanent remote server is needed.
- The source installer creates one replaceable app, bin, config, logs and backups under a chosen root. A separate Git checkout may live in repo. Runtime holds the SQLite queue, submissions, receipts, locks, verified caches and temporary job folders.
- Native local jobs run in the original project after a file identity check. Remote submissions freeze selected inputs. Successful delivery removes verified staging copies. Explicit containers use isolated input trees.
- Normal planning checks mapped directories and mounts. Strict planning rehashes the manifest without updating the verification cache. Launch verifies new or changed inputs. Quick verification reuses prior hashes when device, inode, size, mtime and ctime match. Strict launch rehashes every listed file. External resource roots are never cleanup targets. GPUJob itself never writes to mapped originals. A trusted job has the invoking user's permissions.
- delivery.py keeps outputs at the original project or declared absolute destination. Transfer to a private partial directory on the destination volume, verify size and SHA-256, then use renameat2 with RENAME_NOREPLACE. Recheck delivered files and the remote inventory before cleanup. Only logs, metadata and paths stay under receipts. Local scripts retain normal write permissions. Remote writes outside the managed workspace cannot be tracked.
- A worker uses its host boot ID, process birth time and a job-specific owner binding. A stale proof cannot authorize a restart. The controller can resume scheduling and transfer after `gpujob recover`. When the controller machine is down, a remote worker can continue. If the execution machine reboots, training stops. There is no boot service and no automatic checkpoint resume.
- GPUJob is cooperative. An idle device has no observed compute processes, at most 64 MiB used, zero reported utilization and passes device health checks. Two launch-time samples and advisory per-device locks reduce collisions. Sustained foreign compute, device changes or telemetry loss trigger shutdown of the supervised job. This is neither an OS-level reservation nor isolation from arbitrary programs. No MIG scheduling, multi-host training, privileged services or cluster integration. A port is selected by binding an ephemeral socket and holding a cooperative lock. An unrelated process can still win the bind race.

## Agent interface

Place `--json` before the program argument separator. Successful responses contain `ok=true` and `data`. Errors include `error.code`, `error.message` and `error.next`. A status query can succeed while the job itself failed. Check `data.state`. `logs --json` streams records with id, state and log. CLI exit codes include 2 for usage or validation, 3 for immediate busy or space checks, 4 for link or node problems and 5 for a non-successful wait. `--key` deduplicates a request with the same computed input fingerprint (including file metadata). It does not provide global exactly-once semantics.

`show ID --json` carries the event timeline, planned and actual command, assignment, timing, transfer statistics, termination, receipt and cleanup if available. Byte counters represent selected file sizes. rsync protocol statistics are separate. No synthetic estimate is substituted for missing timings.

## Native environment resolution

The client freezes activation and project constraints once. requirements.py reads bounded local manifests and direct imports. envscan.py inventories trusted locations without executing candidates. Only the selected interpreter runs a small isolated probe. selection.py resolves explicit requests, saved choices, mappings and viable existing environments. Plans never save choices. Submission records eligible nodes and their interpreter fingerprints. The scheduler checks them again and the worker verifies the selected interpreter before starting the child. An explicit preparation recipe is handled separately before GPU reservation. No framework import, device computation, user script execution or online resolver is needed for discovery.

The monitor retains combined and separate streams for new jobs. Cross-stream ordering depends on buffering. Exit status and transport or collection errors remain distinct. A non-zero process exit does not trigger automatic repair or a new invocation.

## 设置界面的维护入口

以忙时策略为例，`cli.run_cli` 在工作根检查之前分派 `config`，`preferences.command` 只为交互终端延迟导入 `tui`。`terminal.Menu` 负责方向键、过滤、数字模式和回显。`tui.setting` 把选择交给 `preferences.change`，与 `config set on_busy` 共用同一校验、登记锁和 `config.save_toml`。增加或调整文字请改 `messages.TEXT` 中成对的英文和中文。

`project.locate` 识别项目，`preferences.effective` 为界面和 `project.build` 解析优先级。`scheduler.submit` 冻结策略，`allocate` 使用已保存的 busy。服务不会因之后编辑偏好改变已受理任务。执行端只接收解析后的运行参数，不导入终端组件。

排查时对比 `config --json`、`config get --entry train.py --json`、`plan train.py --json` 的来源字段。保存失败时检查用户配置根、preferences.toml、register.lock 和文件权限，冲突时重开核对。不要删除锁或手动清空文件。执行 `python3.11 -B -m unittest discover -s tests -p test_settings.py`，再在 80×24 与 TERM=dumb 下手动改值、取消并重开。


## Configuration path

`cli.py` routes non-interactive calls to `preferences.command`. `onboarding.py` and `project_menu.py` share `terminal.py` with `tui.py`. Edit bilingual labels in `messages.py`. Work-root probes and checked creation are in `worker.py`, invoked by `cluster.py`. `profiles.py` defines fields, locates the root, validates a draft and saves a private overlay with the existing lock and atomic TOML writer. `project.resolve/build` and `preferences.effective` resolve actual values. Preview calls the normal scheduler planner with an in-memory draft. Only `cli.submit_run` can continue a quick setup. See `tests/test_onboarding.py` and the existing CLI, terminal and scheduler suites.
