# 安装与接入 GPUJob 5.1.0rc1

请先阅读 [README](README.md) 和本文件，核对来源及随附校验值。使用现有用户权限。只访问指定节点及已授权项目，禁止修改系统服务、用户组、SSH 信任或既有环境。

## 先查后装

检查 `command -v gpujob`、`gpujob --version`、`python3 -V` 及 `command -v ssh tmux rsync findmnt`。控制端需要 Python 3.11+ 和 sqlite3。两端需要 Linux /proc、/usr/bin/python3 ≥3.7、/usr/bin/rsync 和 findmnt，GPU 作业需要可用的 nvidia-smi。先检查数据盘和 `df -hi`。已有可用版本应直接复用。版本冲突先核对 [升级说明](docs/upgrade.md)。

下面三种方式任选一种。将 python3.11 替换为实际满足条件的解释器。工作目录为含 dist 的交付目录。

```bash
# 有 pip 和 venv 时优先私有安装，运行时无需激活管理 venv
python3.11 -m venv "$HOME/.local/share/gpujob-cli-51"
"$HOME/.local/share/gpujob-cli-51/bin/python" -m pip install --no-index --no-deps ./dist/gpujob-5.1.0rc1-py3-none-any.whl
"$HOME/.local/share/gpujob-cli-51/bin/gpujob" --version

# 或者在允许用户安装的解释器下
python3.11 -m pip install --user --no-index --no-deps ./dist/gpujob-5.1.0rc1-py3-none-any.whl

# 没有 pip 或环境受管理时，解压源码，直接执行安装器
python3.11 -m zipfile -e ./GPUJob-5.1.0rc1.zip ./unpacked
cd unpacked/GPUJob-5.1.0rc1
python3.11 install.py --user
```

禁止 --break-system-packages。缺少新版解释器时请用户提供已有 Python 绝对路径。源码安装器输出真实入口，默认 `~/.local/bin/gpujob`。与旧版并行用 `python3.11 install.py --user --name gpujob51`。后续始终用已经验证的绝对路径或同一个入口名。PATH 缺失可在当前 shell 执行 `export PATH="$HOME/.local/bin:$PATH"`。不要改全局 shell 配置。

## 接入及授权

1. `gpujob discover --json` 只枚举明确别名，必要时加 `--ssh-config`。只对获准的单个目标执行 `discover --check worker`。主机未知、登录受阻时交由用户核实，不代办授权。
2. 已初始化先查 `servers`。对新目标执行 `gpujob add worker -y`。独立 SSH 别名可用 `--ssh`，配置用 `--ssh-config`。数据卷使用 `--local-work`、`--work` 指向两端各自专属的新目录，本地参数仅首次初始化时生效。
3. `gpujob map list` 和 `gpujob env list` 查重复项。仅为用户指定的资源添加映射。没有提供映射时跳过。检查 `env inspect`、`plan ... --json` 中的来源、预算和未完成准备。构建仅使用已授权的锁定本地包与本地可信镜像。不得用其他版本替代。
4. 在本地发行包的 examples/hello 目录，`gpujob plan hello.py --on worker:cpu --json`，获得合成测试授权后 `gpujob run hello.py --on worker:cpu --wait`。复核 `show ID --json`、`result ID --path`、metrics.json、receipt 和 clean。若重发使用同一请求的唯一 `--key`。不得以验收为由运行真实实验。
5. 仅在需要时安装 [Skill](skills/gpujob-training/SKILL.md)。先备份已有同名目录。用户级目录为 `~/.agents/skills/gpujob-training`，也可在隔离示例仓库的 `.agents/skills/` 验证。不要覆盖用户已有 Skill 和全局规则。启动两个新会话，分别测试自然语言查询及显式预检，比较 `jobs --all --json` 数量。升级须连同 references 一起验证。卸载时移出自己创建的目录，恢复旧副本。
6. 返回实际命令、入口、版本、占用、证据、限制和 [回退方式](docs/upgrade.md)。不要输出凭据、完整私有环境清单或原始实验内容。

## 可复制模板

```text
请阅读此版本的 README 和 INSTALL_FOR_AGENT.md，用当前普通用户权限实际安装、接入和验证 GPUJob 5.1.0rc1。先核对已有入口、版本、配置和活动任务，已有可用配置请复用。

安装来源与版本：[可信 GPUJob-5.1.0rc1 解压目录，或经校验的 wheel 及配套文档]
主服务器 A：[当前主机，或有权限登录的 SSH 别名]
目标服务器 B：[A 上的 SSH 别名，可以填写多个]
专用 SSH 配置：[可留空]
公共文件映射：[每行写 名称 | A 绝对路径 | B别名:目标绝对路径，可留空]
环境映射：[每行写 本机解释器或环境名 | B别名:目标解释器，可留空]
环境策略：[默认 auto，也可指定 mapped 或 docker]
构建与传输预算：[默认保守上限，可留空]
项目和原始运行命令：[可留空]
验收许可：[默认仅合成 CPU 示例。若授权 GPU，写明节点、卡池和时长]

请通过标准 CLI 完成发现、服务器登记、可选映射、环境检查、只读预检和获准的隔离验收。不得传整库、改动科研项目和用户环境或发起真实实验。需要新登录授权、系统安装、超预算、覆盖部署时先问。只询问实际缺项。最后给出可复制的命令、实际结果和清理回执、缓存占用、未验证项、回退及卸载方法。
```
