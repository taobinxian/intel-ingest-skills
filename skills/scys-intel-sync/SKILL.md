---
name: scys-intel-sync
description: 生财有术只读情报同步技能（基于 scys-mcp），支持每日精华帖与日报归档、同城未来 14 天周末线下聚会雷达、以及按关键词深挖历史精华与项目案例库。Use when 执行生财每日精华汇总、查询杭州等城市周末生财线下局、或在聊到某个赛道时检索生财有术过往高赞实盘案例。
---

# SCYS Intel Sync — 生财有术只读情报同步

## 安全与限流铁律（严禁违反）

1. **全程严格只读**：严禁调用 `topicLike`、`addCoinToTopic`、`addFavorite`、`moveFavorite`、`skillhubRateSkill`、`skillhubCreateComment` 等任何写操作工具。
2. **严禁直接抓取网页**：不得通过浏览器或 `curl` 爬取 `scys.com` 网页，所有数据统一经由 `scys-mcp` 获取。
3. **低并发与限流退避**：串行或低并发调用 `scys-mcp`；如遇 `MCP_RATE_LIMITED`，严格按返回的 `retryAfterSeconds` 等待后重试。
4. **外部资料红线**：所有产出均标注「外部社区资料，仅作参考，不代表个人对外承诺」，严禁输出任何密钥、Token 或真实服务器 IP。

## 支持的 3 种标准模式

### 模式 1：`daily-essence`（每日日报 + 24 小时新加精精华帖）
1. 获取时间窗：`TODAY`（`YYYY-MM-DD`）、`MONTH`（`YYYY-MM`）、`NOW`（当前秒级时间戳）、`START`（24 小时前秒级时间戳）。
2. 依次调用 `scys-mcp` 只读接口：
   - `getDailyReport`（无参数）：获取当期生财日报重点（`notice` 为空时直接省略，不写占位提示）。
   - `searchTopic`：`isDigested: true`、`orderBy: "gmt_digested"`、`gmtCreateStart: START`、`gmtCreateEnd: NOW`、`displayMode: 1`、`pageSize: 10`、`pageIndex: 1`（总数超 10 依次翻页）。注意字段位于 `items[i].topicDTO`，详情链接位于 `items[i].detailUrl`。
   - 对过去 24 小时新加精帖子（及日报中重点提及的精华帖），逐篇调用 `topicDetail`（传 `entityType` 与十进制字符串 `entityId`）读取完整正文（结合 `articleContent` 与非空 `articleContentContainFeishuDoc`）。
3. 按固定结构产出 Markdown：
   - `# <TODAY> 生财有术精华帖每日总结` + 元信息 + 外部资料声明
   - `## 一、当期生财日报重点`（今日信号、圈友讨论、外部工具生态，附原链接）
   - `## 二、过去 24 小时新加精精华帖总结`（每篇固定四项：**核心结论**、**适用方向**、**可复用动作**、**原帖链接**）
   - `## 三、共性观察与可借鉴点`（2–4 条，每条标明出处帖标题）
4. 写入目标知识库月份目录并读回前几行校验，再按需通过钉钉 `dws`（清空代理直连、保留 `--ai-tag=true`、校验 JSON 回执、避免半角 `$` 破坏渲染）发送精简摘要与文件附件。

### 模式 2：`local-parties`（同城未来 14 天周末线下聚会雷达）
1. 获取 `TODAY`、`NOW` 与 14 天后 `END_DATE`、`END_14D`。
2. 调用 `scys-mcp` 的 `searchParties`：`city`（如 `"杭州市"`）、`startTimeFrom: NOW`、`startTimeTo: END_14D`、`capacityStatus: "ALL"`、`pageSize: 50`（若 `hasNext=true` 顺序翻页）。
3. **以 `startTime` 秒级时间戳为权威时间**：换算本地日期与星期，仅保留周六/周日且 `partyStatus == "APPROVED"`、`lifecycleStatus != "ENDED"` 的场次（若简介文字日期与 `startTime` 冲突，以 `startTime` 为准并注明）。
4. 分类补全：
   - **重点推荐（AI 落地 / 商业化 / `typeCode == 12`）**：逐个调用 `getPartyDetail`（十进制字符串 `partyId`）补全组局官、嘉宾与具体地点；
   - **其他同城周末局（备选）**：直接用列表摘要单行简列。
5. 输出并按需推送钉钉（附名额、费用、报名截止时间与聚会链接）。

### 模式 3：`topic-research`（按主题深挖案例与项目库）
1. 针对用户指定的赛道/关键词，依次调用 `searchTopic`、`searchProjectCases`、`projectLibSearch`（每次控量 5–10 条），挑选高赞/高实操度样本调用 `topicDetail` 或 `projectLibDetail`。
2. 去水提炼为商业模式、客单价、获客方式、真实踩坑与可借鉴动作，按 `YYYY-MM-DD_<主题>_生财案例调研_整理稿.md` 写入收件区。
