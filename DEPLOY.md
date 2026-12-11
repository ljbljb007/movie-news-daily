# Cloudflare Pages + GitHub Actions 自动部署指南

本项目已内置每日自动构建工作流（`.github/workflows/daily-digest.yml`）与静态站点构建脚本（`scripts/build_site.py`），每天北京时间 **21:00** 自动抓取电影资讯、AI 精编并发布到 `site` 分支，由 Cloudflare Pages 自动上线到你的二级域名（如 `movie.297281.xyz`）。

## 第 1 步：在 GitHub 仓库配置 Secrets

打开你的 GitHub 仓库 -> **Settings** -> **Secrets and variables** -> **Actions** -> **New repository secret**，添加以下变量：

| Secret 名称 | 是否必填 | 说明 |
|---|---|---|
| `MOVIE_LLM_API_KEY` | 必填 | 任意 OpenAI 兼容接口的 API Key（如 DeepSeek、硅基流动、OpenRouter、OpenAI 等） |
| `MOVIE_LLM_BASE_URL` | 可选 | 接口地址，例如 DeepSeek 填 `https://api.deepseek.com/v1`（不填默认 OpenAI 官方） |
| `MOVIE_LLM_MODEL` | 可选 | 模型名称，例如 `deepseek-chat`、`gpt-4o-mini` 等（不填默认 `gpt-4o-mini`） |

配置完成后，进入仓库的 **Actions** -> 选择 **Daily Movie Digest** -> 点击 **Run workflow** 手动触发一次，约 1~2 分钟后仓库会自动生成 `site` 分支。

## 第 2 步：在 Cloudflare Pages 绑定仓库

1. 登录 [Cloudflare Dashboard](https://dash.cloudflare.com/) -> **Workers & Pages** -> **Create** -> **Pages** -> **Connect to Git**。
2. 选择刚刚推送的 GitHub 仓库。
3. 构建设置按如下填写：
   - **Production branch**：`site`
   - **Build command**：留空
   - **Build output directory**：`/`
4. 点击 **Save and Deploy**。

## 第 3 步：绑定二级域名（`297281.xyz`）

1. 在该 Cloudflare Pages 项目页面点击 **Custom domains** -> **Set up a custom domain**。
2. 输入你想用的二级域名，例如 `movie.297281.xyz`。
3. 由于 `297281.xyz` 已托管在 Cloudflare，系统会自动添加 CNAME 记录并签发免费 HTTPS 证书，等待约 1 分钟即可访问。
