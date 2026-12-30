# 本地快速召回

这是 macOS 上的可选运行路径。正在执行任务的助手只接收简短的历史线索，仍需核对当前事实和权限。服务不用云端模型，不写笔记，不执行提示中的命令。MCP 的显式长文检索仍可使用。

## 部署和回滚

安装程序依赖 Python 3.11+、macOS launchd、支持 FTS5 的 SQLite 和`install.sh` 建的固定目录（默认 `~/.agents/use-family/memory-use`，可用 `MEMORY_USE_HOME` 或 `USE_FAMILY_DIR` 改）。命令、技能链接和后台服务都指向它，与从哪里运行安装程序无关；git worktree 会被拒绝，因为它随时可能被删。先审查代码及宿主配置。编译可在同架构构建机完成。只有明确同意迁移旧插件和安装钩子时才执行 --apply。

```sh
cd ~/.agents/use-family/memory-use
mkdir -p dist
clang -O2 -Wall -Wextra -Werror scripts/recall_hook.c -o dist/recall-hook
python3 scripts/install_fast.py --apply dist/recall-hook
memory-use fast status
memory-use fast hint '发布 GitHub Release' --session demo
memory-use fast hint '发布 GitHub Release' --session demo
```

安装会切换 memory-use 的 CLI 和技能软链接，注册当前用户的 LaunchAgent，把快速钩子追加到 Codex 和 Claude Code 的配置，停用这两个宿主的旧版 memory-use 插件以免重复执行，并开启 use-live 的短提示通道。已有其他插件和钩子保持原样。安装不批准信任。请在 Codex 的 /hooks 中审核 memory-use-recall，重新打开宿主会话。旧版的 Stop 提醒、失败计数和编辑笔记的提示不迁移，原配置可恢复。重装旧版技能或升级工具管理器后应再次检查入口。

安装会打印备份目录，存放原始配置及链接清单。不要共享备份。执行 `python3 scripts/install_fast.py --rollback 备份目录` 可停止服务、恢复旧入口、还原配置；如果宿主在安装后修改了其他设置，仅合并撤销本工具的改动。冲突时会停止，避免覆盖较新的更改。索引仍留在本地。MEMORY_USE_RECALL_OFF=1 可在单个调用进程中禁用自动检索。

### 换到新版本

```sh
curl -fsSL https://raw.githubusercontent.com/leeguooooo/memory-use/main/install.sh | sh   # 或在固定目录里 git pull
python3 ~/.agents/use-family/memory-use/scripts/install_fast.py --upgrade
```

第一行更新固定目录，并把命令和技能链接指过去；第二行把后台服务也换过去，等新服务答话了才算成功。中途任何一步失败，都会放回原来的文件和链接，再启动旧服务。钩子命令不变，已有的宿主配置原样保留，不用重新审核；安装后你又打开了 memory-use 插件的，也不会替你关掉，只提示一声。`--upgrade` 沿用已装的钩子程序，要换就在后面写上新编译的文件。宿主给钩子的 timeout 短于 10 秒时会提示一声：机器很忙时光启动进程就可能超过 1 秒，宿主会因此拒绝命令。

每次都会打印备份目录。`--rollback` 最新的那个回到上一个版本，前提是旧代码还在；`--rollback` 最早的那个是卸载，旧代码删了也能用。

## 触发和预算

- 任务输入、项目首次进入、命令执行前、命令返回后及上下文压缩后分别判断。Codex 的 PostCompact 先记标志，在下一次支持上下文的事件恢复提示。退出码为零的远端失败也会从结果中识别。
- L0 在内存处理已验证的规则与术语。程序里不带任何经验：遇到什么该怎么办，只来自笔记里的规则（见下文），没有规则就不出建议。
- L1 用 SQLite FTS5 召回路径和标题，中文切成相邻双字词。只返回高匹配度的简短索引指针。L2 用有限的同义词概念表异步匹配，不使用向量模型；只在本会话及同项目下一次工具调用有机会返回，45 秒失效，换话题后丢弃。不会因慢检索阻塞用户输入。
- 每次至多一条，普通不超过 80 UTF-8 字节，重要不超过 200 字节。按字节保守限制，不包含宿主协议本身的包装。相同会话和工作目录中按主题去重，每轮最多四个不同主题，压缩后会重新计数。最多缓存 256 组会话，空闲一小时重置。服务重启也会清空去重状态。
- 前台 C 客户端只有 10 毫秒 I/O 预算，输入最大 128 KiB。服务缺失、超时或输入超限时无输出放行。进程调度和宿主加载不受这个截止时间约束。遇到系统负载尖峰不能保证绝对耗时上限。
- 服务启动后、每 60 秒在后台检查 Markdown 的元数据，只重读变化文件。忽略归档、隐藏目录、符号链接和大于 512 KiB 的文件。可手动执行 `memory-use fast index`，不建议放在前台钩子里。服务启动或索引不可用时不回退到全量扫描。
- 通过本机 Unix 套接字通信。运行状态和服务缓存目录只允许当前用户访问。索引保存相对路径、术语别名、标题词摘要、规则和提示。不留原始任务文本、工具结果或对话日志，未压缩的笔记正文不会进入自动返回值。用户主动写入的提示可能进入宿主模型上下文，不要包含个人数据、凭据和原始日志。

## 可选的规则元数据

在自己的 Markdown 中显式添加一行 JSON 注释可提供短提示。日期必须不晚于今天，示例日期请换成实际复核日。不要把他人不可信的文本当作规则。

```md
<!-- memory-use:recall {"key":"package-check","project":"sample","triggers":["package verify","包校验"],"hint":"先核对安装包校验和。","updated":"2026-12-01","review_days":90,"priority":"high","verified":true,"on_start":true} -->
```

同主题按项目、优先级、验证状态和复核日期排名。同分冲突只提醒核实，不擅自选用结论。过期规则不参与匹配。project 缺省为全局；启动提醒仅用于指定项目。项目按工作目录及其父目录名判断，同名项目应避免混用。规则仅为建议，不能改变授权范围。

## 验收

执行 `python3 -m unittest discover -s tests -p test_fast_recall.py`。CLI 接入点为 memory-use fast，MCP 接入点为 memory_hint。use-live 的 family_route 与 family_preflight 支持安装程序开启的 allow-family 标记。未启用时不查询服务。首条提示足以解决路由问题时，不必再请求完整 brief。
