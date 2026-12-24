# 安装与接入 GPUJob 5.4.0rc1

请先阅读 [README](README.md) 和本文件，核对来源及随附校验值。使用现有用户权限。只访问指定节点及已授权项目，禁止修改系统服务、用户组、SSH 信任或既有环境。

## 先查后装

检查 `command -v gpujob`、`gpujob --version`、`python3 -V` 及 `command -v ssh tmux rsync findmnt`。控制端需要 Python 3.11+ 和 sqlite3。两端需要 Linux /proc、/usr/bin/python3 ≥3.7、/usr/bin/rsync 和 findmnt，GPU 作业需要可用的 nvidia-smi。先检查数据盘和 `df -hi`。已有可用版本应直接复用。版本冲突先核对 [升级说明](docs/upgrade.md)。

优先使用已核验的源码和独立工具根。以下示例在源码目录执行。

```bash
python3.11 install.py --user --root "$HOME/tools/gpujob"
export PATH="$HOME/.local/bin:$PATH"
command -v gpujob
gpujob --version
```

控制端解释器需要长期可用。不要修改系统 Python、用户登录文件或覆盖已有命令。已有并行队列应先按升级文档核对工作根、身份、未回收文件和历史 ID。安装器不会自动收编旧目录。离线 wheel 可供独立 venv 使用，其入口、配置及升级由调用方自行管理。不要与源码安装混用。

## 项目设置

`gpujob config apply --on worker:auto:1 --busy queue --timeout 20m --plan train.py --json` 只预检草稿。核对 revision、输入、命令和接收路径。有持久设置授权才将 `--plan train.py` 换为 `--expect REV` 写入外部覆盖。`saved` 只表示已保存。`run` 需要独立授权，回执不清时用 `gpujob jobs --key KEY --json` 查账，禁止换键重复提交。详见[配置规则](docs/projects.md)。

## 接入及授权

`gpujob config` 是人工设置入口。自动化直接使用 `gpujob config --json` 获取脱敏本地摘要。运行前查 `gpujob config get --entry train.py --json` 和 `plan --json`。仅在有明确配置修改许可时使用 `gpujob config set on_busy queue --json` 等完整命令。禁止代按键、写入秘密、把安装授权当作运行或环境构建授权。节点、解释器、数据映射沿用 add、env、map。

1. `gpujob discover --json` 只枚举明确别名，必要时加 `--ssh-config`。只对获准的单个目标执行 `discover --check worker`。主机未知、登录受阻时交由用户核实，不代办授权。
2. 先查 `gpujob init --json` 和 `servers`。全新安装先用 `gpujob init --probe --json` 核实候选，再用 `gpujob init --work /mounted/personal/new-work --identity ID --json`。远端探测追加 `--ssh worker`，用远端 identity 执行 `gpujob add worker --work /mounted/personal/new-peer --identity ID -y`。已有工作根跳过初始化。独立 SSH 别名可用 `--ssh`，配置用 `--ssh-config`。数据卷使用 `--local-work`、`--work` 指向两端各自专属的新目录，本地参数仅首次初始化时生效。
3. 按[环境指南](docs/environments.zh-CN.md)使用 `gpujob env list worker --json` 和 `gpujob env info worker NAME --json`，用户指定环境优先。检查 `plan --json` 的 data.environment。歧义通过 data.candidates 澄清，不自动改变选择。`env sync` 默认预览，仅在获准后用 `--apply`。进程启动后按 `show` 和日志报告原始错误，不调参或重启。`gpujob map list` 和 `gpujob env list` 查重复项。仅为用户指定的资源添加映射。没有提供映射时跳过。检查 `env inspect`、`plan ... --json` 中的来源、预算和未完成准备。构建仅使用已授权的锁定本地包与本地可信镜像。不得用其他版本替代。
4. 在本地发行包的 examples/hello 目录，`gpujob plan hello.py --on worker:cpu --json`，获得合成测试授权后 `gpujob run hello.py --on worker:cpu --wait`。复核 `show ID --json`、`result ID --path`、metrics.json、receipt 和 clean。若重发使用同一请求的唯一 `--key`。不得以验收为由运行真实实验。
5. 仅在需要时安装 [Skill](skills/gpujob-training/SKILL.md)。先备份已有同名目录。用户级目录为 `~/.agents/skills/gpujob-training`，也可在隔离示例仓库的 `.agents/skills/` 验证。不要覆盖用户已有 Skill 和全局规则。启动两个新会话，分别测试自然语言查询及显式预检，比较 `jobs --all --json` 数量。升级须连同 references 一起验证。卸载时移出自己创建的目录，恢复旧副本。
6. 返回实际命令、入口、版本、占用、证据、限制和 [回退方式](docs/upgrade.md)。不要输出凭据、完整私有环境清单或原始实验内容。

## 可复制模板

```text
请阅读此版本的 README 和 INSTALL_FOR_AGENT.md，用当前普通用户权限实际安装、接入和验证 GPUJob 5.4.0rc1。先核对已有入口、版本、配置和活动任务，已有可用配置请复用。

安装来源与版本：[可信 GPUJob-5.4.0rc1 解压目录，或经校验的 wheel 及配套文档]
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

## 验收

用工具根之外的隔离项目运行 examples/hello。核实 `gpujob result --last --path` 在项目内，metrics.json 可直接读取，并核对 `show ID --json` 的退出码和 clean。远端与本机需分别验证。不要用正式训练验收安装。跨版本历史先查 `gpujob history --json`。Skill 只复制 `skills/gpujob-training` 到用户级 `~/.agents/skills/`，先备份同名目录。
