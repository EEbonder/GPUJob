# 单根部署、升级与回退

建议用受信任的 Git 仓库和带版本的 Tag 管理代码。私有分支先测试，保留历史，不强推。将仓库克隆到独立工具根的 repo 下。在仓库内执行安装。已有工作根不要重新初始化。

```bash
ROOT="$HOME/tools/gpujob"
cd "$ROOT/repo"
python3.11 install.py --user --root "$ROOT"
```

## 5.3 到 5.4

旧根、节点、队列和历史原样保留。按下方同布局流程升级控制端及每个执行器，另备份并同步同一提交的可选 Skill。不要重做 init。用户私有项目覆盖新增在配置根 overrides，撤销留档在 removed。旧版本不读取这些覆盖，回退前记录生效值，回退后显式指定原目标和执行条件再预检。保留新数据库和所有回执。全新无目标脚本需要 `--on` 或项目设置，自动化可先 `config get --entry train.py --json`。既有手写配置不重写。

## 从 5.3.0rc3 升级设置界面

先排空任务。新版本使用既有配置根，新增用户私有 preferences.toml，未设置时沿用原默认值。备份时包含该文件和 choices 目录。升级须同步受管执行器，确保项目覆盖的字面值可传到目标端。检查 `gpujob config --json` 后在 SSH 中打开 `gpujob config`。终端库缺失时可用数字菜单。旧版本忽略新偏好，回退时不要用旧库覆盖新任务或删除偏好。未确认 SSH 回执时先按原身份检查节点和工作根。

## 5.2 到 5.3

现有节点、别名、资源、TOML、队列和历史编号继续使用。先确认 `gpujob env list` 与 `gpujob project list`。`config/env-roots` 保存受信任环境目录，`choices` 保存用户选择，`discovery` 是候选清单及上次验证记录。旧版不使用这些文件。无需迁移数据库。

已有自动准备脚本需要审阅。`auto` 仅复用。`env sync` 默认预览，选定准备方式且获准后加 `--apply`。作业内准备需明确模式和 `--allow-prepare`。`run --wait` 传递程序失败码。请先排空新版本作业再回退，旧版不具备新环境选择能力。回退后同步执行器与 Skill，先用原有逻辑别名预检。若当前仓库为候选版分支，使用已审核的候选提交和标签，勿直接合并其它分支。

## 同布局升级

先查看 jobs、service status 和保留工作区。排空队列及未完成回传，确认原项目已接收文件。备份 config、runtime、logs、Skill 和用户引导。升级时保留原机密权限。停服后再备份 SQLite，核对 PRAGMA integrity_check。记录 git rev-parse HEAD 和安装解释器。先阅读目标版本的兼容要求。网络受限可从可信工作机传 Git bundle，本机 fetch 后仍执行快进更新。

```bash
gpujob service status
gpujob service stop
git status --short
git fetch --tags origin
git merge --ff-only origin/main
python3.11 scripts/manage.py upgrade --root "$ROOT"
python3.11 scripts/manage.py upgrade --root "$ROOT" --apply
gpujob --version
gpujob servers
gpujob node update worker
gpujob doctor
gpujob service start
```

逐台更新执行器。核对环境、映射和历史，再跑独立 CPU 项目。升级不触碰现有配置和结果。程序变化才会替换 app，并在 backups/previous 中保留上一个受管程序。只检查 manifest、服务、未完成作业和可执行性，无法推断所有未来版本的配置兼容性。安装器不接管未知目录。无用户级链接安装时，维护命令也应传 --no-link。

## 回退和卸载

同一数据格式才可直接回退。没有 previous 时，从 Git 取兼容提交，核对后从该树升级程序。跨格式恢复须用迁移前的专用备份，不能拿新库直接运行旧程序。不要在有新作业时覆盖旧数据库。回退后核对每台执行器和项目预检。卸载只移除受管入口和当前 app，保留配置、历史和工作根，执行前核对路径。使用原 install.py 可重装。按需单独撤下本人使用的执行器和 Skill。使用 pip 的用户在原独立环境内管理包。

```bash
gpujob service stop
python3.11 scripts/manage.py rollback --root "$ROOT" --apply
gpujob node update worker
gpujob doctor
gpujob service start
# 仅卸载时，排空后停服并预览，确认后再执行第二条
gpujob service stop
python3.11 scripts/manage.py uninstall --root "$ROOT"
python3.11 scripts/manage.py uninstall --root "$ROOT" --apply
```

## 旧布局的一次性迁移

分别盘点执行器、身份、卷、缓存、配置、外部引用和正在排队的工作。不要跨卷复制身份或让两套调度器同时分配。逐库备份，按版本和原 ID 留只读索引。把历史成果按归属移入各项目，核对原始回执、路径和完整文件摘要，修复读取方。保留原始快照与回退保障。

migrations/from_v4.py 只生成草稿，需要复核资源、输入和模板。migrations/index_history.py 在已经按本版本分离的离线根上建立索引，前提是旧账本及快照已置于 runtime/history/v4 和 v50，现行队列位于 runtime，runtime/receipts 下的每个已回收作业已具备 receipt.json 与 delivery.json。不要把它当作自动搬迁器。迁移前后的卷、项目所有权、SHA-256 和可恢复性都需单独核实。
