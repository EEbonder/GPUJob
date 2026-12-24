# GPUJob 5.4.0rc1

GPUJob 为个人科研用户和小型实验室提供轻量级 GPU 任务调度。你可以在当前项目中通过 SSH 提交训练或推理脚本，复用目标 Linux 服务器上的 Python 环境，指定显卡或等待空闲卡。每个作业在一台机器上执行，支持单卡和多卡，无需 root。

远端任务完成后，GPUJob 校验声明的输出并回传至原项目。回传失败时保留远端文件。程序报错时保留日志与退出码，不自动改参数或重跑。

**当前候选版** `5.4.0rc1` · [中文版本记录](CHANGELOG.md) · [升级与回退](docs/upgrade.md) · [版本维护](docs/release.md)

## 第一次使用

控制端需要 Linux、Python 3.11+ 和 tmux，两端需要 rsync、findmnt 和系统 Python 3.7+。先确认控制端能用已有 SSH 别名登录目标机，已核实主机密钥。使用普通用户安装，训练环境单独选择。

在已校验的源码包解压目录执行。`init` 选择两端独立的新工作目录，目标节点取名 `worker`。`config` 选「当前项目 → 启动向导 → worker → CPU」，选择汇总预览并保存。可在 Python 环境中填目标机的 `/usr/bin/python3`。本示例不需要 GPU 或第三方 Python 包。

```bash
python3.11 install.py --user
export PATH="$HOME/.local/bin:$PATH"
gpujob --version
gpujob init
demo=$(mktemp -d "$HOME/gpujob-demo.XXXXXX")
cp examples/hello/hello.py "$demo/"
cd "$demo"
gpujob config
gpujob plan hello.py
gpujob run hello.py --wait
cat outputs/metrics.json
```

查看文件中的 `Hello GPUJob`、目标主机名和 `gpus: 0`。若 HOME 在系统盘，请在引导中选挂载数据盘下本人可写的父目录，专用子目录由工具创建。先有旧版请按[升级说明](docs/upgrade.md)操作。

## 在自己的项目里

`cd` 到项目，`gpujob config` 选择「当前项目」。将节点、卡数、解释器和模型绑定保存在项目外。可以为 `infer.py` 另选环境或卡数。默认不用编辑文件。打开 `gpujob config get --entry train.py --json` 可查来源。

无配置直接在终端输入 `gpujob run train.py` 且缺目标时，可当场设置。保存后默认回车仅保存，选「继续执行本次任务」才会重新预检并提交。条件已齐的 `run` 会直接提交，单纯检查请用 `plan`。

[第一次跑通](docs/quickstart.zh-CN.md) · [中文配置说明](docs/guide.zh-CN.md) · [English setup and profiles](docs/projects.md) · [Python 环境](docs/environments.zh-CN.md)

## 一次安装，一个入口

默认根为 `~/.local/share/gpujob`。可在首次安装时用 `python3.11 install.py --user --root "$HOME/tools/gpujob"` 指定独立根。源码可放在根内的 `repo/`。更新只替换 `app/`，没有按版本增长的部署目录。将项目放在工具根之外。已有部署请先查 `gpujob service status` 并阅读[升级与回退](docs/upgrade.md)。

本机普通任务在原始项目执行，文件写入行为由脚本决定。远程任务把声明的输出直接交还主机项目。默认目录是 `outputs/`，可通过当前项目设置或 `--out` 声明其他目录。脚本应写入 `GPUJOB_OUTPUT` 或同一个明确的路径。重跑时请指定新目录。不同内容不会覆盖旧文件，冲突时保留远端。`gpujob result 1 --path` 返回项目路径。`--to` 只用于显式导出副本。

```bash
gpujob --version
gpujob servers
gpujob status
gpujob plan train.py --on worker:auto:4
gpujob run train.py --on worker:auto:4
gpujob jobs
gpujob logs 1 -f
gpujob result 1
gpujob history
```

## 让 Agent 操作

将发行包与 [Agent 安装指引和请求模板](INSTALL_FOR_AGENT.md) 交给 Agent。设置和提交分别授权。普通用户可独立使用全部命令。

## 日常使用

```bash
gpujob status
gpujob plan train.py --on worker:auto:4
gpujob run train.py --on worker:0-3 -- --epochs 5
gpujob run infer.py --on worker:4 --include checkpoints/best.pt -- --weights checkpoints/best.pt
gpujob jobs
gpujob logs 1 -f
gpujob result 1 --path
```

`worker:4` 指第 4 号物理卡，`worker:auto:4` 指同一节点任选四张，不足就等。多进程 DDP 脚本显式加 `--launcher torchrun`。默认回收 outputs 或 `GPUJOB_OUTPUT`。未知产物、空目录和校验失败会保留工作区。目标环境需有实际依赖。

两端已有相同输入时可以一次登记。只绑定根路径，按本次依赖核对内容。

```bash
gpujob map add photos /data/photos worker:/mnt/photos
gpujob run infer.py --on worker:1 -- --image /data/photos/a.jpg
```

## Installation and advanced use

Use a verified **local** release. No public package is assumed. From the directory containing dist, with an available user site and pip, use

```bash
python3.11 -m pip install --user --no-index --no-deps ./dist/gpujob-5.4.0rc1-py3-none-any.whl
```

Use [the installation guide](INSTALL_FOR_AGENT.md) for a private venv, missing pip, a managed Python installation or an existing command. [Shared inputs and environments](docs/guide.zh-CN.md) · [TOML examples](docs/projects.md) · [Troubleshooting](docs/recovery.md) · [Architecture](docs/design.md) · [Release notes](CHANGELOG.md) · [Release checklist](docs/release.md).

Use trusted scripts and machines. User-level GPU reservations cannot stop other users. A host mapping alone cannot prevent writes by your own application. There is no multi-host training, automatic resumption of model training or dependence on a model API.
