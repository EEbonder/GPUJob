# GPUJob V5 使用手册

GPUJob 在主机上接收命令，将一个作业放在一台 Linux 机器上执行。可以让两台机器各跑不同的实验。单个作业始终在同一节点上使用一张或多张卡。全程使用普通用户权限，CLI 独立工作。

## 1　从安装到第一份结果

主机需要 Python 3.11 以上、SQLite 支持、tmux、OpenSSH 和 rsync。两端需要 Linux 的 /proc、findmnt、/usr/bin/python3（至少 3.7）与 /usr/bin/rsync。GPU 任务另需可用的 nvidia-smi、驱动和目标环境。确保两台机器时钟接近、SSH 主机密钥已核实、批处理登录可用。请先用 findmnt 核实数据盘，检查空间和 inode。示例使用双方用户主目录的新子目录。真实大作业应改用已挂载数据盘上专属新目录，父目录须存在。

在解压目录执行。下文约定主机叫 main，SSH 别名和远端节点名都叫 worker，程序名为 gpujob。并行安装时用对应的入口名替换。

```bash
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes worker 'hostname; command -v python3 rsync findmnt'
python3.11 install.py --user
export PATH="$HOME/.local/bin:$PATH"
gpujob init --name main --work "$HOME/gpujob-work"
gpujob node add worker --work '~/gpujob-work'
gpujob doctor
cd examples/hello
gpujob run --on worker:cpu --wait
cat "$(gpujob result --last --path)/metrics.json"
```

看到远端主机名、Hello GPUJob、GPU 数 0 和端口，即已完成最小远程闭环。`--last` 在提交的项目根目录使用。有并发任务时用数字 ID 明确指定。SSH 别名不同时用 `gpujob node add worker --ssh lab-box --work '~/gpujob-work'`。若需独立 SSH 配置，在首次添加时传 `--ssh-config "$HOME/.ssh/config"`。程序不会代设免密登录。控制端配置位于 `~/.config/gpujob/`。程序放在 `~/.local/bin` 和 `~/.local/share/gpujob` 下。安装程序不改 shell 启动文件。

## 2　直接执行脚本

先在两端准备各自可用的 Python 环境。登记一次本地与远端解释器路径即可复用。不要把不同 CPU 架构的虚拟环境打包传输。

```bash
gpujob env add torch --local /your/local/env/bin/python --node worker=/your/remote/env/bin/python
gpujob env list
gpujob status
gpujob status worker -v
```

进入有 train.py 的项目根目录。以下各行是按需选择的独立例子。脚本需要相应环境和参数，运行前先用 plan 核实。

```bash
gpujob plan train.py --on worker:auto:4 --env torch
gpujob run train.py --on worker:0-3 --env torch
gpujob run train.py --on worker:auto:4 --env torch --launcher torchrun -- --epochs 5
gpujob run infer.py --on worker:2 --env torch --include checkpoints/best.pt --out exp_v2 -- --weights checkpoints/best.pt --output exp_v2
gpujob run --on worker:1 --env torch -- python -m package.infer --batch 4
gpujob run train.sh --on main:0,2
```

| 资源表达式 | 调度行为 |
|---|---|
| `worker:0-3` | 精确申请物理卡 0、1、2、3，缺一张就等待 |
| `worker:0,2,5` | 只允许列出的三张物理卡 |
| `worker:4` | 只用 4 号卡 |
| `worker:auto:4` | 在指定服务器选择任意四张空闲卡，允许不连续，不足时在该机排队 |
| `auto:4 --prefer worker` | 允许任一已登记节点，优先 worker，始终单机四卡 |
| `main:0-2` | 在主机本地执行，同盘隔离快照，不经过 SSH |
| `worker:cpu` | 不申请 GPU。未配置目标且未传 `--on` 时默认本机 CPU |

默认忙时排队。显式 `--busy fail` 只在卡可用时接受。无权使用、卡号不存在和卡数超过可用设备范围会报错。查询空闲不等于获得资源许可。与其他用户之间没有系统级独占。程序以 UUID 设置可见设备，训练进程内按 0 到 N−1 编号。脚本里出现 CUDA_VISIBLE_DEVICES 会有轻量警告，不会触发自动改写。自行覆盖该变量可能逃离申请范围，须人工检查。

`.py` 默认用 Python 单进程，`.sh` 默认用 Bash。选四张卡只控制可见性。多进程 DDP 程序需要声明 torchrun 或自行启动，程序本身要支持多卡。GPUJob 不会记住上次临时启动器。提交行显示候选节点、卡、环境、启动命令和回收目录。排队时卡号未定，`<allocated>` 和 `$JOB` 分别表示启动时分配的端口和工作目录。用 `show ID` 查最终命令及实卡。

```bash
gpujob run --on worker:auto:4 --env torch -- accelerate launch --num_processes '{gpus}' --main_process_port '{port}' train.py
gpujob run --on worker:auto:4 --env torch -- deepspeed --master_port '{port}' train.py
gpujob run --on worker:cpu -- bash -c 'echo "$MASTER_PORT" > "$GPUJOB_OUTPUT/port.txt"'
```

`--` 后面按原始参数数组执行。外部启动器要事先安装，核对其单机配置、端口参数和设备选择规则。透传命令只校验解释器、声明的模块和资源，仍需核实第三方命令及参数。不要让主机先展开远端变量。提供 GPUJOB_NGPUS、GPUJOB_CARDS、GPUJOB_ID（内部工作区标识）、GPUJOB_OUTPUT、MASTER_PORT 和 MASTER_ADDR。需要 argv 参数时支持 `'{gpus}'`、`'{port}'`、`'{output}'` 等占位符。端口先探测、再用工具内部锁预留，其他程序仍有抢占窗口。任务使用单独的 HOME、临时区和缓存目录，默认不继承交互式登录环境或凭据。

## 3　三层配置与文件约定

**第一层**　简单脚本无需登记。代码按项目快照执行，默认回收 `outputs/`。配置缺省时当前目录就是项目根。不要从用户目录、数据根目录或含无关项目的目录提交。

**第二层**　项目根的 `gpujob.toml` 可以写注释。下面的配置只给 train.py 套用 torchrun。切换 infer.py 时仍走 Python。

```toml
env = "torch"
outputs = ["outputs"]
requires = ["torch"]  # 检查顶级 Python 模块是否存在

[scripts."train.py"]
launcher = "torchrun"
```

**第三层**　复杂实验可加具名任务、资源和临时输入。也可在项目之外写 TOML 并登记。查找从当前目录向上，遇到 Git 边界停止。同根外部登记优先，使用一份有效配置。任务级同名字段替换项目字段，命令行参数优先。外部配置的副本保存在控制端 projects 目录。修改原模板不会自动改动登记副本。

```toml
env = "torch"
on = "worker:auto:4"
on_busy = "queue"
outputs = ["exp_v2"]
required = ["exp_v2/metrics.json"]
peak_mib = 2048
timeout = 3600

[resources]
DATA_ROOT = "samples"

[tasks.eval]
command = ["python", "infer.py", "--data", "{resource.DATA_ROOT}", "--weights", "{input.model}", "--output", "{output}"]

[tasks.eval.inputs.model]
path = "/absolute/path/to/best.pt"
```

```bash
gpujob project list
gpujob project add demo --source "$PWD" --config "$HOME/profiles/demo.toml"
gpujob project show demo
gpujob plan demo/eval --on worker:0
gpujob run demo/eval --on worker:0
```

`project remove demo` 只把登记移到配置目录的 removed 子目录，保留项目和作业记录。登记前先按绝对路径查重。环境或节点配置使用 TOML。不要手改卷身份、节点标记或哈希清单。默认保留 8 GiB 和任务预算，`reserve_gib` 只能提高项目的保留量。默认估算峰值 512 MiB，大型作业需按模型、检查点和峰值设置 `peak_mib`。

**同步范围**　默认排除 .git、虚拟环境、outputs、logs、runs、checkpoints、data、datasets、常见缓存、模型权重和压缩文件等。项目根可添加 `.gpujobignore`。每行一个区分大小写的通配模式。含斜杠时匹配相对路径，否则匹配文件或目录名。支持整行 # 注释，无 Git 取反语法。示例

```text
archive/
*.tmp
reports/*.html
```

- `--include checkpoints/best.pt` 加入单个被忽略文件，可重复，也可指定目录。不会因此上传旁边的权重。软链接默认跳过并提示，显式包含链接时需要改为真实路径或资源映射。常见密钥名会被拦截，程序不会扫描全部文件内容，提交前仍应自行检查。
- `--out exp_v2` 替换原有回收目录，可重复。按工作区项目根的相对路径指定，输入和输出不得重叠。GPUJOB_OUTPUT 指向第一个输出目录。脚本若只认自己的 `--output`，需同时将该参数传给脚本。所有声明目录都要产生非空文件。`required` 声明的文件还必须存在且非空。
- 本机执行使用筛选过的隔离快照，优先文件系统写时复制，不支持时复制一次。同盘重命名进入工作区，完成后直接发布，保留该工作副本。远端作业通过 SSH 和 rsync 增量直传，支持中断后的部分文件复用。8 MiB 以内的普通代码按内容复用。显式临时输入不进代码缓存。反复使用的大权重建议登记为资源。

## 4　复用公共数据集和权重

```bash
gpujob resource add samples --local /data/sample-set --node worker=/mnt/datasets/sample-set
gpujob resource add weights --local /data/model-v1
gpujob resource push weights --to worker
gpujob resource list
```

已有同一资源时直接映射两端目录。首次登记会计算并核对 SHA-256。已有清单可用 `--manifest /path/to/manifest.json` 指定相对文件名到 `[字节数, SHA256十六进制字符串]` 的 JSON 对象，避免遍历整库。无远端副本时显式 push，只写 GPUJob 专属版本目录，不覆盖已有公共文件。新版本使用新名字。默认预检只核实资源路径和挂载，`--verify strict` 读取并校验清单列出的全部文件。启动时快速模式对新文件及设备、inode、大小、mtime、ctime 有变化的文件重验内容。

任务从环境变量或 `{resource.DATA_ROOT}` 读取真实路径。GPUJob 的同步和清理不会写入公共目录。执行脚本本身拥有调用用户的文件权限，重要资料应通过权限设为只读。资源清单限制核对范围，不隔离脚本能读到的其他文件。完整的双机合成数据操作见 [projects.md](projects.md)。

## 5　监控、回收与恢复

```bash
gpujob jobs
gpujob show 7
gpujob logs 7 -f
gpujob wait 7 --timeout 120
gpujob result 7 --path
gpujob result 7 --to ./export-7
gpujob cancel 8
gpujob service status
gpujob recover
```

数字是作业 ID。`logs -f` 读取周期镜像，可能延迟几秒。`wait` 和 `collect` 默认最多等待 120 秒，客户端超时不取消作业。`run --wait` 持续跟随，退出客户端不代表取消。`result --path` 显示首个回收目录，额外补拉后可能显示汇总目录。`--to` 需新目录，会保留原输出层次。归档中有 logs、receipt.json 和 execution.json。失败、超时和取消后如已产生结果，也走回收校验。启动前就取消的任务没有训练回执。

| 现象 | 操作 |
|---|---|
| 等待卡 | `gpujob status -v` 和 `gpujob show 7` 核对，不自动换节点 |
| 断 SSH 或调度器停止 | 连接恢复后 `gpujob recover`，单项可 `gpujob collect 7` |
| 掉盘或卷标变化 | `findmnt -T /实际工作路径`，等原卷恢复再重试。不要重建同名空目录或标记 |
| 空间不足 | 两端检查 `df -h`、`df -i`，释放允许清理的其他空间后 `gpujob recover 7` |
| 输出目录外有新文件 | 先看提示。`gpujob recover 7 --add unexpected.pt` 补拉指定项目相对路径 |
| 声明目录为空 | 先查保存路径和日志。确认允许空结果后才用 `gpujob recover 7 --accept-empty` |
| 校验失败、缺分片、身份不明 | 保留工作区。排查完后可 `gpujob rescue 7 files/outputs --to ./rescue-7` 单独导出到新目录 |
| 进程中断 | 查看 `gpujob show 7 --json` 和日志。确认检查点可用，再以训练脚本的续训参数另行提交 |

`--accept-empty` 不跳过必需文件、其他未声明文件和校验。`rescue` 的路径相对于整个工作区，已停止且保留的作业才可操作，导出后保留原件。校验或传输失败时不会发起清理。收到回执后再次核对远端文件清单，再限定清理本次作业目录。`clean.state=absent` 表示该工作区不存在，公共资源、内容缓存和历史结果仍在。工作区外绝对路径无法监管。tmp 和 cache 专供临时文件，程序对部分明显模型和数据格式会拦截，不能把它们当输出目录。

调度器随提交自动启动，在专用 tmux 会话里运行。远端监督进程脱离 SSH。关闭客户端电脑、断开 SSH 或结束 Codex 后，已启动的作业正常情况下继续运行。主控机停机期间远端可以继续执行，调度和回收暂停。主控机重新开机后核实挂载并执行 `gpujob recover`。执行机重启会中断训练，程序不会假装恢复 GPU 进程。GPUJob 没有安装系统服务。用户会话被系统强制清退的策略仍可能影响进程。

## 6　自动化、验收与升级

`plan` 与 `run --dry-run` 不提交、不排队。`--json` 放在参数分隔符之前。一般响应看 ok 和 data，失败看 error.code、message、next。`show` 操作成功还要看 data.state、ended.exit_code、receipt 和 clean。`logs -f --json` 提供逐条 JSON。提交可能重发时选择唯一 `--key`，相同请求返回原 ID，内容变化会冲突。程序不会为一次新实验偷偷复用旧启动器。

在仓库根可执行 `python3.11 -I -B tests/test_core.py`。完成节点登记后运行 `python3.11 -I -B tests/smoke.py worker`，会产生五个合成 CPU 作业，其中一个故意失败。PyTorch 例子在 examples/pytorch-ddp，运行前确认资源许可和解释器映射。只给 train.py 配置 torchrun，infer.py 是单进程启动探针。

升级采用并行安装，旧队列留给旧版本。详见 [迁移与回滚](upgrade.md)。安装 Skill 仅需将 skills/gpujob-training 复制到主机的 ~/.agents/skills 下，先备份同名旧文件。核对全局指令有无锁定旧入口。升级时同步更新 references，用两个项目的新会话验证发现、显式调用和自然语言预检。卸载时移出整个 Skill 目录，恢复旧副本和自己改过的引导区块。Skill 不参与运行时调度。

若 Codex 以受限沙箱运行，远端预检需要连通已授权的 SSH 别名。提交还需要对 GPUJob 工作目录的写权限。建议在受信任的主机终端先执行 `gpujob service start`，再让会话使用明确获准的目录和网络范围。新会话不自动获得该权限。工作目录若以同一路径绑定挂载，程序会核对原挂载、同一文件系统设备与准确子路径，再检查原有卷标。不同卷或绑定到其他目录仍会被拦截。
