---
name: multi-source-radar
description: 配置驱动的多平台公域情报雷达（支持 TikHub 9 平台与 GitHub AI Agent 热门/Watchlist 动态），完成抓取、过滤打分、跨日去重、去水摘要、知识库归档与钉钉/飞书投递。Use when 执行每日定时公域情报简报（FDE、AI 变现、GitHub AI Agent 或自定义行业赛道），或需要复用通用配置引擎快速搭建新的行业情报雷达。
---

# Multi-Source Radar — 配置驱动的多平台公域情报雷达

## 定位与架构

本技能将「采集/过滤/去重/投递」交给零依赖 CLI `intel-radar`，Agent 专注于读取 `candidates.json` 做高质量去水提炼与行动建议。
- 本地私有配置目录：`${INTEL_INGEST_HOME:-~/.config/intel-ingest-skills}`（含 `.env` 与 `profiles/<name>.json`，严禁提交至代码仓库）。
- 仓库脱敏示例模板：`profiles/*.example.json`（含 `fde`、`ai-monetization`、`github-ai-agent`、`client-industry`）。
- 本引擎不包含任何个人社交账号收藏夹抓取（已彻底移除 `douyin-open-cli` 渠道）。

## 标准执行流（定时 Sidecar 与按需通用）

### Step 1：拉取候选数据（`--fetch-only`）
```bash
intel-radar --profile <profile-name-or-path> --fetch-only [--date YYYY-MM-DD]
```
解析 stdout 输出的单对象 JSON，提取：
- `today`、`month`、`generated_at`、`candidates_path`、`kb_output_path`
- `new_count`、`seen_recent_count`、`watchlist_count`
- `tikhub_credit_text`、`platforms_ok`、`platforms_failed`

### Step 2：读取 `candidates.json` 并按赛道视角去水提炼
读取 `candidates_path`，结合目标 Profile 的角色视角生成中文 Markdown 简报：
- 优先分析 `top_new_items`（若当天 `new_count` 极少或为 0，可参考 `top_seen_recent` 并如实注明「近 24 小时新增较少」）。
- 若存在 `watchlist_updates`（如 `github-ai-agent` Profile），必须单列「重点跟踪 / 观察名单工程动态」章节，提炼近期 commits、open PR 和 open issues 的关键变化与风险信号。
- **质量与合规红线**：
  1. 坚决过滤大厂泛招聘 JD、速成培训班、「评论区领资料包」引流帖与无实证暴富口号；
  2. 所有数字、作者名与 URL 必须原样取自 `candidates.json`，严禁编造；
  3. 顶部明确标注「外部公域资料整理，仅作参考，不代表个人对外承诺」；
  4. **钉钉 Markdown 兼容红线**：正文**绝对不要出现半角 `$` 符号**（金额统一写 `USD` 或 `美元`），中文冒号放在加粗外侧（`**标题**：`），总字数控制在 3000–3400 字以内；
  5. 末尾如实记录 `tikhub_credit_text`（若有）与 `platforms_failed` 异常渠道，不得隐瞒失败。

### Step 3：写入知识库并回读校验
- 将生成的 Markdown 写入 `kb_output_path`（Overwrite 模式），随后读取前 20 行确认落盘成功且非空。
- 严禁修改只读原始素材区或触碰敏感凭证区。

### Step 4：多端投递与去重入库（`--deliver`）
```bash
intel-radar --profile <profile-name-or-path> --deliver "<kb_output_path>" --date "<today>"
```
- CLI 自动完成：钉钉私聊/群推送（清空代理直连、保留 `--ai-tag=true`、半角 `$` 自动清洗）、飞书推送（如启用）、从指定行动章节提取 1–2 条最小动作写入飞书待办（如启用，带防重），并更新 `seen_items.json`。
- 校验模式可用 `--dry-run` 跳过真实外发与状态写入。
- 解析 stdout JSON 回执，核对 `ok`、`delivered`、`dingtalk_delivered`、`feishu_delivered`、`feishu_todos`、`seen_updated`；任一失败须如实汇报，不得伪称成功。

### Step 5：汇报结果
简洁输出：新增条目数（及 Watchlist 跟踪数）、知识库落盘路径、各通道投递与待办写入回执、TikHub 余额（如适用）及核心摘要。
