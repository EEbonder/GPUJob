# GPUJob 5.3.0rc4

GPUJob 为个人科研用户和小型实验室提供轻量级 GPU 任务调度。你可以在当前项目中通过 SSH 提交训练或推理脚本，复用目标 Linux 服务器上的 Python 环境，指定显卡或等待空闲卡。每个作业在一台机器上执行，支持单卡和多卡，无需 root。

远端任务完成后，GPUJob 校验声明的输出并回传至原项目。回传失败时保留远端文件。程序报错时保留日志与退出码，不自动改参数或重跑。

**当前候选版** `5.3.0rc4` · [中文版本记录](CHANGELOG.md) · [升级与回退](docs/upgrade.md) · [版本维护](docs/release.md)

## 直接使用目标机器上的 Python

已安装并能从主机通过 SSH 访问 worker 时，先添加一次节点。在项目中执行下列命令。请将 vlm-train 换为目标端的真实名称。

```bash
gpujob add worker
gpujob env list worker
gpujob plan train.py --on worker:0-3 --env vlm-train
gpujob run train.py --on worker:0-3 --env vlm-train --remember entry
```

也可以直接 `gpujob run train.py --on worker:0-3`。多个候选难以区分时，终端可选一次、记住入口或记住项目。非交互调用请查看 `--json` 返回的候选。现有解释器无需打包或额外映射。默认不安装依赖，版本差异会提示。需要约束时使用 `--strict-env`。指定四卡只控制可见设备，DDP 程序请按项目要求使用启动器。

[第一次跑通](docs/quickstart.zh-CN.md) · [环境选择和错误处理](docs/environments.zh-CN.md)

## 自己操作

已安装 GPUJob 时，在项目目录运行 `gpujob config`。用方向键和回车设置，Esc 返回，q 退出。以下是 SSH 会话中切换中文后的脱敏菜单。数量取决于本机登记。

```text
GPUJob 5.3.0rc4   设置
> Language / 语言          简体中文
  服务器                   已登记 2 项
  Python 环境              已映射 0 项
  公共资源映射             已登记 0 项
  环境变量                 1 项变量
  运行偏好                 快速失败 · 0 s
```

菜单中添加一次节点，确认项目输出目录后退出，在同一目录可用 `gpujob plan train.py --on worker:0` 预检。确认后用 `gpujob run train.py --on worker:0` 提交。指定的节点和显卡需有使用许可。详见[键盘设置和对应命令](docs/guide.zh-CN.md#键盘设置)。

从已校验的**本地源码包**解压目录开始。假设 `worker` 是主机上已有的可信 SSH 别名。需要 Python 3.11+、tmux 和两端的 rsync、findmnt、系统 Python 3.7+。先确保非交互 SSH 可用和主机密钥已验证。

```bash
python3.11 install.py --user
export PATH="$HOME/.local/bin:$PATH"

gpujob discover
gpujob add worker -y
demo=$(mktemp -d "$HOME/gpujob-demo.XXXXXX")
cp examples/hello/hello.py "$demo/"
(cd "$demo" && gpujob run hello.py --on worker:cpu --wait && cat outputs/metrics.json)
```

看到 Hello GPUJob 和 success 即可。`discover` 可省略，`-y` 跳过可选向导。服务器只需添加一次。目录里有同名旧版请先看[升级与迁移](docs/upgrade.md)。完整步骤见[中文手册](docs/guide.zh-CN.md)。

## 一次安装，一个入口

默认根为 `~/.local/share/gpujob`。可在首次安装时用 `python3.11 install.py --user --root "$HOME/tools/gpujob"` 指定独立根。源码可放在根内的 `repo/`。更新只替换 `app/`，没有按版本增长的部署目录。将项目放在工具根之外。已有部署请先查 `gpujob service status` 并阅读[升级与回退](docs/upgrade.md)。

本机普通任务在原始项目执行，文件写入行为由脚本决定。远程任务把声明的输出直接交还主机项目。默认目录是 `outputs/`，可通过 TOML 或 `--out` 声明其他目录。脚本应写入 `GPUJOB_OUTPUT` 或同一个明确的路径。重跑时请指定新目录。不同内容不会覆盖旧文件，冲突时保留远端。`gpujob result 1 --path` 返回项目路径。`--to` 只用于显式导出副本。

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

将本地发行包和 [INSTALL_FOR_AGENT.md](INSTALL_FOR_AGENT.md) 提供给 Agent，复制下面的请求。普通用户不需要安装 Skill。Agent 使用同一套 CLI 和登记。

```text
请阅读此版本的 README 和 INSTALL_FOR_AGENT.md，用当前普通用户权限实际安装、接入和验证 GPUJob 5.3.0rc4。先核对已有入口、版本、配置和活动任务，已有可用配置请复用。

安装来源与版本：[可信 GPUJob-5.3.0rc4 解压目录，或经校验的 wheel 及配套文档]
主服务器 A：[当前主机，或有权限登录的 SSH 别名]
目标服务器 B：[A 上的 SSH 别名，可以填写多个]
专用 SSH 配置：[可留空]
公共文件映射：[每行写 名称 | A 绝对路径 | B别名:目标绝对路径，可留空]
环境映射：[每行写 本机解释器或环境名 | B别名:目标解释器，可留空]
环境策略：[优先已有环境，可填写目标环境名或解释器绝对路径]
构建与传输预算：[默认保守上限，可留空]
项目和原始运行命令：[可留空]
验收许可：[默认仅合成 CPU 示例。若授权 GPU，写明节点、卡池和时长]

请通过标准 CLI 完成发现、服务器登记、可选映射、环境检查、只读预检和获准的隔离验收。不得传整库、改动科研项目和用户环境或发起真实实验。需要新登录授权、系统安装、超预算、覆盖部署时先问。只询问实际缺项。最后给出可复制的命令、实际结果和清理回执、缓存占用、未验证项、回退及卸载方法。
```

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
python3.11 -m pip install --user --no-index --no-deps ./dist/gpujob-5.3.0rc4-py3-none-any.whl
```

Use [the installation guide](INSTALL_FOR_AGENT.md) for a private venv, missing pip, a managed Python installation or an existing command. [Shared inputs and environments](docs/guide.zh-CN.md) · [TOML examples](docs/projects.md) · [Troubleshooting](docs/recovery.md) · [Architecture](docs/design.md) · [Release notes](CHANGELOG.md) · [Release checklist](docs/release.md).

Use trusted scripts and machines. User-level GPU reservations cannot stop other users. A host mapping alone cannot prevent writes by your own application. There is no multi-host training, automatic resumption of model training or dependence on a model API.
