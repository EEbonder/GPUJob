---
name: gpujob-training
description: Install and use GPUJob 5.1 for GPU status, remote Python training and inference, SSH node onboarding, shared files, environment migration, job monitoring, recovery and collection. 用于查卡、选空闲卡、按卡号训练推理、公共资源映射、环境迁移及作业管理。查询、讨论、预检不授权提交。
---

# GPUJob 5.1

1. 按用户和项目约定核实入口。下文用 `gpujob` 表示已确认的 5.1 命令。并行试用可指定 `gpujob51`，先核对 `--version`，绝不要把旧作业交给新队列。安装或接入服务器时读 [接入](references/profiles.md)。
2. 只查状态时只调用该入口的 `status --json`，按节点报告空闲物理卡、预留和不可达。不要提交、登记、构建或自动修复。只预检使用 `plan --json`，明确哪些准备尚未完成。
3. 运行前查看当前路径、项目根、AGENTS.md、README、入口、参数、已有环境、输入与输出。一次性运行直接给脚本或完整命令，不要求用户写 TOML。已有登记用 `project list --json`、`project show NAME --json` 核实并复用。须持久登记时遵循 [配置约定](references/profiles.md)，只在授权范围写外部配置。
4. “在 A100 上任选四张空闲卡”用 `--on a100:auto:4`，允许不连续，不足时原机排队。指定 0–3 用 `a100:0-3`。只有明确允许任意一台机器才用 `auto:4`。单个任务不跨机拼卡。按项目真实约定决定是否加 torchrun，不推断训练参数或改写业务脚本。
5. 先核实 map、env、plan 的资源、依赖、预算、执行命令和告警。缺模型身份、训练入口、实验设置或超出许可时只问缺项。授权明确且条件齐备才以相同参数 `run`，用唯一 `--key` 避免重发，保存数字 ID。不要自行编写 SSH 同步、环境迁移、选卡或清理服务。
6. 长任务交给 GPUJob。按 [命令与恢复](references/operations.md) 核对真实分配、退出码、结果文件、回执和清理。区分排队、环境准备、训练、回收和未核实状态。调度恢复不得代替训练脚本的断点续训。
