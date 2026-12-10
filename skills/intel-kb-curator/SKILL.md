---
name: intel-kb-curator
description: 外部情报周度归并与知识库收件区消化技能（基于 intel-curator CLI），支持将一周零散的每日简报去重增量合并进专题文档（写前自动备份），以及只读扫描收件区输出归档建议清单供人工审批。Use when 每周日归并专题情报日报，或整理消化堆积在 00-收件区 的外部整理稿。
---

# Intel KB Curator — 情报周度归并与收件区消化

## 核心安全红线

1. **写前必备份 + 路径白名单**：专题增量合并仅允许写入 Profile 白名单内的目标文档，写入前必须自动全量备份原文件到 `backup_dir`。
2. **收件区绝不擅自移动或删除**：对 `00-收件区/` 的整理只输出归档/合并/清理建议表，未经用户明确确认严禁移动、改名或删除任何文件。
3. **只读区与敏感区禁入**：严禁触碰原始素材只读区（如 `10-原始素材/`）或隐私凭证区（如 `99-隐私与敏感隔离区/`）。

## 模式 A：专题日报周度归并（配置驱动）

### Step 1：列出待归并简报
```bash
intel-curator --profile <curator-profile> --list-pending [--date YYYY-MM-DD]
```
解析 stdout JSON 获取 `today`、`pending_count`、`span`、`pending_files`、`kb_root`、`target_files`、`plan_output_path`。
若 `pending_count == 0`，简洁汇报本周无新增待归并简报并结束。

### Step 2：阅读简报与现有专题文档并去重路由
- 依次读取 `pending_files` 与 `kb_root` 下的全部 `target_files`。
- 严格对比现有内容去重：仅提炼本周真正新增的高价值事实、真实案例、获客/报价/验收信号、工具栈与踩坑教训（每个专题文档最多 5 条）。
- 条目格式固定为：`- **关键词**：具体事实/做法（外部参考，来源：<日期与来源线索>）`；禁止编造数字，禁止半角 `$`（金额写 `USD` 或 `美元`）。

### Step 3：写入合并计划并执行（自动备份 + 幂等追加）
将 JSON 计划写入 `plan_output_path`。可同时写入 Step 1 返回的 `pending_files`，仅归并本次阅读的简报。
```json
{
  "weekly_summary": "本周 1–2 句核心结论",
  "updates": [
    { "file": "01-基础认知与行业背景.md", "bullets": ["- **...**：..."] }
  ]
}
```
执行应用命令（验收阶段可加 `--dry-run`）：
```bash
intel-curator --profile <curator-profile> --apply-plan "<plan_output_path>" --date "<today>"
```
校验返回 JSON 中的 `ok`、`merged_reports`、`updated_files`、`backup_dir` 及通知回执。

## 模式 B：收件区只读巡检与消化建议

```bash
intel-curator --scan-inbox "<inbox_dir>" [--stale-days 14]
```
读取返回 JSON 中的分类统计、超时未消化列表与同主题聚类，向用户输出简洁清晰的《收件区整理建议表》（建议目标目录 / 建议合并文档 / 建议归档或清理项），待用户确认后再执行具体文件操作。
