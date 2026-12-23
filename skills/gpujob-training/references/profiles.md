# 项目接入

先查 `gpujob project list --json`，按真实根路径去重。已有项目用 `gpujob project show demo --json` 核对，项目内检查 `gpujob.toml` 和 `.gpujobignore`。查 `gpujob env list --json` 与 `gpujob resource list --json`。不要输出凭据。校验数据版本、模型、启动器、读写路径、工作目录和 Python 模块。只读资源按环境变量映射，启动前验证清单。显式要求严格校验时用 `--verify strict`。

一次性直接跑脚本。需要保留复杂命令时，在用户已授权接入或运行的前提下，在项目外的私有临时目录创建如下 TOML，替换为项目的真实约定。没有使用的字段删掉。

```toml
env = "torch"
outputs = ["exp_v2"]
requires = ["torch"]

[scripts."train.py"]
launcher = "torchrun"

[resources]
DATA_ROOT = "samples"

[tasks.predict]
command = ["python", "infer.py", "--data", "{resource.DATA_ROOT}", "--output", "{output}"]
include = ["checkpoints/best.pt"]
```

```bash
gpujob project add demo --source "$PWD" --config "$profile"
gpujob project show demo --json
gpujob plan demo/predict --on a100:0 --json
```

`$profile` 指向上一步的 TOML。登记复制到 `~/.config/<入口名>/projects/demo.toml`，同根外部配置优先。不要绕开旧版任务的 `review`。若公共目录未登记且已授权，按 `gpujob resource add samples --local /path/to/local --node a100=/path/to/remote` 验证映射。新版本使用新名字。未登记的单次项目内权重选 `--include checkpoints/best.pt`，外部输入可用 `[inputs.model]` 下的 `path = "/absolute/path/to/model.pt"` 和命令中的 `"{input.model}"`。严禁把整个用户目录或公共库作为临时输入。没有明确输出约定时先澄清，`--out` 不改脚本。
