# 第一次在另一台机器上运行脚本

准备两台自己有使用权的 Linux 机器。一直在主机操作。下文用 worker 代表主机上已验证、可免交互登录的 SSH 别名。主机准备 Python 3.11+ 和 tmux，两端准备系统 Python 3.7+、rsync、findmnt。已有部署请跳到第 2 步，勿重复初始化。

## 1. 从本地解压目录安装

```bash
python3.11 install.py --user
export PATH="$HOME/.local/bin:$PATH"
gpujob --version
gpujob add worker
```

如提示可选资源登记，可先跳过。若默认工作目录所在的卷不合适，按[手册](guide.zh-CN.md)指定独立数据盘目录。首次接入只需一次。

喜欢键盘操作时，安装后可用 `gpujob config` → 服务器 → 添加，代替 `gpujob add worker`。选择可信 SSH 别名，核对两端专用工作根后保存。公共路径和解释器都可以以后再配。非交互调用用 `gpujob config --json`。

## 2. 不用显卡先跑通

在同一解压目录执行。示例只用系统 Python，并在新建的独立目录接收结果。

```bash
demo=$(mktemp -d "$HOME/gpujob-demo.XXXXXX")
cp examples/hello/hello.py "$demo/"
cd "$demo"
gpujob run hello.py --on worker:cpu --wait
cat outputs/metrics.json
gpujob result --last --path
```

看到 success 和 Hello GPUJob 后，文件已经在主机。若希望查看作业细节，用输出中的数字编号替换下文的 1。

## 3. 在自己的项目中使用现有环境

在有 train.py 的项目根先查卡和环境。核实脚本实际写入 outputs，或用 `--out` 声明对应位置。下列命令假设有 0 至 3 号卡的使用权，目标环境名为 vlm-train。

```bash
gpujob status
gpujob env list worker
gpujob plan train.py --on worker:0-3 --env vlm-train
gpujob run train.py --on worker:0-3 --env vlm-train --remember entry
gpujob jobs
gpujob logs 1 -f
gpujob result 1
```

不知道名字时直接 `gpujob run train.py --on worker:0-3`，按菜单核对完整路径和版本。已有唯一可靠选择时会直接提交。仅查看时务必使用 plan。记住后，同一入口和环境下可以省略环境参数。改变任务输出目录可避免与历史实验冲突。

只要求该机器任意四卡就写 `worker:auto:4`。这只设置可见设备。项目平时用 torchrun 才加 `--launcher torchrun`。脚本参数放到 `--` 后。停止跟随日志不会取消任务，确实要终止才执行 `gpujob cancel 1`。

[环境专项与故障排查](environments.zh-CN.md) · [资源映射](guide.zh-CN.md) · [升级、回退及卸载](upgrade.md)
