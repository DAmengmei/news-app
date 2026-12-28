# AGENTS 交接约定

## 先读什么

1. 根目录 [进度.md](进度.md)：当前完成项、待验项、负责人审查决定。
2. [开发计划](docs/开发计划.md) 与对应阶段任务单（`docs/plan/01-采集与摘要.md` … `04-验收与试用.md`）；技术细节查 [开发设计](docs/开发设计.md)。
3. 产品样刊 `docs/今日经纬_全球热点新闻App设计文档.html`（交互与视觉参考）。

资料目录如不在当前仓库，向负责人确认位置后从原位置读取；文档与代码中不要写死本机绝对路径。

## 目录与边界

- `backend/app/`：FastAPI 应用（`main.py`）、配置（`config.py`）、数据库（`db/`）、API 路由（`api/v1/`）、后续业务模块（`ingestion/`、`services/`、`delivery/`）、`worker_main.py`。
- `backend/migrations/`：Alembic 环境与版本文件。
- `backend/tests/`：`unit/` 与 `integration/`；集成测试连接真实 PostgreSQL 的独立测试库。
- `frontend/src/`：Vue 源码；`frontend/tests/unit/` Vitest；`frontend/tests/e2e/` Playwright。
- `deploy/`：Caddyfile 与生产脚本；`scripts/verify.ps1`：统一验证入口；`docs/acceptance/M1.md`～`M4.md`：阶段验收记录。
- `.env` 与 `secrets/` 不入库；`.env.example` 只放变量名、无害占位值与离线默认值。

## 已实测命令（M1-01、M1-02、M1-03、M1-04、M1-05、M1-06，2026-12-27；M2-01，2026-12-28）

```powershell
Copy-Item .env.example .env
$dc = @('-f', 'docker-compose.yml', '-f', 'docker-compose.dev.yml')
docker compose @dc config --quiet
docker compose @dc build
docker compose @dc up -d --wait postgres
docker compose @dc run --rm api alembic upgrade head
docker compose @dc up -d --wait
./scripts/verify.ps1 -Suite all
```

- 本机默认执行策略会拦截 `.ps1`：用 `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` 后再调用 `./scripts/verify.ps1`，或使用 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify.ps1 -Suite ...`。不要改动机器级策略。
- 依赖与测试全部在容器内完成：`backend`（Python 3.12、uv 0.8.22、pytest）、`frontend`（Node 22、vue-tsc、Vitest、Vite 6）、`e2e`（Playwright 1.66.1 Chromium）。宿主机无需 Node/Python 安装项目依赖；本机 `npm.ps1` 受执行策略限制，若确需在宿主机调用请用 `npm.cmd`。
- 隔离项目：开发 `today-meridian-dev`；后端测试 `today-meridian-test`（独立卷，`TEST_DATABASE_URL` → `jw_test`）；前端工具 `today-meridian-tools`；E2E `today-meridian-e2e`（端口 18443，自动清理）。`verify.ps1` 的 E2E 流程会在隔离 E2E 库中用受限命令创建合成管理员（仅测试合成凭据，结束时随数据卷删除），不影响开发库。
- 数据库：8 个 Alembic 迁移（`0001_extensions` → `0008_pause_ec_press_rss`），单头 `0008_pause_ec_press_rss`；共有 34 张表、14 个分类、6 个来源模板，以及经负责人批准的 3 个 `active` 来源（`fed_press_rss`、`cna`、`china_news_service`）和被负责人暂停的 `ec_press_rss`（`disabled`、`allow_fetch=false`）。`tests/conftest.py` 在测试库自动迁移到 head；迁移往返测试先清空一次性测试库再 `downgrade base`，之后重新 `upgrade head`。
- 来源启用前必须由负责人逐项审查 `docs/sources/review.md` 并在 `docs/sources/approvals.md` 记录：当前 `fed_press_rss`、`cna`、`china_news_service` 为 `active`（`allow_fetch`/`allow_summary`/`allow_distribution=true`、`display_mode=full`，图片/离线缓存/公开网址外发/摘要外发均为 false）；`ec_press_rss` 已于 2026-12-27 被负责人暂停为 `disabled`/`allow_fetch=false`（保留历史许可列，禁用期间不抓取/不摘要/不分发）；其余 15 个候选保持 `disabled` 且八项许可全部未授权。不得因核查通过而自动启用，也不得绕过 robots/条款/配额人工审查；重新启用 EC 需负责人再次明确批准。
- M1-03/M1-04 测试全部使用 `tests/fixtures/sources/` 合成夹具，注入 `httpx.MockTransport` 与假 DNS，禁止在自动测试、开发栈或默认 Worker 中访问真实来源；真实联调只能经 `ALLOW_REAL_PILOT=1` 的 `python -m app.cli.real_pilot`（仅接受上述 4 个批准过的 code，默认 `--max-items 1`），Docker Desktop 出口代理例外还须同时 `--allow-egress-proxy` 与 `ALLOW_DOCKER_DESKTOP_EGRESS_PROXY=1`，默认严格拒绝 `198.18.0.0/15` 与 `2001:2::/48`；联调后必须把 api 容器从 `today-meridian-dev_edge` 断开，恢复仅内部网络。当前 Worker 已注册 `summary.progress`（默认 stub）与受 `ALLOW_WORKER_RECHECK=1` 门控的 `recheck.articles`，但尚未注册真实采集任务处理器。
- M1-04 已持久化 `events`、`event_categories`、`articles`、`article_versions` 并输出 `PendingProgress`；**不得**写占位摘要或占位 `EventVersion`；新建事件 `current_version_no=0`、`latest_news_at=first_published_at` 为未发布基线，正式进展与 `latest_news_at` 由 M1-05 摘要校验成功后原子推进。M1-04 的后端测试仍全部为合成样本（200 次转载、同城不同地震编号、拟议→通过、拆分与窗口）。
- M1-05 摘要与预算已实现：默认 `LLM_MODE=stub`（`StubSummaryClient`，不访问网络）；只有显式 `live` 且配置 `LLM_BASE_URL`/`LLM_MODEL`/`LLM_API_KEY` 才会构建 OpenAI 兼容客户端，缺配置立即拒绝；**未获负责人授权不得配置或调用真实模型**。Worker 已注册 `summary.progress` 处理器；`IngestionService` 默认把 `PendingProgress` 幂等入队，受控真实联调 CLI `real_pilot.py` 显式关闭摘要入队。预算默认固定 80 元/月（每账期仅计一次）、实际或月底预测 >120 元告警（等于 120 不告警）、到 150 元或新增预占会达到/超过 150 元即阻止；预占与结算写入 `ops_cost_ledger`，并发由账期咨询锁串行化，月末可对账。
- M1-06 同址复查与撤回已实现：`IngestionService.recheck_article/recheck_existing_articles` 使用条件请求（`If-None-Match`/`If-Modified-Since`）与正文哈希；首次入库设置 `recheck_until=首发+72h`，收藏可延长抽检；304 不增版，404/410 或撤稿声明调用 `RetractionSyncService.mark_retracted`；正文变化生成新 `ArticleVersion`（`is_correction`、`corrected_at`）后调用 `handle_correction`。更正先在独立事务停用旧 `EventVersion` 并清检索向量，再生成新摘要；模型失败时旧版保持停推；成功后同事务写入新 `EventVersion`；严重更正只给已读/已收成员写 `user_correction_notices`，重跑幂等。撤回清空该报道全部历史正文与检索向量；有其它合规全文来源时用其摘要重建 `EventVersion`，最后一个全文来源撤回时事件置 `retracted` 并写撤回说明。Worker 新增 `recheck.articles` 处理器，必须显式 `ALLOW_WORKER_RECHECK=1` 才发起真实复查；默认测试/开发不设置该变量。M1-06 新增 7 项；加入 M2-01 后后端总数为 141 项（详见下条）。
- M2-01 会话、管理员与双端页面框架已实现（2026-12-28，负责人验收通过；M2-02 获准开始）：新增 `security/`（Argon2id 密码策略与本地常见泄露库、匿名短期签名 CSRF、会话 CSRF、HMAC 挑战令牌、账号+IP 双维内存限流、TOTP Fernet 加密与一次性恢复码哈希、日志脱敏）、`api/v1/{auth,me,admin}.py`、`api/deps.py`、`schemas/`、`services/{auth_service,mail_service}.py`、`cli/bootstrap_admin.py`；更新 `main.py`、`config.py`、`logging_setup.py`。`GET /api/v1/auth/csrf` 提供匿名短期令牌，登录后返回会话 CSRF 并在再次获取时轮换；登录/二次验证/退出、`/me`、TOTP 绑定/确认/恢复码再生成、管理员概览均已接入。会话 Cookie 为 `HttpOnly; Secure; SameSite=Lax; Path=/`；保持登录最长 30 天。管理员未完成 TOTP 只能进入绑定页（受限会话），绑定确认后撤销全部会话并强制重登；`/admin/overview` 需管理员且已完成 TOTP。首位管理员用 `docker compose ... run --rm --no-deps api python -m app.cli.bootstrap_admin --email ...`（仅无管理员时；密码经 `JW_BOOTSTRAP_ADMIN_PASSWORD` 或交互输入）；`SESSION_SECRET`/`TOTP_ENCRYPTION_KEY` 开发/测试可留空走明确回退，**生产缺失会拒绝**，开发回退密钥不得用于生产。M2-01 无新迁移，head 仍 `0008_pause_ec_press_rss`（34 张表）。前端已有 `api/{client,auth}.ts`、`stores/auth.ts`、`router/{index,next}.ts`、tokens/base 样式、`AppShell.vue`、`Welcome.vue`、`Login.vue`、`TotpSetup.vue`、`TodayView.vue`；桌面左栏 240px、移动端 ≤740px 底栏 5 项、未开放入口禁用；`/today` 为受保护占位页。后端测试 **141 项**（M2-01 新增 20 项）、前端单测 **13 项**、E2E **6 项**；M2-01 最终 `verify.ps1 -Suite all` 退出码 0。M2-02 已获准继续（尚未完成）；M2-03 起尚未开始；未启用真实来源/模型/邮件/推送/发布。

## 交接要求

- 每完成一项任务：更新 [进度.md](进度.md) 与对应 `docs/acceptance/M*.md`（任务编号、版本/工作区状态、环境、命令、预期与实际、通过/失败/待验、脱敏证据、回退步骤），只勾选有证据的验收框；然后停下向负责人汇报，等待确认后再继续下一任务。
- 需要负责人决定/授权的事项先提问并停下：真实来源启用、真实模型/邮件/推送凭据、域名与备份材料、真机验证、上线发布；未确认前来源保持 `disabled`，默认离线模式不变。
- 保护工作区：只暂存明确属于当前任务的文件。当前工作区可能出现 JetBrains `.idea/` 文件（用户环境自动生成），不要提交、删除或覆盖。不要修改 `docs/开发设计.md`、产品 HTML 样刊与未涉及的任务单。
- 迁移/模型变更必须附升级与回退验证；测试库守卫（`app/db/guard.py` 与 `scripts/verify.ps1`）不得绕过；不得将测试版次、合成样本或真实凭据写入生产。
- `scripts/verify.ps1` 必须保持纯 ASCII：它当前是无 BOM UTF-8，Windows PowerShell 5.1 会按系统代码页解析，加入中文注释会吞掉下一行（M2-01 曾因此使合成密码赋值变成注释）。新增验证逻辑时只写 ASCII 注释/消息。
- 保持契约：`/api/v1` 前缀、统一响应包装、应用内阅读原文（无外跳）、严格 24 小时窗口、共享内容与个人数据隔离、预算 120 元预警 / 150 元熔断。
