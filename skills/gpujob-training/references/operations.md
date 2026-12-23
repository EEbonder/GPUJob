# V5 操作与恢复

旧版并行部署时先查本机的 `~/.local/share/gpujob5/legacy-help/SKILL.md` 及同目录 references（若存在），按原协议操作。下列 `gpujob` 表示已核实的 V5 入口。先确认节点别名和可用设备，遵守资源许可。每次仅使用一台物理机。

```bash
gpujob status -v --json
gpujob plan train.py --on a100:auto:4 --launcher torchrun --env torch --json
gpujob run train.py --on a100:auto:4 --launcher torchrun --env torch --busy queue --json
gpujob run infer.py --on a100:2 --include checkpoints/best.pt --out exp_v2 -- --weights checkpoints/best.pt --output exp_v2
gpujob run --on a800:0-2 --env torch -- python -m package.train --epochs 2
gpujob jobs --json
gpujob show 7 --json
gpujob logs 7 -f
gpujob wait 7 --timeout 120 --json
gpujob result 7 --json
gpujob result 7 --to ./new-export
```

- `--` 后参数按 argv 传入。环境中有 `GPUJOB_NGPUS`、`GPUJOB_CARDS`、`MASTER_PORT`、`GPUJOB_OUTPUT`。用 `'{gpus}'` 和 `'{port}'` 向启动器传参，避免控制端提前展开变量。按物理卡申请，进程内按可见卡从 0 编号。不要把候选卡号固定到配置。
- `plan` 或 `run --dry-run` 只预检。JSON 的 `ok` 表示操作结果。轮询 `show` 还要核实 `data.state`，候选看 `summary`，实际看 `physical`、`ended.start`。获取日志使用 `logs --json` 或 `logs -f --json`。提交响应不确定时先查 `jobs`。可用同一请求的唯一 `--key` 去重。
- 仅在明确请求时 `gpujob cancel 7`。随后 `show` 核对终态。调度器重连用 `gpujob recover`，单个保留任务排除原因后用 `gpujob recover 7` 或 `gpujob collect 7`。`interrupted` 先调查，禁止重复启动。训练断点续训必须有训练程序支持和明确的检查点。
- `EXTRA` 核对路径后 `gpujob recover 7 --add unexpected.pt`。`EMPTY` 先检查日志和保存位置，得到用户认可后才可 `gpujob recover 7 --accept-empty`。单独导出用 `gpujob rescue 7 files/unexpected.pt --to ./rescue-7`，保留原件。挂载、校验、分片、所有权或身份异常不可强制跳过。禁止手删或根据 PID 猜测并杀进程。
- 完成核对 `ended.exit_code`、`archive`、`receipt`、`clean.state` 和实验指标。`clean.state=absent` 只指本次工作区。旧版历史用 `gpujob history --json` 查看迁移索引，原详情在旧版。升级时同步替换本目录，使用新会话在两个项目运行只读预检。卸载时将本目录移出 skills 搜索路径，并只撤销本人创建的关联引导。
