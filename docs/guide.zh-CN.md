# GPUJob 5.4.0rc1 使用手册

## 初始化

[新用户示例](quickstart.zh-CN.md)从安装到收到结果。`gpujob init` 共三步。确认控制端工作区、从已有 SSH 别名接入目标并选工作区、看摘要。可以跳过远端。再次进入可看状态、补齐或重看教学。旧根固定不变。`gpujob init --probe --json` 只读，追加 `--ssh worker` 只探测指定目标。★ 优先给出合规的默认位置，再看已挂载卷上的本人目录。选中后看父目录、最终路径、系统盘、卷、空间、已知配额与可写性。被拒时先核实挂载、所有权和空间，不能用允许系统盘的选项绕过掉盘保护。仅明确要用系统盘时才在初始化命令加 `--allow-root-fs`。

## 键盘设置

SSH 登录控制端，在项目根输入 `gpujob config`。首页仅统计本地登记，不能据此判断服务器当前在线或数据内容相同。设置界面不会提交作业、安装业务依赖、构建镜像或上传数据集。日常操作仍可完全使用 CLI。

| 设置 | 用法和范围 |
| --- | --- |
| 语言 | 自动、简体中文、English。自动按 LC_ALL、LC_MESSAGES、LANG 选择，未知回退英文。只影响当前用户的设置菜单。 |
| 服务器 | 从 SSH 别名选择或手输，支持选择已有 SSH 配置。检查目标账号、节点名与两端专用工作根后确认。添加会在选定节点初始化受管执行器。连接测试需主动发起。有在途或待回收作业时不能解除登记，解除不会删除服务器文件。 |
| 当前项目 | 选择启动向导、直接编辑、单脚本设置或跳过。已有设置可检查来源、修改、预检或撤销。草稿仅保存后生效。 |
| Python 环境 | 先选节点，浏览静态候选，按名称或路径筛选，或输入解释器绝对路径验证。区分缓存、静态发现、可信和上次验证时间。选择环境映射用于多个项目，记忆仅关联项目或入口。可单独检查、忘记或解除映射。不会追加信任根。 |
| 公共资源映射 | 输入名称、本机根，选择节点并输入目标根。保存仅检查路径、权限和卷。后续可主动抽样或选择清单，两者都要读文件计算摘要。未持久记录的核验状态显示未知。解除只改登记。 |
| 环境变量 | 只设置当前项目的业务进程变量。先确认项目根。输入不回显，确认页核对允许的值再保存。任务或脚本显式值优先，其次为当前用户的项目覆盖，最后是项目 vars。清除覆盖后恢复下层值。 |
| 运行偏好 | 用户默认忙时排队或快速失败。运行超时范围 0–2147483647 秒，0 不限。CLI 明确提供的值优先，其次为任务、项目、用户偏好、内置默认。不会改变已提交的作业。`wait --timeout` 只限制客户端等待时间。 |

↑↓ 移动，Enter 打开或确认。长列表直接打字筛选，? 查看完整内容，Esc 清除搜索、退出编辑或逐级返回。首页按 Esc 或 q 退出。编辑时 q 是普通字符，退格删除，Ctrl+U 清空，支持本机路径 Tab 补全。单项立即保存，多字段先预览再确认。解除登记默认取消。Ctrl+C 或断线会丢弃未提交编辑，之前确认过的设置保留。若远程初始化回执不确定，先核对 `gpujob servers` 和 `gpujob doctor worker`，不要换名字或另建根重试。

建议使用 80×24 或更大终端。过窄、TERM=dumb、没有方向键能力或 curses 时使用数字模式。输入编号回车，0 返回，/文字 筛选，编辑中输入 /back 取消。内容过长可滚动查看。设置界面不依赖颜色。

### 选一次，之后只给脚本名

1. 选择目标和 GPU 模式。`worker:auto:1` 只用该机一张空闲卡，`worker:0,2` 固定物理编号。多卡时普通 Python 只设置可见设备，按项目约定选择 torchrun。忙时策略继承、排队或快速失败。运行超时可填 `20m`、`2h`、秒数或 0。
2. Python 沿用已有记忆，或从可信候选中选。选「模型和数据依赖 → 添加」后选择登记资源或已映射的目录。变量方式输入 `MODEL`，程序要读取该变量。若脚本只接受 `--model-dir`，选参数方式，填写变量名及该参数，工具生成独立的路径参数。未登记目录可以现场添加，登记单独生效。解除绑定不删资源。目录映射仅说明位置，预检可达也不代表整库相同。版本资源使用 `plan --verify strict` 核实清单，缺文件时按预检提示补齐。单独指定需要的文件，核对预检中需传输和复用的字节。
3. 确认实际输出、必需文件及额外输入。参数用引号保留空格，不会执行 shell 展开。预览列出改动，未知传输量要等选择预检才估算。`?` 查看完整细节，数字模式可输入 `?6`。预检读取当前草稿，不上传、不占卡、不创建作业。选择保存后回到项目运行 `gpujob plan train.py`，确认后执行 `gpujob run train.py`。
4. 缺设置时，交互式 `run` 可启动快捷配置。保存后默认回车仅保存。选择继续才提交一次，返回修改只编辑下一份草稿。取消、断线不撤销已保存配置。已点继续后回执不明，用显示的 `gpujob jobs --key KEY` 查账。不要换键重发。`--dry-run`、机器调用及普通配置都不会弹出继续提交。

### 设置存在哪儿

按项目规范路径隔离，设置在配置根的 `overrides/`。项目内文件与旧外部登记同在时沿用旧登记，并在 `shadowed` 列出遮盖的文件。相同范围内用户覆盖优先，入口级优先于项目级，命令行优先于入口。解释器显式设置优先于项目记忆。列表和绑定表按字段替换。原有手写文件、未知字段和注释不动。全新项目可改选导出 `gpujob.toml`，已有文件或覆盖时不覆盖。`config reset --entry infer.py` 只撤销入口覆盖，`config reset` 撤销本项目及各入口的外部覆盖，旧文件保留在配置根 removed 中。用户偏好、变量、环境记忆和映射单独管理。已受理任务不变。

### 等效非交互命令

```bash
gpujob config --json
gpujob config get --entry train.py --json
gpujob config apply --on worker:auto:1 --busy queue --timeout 20m --preview --json
gpujob config apply --on worker:auto:1 --busy queue --timeout 20m --plan train.py --json
gpujob config apply --on worker:auto:1 --busy queue --timeout 20m
gpujob config apply --entry infer.py --on worker:cpu
gpujob config set language zh-CN
gpujob config set on_busy fail
gpujob config set timeout 3600
gpujob config unset timeout
gpujob config set vars.OMP_NUM_THREADS 4 --project .
gpujob config get vars.OMP_NUM_THREADS --project . --json
gpujob config unset vars.OMP_NUM_THREADS --project .
gpujob env list worker
gpujob env info worker vlm-train
gpujob env remember worker vlm-train --entry train.py
gpujob env forget worker --entry train.py
gpujob map add photos /data/photos worker:/mnt/photos
gpujob map check photos --node worker
gpujob map check photos --node worker --sample 3
gpujob map check photos --node worker --manifest files.txt
gpujob plan train.py --on worker:cpu --json
```

`config` 无操作参数时，在 CI、管道、重定向、`--no-input` 和 `--json` 下只返回本地摘要。明确的 set、unset 也支持 --json。项目按外部登记、gpujob.toml 或 Git 根识别。无 Git 时可识别常见入口，识别有误请检查项目根或从项目目录用 `--project .` 明确范围。工具安装根、私有配置区和 HOME 不能作为项目。覆盖项目显式定义的同名变量需要 `--replace`。切换项目后，变量随规范化根路径隔离。用户偏好与项目变量都放在私有配置根中的 preferences.toml。

值按字面传递，命令行含空格、美元符或通配符时请用单引号。可设 OMP_NUM_THREADS、MKL_NUM_THREADS 或 WANDB_MODE。不要输入任何凭据。含 TOKEN 的名称（包括 TOKENIZERS_PARALLELISM）、调度器或加载器管理的名称、与资源绑定重名的变量及可识别的敏感值会被拒绝。识别规则不能判断任意文本是否为秘密。

`plan --json` 的 policy、timeout、vars 是本次任务的生效值，decisions 显示来源。环境选择、数据路径替换、声明输出和空结果保护沿用下文的约定。

## 结果由项目管理

- 安装默认 `~/.local/share/gpujob`，可显式指定 `--root`。用户 PATH 入口指向 `bin/gpujob`。程序在 app，配置在 config，运行日志在 logs，队列、锁、代码缓存、回执和暂存分别位于 runtime 的子目录。不要把科研项目或要保留的输出放在安装根内。清理工具前需排空活跃及保留任务。
- 指定本机执行普通进程时，原项目是实际工作目录，保留 cwd 约定和显式输入路径，排队时会检查源文件变化。原脚本仍然能写入或覆盖用户文件。请给并行与重复实验不同输出名。显式容器任务按容器隔离。跨节点 auto 可能为远端预留输入快照。
- 远端任务在隔离工作区写入，回传到主机项目原路径。先比对清单和 SHA-256，目标卷暂存验证后逐文件无覆盖发布。若重试，内容相同的文件复用。并发或中断可能已有部分文件到位，以 success 及清理回执为准。同名不同内容会暂停，先用 rescue 将远端导出至新目录，核实本地冲突后再 recover。未声明、空目录、可疑链接或损坏分片会保留现场。
- 对应关系必须明确。项目相对路径直接使用，声明的绝对目录可通过独立 argv、`--参数=路径`、vars、`{output}` 或 GPUJOB_OUTPUT 传入。远端目录参数会映射到私有目录。工具不会改写脚本字面量、动态计算的绝对路径或通用配置。工作区之外的写入无法自动回收。预检无法证明程序未来的所有写入行为。
- `gpujob history` 列出已导入记录。`gpujob show v50:1`、`gpujob logs v51:1`、`gpujob result v4:j... --path` 使用带前缀的只读编号。`gpujob jobs --all` 显示现行队列。旧记录不可重发或取消。历史结果分散在多个位置时，查看回执目录下 delivery.json 的逐文件路径。
- 需要执行期间回传时，`publish = ["published.json"]` 指向首个输出目录下的相对清单，内容为相对文件名到 `[字节数, SHA256]` 的对象。`[checkpoint_streams]` 中按名称指定每次上限字节。作业在 `gpujob-stream/名称/publish.json` 原子发布 step 和 files，等待 `gpujob-acks/名称/清单摘要.json`。控制端校验并持久化后才确认。已确认的检查点在第一个输出目录旁 `.gpujob-live/作业标识`，由项目管理。普通训练无需此协议。

```bash
# 脚本写入 GPUJOB_OUTPUT 时，每次可指定独立目录
gpujob run train.py --on worker:auto:4 --out outputs/experiment-1
gpujob result --last --path
# 脚本使用自己的目录参数时同时给出声明
gpujob run infer.py --on worker:0 --out predictions -- --output predictions
```

## 首次运行

安装见 [安装指南](../INSTALL_FOR_AGENT.md)。已有受信任的 SSH 别名 worker 时，安装后只需两条主要命令。使用源码包提供的 hello.py，无需 AI、项目登记或 TOML。

```bash
gpujob add worker -y
(cd examples/hello && gpujob run hello.py --on worker:cpu --wait)
```

不知道别名时先执行 `gpujob discover`。只解析当前用户显式 Host、常规 Include 和重复项，跳过模式与否定别名，不运行 Match exec，不做网络扫描。相对 Include 按用户 ~/.ssh 目录解析。`discover --check worker` 才发起指定目标核验。只用可信 SSH 配置。`servers` 查已登记路径，`status -v` 查占用。默认严格检查主机密钥，禁止转发。Windows 上能连接的别名需要在主机上另有可用配置。

```bash
gpujob discover --ssh-config "$HOME/.ssh/lab.conf"
gpujob add worker --ssh lab-box --ssh-config "$HOME/.ssh/lab.conf" --local-name main --local-work /data/me/gj --work /mnt/storage/me/gj -y
gpujob servers
gpujob doctor worker
```

这是首次接入的另一种写法。默认主机名 local，源码安装的主机工作根为安装根下的 runtime，远端为 ~/gpujob-work。优先选已挂载数据盘下的新目录。已有目录、信任或挂载异常必须先核实。`-y` 保留参数兼容，映射改在设置中按需添加，非交互和 JSON 模式不会等待输入。重复 add 会检查已登记的服务器并复用。`remove worker` 只注销目标，存在活动或未回收任务时阻止操作，旧结果、资源和执行器仍保留。恢复同名登记要指向原机器。

## 看懂一次预检

```bash
gpujob plan train.py --on worker:auto:4 --json
gpujob run train.py --on worker:auto:4 --dry-run
gpujob run train.py --on worker:auto:4 -- --epochs 5
```

plan 不发送输入、不装环境、不提交、不启动调度。读取实际依赖摘要和 SSH 探测可能需要时间。`--` 后参数原样传递，原程序若有同名参数请放在分隔符后。支持从项目子目录发起，脚本相对当前目录定位，默认保留调用目录，配置可显式指定 cwd。输出目录相对于项目根，建议从程序读取 GPUJOB_OUTPUT。仅在明确需要时选择 torchrun。

| JSON 字段 | 含义 |
|---|---|
| schema、version、ok、error | 接口版本、程序版本、操作成功与结构化错误 |
| data.node、cards、logical、reservations | 候选节点、物理卡、进程内逻辑编号和工具内部预留 |
| data.decisions、cwd、command、outputs | 选择来源、工作目录、启动命令、输出 |
| data.environment | 解释器来源、平台、ABI、框架版本差异、指纹、缓存、构建方式和准备状态 |
| data.inputs、resolution | 路径依赖总量、直读、缺失、冲突、额外传输及前 20 个解析示例 |
| data.budget | 两端容量、inode、保留量、上传估计、构建预留和缓存命中 |
| show 的 stats | 实际调度阶段耗时、文件逻辑字节、rsync 统计和实际准备记录 |

`ready=false` 表示尚需准备。文件逻辑字节不包含 SSH 协议开销。rsync 的传输统计与网卡计数口径不同。时间、其他作业峰值、镜像层和断点轮换若为 null 表示未知。控制端工作根和目标根均需有足够空间，另用 `df -h` 和 `df -i` 核对，尤其要核对 Docker 独立存储盘。

## 根映射、逐文件选择与限额

```bash
gpujob map add photos /data/photos worker:/mnt/photos
gpujob map add photos /data/photos other:/vol/photos
gpujob map list
gpujob map check photos --node worker
gpujob map check photos --node worker --sample 5
gpujob map check photos --node worker --manifest /path/to/list.txt
gpujob run infer.py --on worker:cpu -- --image /data/photos/a.jpg
gpujob run --on worker:cpu --manifest photos=/path/to/list.txt -- python read_subset.py
```

无参数的 `map add` 可交互登记。目录必须已存在，首次只核对路径、权限和文件系统，不创建远程数据目录。允许嵌套映射，按目录完整边界取最长匹配。禁止重复根、软链接、路径穿越及工作根重叠。`map remove photos --node worker` 仅移除该节点登记，不删除目录。版本化 `resource` 适合需冻结一份清单或显式推送的完整资源，保留原接口。

- `--input PATH` 可重复，指定文件或明确的有限子树。`--manifest [映射名=]路径` 可重复。纯文本逐行写相对路径，JSONL 每行可写 `{"path":"a.jpg","size":4,"sha256":"完整摘要"}`。JSON 文件也可使用相对路径到 `[字节,摘要]` 的字典。命名清单相对源映射根，未命名的相对清单所在目录。清单原文不改动。不要把整库作为临时输入。
- 核验使用完整 SHA-256，分批向目标发送摘要，匹配项直接打开 B 上的原件，缺件与同名冲突使用作业私有副本，原件不变。路径检查或抽样结果不能证明其余内容一致。提交时冻结输入内容摘要和映射，之后源文件变化导致补传校验失败。清单读取上限 64 MiB，最多一百万条引用、十五万个唯一文件，另有元数据大小上限。
- `GPUJOB_PATHS` 指向私有 JSON，对应关系是源端绝对文件名到作业可读文件名。多个 rank 或分支可以读取同一张表。示例见 [read_subset.py](../examples/subset/read_subset.py)。不把有额外样本的公共根假装成精确子集。需要枚举单一目录的程序请改用已有逐文件入口或单独评估私有副本。工具不会静默重组整库。
- 常见文件参数、`--path-env IMAGE_FILE`、项目 vars、项目内 `--config settings.json` 的已映射路径可按任务解析。配置改写生成私有 JSON。脚本中的部分字面量 open / Path 路径在系统 Python 的 CPU 任务上可用 bwrap 按文件只读绑定，环境和硬件不支持时先改用参数。动态字符串、任意框架配置、源码和冻结清单都不会被全局替换。普通主机路径不提供权限隔离。
- 默认按逻辑 MiB 限制 data 64、model 32、code 128、env 256。`--budget photos=128` 可对命名映射的补传单独指定上限，`--budget model=64` 只针对临时模型；请只在获得许可后提高。超限时先添加映射、缩小依赖，或取消。直读原件不计上传额度。`--exclude '*.tmp'` 追加排除模式。明确传入 `--include` 才能带上默认忽略文件，敏感路径仍受保护。
- `map` 轻量匹配和 `resource` 版本注册分别统计。公共数据访问权限由账号和文件系统决定。除已明确采用的只读挂载外，请用系统权限保护原件，任务本身仍是受信任的用户代码。

## 环境如何选择

建议先看[新用户速通](quickstart.zh-CN.md)和[环境专项与故障排查](environments.zh-CN.md)。新增 `gpujob env list worker` 查看现有环境，`gpujob env info worker NAME` 仅验证指定项。直接 `gpujob run train.py --on worker:0 --env NAME` 即可。无歧义时可省略 `--env`。使用 `--remember entry` 明确记住当前入口，项目内共用加 `--remember project`。已有配置优先于记忆。

普通模式提示版本差异，`--strict-env` 或项目 `strict_env = true` 启用严格检查。`env sync` 默认预览。仅在确认体积、预算、目标和离线来源后用 `--apply` 构建，或在明确准备模式的 run 上加 `--allow-prepare`。未登记已有环境可以直接使用。以下是可选的登记和高级操作。

```bash
gpujob env inspect
gpujob env map torch worker:/remote/env/bin/python --local /local/env/bin/python
gpujob env list
gpujob env check torch
gpujob plan train.py --on worker:0 --env torch
gpujob env builder worker /remote/python312/bin/python
gpujob env sync worker --env-mode rebuild --wheelhouse ./gpujob-wheels --require my_package
gpujob env cache worker
gpujob env prune worker FINGERPRINT
```

`env map` 无参数可启动向导，更新加 `--replace`，解除用 `env unmap torch worker`。`env builder` 指定已有的目标端 Python，仅作构建起点，不在其中装包。源端优先识别 VIRTUAL_ENV、CONDA_PREFIX 和 PATH 中的业务 Python。显式名称、项目声明及唯一登记优先。无激活、无锁且无指定依赖时使用节点系统 Python。系统版本不一定相同，务必核对预检。多个登记无法判定时用 `--env NAME`。关键模块可由 requires 声明，缺模块或解释器不可用时不会偷偷降级。

| 模式 | 行为 |
|---|---|
| auto | 按显式选择、配置、记忆、映射、已验证缓存及原生候选复用。没有可靠候选时请用户选择 |
| mapped | 强制已登记解释器，缺失即报错 |
| pack | 仅限同平台同 ABI 的可迁移纯 Python venv，检查链接、原生库、路径前缀和非可移植文件，再将包移至新建隔离环境 |
| rebuild | 目标原生 Python 创建私有 venv，使用目标架构本地 wheel。跨架构禁止直接搬解释器或 .so |
| docker | 实验性后端。要求已有 rootless Docker、本地已验证的同架构基础镜像摘要和空间。强制模式失败不会换后端 |

重建从项目的 requirements.lock 或 requirements.txt 读取完整 `name==version` 清单。缺锁时从可识别的纯 Python 环境提取包版本。项目根的 gpujob-wheels 或显式 --wheelhouse 只放获准的目标平台 wheel，包含所有依赖。安装使用本地离线源，不解析远端网址。必需的 Python 主次版本、解释器、ensurepip、包或动态库缺失需先补齐。未提供可移植锁的 Conda 二进制、editable 本地源码、CUDA 扩展和需要编译的包，优先映射已验证目标环境或先准备匹配 wheel。不会自动编译任意源码。正常情况下只需配置一次解释器映射。

环境准备在计算预留之前，按指纹互斥并复查就绪标记。环境失败请查 `show ID --json`，修复后 `recover ID`，关键依赖发生变化应提交新请求。`env cache` 给出实测占用，`env prune NODE FINGERPRINT` 只预览。确需清理且无引用时才加 `--apply`。工具保守地保护该节点所有未完成、待核实和待回收任务，拒绝自动删镜像。保留的中断构建目录需人工核实。

Docker 参数为 `--env-mode docker --image repo@sha256:完整摘要`。当前只用本机已存在且已锁定的目标镜像。构建上下文仅含配方和符合精确版本的 wheel，禁用构建网络，运行时禁用网络、只读根、最小挂载、256 MiB 共享内存和获配 UUID。仅支持 rootless 守护进程将容器身份映射到宿主普通用户。没有访问权时不要更改用户组或开启高权限服务。Docker 和 GPU 容器需要单独现场验证。

---

## V5 兼容工作流

GPUJob 在主机上接收命令，将一个作业放在一台 Linux 机器上执行。可以让两台机器各跑不同的实验。单个作业始终在同一节点上使用一张或多张卡。全程使用普通用户权限，CLI 独立工作。

## 1　从安装到第一份结果

主机需要 Python 3.11 以上、SQLite 支持、tmux、OpenSSH 和 rsync。两端需要 Linux 的 /proc、findmnt、/usr/bin/python3（至少 3.7）与 /usr/bin/rsync。GPU 任务另需可用的 nvidia-smi、驱动和目标环境。确保两台机器时钟接近、SSH 主机密钥已核实、批处理登录可用。请先用 findmnt 核实数据盘，检查空间和 inode。示例使用双方用户主目录的新子目录。真实大作业应改用已挂载数据盘上专属新目录，父目录须存在。

在解压目录执行。下文约定主机叫 main，SSH 别名和远端节点名都叫 worker，程序名为 gpujob。

```bash
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes worker 'hostname; command -v python3 rsync findmnt'
python3.11 install.py --user
export PATH="$HOME/.local/bin:$PATH"
gpujob init --name main --work "$HOME/.local/share/gpujob/runtime"
gpujob node add worker --work '~/gpujob-work'
gpujob doctor
cd examples/hello
gpujob run --on worker:cpu --wait
cat "$(gpujob result --last --path)/metrics.json"
```

看到远端主机名、Hello GPUJob、GPU 数 0 和端口，即已完成最小远程闭环。`--last` 在提交的项目根目录使用。有并发任务时用数字 ID 明确指定。SSH 别名不同时用 `gpujob node add worker --ssh lab-box --work '~/gpujob-work'`。若需独立 SSH 配置，在首次添加时传 `--ssh-config "$HOME/.ssh/config"`。程序不会代设免密登录。源码安装的配置在工具根的 config 目录。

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
| `main:0-2` | 本地原项目执行，按进程设置可见卡 |
| `worker:cpu` | 不申请 GPU。未配置目标且未传 `--on` 时默认本机 CPU |

默认忙时排队。显式 `--busy fail` 只在卡可用时接受。无权使用、卡号不存在和卡数超过可用设备范围会报错。查询空闲不等于获得资源许可。与其他用户之间没有系统级独占。程序以 UUID 设置可见设备，训练进程内按 0 到 N−1 编号。脚本里出现 CUDA_VISIBLE_DEVICES 会有轻量警告，不会触发自动改写。自行覆盖该变量可能逃离申请范围，须人工检查。

`.py` 默认用 Python 单进程，`.sh` 默认用 Bash。选四张卡只控制可见性。多进程 DDP 程序需要声明 torchrun 或自行启动，程序本身要支持多卡。GPUJob 不会记住上次临时启动器。提交行显示候选节点、卡、环境、启动命令和回收目录。排队时卡号未定，`<allocated>` 和 `$JOB` 分别表示启动时分配的端口和工作目录。用 `show ID` 查最终命令及实卡。

```bash
gpujob run --on worker:auto:4 --env torch -- accelerate launch --num_processes '{gpus}' --main_process_port '{port}' train.py
gpujob run --on worker:auto:4 --env torch -- deepspeed --master_port '{port}' train.py
gpujob run --on worker:cpu -- bash -c 'echo "$MASTER_PORT" > "$GPUJOB_OUTPUT/port.txt"'
```

`--` 后面按原始参数数组执行。外部启动器要事先安装，核对其单机配置、端口参数和设备选择规则。透传命令只校验解释器、声明的模块和资源，仍需核实第三方命令及参数。不要让主机先展开远端变量。提供 GPUJOB_NGPUS、GPUJOB_CARDS、GPUJOB_ID（内部工作区标识）、GPUJOB_OUTPUT、MASTER_PORT 和 MASTER_ADDR。需要 argv 参数时支持 `'{gpus}'`、`'{port}'`、`'{output}'` 等占位符。端口先探测、再用工具内部锁预留，其他程序仍有抢占窗口。远端任务使用单独的 HOME、临时区和缓存目录，默认不继承交互式登录环境或凭据。

## 3　三层配置与文件约定

**第一层**　简单脚本无需登记。本机按原目录执行，远端按同步清单执行，默认回收 `outputs/`。配置缺省时当前目录就是项目根。不要从用户目录、数据根目录或含无关项目的目录提交。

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
- `--out exp_v2` 替换声明，可重复。相对目录以项目根为基准。脚本若接受 `--output`，需同时传递给脚本。GPUJOB_OUTPUT 始终指向第一个声明目录。目录应有非空文件，required 指定必需产物。
- 远端通过 SSH 与 rsync 增量直传，支持部分文件复用。8 MiB 以内的普通代码按内容复用。临时输入不进代码缓存。重复使用的大权重建议登记资源。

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

`gpujob logs 7 --stderr` 和 `gpujob logs 7 --stdout` 查看新版任务分流日志，旧任务可用合并日志。`run --wait` 传回程序的非零退出码，单独 `wait` 仍对未成功返回 5。ID 指当前队列的作业。日志可能延迟几秒。wait 和 collect 默认最多等待 120 秒，超时不取消作业。run --wait 持续跟随，关掉客户端不会取消。result --path 显示首个项目输出路径。result --to 是可选的额外复制，要求目标不存在。回执、日志和执行信息位于 runtime/receipts。失败、取消也会检查已有产物。调度前取消没有执行回执。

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

升级前先排空并停服，变更后检查每个节点。详见 [迁移与回滚](upgrade.md)。安装 Skill 仅需将 skills/gpujob-training 复制到主机的 ~/.agents/skills 下，先备份同名旧文件。核对全局指令有无锁定旧入口。升级时同步更新 references，用两个项目的新会话验证发现、显式调用和自然语言预检。卸载时移出整个 Skill 目录，恢复旧副本和自己改过的引导区块。Skill 不参与运行时调度。

若 Codex 以受限沙箱运行，远端预检需要连通已授权的 SSH 别名。提交还需要对 GPUJob 工作目录的写权限。建议在受信任的主机终端先执行 `gpujob service start`，再让会话使用明确获准的目录和网络范围。新会话不自动获得该权限。工作目录若以同一路径绑定挂载，程序会核对原挂载、同一文件系统设备与准确子路径，再检查原有卷标。不同卷或绑定到其他目录仍会被拦截。
