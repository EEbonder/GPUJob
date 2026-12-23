# 复用目标端 Python

## 选择和记忆

已有 SSH 节点 worker。下文示例中的名称和绝对路径应换成实际发现值。以下 run 写法按需选一种。

```bash
gpujob env list
gpujob env list worker
gpujob env info worker vlm-train
gpujob env match worker --entry train.py
gpujob env diff worker vlm-train --entry train.py
gpujob plan train.py --on worker:auto:2 --env vlm-train --json
gpujob run train.py --on worker:auto:2 --env vlm-train --remember entry
gpujob run train.py --on worker:auto:2 --env /opt/envs/vlm-train/bin/python
```

`env list` 保留旧版逻辑映射查询。带节点时列静态候选。`env discover worker` 或 `env refresh worker` 刷新清单。`env info` 验证单个解释器，将最近一次验证时间和摘要保存在工具配置目录。静态结果最多复用 300 秒，JSON 的 last_probe 是上次记录，提交时重新核实。名称重复用绝对路径。别名与实环境冲突时，`--env alias:torch` 指登记项，`--env name:torch` 指实际名称。`system` 保留给系统解释器。

自动模式按以下顺序判断。

1. 明确传入的 `--env`，其次为项目或入口声明。显式选择无效时停止。
2. 当前项目与节点下的入口记忆，然后项目记忆。只有明确要求才保存。位置、源端、版本约束、节点或解释器变化时重新检查。
3. 本机使用已激活的 Python。远端尝试与源端精确对应的用户映射。多个不同目标交给用户选择。
4. 没有激活、约束和明显外部依赖的简单入口可以使用系统 Python。其它任务优先唯一合适的已验证缓存，再考虑已有环境。无法区分时不按目录顺序猜选。动态导入、脚本内部切换解释器和 Shell 逻辑无法完整推断，建议明确指定。
5. 没有可用项时可另行预览准备。不会自动联网、改包或迁移整个环境。

```bash
gpujob env remember worker vlm-train --entry train.py
gpujob env forget worker --entry train.py
gpujob env remember worker vlm-infer
gpujob env forget worker
```

不带 `--entry` 为项目范围。记忆写在工具的 config/choices，显式项目配置仍优先。仅交互终端的 run 能打开菜单，0 取消，p 输入绝对路径，选中后可仅本次、记住入口、记住项目、建立别名或返回。`--no-input`、`--json`、CI 和 plan 不询问。存在歧义时 JSON 返回 error.code、error.next、data.candidates、data.requires_choice。预检不修改记忆或项目，也不实际上传输入、准备环境或占用设备。

## 范围和信任

读取当前用户 Conda 环境清单、常见 Conda、Miniforge、Micromamba、venv、uv 目录、登记路径和有身份标记的私有缓存。特殊路径需要用户核实后用 `gpujob env root worker /opt/my-envs` 添加专用目录。此操作授权信任符合属主条件的组可写环境，请只登记确实可信的目录。扫描根本身及直接子项，不扫整盘。最多 16 个自定义根，每根至多查看 128 项、整次最多 96 项，循环预算约 5 秒。候选缺失或清单达到限制时可直接填完整路径。

清单枚举不运行解释器。验证原生 Python 时核对文件、权限、属主、平台和解释器身份，在空 GPU 可见列表下以 `-IBS` 探测版本。包版本等来自元数据和普通 .pth 路径，不执行其中的代码。只使用可信机器与环境，脚本实际运行时仍享有当前账号权限。探测不会完整复制 shell 激活钩子、动态链接器搜索或用户 site。普通程序的 PATH 优先使用所选解释器目录。外部启动器、绝对路径命令和脚本自行激活环境的行为需自行核对。

沙箱里系统文件的属主可能显示为未映射的用户。普通模式会跳过不可核实的默认源系统 Python，并提示源端信息不足。目标端仍必须通过检查。严格模式无法核验源端时停止。需要完整比对时，可在可信的主机终端激活项目环境后预检。不要降低权限检查。

## 读懂 plan

关注 data.environment 的 source、target、origin、python、fingerprint、level、missing、dependency_diff、framework_diff、ready、cache_hit、upload_bytes 和 peak。GPU 预检报告可查询的驱动与 PyTorch CUDA 构建信息，cuda_runtime_verified 为 false。架构不同的原生环境可各自执行脚本，二进制环境不能原样跨架构搬运。动态库位置仅作线索，不能证明扩展、驱动或通信后端一定能加载。业务依赖无需为预检实际导入。

- EXACT 表示已检查需求相符。COMPATIBLE 表示已知范围满足。PARTIAL 表示有未确认差异或解析限制。INCOMPATIBLE 表示发现缺项或冲突。UNKNOWN 表示没有充分约束。是否允许执行请另看 ready。
- 默认尊重明确选择，版本漂移或静态推断缺项给出提示。解释器失效、必需启动器或明确要求的模块缺失、队列中的身份变化会阻止启动。可用 `gpujob plan train.py --on worker:0 --env vlm-train --strict-env` 检查严格模式，run 同样传入。版本范围照项目声明检查，需要冻结时在 requirements.txt 或 requirements.lock 写明 `torch==版本`。可在 gpujob.toml 项目或入口配置中设置 `strict_env = true` 和 `requires = ["torch"]`。
- 识别简单 requirements 文件、pyproject.toml 的 project 部分、environment.yml 简单列表、直接导入和少量本地源文件。复杂条件、动态构建和 uv.lock、poetry.lock 的传递依赖不会完整解析。严格模式会拒绝无法验证的约束。缺少可选 packaging 时仅比较简单数字和精确版本。

## 独立准备

```bash
gpujob env builder worker /opt/python/bin/python
gpujob env sync worker --env-mode rebuild --wheelhouse ./gpujob-wheels
# 审核后且明确授权才应用
gpujob env sync worker --env-mode rebuild --wheelhouse ./gpujob-wheels --apply
gpujob env cache worker
```

复用已有环境无需以上操作。准备前查看目标位置、方法、上传、下载、峰值估算、缓存和 changes_existing。rebuild 使用同一 Python 主次版本、精确锁和可信离线 wheel。pack 仅支持同平台、同 ABI、可移植的纯 Python venv。docker 需要已有 rootless 后端和本地固定摘要镜像。作业内实际准备要指定方式并加 `--allow-prepare`。不会在已有科研环境中安装。详见[手册](guide.zh-CN.md)。

## 遇到错误

| 现象 | 下一步 |
|---|---|
| ENV_NOT_FOUND、ENV_AMBIGUOUS | `gpujob env refresh worker`，核对路径和别名后显式传入 |
| ENV_PERMISSION_DENIED、ENV_BROKEN、ENV_PLATFORM_INCOMPATIBLE | `gpujob env info worker /absolute/bin/python`，核实本机原生解释器与权限，不自行提权 |
| ENV_DEPENDENCY_MISSING、ENV_VERSION_MISMATCH、ENV_RUNTIME_UNAVAILABLE、ENV_CONSTRAINT | `gpujob env diff worker NAME --entry train.py` 对照声明与启动器，必要时请用户确认 |
| ENV_CHANGED | `gpujob show 7 --json` 核对节点及指纹，检查旧作业是否已经启动。确认后更新记忆或取消未启动的旧单，禁止盲目重发 |
| ENV_PREPARATION_REQUIRED、ENV_PREPARATION_FAILED、BUILD、PORTABILITY、LOCK | 检查预览、离线包、架构、预算和缓存。先确认准备状态，再处理原任务 |
| 进程非零退出 | `gpujob show 7 --json`，`gpujob logs 7 --stderr`，`gpujob logs 7 --stdout`，`gpujob result 7` |
| SSH 中断、回收保留 | 先核对原 ID，再按[恢复手册](recovery.md)重连或补拉，避免重复启动 |

`failure_stage` 区分工具、准备、已启动的程序和取消。先核对实际解释器、传入参数、设备、路径与回传清单。程序堆栈保留原文，分流日志各自有序，合并日志受缓冲影响。`run --wait` 返回程序失败码，信号终止按 128 加信号号，原始记录见 exit_code。单独 wait 对未成功仍返回 5。不会根据 Python 异常、OOM 或数据错误改代码、调参、安装依赖或重跑。
