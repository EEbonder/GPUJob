# 命令与恢复

将入口名、节点、参数和数字 ID 替换成现场值。保留 `--` 后的用户参数。

```bash
gpujob status -v --json
gpujob plan train.py --on worker:auto:4 --env torch --launcher torchrun --json
gpujob run train.py --on worker:auto:4 --env torch --launcher torchrun --key REQUEST_ID --json
gpujob run --on worker:cpu -- python -m package.evaluate --split test
gpujob run infer.py --on worker:1 --include checkpoints/best.pt --out exp_v2 -- --weights checkpoints/best.pt --output exp_v2
gpujob jobs --key REQUEST_ID --json
gpujob jobs --json
gpujob show 7 --json
gpujob logs 7 -f
gpujob wait 7 --timeout 120 --json
gpujob result 7 --json
gpujob result 7 --to ./export-7
```

5.4 的设置预览和 plan 均不提交。回执不明先按原请求键查账，核实前不重发。

JSON 看 schema、ok、data 或 error.code / message / next。plan 看 environment.ready、method、fingerprint、inputs、budget、resolution 和 warnings。show 的 state 才是作业状态。按 physical、ended.start、ended.exit_code、receipt、clean.state 和真实指标交付。仅获授权时 cancel ID。

断线后用 `gpujob recover` 恢复调度，`gpujob collect 7` 重试回收。遇到 EXTRA 先核对产物，再 `gpujob recover 7 --add extra.pt`。EMPTY 仅在确认无遗漏后 `gpujob recover 7 --accept-empty`。可对保留的已结束作业用 `gpujob rescue 7 files/outputs --to ./rescue-7`。挂载、身份、校验、分片、启动不确定或原始环境异常必须停下排查，不强删、不重跑。缓存清理先 `gpujob env prune worker FINGERPRINT` 预览，明确授权再加 `--apply`。

更新时先备份同名目录，验证工具版本和新会话发现。卸载将自己的 Skill 移出搜索目录并恢复备份。不得替换其他 Skill 或无关指令。

## 统一入口和项目结果

`gpujob jobs --all --json` 查现行队列。`gpujob history --json` 查迁移记录。`gpujob show v50:1 --json`、`gpujob logs v51:1`、`gpujob result v4:j... --path` 接受只读历史引用，使用实际 ref。不同版本编号不可互换。

`gpujob result 7 --path` 是主机项目路径。`--to` 只在明确需要额外导出副本时用。回执目录里的 delivery.json 保存逐文件位置。对同名不同内容先核实旧文件归属，未获授权不挪动旧文件。通过 rescue 另存后按需 recover，检查远端状态再宣告完成。升级后核对 servers、doctor、环境、预检及独立会话。

新版作业可用 `gpujob logs 7 --stdout` 和 `gpujob logs 7 --stderr` 查看分流日志。`gpujob show 7 --json` 返回退出记录和 failure_stage。保留实际命令、解释器、指纹、退出码、栈及结果路径，先核对路径映射、设备、环境变量和同步记录。不要把进程失败等同于准备失败。旧作业查看合并日志。

设置变更后用 `plan --json` 检查 policy、timeout、vars 及 decisions，旧作业使用受理快照。仅查询设置时使用 `gpujob config --json`，不访问目标端。
