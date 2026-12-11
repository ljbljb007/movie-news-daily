# 架构设计与防反爬技术规范

本技能在设计时深度吸收并融合了 3 个优秀开源项目的核心工程思想，并针对 **WorkBuddy 无头浏览器受限环境** 与 **国内电影站点反爬特征** 做了专门重构。

---

## 一、对 3 个参考 GitHub 项目的借鉴与演化

### 1. `2120805145/maoyan-movie-api-cf`（猫眼电影数据融合与缓存架构）
- **借鉴点**：
  - **双端点融合**：结合 `api.maoyan.com/mmdb/movie/v3/{movieId}.json`（片名/外文名/剧情简介/片长/地区/上映日）与 `piaofang.maoyan.com`（实时票房/累计票房/票房占比/排片率/大盘数据）。
  - **TTL 缓存策略**：对低频变动影片详情使用 3600 秒缓存、实时票房大盘使用 900 秒缓存，避免重复轰炸源站。
  - **统一 `_meta` 可观测性**：返回结构中包含 `fromCache`、`dataSources`、UTC+8 请求时间及降级状态。
- **本技能优化**：
  - 在原有详情接口基础上补充了 `m.maoyan.com/ajax/movieOnInfoList`（热映）、`comingList`（待映定档）、`mostExpected`（最受期待榜）与 `piaofang.maoyan.com/dashboard-ajax/movie`（全网大盘 JSON），无需解析脆弱的票房 HTML 正则即可直接拿到结构化实时票房。

### 2. `imsyy/DailyHotApi`（统一适配器模型与热榜聚合规范）
- **借鉴点**：
  - **统一归一化数据模型**：无论上游是 JSON、HTML 还是 RSS，进入存储前统一映射为标准结构（`id`, `source_id`, `source_name`, `category`, `title`, `url`, `mobile_url`, `desc`, `hot_score`, `published_at`, `cover`, `extra`）。
  - **模块化源注册表 + 单源异常隔离**：每个信息源独立异常捕获与统计，任意一个站点超时或限流不会中断整轮聚合。
- **本技能优化**：
  - 不仅支持直连用户自建的 DailyHotApi 实例（`sources set-dailyhot`），还内置了纯 Python 直采的百度电影热搜、微博影视关键词热搜（动态联动当日院线片名过滤掉娱乐八卦噪音）、B站影视区排行（过滤纯剪辑水视频，优先保留深度拉片/影评）。

### 3. `DIYgod/RSSHub`（标准化 RSS/Atom 与榜单路由范式）
- **借鉴点**：
  - **统一内容源接入规范**：用标准 RSS/Atom 解析器承载大量垂直媒体，并支持随时免代码挂载任意 RSSHub 路由（如自建 RSSHub 的 `/douban/movie/ustop`北美票房榜等）。
- **本技能优化**：
  - 原生内置 5 个高权威国际电影行业 RSS（Variety Film、Deadline Film、The Hollywood Reporter Movies、IndieWire、Collider Movie News）与国内官方垂直源 1905 电影网快讯。
  - 针对部分国外站点偶发畸形 XML / 未闭合 CDATA 导致标准 XML 解析器报错的问题，内置**正则容错回退解析器**与控制字符清洗。

---

## 二、豆瓣防反爬核心设计：Android 移动端请求头直连 `rexxar/api/v2/`

### 为什么不抓取 PC 端网页或启动 Playwright？
1. 豆瓣 PC 端（`movie.douban.com`）对高频/数据中心 IP 极易触发 `sec.douban.com` 图形验证码或返回残缺 HTML；
2. 手机版 WorkBuddy / 轻量化终端通常没有预装或无法启动无头浏览器（Chromium），启动浏览器内存开销大且耗时长。

### 豆瓣 Rexxar v2 移动端纯 JSON 方案
直接调用 `https://m.douban.com/rexxar/api/v2/` 系列内部移动端接口，核心要点如下：

1. **模拟真实 Android Chrome Mobile UA 池轮换**（6 款主流机型 Chrome UA 随机/按源分配）。
2. **严格匹配 `Referer` 与 `Origin` 校验**：豆瓣 `subject_collection` 接口会校验请求来源页，若缺失或写错会返回 `invalid_request`：
   - 榜单集合接口 `https://m.douban.com/rexxar/api/v2/subject_collection/{col}/items?start=0&count=15&for_mobile=1`
     → 必须配对 `Referer: https://m.douban.com/subject_collection/{col}`
   - 影片详情接口 `https://m.douban.com/rexxar/api/v2/movie/{id}?for_mobile=1`
     → 必须配对 `Referer: https://m.douban.com/movie/subject/{id}/`
   - 热门长评接口 `https://m.douban.com/rexxar/api/v2/movie/{id}/reviews?start=0&count=3&order_by=hot&for_mobile=1`
     → 必须配对 `Referer: https://m.douban.com/movie/subject/{id}/`
3. **补全 CORS 移动端标头**：`Origin: https://m.douban.com`、`Accept: application/json, text/plain, */*`、`Accept-Language: zh-CN,zh;q=0.9`、`Sec-Fetch-Site: same-origin`、`Sec-Fetch-Mode: cors`、`Sec-Fetch-Dest: empty`。

### 已内置的豆瓣 Rexxar 集合端点
| Source ID | Collection ID | 用途 |
|---|---|---|
| `douban_showing` | `movie_showing` | 正在热映影片及评分/评价人数监控 |
| `douban_weekly` | `movie_weekly_best` | 豆瓣一周口碑榜 |
| `douban_hot` | `movie_hot_gaia` | 豆瓣热门电影趋势 |
| `douban_soon` | `movie_soon` | 即将上映新片 |
| `douban_realtime` | `movie_real_time_hotest` | 豆瓣实时热门电影 |
| `douban_reviews` | `movie/{id}/reviews` | 自动跟踪热映前 3 部电影的高赞长评 |

---

## 三、全链路防风控与正文抽取安全机制

1. **域名级串行节流**：对 `douban.com` / `maoyan.com` / `weibo.com` 同域请求强制间隔 **1.2 ~ 2.6 秒随机延迟**；其他站点间隔 0.4 ~ 1.0 秒。
2. **条件 GET 与本地 SQLite 缓存**：RSS/Atom 自动保存 `ETag` 与 `Last-Modified`，命中 `304 Not Modified` 零正文传输。
3. **熔断与指数退避**：检测 HTTP 403/429、重定向至 `sec.douban.com` / `verify.meituan.com` 或响应体含 `invalid_request` 时立即触发熔断冷却（15m → 30m → 60m → 180m）。
4. **防 JS 污染的文章正文抽取**：针对 Variety 等站点在 `<script>` 内混淆代码里包含 `<p>` 片段的问题，`extractor.py` 先提取 `<script type="application/ld+json">` 中的 `articleBody`，随后**彻底剥离所有 `<script>` / `<style>` / `<nav>` / `<aside>` / `<footer>` 标签**，再提取 `<article>`/`<main>` 内的 `<p>` 段落并做 `html.unescape()` 还原。
