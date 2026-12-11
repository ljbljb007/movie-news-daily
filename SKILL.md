---
name: movie-news-aggregator
version: 1.0.0
display_name: 电影资讯聚合助手
display_name_en: Movie News Aggregator
description: >-
  电影资讯聚合助手：多源定时抓取国内外电影行业资讯、票房大盘与豆瓣榜单；AI 初筛去噪只留干货，抓取原文生成中文标题、一句话摘要与核心要点，自动跨源跨时段合并同一事件减少重复报道，并生成 Markdown 与交互式 HTML 电影日报。
  触发词：「电影资讯聚合助手」「电影日报」「电影新闻汇总」「每日电影资讯」「聚合电影新闻」「查电影票房评分」「电影行业动态」。
  当用户想要汇总最新电影行业新闻、查看今日电影日报、配置每小时自动抓新闻与每日定时推送、或查询某部电影的豆瓣与猫眼详情时使用。
description_zh: >-
  电影资讯聚合助手：参考 maoyan-movie-api-cf、DailyHotApi 与 RSSHub 架构，每小时抓取国内外电影资讯、猫眼票房与豆瓣 rexxar 移动端纯 JSON 数据；AI 初筛干货、抓取原文并生成中文标题/摘要/要点，自动合并同一事件，输出 Markdown 与可交互 HTML 电影日报。
description_en: >-
  Movie News Aggregator for WorkBuddy and desktop: Hourly multi-source film news & chart ingestion using Android mobile headers against Douban rexxar v2 JSON API (no headless browser), Maoyan box office, international film RSS, and Chinese vertical feeds; AI triage, full-text extraction, Chinese translation & bullet summaries, cross-source event merging, and daily Markdown/HTML newspaper generation.
---

# 电影资讯聚合助手 (Movie News Aggregator)

面向影迷与影视从业者的**高信噪比、低反爬风险、跨语种事件合并**电影资讯聚合助手，**同时兼容「手机版 WorkBuddy 定时任务」与「Mac/Linux 本机定时/守护运行」**。脚本全部基于 **Python 3 标准库（零第三方依赖）**，在 WorkBuddy 沙箱内无需配置任何外部 LLM API Key，直接由 WorkBuddy 内置大模型完成初筛、翻译精编与跨时段合并。

> **路径约定**：下文中的 `<SKILL_DIR>` 指本 `SKILL.md` 所在目录（主脚本为 `<SKILL_DIR>/scripts/movie_aggregator.py`）。
> - 在 **WorkBuddy（手机版 / 云端）** 中，统一加上 `--data-dir ./.movie-news-aggregator` 将数据库与日报持久化在当前工作区；
> - 在 **Mac / Linux 本机** 可省略 `--data-dir`（默认 `~/.movie-news-aggregator`）。

---

## 核心能力与架构亮点

1. **融合三大开源项目设计精华**（详见 [references/architecture-and-sources.md](./references/architecture-and-sources.md)）：
   - **`maoyan-movie-api-cf`**：猫眼双端点融合（实时票房大盘 + 影片详情 API）+ TTL 缓存 + 透明降级元信息。
   - **`DailyHotApi`**：统一归一化数据结构 + 模块化源注册表 + 单源隔离容错（单源异常绝不拖垮整轮采集）。
   - **`RSSHub`**：标准 RSS/Atom（含畸形 CDATA 容错解析）+ 电影节/好莱坞行业权威源（Variety、Deadline、THR、IndieWire、Collider）+ 免代码自定义 RSS / RSSHub 路由扩展。
2. **零无头浏览器防反爬设计**：
   - 豆瓣全线采用模拟 **Android 移动端 Chrome 请求头** + 精确 `Referer` 绑定直连 `https://m.douban.com/rexxar/api/v2/`，稳定返回纯 JSON，**无需启动 Playwright/Puppeteer**。
   - 叠加域名级串行节流、启动随机抖动、HTTP TTL 缓存、ETag/`If-Modified-Since` 增量请求与熔断指数退避。
3. **两阶段 AI 漏斗 + 异动雷达 + 跨源跨时段合并**：
   - 先由脚本完成**快照异动雷达**（豆瓣开分/评分突变 `≥0.3`、猫眼票房破亿关口）、URL 指纹去重、垃圾过滤与预聚类；
   - 再由 AI 按 [references/editorial-rubric.md](./references/editorial-rubric.md) **只筛选真正有干货的内容**，仅对入选条目抓原文全文，生成中文标题（英文原文自动保留原标题）、一句话摘要与核心要点，并将同一事件跨媒体、跨小时合并到同一个 `cluster_id`。

---

## 工作流程（请严格按场景执行）

### 场景 A：立即聚合一轮并生成/更新今日电影日报（用户主动触发）

当用户说「生成今天的电影日报」「抓一轮最新电影资讯」「看看今天电影圈有什么大事」时，按以下 **5 步流水线** 执行：

#### 第 1 步：抓取信息源并获取待初筛清单
```bash
python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator fetch --no-jitter --limit-pending 35
```
查看返回的 JSON：
- `pending_triage`：本轮新入库的待初筛条目（含 `id`, `source_name`, `category`, `lang`, `title`, `desc`, `signal_score`, `pre_cluster_key`）。
- `existing_today_clusters`：今天前几轮已经整理好的事件列表（用于后续**跨时段合并**）。
- `degraded_sources`：若有降级/失败信息源，记录并在最终报告如实披露。

> 若 `pending_triage` 为空且 `existing_today_clusters` 非空，直接跳到 **第 5 步** 生成当前最新日报。

#### 第 2 步：AI 初筛（只留真正有干货的内容）
严格对照 [references/editorial-rubric.md](./references/editorial-rubric.md) 的筛选标准，从 `pending_triage` 中挑出 **8~18 条**真正有价值的条目（`approve_ids`），其余低价值/水文/重复热搜词归入 `reject_ids`：
```bash
python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator reject --ids "<reject_id_1>,<reject_id_2>,..."
```

#### 第 3 步：只对入选条目抓取原文全文
```bash
python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator fetch-articles --ids "<approve_id_1>,<approve_id_2>,..."
```
脚本会根据条目类型自动抽取正文（JSON-LD `articleBody` / 清洗后的正文 `<p>` 段落 / 豆瓣 Rexxar 详情与高赞影评 / 猫眼详情）。

#### 第 4 步：AI 中文精编与同事件自动合并
阅读第 3 步返回的 `articles` 原文全文，结合 `existing_today_clusters` 与 `pre_cluster_key`：
1. 将报道**同一事件**的中英文多篇条目（如 Variety + Deadline + 1905 同时报道同一部电影定档或同一票房新闻）归为同一个 cluster；若该事件今天早些时候已收录在 `existing_today_clusters` 中，填入 `merge_into_cluster_id` 进行追加演进。
2. 英文标题翻译为地道、克制的中文影视行业标题（`title_zh`），并保留英文原标题（`title_orig`）。
3. 基于原文事实提炼**一句话摘要**（`summary_zh`）和 **2~4 条干货核心要点**（`key_points`，严禁编造原文未提及的票房数字、档期或人名）。
4. 评定 `category`（`industry`/`boxoffice`/`release`/`awards`/`review`/`signal`/`news`）和重要度 `importance`（`S`/`A`/`B`/`C`/`D`）。
5. 写入保存（推荐将 JSON 写入临时文件或直接通过 `--json` / `--file -` 传入）：
```bash
python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator save-curated --reject-remaining --file - <<'EOF'
{
  "clusters": [
    {
      "merge_into_cluster_id": "",
      "source_item_ids": ["id1", "id2"],
      "category": "industry",
      "importance": "A",
      "title_zh": "中文标题",
      "title_orig": "Original English Headline (if English)",
      "summary_zh": "一句话讲清发生了什么及行业影响。",
      "key_points": ["要点1（含具体数据/人名/时间）", "要点2"],
      "movie_entities": ["片名1"]
    }
  ]
}
EOF
```

#### 第 5 步：渲染输出 Markdown + 交互式 HTML 电影日报
```bash
python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator digest --format all
```
按照 [references/report-templates.md](./references/report-templates.md) 的交付规范：
- 在对话中直接输出**高信噪比 Markdown 日报精华**（保留原始出处链接与多源合并标记）；
- 附上生成的交互式 HTML 日报文件链接（`html_path`）方便用户离线打开筛选检索；
- 若存在 `degraded_sources`，必须在结尾用一句话透明告知。

---

### 场景 B：配置「每小时抓一轮 + 每日自动推送日报」定时任务

#### 模式 A：WorkBuddy 环境（手机版 / 云端 —— 优先）

> **强制执行规则（不可跳过）**：
> 1. **必须实际调用 WorkBuddy 的「创建定时任务」系统工具**，将以下 **2 个定时任务** 真正写入用户的定时任务列表，**严禁只回复文字教用户自己创建！**
> 2. **频率遵守平台限制**：WorkBuddy 最低定时间隔为 **1 小时**，每小时采集任务使用 `0 * * * *`（每小时一次），由脚本内 `--jitter-min 10 --jitter-max 45` 自动叠加密钥级随机秒数防反爬。
> 3. **静默原则**：每小时采集任务平时静默积累，**仅当检测到 `S` 级重大突发新闻（`s_tier_alerts` 非空）时**立即给用户发快讯提醒；日常汇总在每天固定时间由日报推送任务一次性发出。

调用 WorkBuddy 定时任务工具创建以下两个任务：

1. **任务 1：每小时采集与AI初筛归并**
   - **任务名称**：`电影资讯聚合：每小时抓取初筛`
   - **执行频率**：每 `1` 小时执行一次（`0 * * * *`）
   - **定时任务执行指令**：
     > 1. 运行 `python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator fetch --jitter-min 10 --jitter-max 45 --limit-pending 35`；
     > 2. 若 `pending_triage` 非空，按 `<SKILL_DIR>/references/editorial-rubric.md` 初筛出有干货的条目（其余 `reject`），仅对入选条目运行 `fetch-articles`，再进行中文标题/摘要/要点精编与同事件合并后运行 `save-curated --reject-remaining`；
     > 3. 仅当 `s_tier_alerts` 非空时立即向用户发送 1 条简短突发快讯；否则保持静默，不打扰用户。

2. **任务 2：每日电影资讯日报推送**
   - **任务名称**：`电影资讯聚合：每日电影日报`
   - **执行频率**：每天固定时间执行（默认每晚 `21:00`，即 `0 21 * * *`；若用户指定早报如 `09:00` 则按用户时间）
   - **定时任务执行指令**：
     > 1. 先补抓一轮确保数据最新：`fetch --jitter-min 5 --jitter-max 20`，若有未归并的优质条目先完成 `fetch-articles` 与 `save-curated --reject-remaining`；
     > 2. 运行 `python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator digest --format all`；
     > 3. 读取生成的 Markdown 日报并在对话中发送给用户，同时附上交互式 HTML 日报路径（如有 `degraded_sources` 一并如实标注）。

创建完成后，向用户明确汇报已创建的两个定时任务名称、周期、存储目录与查看/管理方式；若系统工具返回错误，必须如实报告报错原因。

#### 模式 B：Mac / Linux 本机无头自动运行（配合 Webhook 推送）

如果用户在本地终端希望全自动后台运行（不经过 WorkBuddy 对话窗口），可配置环境变量 `MOVIE_LLM_API_KEY`（及可选 `MOVIE_LLM_BASE_URL`、`MOVIE_LLM_MODEL`）与推送渠道，通过本机 `cron` 调用：
- 每小时静默抓取归并：`0 * * * * python3 <SKILL_DIR>/scripts/movie_aggregator.py auto-run --notify`
- 每晚 21:00 推送日报：`0 21 * * * python3 <SKILL_DIR>/scripts/movie_aggregator.py digest --format all --notify`

---

### 场景 C：单片档案查询 / 信息源与偏好管理

| 用户需求 | 执行命令 |
|---|---|
| 查询某部电影豆瓣+猫眼双源详情 | `python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator movie-info --query "<片名>"` |
| 添加自定义 RSS / RSSHub 源 | `python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator sources add-rss --name "<源名称>" --url "<RSS地址>" --lang en` |
| 接入自建 DailyHotApi 实例 | `python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator sources set-dailyhot --url "https://你的域名" --routes "douban-movie,douban-group"` |
| 设置重点关注/屏蔽关键词 | `python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator config --watch "诺兰,IMAX,戛纳" --mute "饭圈,路透"` |
| 配置企微/飞书/钉钉/Bark/ntfy 推送 | `python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator config --feishu-webhook "<url>"` |
| 查看今日采集统计与健康状态 | `python3 <SKILL_DIR>/scripts/movie_aggregator.py --data-dir ./.movie-news-aggregator status` |

---

## 编辑与可信度红线（必须遵守）

1. **绝不编造未在抓取结果中出现的数据**：所有评分、票房数字、定档日期、演员导演名单必须严格来自脚本抓取的原文或接口 JSON；抓取不到时如实写“暂无/未披露”。
2. **禁止低价值灌水**：明星私生活八卦、纯凑字数盘点（“你绝对错过的10部片”）、无实质内容的饭圈热搜必须过滤掉。
3. **跨源必须给全出处**：合并后的同一事件必须保留所有原始媒体名称与可点击原链接，让读者可一键回溯原文。
4. **数据源状态透明**：任何源遇到 403/429/超时进入熔断冷却时，严禁静默装作无事发生，必须在日报末尾透明提示。

---

## 参考文档
- AI 初筛标准、翻译规范与事件合并 Schema：[references/editorial-rubric.md](./references/editorial-rubric.md)
- 日报输出模板与重要度分级说明：[references/report-templates.md](./references/report-templates.md)
