# 从零跑通一个远程 CPU 示例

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

查看文件中的 `Hello GPUJob`、目标主机名和 `gpus: 0`。若 HOME 在系统盘，请在引导中选挂载数据盘下本人可写的父目录，专用子目录由工具创建。先有旧版请按[升级说明](upgrade.md)操作。

- 菜单用 ↑↓、Enter、Esc，`?` 看详情。窄屏或没有方向键时按数字和回车，`0` 返回。随时可从首页切换语言。`init` 再进时沿用已完成步骤，暂时没有 SSH 可先跳过，选本机 CPU 测试。
- 引导只查你选的 SSH 目标。使用单独 SSH 文件时运行 `gpujob init --ssh-config "$HOME/.ssh/lab.conf"`。请确认两端账号、挂载点、剩余空间和新建路径。已有工作根不能套用新路径。
- 只需安装一次。源码安装默认入口在 `~/.local/bin`，新会话找不到时检查 PATH。使用配套 wheel 时在独立环境安装，不要重复执行源码安装器。`gpujob init` 起操作相同。
- `gpujob jobs` 查编号，`gpujob logs 1 -f` 跟踪日志，`gpujob result 1` 核对回执。请用实际编号。重新跑示例时可加 `--out outputs/again` 避免旧结果冲突。

## 换成自己的脚本

在项目根执行 `gpujob config`，按需选择「当前项目 → 启动向导 → 目标节点 → 自动选卡 → 1」。解释器已有记忆就沿用。模型绑定要与脚本接收的环境变量或路径参数相符。设置输出位置，预览后先选只读预检。检查命令、资源和输出，确认保存。只有持有该节点的运行许可时才执行最后一行。

```bash
gpujob config get --entry train.py --json
gpujob plan train.py
gpujob run train.py
```

启动器按原项目选。普通 Python 可见多张卡时不会自动启动 DDP。程序参数放到 `--` 后。[配置详解](guide.zh-CN.md) · [错误处理](recovery.md) · [已有环境](environments.zh-CN.md)
