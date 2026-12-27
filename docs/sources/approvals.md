# 来源启用审批与真实联调记录（2026-12-27）

> 本文件记录 M0-02 初始核查（见 [review.md](review.md) 与 [registry.csv](registry.csv)）之后的负责人审批决定、权限矩阵、受控真实联调范围、实际结果、限制与回退办法。未出现在本文件批准矩阵中的来源继续保持 `disabled` 与全部权限关闭。

## 1. 负责人审批结论

负责人在审查 `review.md` 与 `registry.csv` 后，明确选择批准以下四个来源进行受控真实联调，并确认：

- 权限组合统一为：**采集 `allow_fetch=true`、AI 摘要 `allow_summary=true`、向亲友成员分发 `allow_distribution=true`、站内展示 `display_mode=full`**；
- `allow_images=false`、`allow_offline_cache=false`、`allow_public_url_share=false`、`allow_summary_share=false`（图片、离线缓存、公开网址外发、摘要外发全部未授权）；
- 对 `china_news_service` 与 `cna`，负责人在被明确告知其条款要求事先取得相关许可后，确认**已取得针对采集、站内全文展示、AI 摘要、向亲友成员分发的明确/书面许可**；
- 本次真实联调范围：仅对四个来源执行**真实列表 + 最多 1 条正文抓取**（`--max-items 1`），完成后停下汇报；M1-04/M1-05 尚未实现，真实 AI 摘要与真实成员分发/推送本次没有执行。

### 1.1 权限矩阵（与 `registry.csv`、迁移 `0007_approved_pilot_sources` 一致）

| code | 名称 | status | allow_fetch | allow_summary | allow_distribution | display_mode | allow_images | allow_offline_cache | allow_public_url_share | allow_summary_share | owner_decision |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fed_press_rss` | 美联储新闻稿 RSS | active | true | true | true | full | false | false | false | false | approved_2026-12-27_real_pilot |
| `ec_press_rss` | 欧盟委员会 Press Corner RSS | active | true | true | true | full | false | false | false | false | approved_2026-12-27_real_pilot |
| `cna` | CNA（亚洲新闻台） | active | true | true | true | full | false | false | false | false | approved_2026-12-27_real_pilot |
| `china_news_service` | 中国新闻网 | active | true | true | true | full | false | false | false | false | approved_2026-12-27_real_pilot |

> 2026-12-27 追加决定：负责人已决定**暂停 `ec_press_rss` 抓取**（`status=disabled`、`allow_fetch=false`），等待官方内容接口或受控渲染方案后再重新审批；详见第 6 节。表中其余三源继续按本矩阵生效。

- 其余 15 个候选（含原有 6 个核心模板 `gdelt_doc`、`hk_gnmis_rss`、`gov_uk_api`、`usgs_quake`、`nasa_news_rss`、`ecb_press_rss`）继续 `status=disabled`、`owner_decision=pending_review`、全部权限关闭。
- 本审批不改变 NewsAPI 免费版、卫报开放平台的排除状态，也不改变 GDELT“仅线索、回原发布方重新核权”的限制。
- 原始书面许可/授权材料由负责人自行保管；仓库只记录负责人确认结论，不包含许可文档或任何凭据。

## 2. 受控真实联调配置

### 2.1 来源配置（迁移 `0007_approved_pilot_sources`）

- `fed_press_rss`：RSS `https://www.federalreserve.gov/feeds/press_all.xml`；允许路径 `/feeds/`、`/newsevents/`；时区 `America/New_York`；地区 `north_america`。
- `ec_press_rss`：RSS `https://ec.europa.eu/commission/presscorner/api/rss?language=en`；允许路径 `/commission/presscorner/api/rss`、`/commission/presscorner/detail/`；时区 `Europe/Brussels`；地区 `europe`。
- `cna`：RSS `https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml`（使用最终 Feed 地址，避免 `/rssfeeds/` 跳转产生额外请求）；允许路径 `/api/v1/rss-outbound-feed`、`/asia/`、`/business/`、`/east-asia/`、`/lifestyle/`、`/luxury/`、`/singapore/`、`/sport/`、`/world/`；时区 `Asia/Singapore`；地区 `asia`。robots.txt `Crawl-delay: 10`。
- `china_news_service`：由初始登记的 `web` 目录页改为 RSS `https://www.chinanews.com.cn/rss/scroll-news.xml`；允许路径 `/rss/scroll-news.xml`、`/cj/`、`/cul/`、`/dwq/`、`/dxw/`、`/gj/`、`/gn/`、`/sh/`、`/tp/`、`/ty/`；时区 `Asia/Shanghai`；地区 `asia`。
- 四个来源的 `fetch_interval_min=30` 为建议值；未找到公开的每日免费额度，`daily_quota_limit` 留空；`last_policy_checked_at=2026-12-27`。

### 2.2 Docker Desktop 出口代理受控例外（仅本次联调）

- 实测本机（宿主机与容器）把外部域名解析为 Docker Desktop 的本地出口代理地址段 `198.18.0.0/15` 与 `2001:2::/48`，被 `SafeHttpClient` 按设计判定为非公网 IP 并拒绝（当时四个站点的目标请求均未发出）。
- 负责人明确批准一个**默认关闭**的受控例外。`SafeHttpClient` 新增参数 `allow_desktop_egress_proxy`（默认 `false`）与 `egress_proxy_allowed_domains`（默认空）。仅当两者同时满足、且解析结果全部属于公网或这两个特殊地址段时，才允许该域名解析结果通过；域名白名单、路径白名单、拒绝回环/私网/元数据/组播地址、逐跳重定向复验、大小上限、robots 校验全部保留。
- 真实联调脚本 `backend/app/cli/real_pilot.py` 只有在 `ALLOW_REAL_PILOT=1` 且同时提供 `--allow-egress-proxy` 与 `ALLOW_DOCKER_DESKTOP_EGRESS_PROXY=1` 时才开启该例外，并把可享受例外的域名限定为四个已批准来源域名；API/Worker 正常运行与全部自动测试均不开启该例外（单元测试验证默认仍拒绝 198.18/2001:2::，开启后私网地址与未列出域名仍被拒绝）。
- 联调期间临时把开发 `api` 容器接入 `today-meridian-dev_edge` 网络以访问外部网络；联调结束后已立即断开，`api` 容器仅保留 `today-meridian-dev_backend`（`internal=true`）网络。

## 3. 真实联调实际结果（2026-12-27 20:29:37 +08:00 开始）

命令（在开发容器内，受控且显式开启上述两个环境变量）：

```text
docker exec -e ALLOW_REAL_PILOT=1 -e ALLOW_DOCKER_DESKTOP_EGRESS_PROXY=1 \
  today-meridian-dev-api-1 python -m app.cli.real_pilot \
  --allow-egress-proxy --max-items 1
```

| code | 列表 HTTP | Feed 条目 | 本次处理条目 | processed | failed | 正文块数 | 耗时 | 结果说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fed_press_rss` | 200 | 20 | 1 | 1 | 0 | 13 | 0.99 s | 首条正文静态抽取成功（display_status=full） |
| `ec_press_rss` | 200 | 10 | 1 | 0 | 1 | 0 | 1.61 s | 首条正文 `failed: empty_content`（详情页为 JS 应用壳，静态 HTML 无正文 DOM） |
| `cna` | 200 | 20 | 1 | 1 | 0 | 19 | 20.90 s | 首条正文抽取成功；遵守 robots `Crawl-delay: 10`（列表前与正文前各等待约 10 秒） |
| `china_news_service` | 200 | 30 | 1 | 1 | 0 | 139 | 0.15 s | 首条正文抽取成功（display_status=full） |

### 3.1 数据库与账本证据（开发库 `jw_app`）

- 四个来源 `status=active`，权限矩阵与第 1.1 节一致，`consecutive_failures=0`，`daily_quota_used=2`（每个来源：列表 1 次 + 正文 1 次）；其余 15 个来源仍为 `disabled`。
- `raw_items`：四个来源各 1 行，共 4 行；`fed_press_rss`、`cna`、`china_news_service` 为 `processed`，`ec_press_rss` 为 `failed`，`skip_reason=empty_content`。
- `source_health_logs`：`fetch_list_ok` 4 条、`fetch_body_ok` 3 条、`article_load_fail` 1 条（EC）。
- `ops_cost_ledger`：`fetch_body_req` 4 条，`estimated_cost_cny` 合计 **0.0000 元**；无任何付费调用、模型调用、邮件或推送。
- `articles` 表当前新增 0 条（按计划由 M1-04 负责持久化报道与正文版本）；`raw_items.article_id` 均为空。
- 请求量：内容请求 8 次（每源列表 1 + 正文 1），另有每源 1 次 `robots.txt` 获取（4 次），合计 12 次真实 HTTP 请求；使用最终 URL 直接访问，未出现跨域重定向或重定向目标请求。
- 联调后代码硬化：失败的空正文条目现在统一返回 `display_status=unavailable`（联调当时输出曾为 `full`，但 `ingest_status=failed`、`blocks=0` 且未保存任何正文）；已增加 `test_empty_extraction_is_failed_unavailable_and_not_stored_as_body` 并复测通过。

## 4. 已知问题、限制与建议

- **EC Press Corner 详情页为客户端渲染**：详情 URL 返回 200，但 HTML 只有应用壳（无 `article/main/p/h1`，规则性正文块为 0，trafilatura 回退亦为空）。本次没有绕过或伪造内容，按 `empty_content` 安全失败；`ec_press_rss` 虽按负责人批准记录为 `active` 与批准权限，但当前无法产出可入库正文/摘要。建议在 M1-04/M1-05 前确定官方内容 API/受控 JS 渲染方案并另行审查，或由负责人决定将 EC 暂停；不得用 RSS 摘要或语言模型补写冒充原文。
- **CNA 与中新网许可**：负责人已确认取得明确/书面许可；本次仅按批准权限真实抓取每源 1 条，未调用模型、未分发、未外发。若条款或授权范围变化，负责人应立即撤销批准并停用来源。
- **摘要与分发未真实执行**：`allow_summary`、`allow_distribution` 已按审批写入来源配置，但 M1-05（摘要）与 M3（编排/投递）尚未实现，本次真实联调仅覆盖 M1-03 的列表/正文抓取与受控抽取；真实摘要、成员分发与推送仍待后续阶段。
- **其余 15 个来源**：仍全部 `disabled`，真实条款/robots 未复核项保持原状态；未获批准不得启用。
- **联调后恢复内网隔离**：开发 `api` 容器已断开 `edge` 网络，仅保留内部 `backend` 网络；Worker 未注册真实采集任务处理器，不会自动发起真实请求；`real_pilot.py` 必须显式通过环境变量和 CLI 参数才会运行。

## 5. 回退办法

- 立即停止：将四个来源（或其中一个）置为 `status='disabled'` 并把 `allow_fetch=false`（同时可清空其他许可）即可阻止后续抓取，不删除既有审计记录。
- 迁移回退：仅对**空测试库/无引用数据的库**执行 `alembic downgrade 0006_source_quota_day` 删除这四个来源行；开发库已产生 `raw_items`/`source_health_logs` 引用，直接降级会被外键阻止，应使用“禁用来源”方式，不得删除来源而留下悬空引用。
- 代码回退：回退本次审批/联调提交（含 `real_pilot.py`、`0007_approved_pilot_sources.py`、受控出口例外参数、Crawl-delay 与 `max_items` 支持、测试与文档）；回退后自动测试与默认运行仍保持严格 SSRF 规则和所有来源禁用基线。
- 审批记录：如需撤销负责人审批，应在 `approvals.md` 追加撤销记录并同步 `registry.csv` 的 `status`、权限列与 `owner_decision`；原始 M0-02 核查记录保持不变。

## 6. 负责人追加决定：暂停 EC Press Corner（2026-12-27）

- 负责人审阅真实联调结果后选择：**暂停 `ec_press_rss` 抓取，等待正文方案**。
- 执行结果：
  - `registry.csv`：`ec_press_rss` 的 `status` 改为 `disabled`、`allow_fetch` 改为 `false`，`owner_decision` 记为 `paused_2026-12-27_pending_content_source`；其余已记录的许可列（`allow_summary=true`、`allow_distribution=true`、`display_mode=full`、图片/离线/外发 false）**保留为历史审批记录**，禁用期间不抓取，因此不会用于摘要或分发。
  - 数据库：迁移 `0008_pause_ec_press_rss` 将 `sources` 中 `ec_press_rss` 置为 `disabled` 且 `allow_fetch=false`（不改动已记录权限与其他来源）。
  - 当前真实来源状态：`fed_press_rss`、`cna`、`china_news_service` 为 `active`（3 个）；`ec_press_rss` 为 `disabled`（暂停）；其余 15 个候选保持 `disabled` 且八项权限全部关闭。总计 19 个登记候选。
  - `ec_press_rss` 关闭后不再进行任何真实抓取；本次决定没有新增任何请求。`registry.csv` 中 `ec_press_rss` 的 `notes` 已追加暂停说明。
- 恢复条件：只有负责人再次明确批准，并确定可获取静态正文的官方接口或受控渲染方案后，才能重新启用（需同步 `registry.csv`、审批记录与数据库迁移；不得直接用 `downgrade 0007` 私自恢复抓取）。
- 回退：如需撤销“暂停”决定，可在负责人确认后执行 `alembic downgrade 0007_approved_pilot_sources`（仅恢复数据库的 `status=active`/`allow_fetch=true`）并同步 `registry.csv`；仍须重新确认 robots、正文可用性与许可范围。
