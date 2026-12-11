# 电影资讯聚合助手 (Movie News Aggregator)

一款专为 **手机版 WorkBuddy** 与 **Mac / Linux 桌面端** 打造的零依赖高信噪比电影资讯聚合技能。

## 核心特点

- **参考三大 GitHub 项目架构打造**：
  - 借鉴 `2120805145/maoyan-movie-api-cf`：猫眼实时票房大盘 + 影片详情双端点融合与 TTL 缓存；
  - 借鉴 `imsyy/DailyHotApi`：统一数据适配器规范、单源故障隔离与热榜直连；
  - 借鉴 `DIYgod/RSSHub`：标准化 RSS/Atom（容错解析）与国内外权威影视媒体拓展能力。
- **Android 移动端请求头防反爬直连豆瓣**：
  - 模拟 Android Chrome Mobile 请求头 + 精确 `Referer` 绑定直连 `https://m.douban.com/rexxar/api/v2/`，无需启动无头浏览器即可稳定获取正在热映、一周口碑、即将上映、热门电影、长评与影片详情纯 JSON。
- **每小时增量抓源 + AI 初筛去噪**：
  - 内置快照异动雷达（自动捕捉豆瓣开分、评分突变 `≥0.3`、猫眼票房破亿关口），结合 AI 筛选剔除水文八卦，仅对干货条目抓取全文。
- **跨语种翻译精编 + 同事件自动合并**：
  - 自动将 Variety、Deadline、THR、IndieWire、Collider 等外媒原文提炼为中文标题 + 一句话摘要 + 核心要点，并把同一事件的中英文、跨小时报道合并成一个事件卡片。
- **双格式电影日报输出**：
  - 一键生成对话友好的 **Markdown 日报** 与暗金影院风格的 **交互式 HTML 日报**（含分类筛选、搜索、票房柱状图与折叠多源出处）。

## 安装方法

### 1. 手机版 WorkBuddy
将整个 `电影资讯聚合助手` 文件夹打包为 `.zip`，在 WorkBuddy「技能（Skill）」管理页导入启用即可。

### 2. Mac / 桌面端
软链或复制到 `~/.agents/skills/movie-news-aggregator`：
```bash
ln -s "/Users/liujianbo/Desktop/skill/电影资讯聚合助手" ~/.agents/skills/movie-news-aggregator
```

## 快速上手对话示例

- 「帮我用电影资讯聚合助手生成今天的电影日报」
- 「帮我开启每小时自动抓电影资讯，每天晚上 9 点推送电影日报」
- 「查一下电影《悲惨世界》的豆瓣和猫眼信息」
- 「把我的自建 RSSHub 北美票房榜加到电影资讯聚合源里」
- 「重点关注 诺兰、IMAX、戛纳，屏蔽 饭圈八卦」

## 运行单元测试

```bash
python3 -m unittest discover -s tests -v
```
