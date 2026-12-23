# 接入与复用

使用受信任的本地版本。安装请按同一发行包的 INSTALL_FOR_AGENT.md。先查 `gpujob --version`、`gpujob discover --json`、`gpujob servers --json`。已有别名只在授权后 `gpujob discover --check worker`。新目标用 `gpujob add worker -y`，独立配置可加 `--ssh-config /path/to/config`。不修改密钥、主机信任、用户组和全局指令。

- `gpujob map list --json` 查询根映射。`gpujob map add photos /data/photos worker:/mnt/photos` 只登记已存在的目录。`gpujob map check photos --node worker` 只检查路径。明确子集用 `--manifest photos=/path/to/list.txt`。清单逐行提供相对文件名。运行时脚本需要读取 `GPUJOB_PATHS` 指向的 JSON 路径表，或使用可改写的文件参数。不要把整个目录作为精确子集。
- `gpujob env inspect --json` 检查调用环境。`gpujob env list --json`、`gpujob env check torch` 核对登记。`gpujob env map torch worker:/path/to/python --local /local/python` 建立显式映射。跨架构按精确依赖和目标平台准备，不拷贝本机原生库。环境优先按[已有环境选择](environments.md)处理。`env sync worker --env-mode rebuild` 默认预览。
- 无持久登记要求时先从项目目录直接 plan。需要登记时将以下内容按真实入口改好，写在项目外私有 TOML 后调用 `gpujob project add demo --source "$PWD" --config "$profile"`。按规范路径复用，不覆盖原配置。

```toml
outputs = ["outputs"]
[scripts."train.py"]
launcher = "torchrun"
[tasks.check]
command = ["python", "infer.py"]
```

明确输出目录，不能猜测参数。`--out` 只控制回收和 GPUJOB_OUTPUT。`--include` 允许例外传输，`--exclude` 缩小范围。超预算需明确同意，不要为绕过限制改名。

用 `gpujob project list --json` 按实际根目录匹配。已授权持久接入时，可在项目外创建临时 TOML 并用 `gpujob project add NAME --source "$PWD" --config /path/to/profile.toml` 登记。只做预检时不写登记。

项目产物应放在工具根外。`gpujob plan train.py --on worker:auto:4 --out outputs/test1` 适用于写入 GPUJOB_OUTPUT 的程序。原脚本硬编码相对目录则声明一致的 --out。独立的绝对目录参数也应同时声明为 --out，勿假设脚本内部绝对路径会被重写。CPU 本机运行也能改动真实项目，先检查写入与覆盖规则。

## 设置与作用范围

在项目根执行 `gpujob config get --entry train.py --json`，检查 project、vars、var_sources、on_busy、timeout 和 sources。未明确项目时先定位项目，再用 `--project DIR`。`gpujob config set vars.OMP_NUM_THREADS 4 --project . --json` 只影响当前项目，明确允许覆盖项目同名值才加 `--replace`。`gpujob config unset vars.OMP_NUM_THREADS --project . --json` 恢复下层值。`gpujob config set on_busy fail --json` 及 `gpujob config set timeout 3600 --json` 是用户默认值。恢复默认用 unset。超时 0 表示不限，区别于客户端等待。不得擅改默认值、保留键或存储凭据。
