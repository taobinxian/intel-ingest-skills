# intel-ingest-skills

面向个人 AI 超级个体与独立顾问的外部情报摄入技能包与零依赖 Python CLI 底座，适配 Antigravity、Claude Code、Codex、Cursor 等多端 Agent。

## 包含的 4 个正交技能

| Skill | 定位 | 典型场景 |
| :--- | :--- | :--- |
| [`url-intel-capture`](skills/url-intel-capture/SKILL.md) | 单条外部链接统一摄入与知识库落盘 | 随手发送文章、公众号、头条、B站、抖音、小红书、YouTube、GitHub 链接，自动查重、抓取/转写、去水拆解并落入收件区 |
| [`multi-source-radar`](skills/multi-source-radar/SKILL.md) | 配置驱动的多平台公域情报雷达 | 一套零依赖 Python CLI + JSON Profile 跑通 TikHub 9 平台（FDE / AI 变现等）与 GitHub AI Agent 热门/Watchlist 日报，支持钉钉/飞书双推与飞书待办 |
| [`scys-intel-sync`](skills/scys-intel-sync/SKILL.md) | 生财有术只读情报同步 | 通过 `scys-mcp` 严格只读拉取生财日报+24h 精华、同城 14 天线下聚会与专题案例库，内置防限流退避与安全边界 |
| [`intel-kb-curator`](skills/intel-kb-curator/SKILL.md) | 情报周度归并与收件区消化 | 将一周新增的每日简报去重增量合并进专题文档（写前自动备份）；只读扫描收件区输出归档映射清单供人机审批 |

## 安装与配置

需要 Python 3.10+。启用钉钉投递时另需已登录的 `dws`。

```bash
# 1. 安装 4 个 Skill 到本地 Agent 目录并软链 intel-radar / intel-curator 到 ~/.local/bin
./install.sh

# 2. 复制示例配置到本机私有目录（严禁将真实凭证提交到仓库）
mkdir -p ~/.config/intel-ingest-skills/profiles
cp profiles/fde.example.json ~/.config/intel-ingest-skills/profiles/fde.json
cp profiles/ai-monetization.example.json ~/.config/intel-ingest-skills/profiles/ai-monetization.json
cp profiles/github-ai-agent.example.json ~/.config/intel-ingest-skills/profiles/github-ai-agent.json
cp profiles/client-industry.example.json ~/.config/intel-ingest-skills/profiles/client-industry.json
cp profiles/fde-curator.example.json ~/.config/intel-ingest-skills/profiles/fde-curator.json
```

在本机私有 `.env` 里按启用的 Profile 设置 `TIKHUB_API_KEY` 或 `GITHUB_TOKEN`。GitHub 支持匿名拉取，使用完整搜索词集时建议配置令牌以减少限流。用 `KB_ROOT` 指定知识库根目录，用 `INTEL_INGEST_HOME` 指定 Profile 与运行状态目录。消息接收人与应用凭据对应的环境变量名见各 Profile 的 `delivery` 配置。

```bash
./install.sh --dry-run
scripts/intel-radar --profile profiles/github-ai-agent.example.json --validate
intel-radar --profile github-ai-agent --fetch-only --dry-run
intel-curator --scan-inbox "${KB_ROOT}/00-收件区" --stale-days 14
python3 -m unittest discover -s tests -v
```

Radar 的 `--fetch-only` 生成候选文件，Agent 按 `kb_output_path` 归档 Markdown 后，再用同一 Profile 和日期运行 `--deliver`。采集试跑仍会请求数据源，候选写入 `raw_dir/dry-run/`，可用返回的 `candidates_path` 查看。投递试跑只返回模拟回执。配置校验可离线运行。

配置 Curator 后，先用 `--list-pending` 取得待归并简报与白名单。生成计划时可把返回的 `pending_files` 一并写入计划，锁定本次处理范围。用 `--apply-plan PLAN.json --dry-run` 预览新增与更新，然后执行实际归并。

详细工程契约与 Profile Schema 见 [`docs/SPEC.md`](docs/SPEC.md)。

## 许可

[MIT](LICENSE)
