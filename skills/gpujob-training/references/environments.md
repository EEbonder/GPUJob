# 目标 Python

1. `gpujob env list --json` 查旧逻辑别名。`gpujob env list worker --json` 查节点候选，必要时 `gpujob env refresh worker --json`。`gpujob env info worker NAME --json` 只验证单项。worker 换成实际节点。不要另写 SSH 搜索或安装脚本。
2. 按任务约定检查入口、原始启动方式和显式约束。`gpujob env match worker --entry train.py --json` 查自动匹配。`gpujob env diff worker NAME --entry train.py --json` 比较指定对象。
3. `gpujob plan train.py --on worker:auto:2 --env NAME --json`。用户指定的已有环境优先。重名用 `name:NAME`、`alias:NAME` 或目标绝对解释器。查看 data.environment 中的 origin、python、target、level、missing、framework_diff、upload_bytes、ready。没有明确选择时先省略 --env。歧义时读取 error.code、error.next 和 data.candidates，向用户展示必要路径和关键差异，不模拟菜单。计划不得保存选择。
4. 普通模式报告包差异，严格复现才加 `--strict-env`。不把静态 CUDA 元数据解释为真实 GPU 可用。获得运行授权后用原参数提交，例如 `gpujob run train.py --on worker:auto:2 --env NAME --key REQUEST_ID --json`。只有用户希望记住时才加 `--remember entry` 或 `--remember project`。单独更改入口记忆用 `gpujob env remember worker NAME --entry train.py`，清除用 `gpujob env forget worker --entry train.py`。去掉 --entry 为项目范围。
5. ENV_CHANGED 先核对旧任务和解释器，不能自动换环境或重发。若确需准备且有离线条件，`gpujob env sync worker --env-mode rebuild --json` 仅预览。报告位置、预算、峰值、缓存和网络，明确授权后才加 `--apply`。作业内准备需显式模式与 `--allow-prepare`。现有科研环境保持只读。不替用户修业务代码或启动历史实验。

设置菜单中的 Python 环境与业务环境变量相互独立。前者通过 env 接口管理，后者通过 `config get --json` 查看。选择或记忆解释器不代表允许安装包或提交任务。
