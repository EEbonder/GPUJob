# 命令与恢复

将入口名、节点、参数和数字 ID 替换成现场值。保留 `--` 后的用户参数。

```bash
gpujob status -v --json
gpujob plan train.py --on worker:auto:4 --env torch --launcher torchrun --json
gpujob run train.py --on worker:auto:4 --env torch --launcher torchrun --key REQUEST_ID --json
gpujob run --on worker:cpu -- python -m package.evaluate --split test
gpujob run infer.py --on worker:1 --include checkpoints/best.pt --out exp_v2 -- --weights checkpoints/best.pt --output exp_v2
gpujob jobs --json
gpujob show 7 --json
gpujob logs 7 -f
gpujob wait 7 --timeout 120 --json
gpujob result 7 --json
gpujob result 7 --to ./export-7
```

JSON 看 schema、ok、data 或 error.code / message / next。plan 看 environment.ready、method、fingerprint、inputs、budget、resolution 和 warnings。show 的 state 才是作业状态。按 physical、ended.start、ended.exit_code、receipt、clean.state 和真实指标交付。仅获授权时 cancel ID。

断线后用 `gpujob recover` 恢复调度，`gpujob collect 7` 重试回收。遇到 EXTRA 先核对产物，再 `gpujob recover 7 --add extra.pt`。EMPTY 仅在确认无遗漏后 `gpujob recover 7 --accept-empty`。可对保留的已结束作业用 `gpujob rescue 7 files/outputs --to ./rescue-7`。挂载、身份、校验、分片、启动不确定或原始环境异常必须停下排查，不强删、不重跑。缓存清理先 `gpujob env prune worker FINGERPRINT` 预览，明确授权再加 `--apply`。

更新时先备份同名目录，验证工具版本和新会话发现。卸载将自己的 Skill 移出搜索目录并恢复备份。不得替换其他 Skill 或无关指令。
