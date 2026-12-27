# 今日经纬

面向亲友小圈层（邀请制）的中文全球热点新闻简报应用：覆盖亚洲、北美与欧洲，按成员时区生成早报、午报与晚报，并坚持在应用内阅读发布方原文。

> 当前进度：**M0-01、M0-02、M1-01、M1-02、M1-03、M1-04、M1-05、M1-06 已完成**。页面目前是工程启动页，尚无新闻、账号或推送功能；19 个候选来源已登记，当前 3 个为 `active`（`fed_press_rss`、`cna`、`china_news_service`；采集/全文/摘要/成员分发，图片、离线缓存、公开网址外发与摘要外发关闭），`ec_press_rss` 因详情页为 JS 应用壳已被负责人暂停（`disabled`/`allow_fetch=false`），其余 15 个未批准候选保持 `disabled`；数据库已建立 34 张表、8 个迁移（当前 head `0008_pause_ec_press_rss`）与任务租约队列。M1-03 自动化验收与 4 来源受控真实联调记录见验收/审批文档；M1-04 实现四时间戳、地域筛选、同稿去重/转载链、事件聚类/拆分与统一 24 小时窗口；M1-05 实现同版摘要绑定与缓存、月度全口径预算（固定 80、120 预警、150 熔断）、并发预占与结算，以及摘要 + `EventVersion` + 检索向量原子发布；M1-06 实现同址条件复查（ETag/Last-Modified/正文哈希）、更正旧版停推与新版本/新摘要绑定、严重更正成员提示（已读/已收、重跑幂等）、404/410 与撤稿声明穿透清理、多来源撤回降级与事件撤回说明；Worker 已注册 `summary.progress` 与受环境门控的 `recheck.articles` 处理器；M1-05/M1-06 仅用 stub 与合成样本（后端 121 项测试通过），**未启用真实模型凭据、未执行真实摘要/分发/邮件/推送、未执行真实来源复查**；开发默认离线模式。完整路线见 [开发计划](docs/开发计划.md)，技术契约见 [开发设计](docs/开发设计.md)，来源审查材料见 [docs/sources/review.md](docs/sources/review.md)，审批与联调记录见 [docs/sources/approvals.md](docs/sources/approvals.md)。

## 技术栈与结构

- 前端：Vue 3.5 + TypeScript 5.6 + Vite 6 + Vitest + Playwright，经 Caddy 同源提供静态产物与 `/api/*` 反代。
- 后端：FastAPI + Pydantic v2 + SQLAlchemy 2（async）+ asyncpg + Alembic，Python 3.12；Worker 与 API 共用镜像、独立进程。
- 数据与网关：PostgreSQL 16、Caddy 2.8；`docker-compose.yml` 为单机生产编排，`docker-compose.dev.yml` 仅用于本地开发/测试。

```text
backend/      FastAPI、Alembic 迁移、配置、Worker、pytest
frontend/     Vue 应用、Vitest 单测、Playwright E2E 与镜像构建
deploy/       Caddyfile（生产自动 HTTPS）与 Caddyfile.dev（本地内部 CA）
scripts/      verify.ps1 统一验证入口
docs/         设计文档、开发计划、阶段任务单与验收记录
```

## 环境要求

- 推荐使用 Docker Desktop（Windows 上启用 WSL 2 / Linux 容器后端）与 Docker Compose v2+。
- 仓库根目录的宿主机只需 Docker、Git 与 PowerShell；Node 22、Python 3.12、PostgreSQL 16、Caddy 和 Playwright 都在容器内运行，不必在宿主机安装。
- 本地开发默认入口为 `https://localhost:8443`，仅绑定 `127.0.0.1`。生产入口为 80/443（由 `SITE_ADDRESS` 与证书配置决定）。

## 首次启动

在仓库根目录执行：

```powershell
Copy-Item .env.example .env
$dc = @('-f', 'docker-compose.yml', '-f', 'docker-compose.dev.yml')
docker compose @dc config --quiet
docker compose @dc build
docker compose @dc up -d --wait postgres
docker compose @dc run --rm api alembic upgrade head
docker compose @dc up -d --wait
docker compose @dc ps
```

- `.env.example` 只含本地占位值；`.env` 已被 Git 忽略，禁止把真实凭据写入模板或提交到仓库。
- `docker-compose.dev.yml` 使用独立项目 `today-meridian-dev` 与独立数据卷；API/Worker 只接入内部网络（`internal: true`），默认不发起真实外网请求。
- 服务就绪后打开 `https://localhost:8443`。接口探针：
  - 存活：`GET https://localhost:8443/api/v1/health/live`（不依赖数据库，正常返回 200）。
  - 就绪：`GET https://localhost:8443/api/v1/health/ready`（数据库可用时 200；不可用时 503 且错误码 `NOT_READY`）。
- 停止：`docker compose @dc down`；连同本地数据卷重置：`docker compose @dc down -v`。请勿对生产项目使用 `down -v`。

## 本地 HTTPS 证书信任（可选）

开发环境由 Caddy 内置 CA（`tls internal`）签发 `localhost` 与 `caddy` 证书。自动化测试已忽略本地证书校验；如需在浏览器中不出现证书警告，可将 Caddy 根证书加入**当前用户**的受信任根存储：

```powershell
New-Item -ItemType Directory -Force secrets | Out-Null
docker compose @dc cp caddy:/data/caddy/pki/authorities/local/root.crt secrets/caddy-root.crt
Import-Certificate -FilePath .\secrets\caddy-root.crt -CertStoreLocation Cert:\CurrentUser\Root
```

- `secrets/` 已被忽略，根证书与私钥不要提交或分享；导入后重启浏览器。
- Chrome / Edge 使用 Windows 证书存储；Firefox 若未启用系统根证书，需要在浏览器设置中单独导入。
- 不需要本地信任时，可直接使用 `curl.exe -k https://localhost:8443/api/v1/health/ready`，或在浏览器中临时接受警告。撤销信任可删除 `Cert:\CurrentUser\Root` 中主题为 Caddy Local Authority 的证书。

## 统一验证

```powershell
./scripts/verify.ps1 -Suite smoke
./scripts/verify.ps1 -Suite backend
./scripts/verify.ps1 -Suite frontend
./scripts/verify.ps1 -Suite e2e
./scripts/verify.ps1 -Suite all
```

若本机 PowerShell 执行策略禁止直接运行 `.ps1`（默认的 `Restricted` 即如此），可在当前会话临时放开进程级策略后运行相同脚本，或直接：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
./scripts/verify.ps1 -Suite all
# 等价的一次性方式
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify.ps1 -Suite all
```

验证组说明：

| 组 | 实际执行内容 |
| --- | --- |
| `smoke` | Compose 校验/构建 → 启动 PostgreSQL → Alembic 迁移 → 启动 API/Worker/网关 → 经 Caddy 检查健康 200 → 停库检查 503 `NOT_READY` → 恢复后 200 → Worker 心跳、优雅停止（退出码 0）与重启。结束后保留开发栈以便直接打开页面。 |
| `backend` | 在隔离项目 `today-meridian-test` 中先执行测试库守卫（`TEST_DATABASE_URL` 必须指向独立的 `*_test` 库，否则拒绝），再真实连接 PostgreSQL 运行 pytest；结束后移除该项目容器、网络与数据卷。 |
| `frontend` | 在 Node 22 容器内依次执行 `vue-tsc --noEmit`、`vitest run` 与生产构建 `vite build`。 |
| `e2e` | 在隔离项目 `today-meridian-e2e`（独立数据卷、宿主端口 18443）启动整套栈，并在 Playwright 容器内运行 Chromium E2E；结束后清理。 |
| `all` | 依次执行以上四组，任一组失败即返回非零退出码。 |

首次运行 `e2e` 会拉取带浏览器的 Playwright 镜像，耗时取决于网络。任何未执行、跳过或缺少服务的项目都不能记为通过。

## 运行模式与安全边界

| 变量 | 默认值 | 当前阶段含义 |
| --- | --- | --- |
| `SOURCE_MODE` | `fixture` | 只使用合成样本；真实抓取必须待负责人完成来源授权后启用 |
| `LLM_MODE` | `stub` | 不调用真实模型 |
| `MAIL_MODE` | `capture` | 邮件仅进入测试收件箱（M2 接入） |
| `PUSH_MODE` | `stub` | 不发送真实推送（M3 接入） |
| `FIXED_MONTHLY_CNY` / `BUDGET_WARN_CNY` / `BUDGET_CAP_CNY` | `80` / `120` / `150` | 预算报警与熔断阈值（M1-05 接入） |

- 生产启动前必须替换本地占位凭据、设置真实 `SITE_ADDRESS` 并按阶段启用所需外部服务；`docker-compose.yml` 本身不含密钥。
- 当前尚未执行真实 AI 摘要、成员分发/推送、账号、阅读或备份逻辑；备份容器在 M4-01 接入。M1-02 已建立 34 张业务表、14 个固定分类、6 个来源模板及租约任务队列；M1-03 已实现来源适配器、SafeHttpClient、RobotsGuard、原子每日配额、正文抽取与审计；M1-04 已实现四时间戳与回源、地域筛选（仅国籍不入选）、URL/原稿编号/SimHash/署名去重与转载链、事件聚类与拆分、实质进展 `PendingProgress` 及统一 24 小时窗口；M1-05 已实现同版摘要绑定与缓存复用、摘要校验、月度全口径预算（固定 80/120 预警/150 熔断）、并发预占与结算，以及摘要、`EventVersion` 主引用与检索向量的同事务发布；M1-06 已实现同址复查（304 不增版、正文变化生成更正版本、404/410 与撤稿声明撤回）、更正时旧版先停推且模型中断不回退、严重更正仅提示已读/已收成员且重跑幂等、撤回清空正文与检索向量、多来源撤回降级与事件撤回说明。来源方面：`fed_press_rss`、`cna`、`china_news_service` 为 `active`（`allow_fetch`/`allow_summary`/`allow_distribution=true`、`display_mode=full`；`allow_images`/`allow_offline_cache`/`allow_public_url_share`/`allow_summary_share=false`）；`ec_press_rss` 已暂停为 `disabled`/`allow_fetch=false`（保留历史许可记录，待官方内容接口或受控渲染方案后重新审批）；其余 15 个候选保持 `disabled` 且权限全关。自动测试只用合成夹具与默认 `LLM_MODE=stub`（不访问真实模型）；一次性受控真实抓取联调仅经 `ALLOW_REAL_PILOT=1` 的 `app.cli.real_pilot` 执行（该 CLI 显式不入队摘要任务），完成后已恢复开发 api 容器仅内部网络。真实模型凭据、真实摘要、真实分发与真实来源复查均未启用；`recheck.articles` Worker 处理器须显式 `ALLOW_WORKER_RECHECK=1` 才会发起真实复查。
- 设计资料位于 `docs/`，任务进度与审查事项持续记录在 [进度.md](进度.md)，阶段证据记录在 `docs/acceptance/`。

## 常用排查

- `docker compose @dc config --quiet` 用于只校验配置；`docker compose @dc ps` 查看健康状态；`docker compose @dc logs --tail 100 api worker caddy` 查看日志。
- 8443 端口被占用时，在 `.env` 中修改 `DEV_HTTPS_PORT` 后重试；生产端口通过 `HTTP_PORT`/`HTTPS_PORT` 控制。
- `backend` 的 pytest 会创建独立的 `jw_test` 库；若 `TEST_DATABASE_URL` 与业务库同名或不是 `*_test` 结尾，测试与脚本都会拒绝运行。
