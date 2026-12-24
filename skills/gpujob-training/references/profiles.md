# 接入与复用

使用受信任的本地版本。安装请按同一发行包的 INSTALL_FOR_AGENT.md。先查 `gpujob --version`、`gpujob discover --json`、`gpujob servers --json`。已有别名只在授权后 `gpujob discover --check worker`。先查 `gpujob init --json`。全新安装用 `gpujob init --probe --json`，目标机另用 `gpujob init --probe --ssh worker --json`。核对真实设备、属主、挂载和空间，经授权分别用 `gpujob init --work PATH --identity ID --json` 和 `gpujob add worker --work PATH --identity ID -y --json`，各用本机探测返回的 path、identity。已登记位置不得重置，独立配置可加 `--ssh-config /path/to/config`。不修改密钥、主机信任、用户组和全局指令。

- `gpujob map list --json` 查询根映射。`gpujob map add photos /data/photos worker:/mnt/photos` 只登记已存在的目录。`gpujob map check photos --node worker` 只检查路径。明确子集用 `--manifest photos=/path/to/list.txt`。清单逐行提供相对文件名。运行时脚本需要读取 `GPUJOB_PATHS` 指向的 JSON 路径表，或使用可改写的文件参数。不要把整个目录作为精确子集。
- `gpujob env inspect --json` 检查调用环境。`gpujob env list --json`、`gpujob env check torch` 核对登记。`gpujob env map torch worker:/path/to/python --local /local/python` 建立显式映射。跨架构按精确依赖和目标平台准备，不拷贝本机原生库。环境优先按[已有环境选择](environments.md)处理。`env sync worker --env-mode rebuild` 默认预览。
- 优先复用。检查 `gpujob config get --entry train.py --json` 中的 project、file、external、shadowed、values、sources 和 bindings。路径登记、可达和严格清单验证是不同状态。以 plan 的实际解释器和路径为准。
- 获准持久配置前，`gpujob config apply --on worker:auto:1 --busy queue --timeout 20m --bind MODEL=weights --plan train.py --json` 只检查草稿。按实际需求删改选项。绑定已有映射用 `--bind DATA=map:samples`。脚本需接受变量，或在核实参数后追加 `--arg=--model-dir --arg='{resource.MODEL}'`。不要覆盖已有参数。模型和映射缺失时先核对身份与许可。
- 获准保存后，把 `--plan train.py` 替换为 `--expect REV`。外部覆盖按规范根隔离，`--entry infer.py` 只改脚本，入口覆盖项目，CLI 临时值优先。`config reset --entry infer.py --preview --json` 预览撤销。整项目 reset 包含全部入口。写入与提交分开授权，saved 不代表 submitted。

明确输出目录，不能猜测参数。`--out` 只控制回收和 GPUJOB_OUTPUT。`--include` 允许例外传输，`--exclude` 缩小范围。超预算需明确同意，不要为绕过限制改名。


项目产物应放在工具根外。`gpujob plan train.py --on worker:auto:4 --out outputs/test1` 适用于写入 GPUJOB_OUTPUT 的程序。原脚本硬编码相对目录则声明一致的 --out。独立的绝对目录参数也应同时声明为 --out，勿假设脚本内部绝对路径会被重写。CPU 本机运行也能改动真实项目，先检查写入与覆盖规则。

## 设置与作用范围

在项目根执行 `gpujob config get --entry train.py --json`，检查 project、vars、var_sources、on_busy、timeout 和 sources。未明确项目时先定位项目，再用 `--project DIR`。`gpujob config set vars.OMP_NUM_THREADS 4 --project . --json` 只影响当前项目，明确允许覆盖项目同名值才加 `--replace`。`gpujob config unset vars.OMP_NUM_THREADS --project . --json` 恢复下层值。`gpujob config set on_busy fail --json` 及 `gpujob config set timeout 3600 --json` 是用户默认值。恢复默认用 unset。超时 0 表示不限，区别于客户端等待。不得擅改默认值、保留键或存储凭据。
