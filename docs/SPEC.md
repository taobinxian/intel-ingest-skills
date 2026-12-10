# intel-ingest-skills — 工程规格与接口契约（SPEC）

- **版本**：v1.0
- **日期**：2026-12-10
- **仓库定位**：面向个人 AI 超级个体与独立顾问的外部情报摄入技能包（`url-intel-capture`、`multi-source-radar`、`scys-intel-sync`、`intel-kb-curator`）及零依赖 Python 3 CLI 底座。
- **核心红线**：
  1. **零第三方 Python 依赖**：仅使用 Python 3.10+ 标准库（`json`, `urllib`, `subprocess`, `re`, `pathlib`, `argparse`, `dataclasses`, `concurrent.futures`, `shutil`, `datetime`, `base64`, `hashlib`, `unittest`），不依赖 PyYAML / requests 等第三方包。配置文件统一使用 **JSON**。
  2. **零硬编码个人隐私/路径/密钥**：仓库内严禁出现任何真实 API Key / Token / Cookie / 真实飞书群 ID / 真实钉钉 `openDingTalkId` / 硬编码 `/Users/<username>/...` 个人路径或主业敏感信息。所有个人运行参数通过环境变量（`.env`）和本机外部配置目录（默认 `~/.config/intel-ingest-skills/`，可用 `INTEL_INGEST_HOME` 覆盖）注入。
  3. **已移除渠道**：**严禁包含 `douyin-open-cli` 个人收藏夹数据源**（明确弃用删除）。
  4. **外部参考隔离**：所有产出的日报/整理稿/合并段落必须保留外部参考属性声明，严禁伪造数据或链接。

---

## 一、仓库目录结构

```text
intel-ingest-skills/
├── .gitignore
├── LICENSE
├── README.md
├── install.sh                      # 安装 4 个 Skill 到本地多端 Agent 目录，并软链 CLI 到 ~/.local/bin/
├── docs/
│   └── SPEC.md                     # 本工程规格书
├── profiles/                       # 仓库内置脱敏示例配置（全部不含真实凭证/群ID/个人绝对路径）
│   ├── fde.example.json
│   ├── ai-monetization.example.json
│   ├── github-ai-agent.example.json
│   ├── client-industry.example.json
│   └── fde-curator.example.json
├── scripts/
│   ├── intel-radar                 # 薄 shell 入口，转发至 python3 -m intel_ingest.radar_cli
│   └── intel-curator               # 薄 shell 入口，转发至 python3 -m intel_ingest.curator_cli
├── src/
│   └── intel_ingest/
│       ├── __init__.py
│       ├── config.py               # .env 加载、环境变量展开、Profile JSON 校验
│       ├── http_client.py          # curl / urllib HTTP 封装（支持清空代理直连、超时与状态码解析）
│       ├── dedup.py                # seen_items.json 跨日去重状态读写与过期清理
│       ├── delivery.py             # 钉钉（dws --ai-tag=true 去代理直连 + 半角 $ 清洗）与飞书推送 + 飞书待办写入
│       ├── adapters/
│       │   ├── __init__.py
│       │   ├── tikhub.py           # 统一 TikHub 9 平台采集 + 正负词/招聘/引流过滤 + 信号打分 + 余额检查
│       │   └── github_agent.py     # GitHub AI Agent 热门搜索 + README 摘要 + Watchlist 动态（迁移自 OpenClaw）
│       ├── radar_cli.py            # `intel-radar` 主命令行（--fetch-only / --deliver / --dry-run / --validate）
│       └── curator_cli.py          # `intel-curator` 主命令行（--list-pending / --apply-plan / --scan-inbox）
├── skills/
│   ├── url-intel-capture/SKILL.md
│   ├── multi-source-radar/SKILL.md
│   ├── scys-intel-sync/SKILL.md
│   └── intel-kb-curator/SKILL.md
└── tests/
    ├── test_config_and_dedup.py
    ├── test_tikhub_filtering.py
    ├── test_github_agent.py
    ├── test_delivery.py
    └── test_curator.py
```

---

## 二、核心 CLI 接口契约

### 1. `intel-radar`（多平台公域情报雷达 CLI）

#### 命令行参数
```bash
intel-radar --profile <path-or-name> --fetch-only [--date YYYY-MM-DD] [--env-file <path>] [--dry-run]
intel-radar --profile <path-or-name> --deliver <report.md> --date YYYY-MM-DD [--env-file <path>] [--dry-run]
intel-radar --profile <path-or-name> --validate
```
- `--profile`：支持传绝对/相对 JSON 路径，或传短名称（如 `fde`，按 `$INTEL_INGEST_HOME/profiles/<name>.json` → `~/.config/intel-ingest-skills/profiles/<name>.json` 顺序解析）。
- `--env-file`：可选显式 `.env` 文件；未传时按 `profile.env_files` 列表及 `~/.config/intel-ingest-skills/.env` 依次加载（**绝不覆盖已有环境变量**）。
- `--dry-run`：不执行真实外部投递（不推钉钉/飞书、不写飞书待办、不写 `seen_items.json`），返回模拟回执以便验收。

#### Profile JSON 统一 Schema
```json
{
  "name": "fde",
  "display_name": "企业AI落地与FDE公域情报",
  "timezone": "Asia/Shanghai",
  "state_dir": "${INTEL_INGEST_HOME}/state/fde",
  "raw_dir": "${INTEL_INGEST_HOME}/raw/fde",
  "output_path_template": "${KB_ROOT}/20-正式知识/05-副业与独立项目/FDE企业AI落地/每日简报/{month}/{date}_FDE公域情报.md",
  "env_files": ["${INTEL_INGEST_HOME}/.env"],
  "adapters": {
    "tikhub": {
      "enabled": true,
      "base_url": "https://api.tikhub.io",
      "token_env": "TIKHUB_API_KEY",
      "check_credit": true,
      "queries": [
        { "platform": "wechat", "label": "公众号(FDE)", "keyword": "企业AI落地", "limit": 10 }
      ],
      "filters": {
        "require_regex_any": [],
        "ai_context_terms": [],
        "negative_terms": [],
        "blocked_subreddits": [],
        "recruit_terms": [],
        "client_override_terms": [],
        "boost_terms": [],
        "hype_penalty_terms": [],
        "spam_patterns": []
      },
      "max_new_items": 30,
      "max_seen_recent": 12
    },
    "github_agent": {
      "enabled": false,
      "token_env": "GITHUB_TOKEN",
      "days": 30,
      "limit": 20,
      "topic_terms": ["ai-agent", "ai-agents", "agentic-ai", "llm-agent", "llm-agents", "autonomous-agent", "multi-agent"],
      "keywords": ["ai agent", "ai agents", "agentic", "llm agent", "llm agents", "autonomous agent", "multi-agent"],
      "blacklist": ["obra/superpowers", "langgenius/dify"],
      "watchlist": {
        "tracking": [
          { "repo": "owner/repo", "reason": "...", "focus": ["..."] }
        ],
        "watching": []
      }
    }
  },
  "delivery": {
    "dingtalk": {
      "enabled": true,
      "open_dingtalk_id_env": "DINGTALK_OPEN_ID",
      "title_template": "{date} 企业AI落地/FDE副业情报",
      "ai_tag": true,
      "sanitize_dollar": true,
      "attach_file": false
    },
    "feishu": {
      "enabled": false,
      "app_id_env": "FEISHU_APP_ID",
      "app_secret_env": "FEISHU_APP_SECRET",
      "chat_id_env": "FEISHU_TARGET_CHAT_ID",
      "title_template": "{date} 每日AI变现情报",
      "todos": {
        "enabled": false,
        "section_heading": "## 四、结合你当前底牌可直接借鉴的 1-2 个最小动作",
        "due_days": 3,
        "max_items": 2
      }
    }
  }
}
```

#### `--fetch-only` 标准输出 JSON（stdout 严格单对象 JSON，日志打到 stderr）
```json
{
  "ok": true,
  "profile": "fde",
  "today": "2026-12-10",
  "month": "2026-12",
  "generated_at": "2026-12-10 08:00:12",
  "candidates_path": ".../raw/fde/2026-12-10/candidates.json",
  "kb_output_path": ".../2026-12-10_FDE公域情报.md",
  "new_count": 18,
  "seen_recent_count": 5,
  "watchlist_count": 3,
  "tikhub_credit_text": "余额 4.39 USD / 免费额度 0.0 USD",
  "platforms_ok": ["抖音(变现案例)(5)", "B站(独立开发与接单)(10)"],
  "platforms_failed": []
}
```
- `candidates.json` 统一结构：
  - `meta`（profile、today、generated_at、tikhub_credit_text、platforms_ok、platforms_failed）
  - `top_new_items`（标准化字段：`id`, `platform`, `channel_label`, `title`, `author`, `url`, `published_at`, `summary`, `metrics`, `score`, `tags`, `extra`）
  - `top_seen_recent`（近期已看但高分样本，供当天新增少时参考）
  - `watchlist_updates`（当 `github_agent.enabled == true` 时填充：每个 `tracking`/`watching` 仓库的 stars/forks/open_issues/pushed_at、近期 5 条 commits、open PRs、open issues）

#### `--deliver <report.md> --date YYYY-MM-DD` 行为要求
1. 读取 `<report.md>`，确认文件存在且非空。
2. 若启用 DingTalk：
   - 清洗半角 `$` 为 `USD`（防钉钉 Markdown 公式渲染破坏）；
   - 通过清空代理环境变量（`env -u http_proxy -u https_proxy -u all_proxy -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY`）调用 `dws chat +messages-send`，强制保留 `--ai-tag=true` 与 `--format json --yes`；
   - 解析返回 JSON 确认投递成功（不能仅靠退出码）。
3. 若启用 Feishu：
   - 获取 `tenant_access_token` 后向目标 `chat_id` 发送飞书卡片/消息并校验 `code == 0`；
   - 若启用 `feishu.todos.enabled`，解析报告指定章节（如第四章最小动作）提取 1–2 条行动项，按标题哈希与 `feishu_todos.json` 防重后调用飞书任务 API 写入（3 天后截止）。
4. 若全部启用的投递通道成功（且非 `--dry-run`），将当日 `candidates.json` 中 `top_new_items` 的条目 ID 写入 `seen_items.json` 去重入库。
5. stdout 输出结构化 JSON 回执：
```json
{
  "ok": true,
  "dry_run": false,
  "profile": "ai-monetization",
  "date": "2026-12-10",
  "report_path": "...",
  "delivered": true,
  "dingtalk_delivered": true,
  "dingtalk_detail": {},
  "feishu_delivered": true,
  "feishu_detail": {},
  "feishu_todos": { "created": 0, "skipped_duplicate": 0, "errors": [] },
  "seen_updated": 18
}
```

---

### 2. `intel-curator`（知识库周度归并与收件区整理 CLI）

#### 命令行参数
```bash
# 模式 A：专题周度归并（泛化自 fde_weekly_kb_merge.py）
intel-curator --profile <path-or-name> --list-pending [--date YYYY-MM-DD]
intel-curator --profile <path-or-name> --apply-plan <plan.json> [--date YYYY-MM-DD] [--dry-run]

# 模式 B：收件区只读扫描与归档建议（严禁擅自移动/删除文件）
intel-curator --scan-inbox <inbox_dir> [--stale-days 14]
```

#### 模式 A 契约（向后兼容 `weekly-fde-kb-merge` 流程）
- `--list-pending`：扫描 `profile.daily_dir` 下所有 `.md` 简报，剔除 `state/merged_reports.json` 已归并文件，返回：
  `{ "ok": true, "today": "...", "pending_count": N, "span": "start ~ end", "pending_files": [...], "kb_root": "...", "target_files": [...], "plan_output_path": "..." }`
- `--apply-plan <plan.json>`：
  - 校验 `plan.json` 结构：`{"weekly_summary": "...", "updates": [{"file": "...", "bullets": ["..."]}]}`，仅允许写入 `profile.target_files` 白名单内的文档（防路径穿越）；
  - 修改前自动将目标专题文档全量备份到 `backup_dir/<today>_<timestamp>/`；
  - 在每个目标文档的 `## 周度增量沉淀` 节下追加 `### <today> 周度整理`（幂等防重：若当天小节已存在则替换或跳过，不重复堆叠）；
  - 更新 `merged_reports.json`；若配置了钉钉/飞书通知则发送精简回执；
  - 返回 JSON：`{"ok": true, "dry_run": false, "merged_reports": N, "updated_files": [...], "backup_dir": "...", "dingtalk_delivered": true}`。

#### 模式 B 契约（`--scan-inbox`）
- 严格**只读**扫描目标收件区目录（如 `00-收件区/`），按文件名日期前缀、主题标签（`日报`/`整理稿`/`方案稿`/`草案`/`调研稿`/其他）分类统计，标出超过 `stale_days` 未消化的旧文件和同主题多份文件，输出结构化 JSON，供 Agent 向用户呈现归档建议表（用户确认后才允许操作）。

---

## 三、历史代码迁移参考与清理要求

Codex 实现时请直接对照以下本机现役脚本提取已验证过的过滤逻辑、平台解析器和容错细节，**同时去除所有硬编码路径/凭证和 `douyin-open-cli` 逻辑**：

1. **TikHub 9 平台采集与 FDE 过滤逻辑**：参考 `/Users/taobinxian/fde-daily-digest/fde_daily_digest.py`（1441 行）的 `parse_wechat` / `parse_xiaohongshu` / `parse_douyin` / `parse_bilibili` / `parse_weibo` / `parse_twitter` / `parse_reddit` / `parse_youtube` / `parse_tiktok`、信号打分与 TikHub 余额查询。
2. **AI 变现采集、飞书推送与飞书待办逻辑**：参考 `/Users/taobinxian/.gemini/config/sidecars/daily-ai-monetization-digest/monetization_digest.py`（769 行）——**明确删除全部 `douyin-open-cli` 个人收藏夹相关代码与字段**，保留抖音/B站/YouTube/Reddit 采集、`SPAM_PATTERNS`、飞书单聊/群推和第四章最小动作写入飞书待办的逻辑。
3. **GitHub AI Agent 搜索与 Watchlist 动态**：完整迁移 `/Users/taobinxian/.openclaw/workspace-techlead/scripts/ai_agent_github_digest.py`（含 `TOPIC_TERMS`、`KEYWORDS`、`ADVANTAGE_PATTERNS`、`recency_score`、README 摘要、黑名单过滤）与 `/Users/taobinxian/.openclaw/workspace-techlead/scripts/github_watchlist_report.py`（含 `tracking`/`watching` 近期 commits、open PRs、open issues）到 `src/intel_ingest/adapters/github_agent.py`，并将 `ai_agent_watchlist.json` 和 `ai_agent_github_blacklist.txt` 的内容沉淀进 `profiles/github-ai-agent.example.json`。
   - **迁移验证通过后**：删除 `/Users/taobinxian/.openclaw/workspace-techlead/scripts/ai_agent_github_digest.py`（按用户明确指示清理）。
4. **周度归并逻辑**：参考 `/Users/taobinxian/fde-daily-digest/fde_weekly_kb_merge.py`（499 行）泛化为 `src/intel_ingest/curator_cli.py`。
5. **`install.sh`**：参考 `/Users/taobinxian/开发/gitRepo/agent-workflow-skills/install.sh`，除安装 4 个 Skill 到本地多端 Agent 目录（`~/.agents/skills`、`~/.codex/skills`、`~/.claude/skills`、`~/.cursor/skills`、`~/.gemini/antigravity/skills`）外，还支持将 `scripts/intel-radar` 和 `scripts/intel-curator` 软链到 `~/.local/bin/`（支持 `--dry-run`）。

---

## 四、验收标准

1. **定向单测全绿**：`python3 -m unittest discover -s tests -v` 全部通过（Mock 网络请求与外部 CLI，覆盖配置展开、去重、TikHub 过滤/打分、GitHub 搜索+黑名单+Watchlist、钉钉 `$` 清洗与去代理参数、飞书待办解析、Curator 备份与路径白名单保护、Inbox 只读扫描）。
2. **零 `douyin-open-cli` 残留**：仓库内 grep `douyin-open-cli`、`douyin_cli` 为 0 命中。
3. **零隐私/密钥硬编码**：仓库内 grep `/Users/taobinxian`、`DGbvF3FG`、`oc_a9494caf`、`sk-`、`secret` 明文值为 0 命中。
4. **CLI 实测**：
   - `scripts/intel-radar --profile profiles/fde.example.json --validate` 返回退出码 0；
   - `scripts/intel-radar --profile profiles/ai-monetization.example.json --validate` 返回退出码 0；
   - `scripts/intel-radar --profile profiles/github-ai-agent.example.json --validate` 返回退出码 0；
   - `scripts/intel-radar --profile profiles/client-industry.example.json --validate` 返回退出码 0；
   - `scripts/intel-curator --profile profiles/fde-curator.example.json --list-pending`（配合临时测试目录）与 `--scan-inbox` 正常输出合法 JSON；
   - 使用 `github-ai-agent.example.json` 实际执行一次 `--fetch-only --dry-run`（或在线拉取验证）验证能拉到 GitHub 候选与 Watchlist。
5. **OpenClaw 清理确认**：`/Users/taobinxian/.openclaw/workspace-techlead/scripts/ai_agent_github_digest.py` 已在迁移验证后删除。
