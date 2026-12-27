# M0-02 来源核查与授权审查材料

> 核查日期：2026-12-27。任务依据：[开发计划](../../开发计划.md) M0-02、[开发设计](../../开发设计.md) 第 4.2 节 sources 与 7.1 节候选来源清单。
> **当前结论（2026-12-27 更新）：本文件第 1～8 节保留 M0-02 初始核查记录（当时 19 个候选全部 `disabled`、八项权限全部未授权）；负责人随后审查并批准 `fed_press_rss`、`ec_press_rss`、`cna`、`china_news_service` 四个来源进行受控真实联调，权限矩阵、许可确认与联调记录见 [approvals.md](approvals.md)。真实联调后发现 `ec_press_rss` 详情页为 JS 应用壳、无法静态抽取正文，负责人决定暂停该来源抓取；当前 `registry.csv` 中 **3 个为 `active`**（`fed_press_rss`、`cna`、`china_news_service`），`ec_press_rss` 为 `disabled`（暂停），其余 15 个未批准候选保持 `disabled`。**

## 1. 范围、方法与限制

- 本文与同目录 `registry.csv` 是桌面核查材料：仅访问官方入口/条款/许可/robots.txt/API 文档等元数据，抓取日期为 2026-12-27；未抓取新闻正文入库、未运行真实采集、未调用模型、未发送邮件或推送、未启用任何来源。
- 核查内容包括：官方入口地址与可达性、条款/许可链接、署名要求、第三方例外、免费额度证据、robots.txt 实际结果、AI 摘要/再分发/缓存/外发风险。
- 网页可能因地区、登录、人机验证、Cloudflare/Akamai 防护或页面改版而不可达；所有未能完整读取或需人工解释的项目在 CSV 中保持 `pending_manual_check` 或 `unknown` 口径，并在下方列出。检索摘要不等于条款原文，采用摘要的项目均已标注。
- `fetch_interval_min` 是建议采集周期（新闻默认 30 分钟，GDACS 建议 60 分钟），不是官方强制值；`daily_quota_limit` 本批 19 项均未找到公开的每日免费额度，全部留空，负责人不得将速率限制（如 GOV.UK 10 请求/秒、SEC 10 请求/秒）误当作每日额度。

## 2. 总览

- 候选总数：**19**；M0-02 初始核查时所有行 `status=disabled`、`owner_decision=pending_review`、`display_mode=restricted`、启用数 **0**；2026-12-27 负责人批准后曾启用 4 个；随后 `ec_press_rss` 因无静态正文被负责人决定暂停，当前启用 **3** 个（见 [approvals.md](approvals.md)），`registry.csv` 已同步为实际状态。
- 类型分布：api 5、rss 12、web 2。
- 地域覆盖（按覆盖地域计，跨地域来源在每个覆盖地域各计一次）：亚洲 7 项、北美 11 项、欧洲 7 项（其中 3 项跨三地；地域按事件发生地/主要影响地筛选，来源覆盖地域不等于可推送地域）。
- 核查状态：terms_checked 9 项、pending_manual_check 10 项。
- robots.txt：实际检查 21 个不同地址（部分来源含两个主机）。10 个有效 200；1 个 200 但返回 HTML 非有效规则（pib.gov.in）；5 个 404（api.gdeltproject.org、earthquake.usgs.gov、api.io.canada.ca、federalreserve.gov、fda.gov）；1 个 307→HTML（www.gdeltproject.org）；4 个 403 不可达（fema.gov、sec.gov、www.cdc.gov、consilium.europa.eu）。**api.weather.gov 有效返回 `User-agent: * / Disallow: /`，与 NWS 文档冲突，已独立复核。**
- 最重要的安全结论：**没有来源满足“可直接启用”的条件**；`canada_news_rss`、`nws_alerts_api`、`usgs_quake` 等仍需人工复核，`china_news_service`/`cna` 在取得明确许可前禁止处理。

### 2.1 候选清单与负责人结论栏（全部待填）

| # | code | 名称 | 类型 | 覆盖地域 | 核查状态 | 负责人是否允许启用（待填） |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `gdelt_doc` | GDELT DOC API | api | asia;north_america;europe | terms_checked | 待审查（保持 disabled） |
| 2 | `hk_gnmis_rss` | 香港政府新闻公报（GNMIS RSS） | rss | asia | terms_checked | 待审查（保持 disabled） |
| 3 | `gov_uk_api` | GOV.UK Content API | api | europe | terms_checked | 待审查（保持 disabled） |
| 4 | `usgs_quake` | USGS Earthquake Feed | api | asia;north_america;europe | pending_manual_check | 待审查（保持 disabled） |
| 5 | `nasa_news_rss` | NASA News RSS | rss | north_america | terms_checked | 待审查（保持 disabled） |
| 6 | `ecb_press_rss` | 欧洲央行新闻稿 RSS | rss | europe | terms_checked | 待审查（保持 disabled） |
| 7 | `canada_news_rss` | 加拿大政府全国新闻 Atom Feed | rss | north_america | pending_manual_check | 待审查（保持 disabled） |
| 8 | `nws_alerts_api` | 美国国家气象局预警 API（NWS） | api | north_america | terms_checked | 待审查（保持 disabled） |
| 9 | `fema_openfema_api` | FEMA OpenFEMA API | api | north_america | pending_manual_check | 待审查（保持 disabled） |
| 10 | `sec_press_rss` | SEC 新闻稿 RSS | rss | north_america | pending_manual_check | 待审查（保持 disabled） |
| 11 | `fed_press_rss` | 美联储新闻稿 RSS | rss | north_america | terms_checked | 待审查（保持 disabled） |
| 12 | `cdc_news_rss` | CDC 新闻室 RSS | rss | north_america | terms_checked | 待审查（保持 disabled） |
| 13 | `ec_press_rss` | 欧盟委员会 Press Corner RSS | rss | europe | pending_manual_check | 待审查（保持 disabled） |
| 14 | `gdacs_alerts_rss` | GDACS 灾害警报 RSS | rss | asia;north_america;europe | pending_manual_check | 待审查（保持 disabled） |
| 15 | `pib_press_rss` | 印度新闻信息局（PIB）RSS | rss | asia | pending_manual_check | 待审查（保持 disabled） |
| 16 | `china_news_service` | 中国新闻网 | web | asia | terms_checked | 待审查（保持 disabled） |
| 17 | `cna` | CNA（亚洲新闻台） | rss | asia | pending_manual_check | 待审查（保持 disabled） |
| 18 | `fda_press_web` | 美国 FDA 新闻发布 | web | north_america | pending_manual_check | 待审查（保持 disabled） |
| 19 | `eucouncil_press_rss` | 欧盟理事会新闻稿 RSS | rss | europe | pending_manual_check | 待审查（保持 disabled） |

## 3. 逐项核查记录

### 3.1 `gdelt_doc` — GDELT DOC API

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`api` / `asia;north_america;europe` / `UTC` / 30 分钟（建议值）。
- 入口与可达性：`https://api.gdeltproject.org/api/v2/doc/doc`；入口为 DOC 2.0 API 文档地址；本次未调用 API 取数。
- 条款/许可：https://gdeltproject.org/about.html#termsofuse — 数据集可供学术/商业/政府无限使用并可再分发，但任何使用或再分发须引用 GDELT Project 并链接官网；DOC 2.0 仅作热点发现线索，聚合片段不得作为全文或摘要原文，须回原发布方重新核权。
- 署名要求：须引用 GDELT Project 并链接 https://www.gdeltproject.org/
- 第三方/例外：GDELT 聚合片段不含原发布方授权；原报道版权归发布方。
- robots：api.gdeltproject.org/robots.txt=404；www.gdeltproject.org/robots.txt=307→博客 HTML（非有效 robots）；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：聚合片段不得作全文/摘要原文；须回原发布方重新核权；不得直接分发。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：仅保留为线索发现；不得进入摘要/分发；待负责人审查。
- 证据链接：https://gdeltproject.org/about.html#termsofuse; https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/; https://api.gdeltproject.org/api/v2/doc/doc; https://api.gdeltproject.org/robots.txt
- 备注：仅线索来源，不得把聚合片段当全文或摘要原文；未见公开免费额度，待确认；fetch_interval_min=30 为建议值。
- 负责人结论：**待审查（pending_review）**。

### 3.2 `hk_gnmis_rss` — 香港政府新闻公报（GNMIS RSS）

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `asia` / `Asia/Hong_Kong` / 30 分钟（建议值）。
- 入口与可达性：`https://www.info.gov.hk/gia/rss/general_zh.xml`；RSS 200 application/xml，含 pubDate +0800。
- 条款/许可：https://www.info.gov.hk/gia/ISD_public_important_notice_tc.html — RSS 实测 200，含 pubDate +0800。官方告示：仅政府版权资料；获授权用户可免费复制分发，不得转售、须准确、须注明资料来源和版权拥有人；第三方资料须另行获准。未明确提及 AI 摘要、离线缓存或成员分发。
- 署名要求：须准确、注明资料来源及版权拥有人；不得转售。
- 第三方/例外：第三方资料须另行获准。
- robots：www.info.gov.hk/robots.txt=200；User-agent:* 仅 Disallow:/isd/40anniversary/；Slurp Crawl-delay 2；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：未明确允许 AI 摘要、离线缓存或成员分发/外发；需逐项授权。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：待负责人确认政府公报的署名与 AI/分发许可；未确认前禁用。
- 证据链接：https://www.info.gov.hk/gia/rss/general_zh.xml; https://www.info.gov.hk/gia/ISD_public_important_notice_tc.html; https://www.info.gov.hk/robots.txt
- 备注：未见公开每日免费额度；AI 摘要/缓存/分发许可需负责人逐项确认；建议 30 分钟；不得转售。
- 负责人结论：**待审查（pending_review）**。

### 3.3 `gov_uk_api` — GOV.UK Content API

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`api` / `europe` / `Europe/London` / 30 分钟（建议值）。
- 入口与可达性：`https://www.gov.uk/api/content`；Content API 根 200 application/json；仅按路径取单页，无搜索/过滤。
- 条款/许可：https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/ — OGL v3.0 材料通常允许再利用（含商业）但须署名并附许可链接；第三方权利、标识、个人数据等不覆盖。GOV.UK reuse 页另有说明。
- 署名要求：按 OGL v3 注明来源与许可链接；第三方例外不得按开放全文展示。
- 第三方/例外：OGL 不覆盖第三方权利、部门/公共机构标识、皇家徽章、专利/商标等。
- robots：www.gov.uk/robots.txt=200；Disallow /*/print$ 与 /search/all*；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：OGL 允许再利用但须署名/附许可；第三方例外不得按开放全文；Content API 单页限制。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：可作为官方 API 候选，但先由负责人确认 OGL/第三方例外与每路径采集许可。
- 证据链接：https://www.gov.uk/help/reuse-govuk-content; https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/; https://content-api.publishing.service.gov.uk/; https://www.gov.uk/api/content; https://www.gov.uk/robots.txt
- 备注：Content API 无需许可/协议，只能按路径取单页，不能搜索/过滤；参考限速 10 请求/秒/客户端（非每日额度）；未见公开每日总额度；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.4 `usgs_quake` — USGS Earthquake Feed

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`api` / `asia;north_america;europe` / `UTC` / 30 分钟（建议值）。
- 入口与可达性：`https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson`；GeoJSON 200 application/json。
- 条款/许可：https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits — 官方检索摘要显示 USGS 数据/信息一般属美国公有领域，请注明 USGS 为来源；第三方图片/内容例外。许可页与 FAQ 实际被 405 人机验证拦截，未能完整读取，需人工复核。
- 署名要求：注明 USGS 为来源（依据公开检索摘要，待人工复核原文）。
- 第三方/例外：第三方图片/内容例外。
- robots：earthquake.usgs.gov/robots.txt=404；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：公有领域倾向但许可页未完整核实；第三方图片例外；AI 摘要待确认。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：先人工复核 USGS 许可页与 robots；通过后再考虑启用。
- 证据链接：https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson; https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits; https://earthquake.usgs.gov/robots.txt
- 备注：仅保留亚洲/北美/欧洲事件；保留 USGS 外部事件编号并走同址复查；未见公开每日额度；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.5 `nasa_news_rss` — NASA News RSS

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `north_america` / `America/New_York` / 30 分钟（建议值）。
- 入口与可达性：`https://www.nasa.gov/news-release/feed/`；RSS 200 application/rss+xml（旧 breaking_news.rss 重定向至此）。
- 条款/许可：https://www.nasa.gov/nasa-brand-center/images-and-media/ — NASA 内容一般不受美国版权保护，第三方版权素材例外；NASA 应被注明为来源；NASA 标识/徽章不属公有领域。页面含 SI（Super Intelligence）特别条款，对 AI 场景署名/措辞有额外要求，AI 摘要与再分发风险高。旧 breaking_news.rss 重定向至此。
- 署名要求：注明 NASA 为来源；第三方素材按原权利；遵守 NASA 媒体指南中的 AI/措辞限制（待负责人复核）。
- 第三方/例外：第三方版权素材、NASA 标识/徽章、SI 条款特别要求。
- robots：www.nasa.gov/robots.txt=200（Allow:/）；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：AI 场景另有 SI 特别条款与署名限制，风险高；第三方素材例外。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：因 SI 条款与 AI 摘要风险，建议暂不启用摘要，仅由负责人评估。
- 证据链接：https://www.nasa.gov/news-release/feed/; https://www.nasa.gov/nasa-brand-center/images-and-media/; https://www.nasa.gov/robots.txt
- 备注：NASA 新闻稿需按地域规则过滤；未见公开每日额度；AI 摘要与成员分发需负责人复核；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.6 `ecb_press_rss` — 欧洲央行新闻稿 RSS

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `europe` / `Europe/Berlin` / 30 分钟（建议值）。
- 入口与可达性：`https://www.ecb.europa.eu/rss/press.html`；RSS 200 application/rss+xml；免责/版权页 200。
- 条款/许可：https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html — 可免费使用但须准确、引用 ECB 为来源，修改须说明；作者署名的 Working Papers/Occasional Papers 以不同出版物形式复制须事先书面授权。须区分 formal_decision 与 speech_opinion。
- 署名要求：须准确、引用 ECB 为来源，修改须说明。
- 第三方/例外：作者署名的 Working Papers/Occasional Papers 等复制需书面授权；页面可能含第三方内容。
- robots：www.ecb.europa.eu/robots.txt=200；未见 /rss/press.html 被禁；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：可引用但须准确/署名/说明修改；作者署名出版物复制可能需书面授权；AI 摘要/分发待确认。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：定位为 ECB 官方稿候选；需先确认 speech_opinion 与再分发要求。
- 证据链接：https://www.ecb.europa.eu/rss/press.html; https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html; https://www.ecb.europa.eu/robots.txt
- 备注：保留 statement_kind（正式决定/讲话观点）；AI 摘要/分发仅作候选；未见公开每日额度；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.7 `canada_news_rss` — 加拿大政府全国新闻 Atom Feed

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `north_america` / `America/Toronto` / 30 分钟（建议值）。
- 入口与可达性：`https://api.io.canada.ca/io-server/gc/news/en/v2?sort=publishedDate&orderBy=desc&publishedDate%3E=2021-10-25&pick=100&format=atom&atomtitle=National%20News`；Atom API（pick=1）200 application/xml；pick=100 建议配置。
- 条款/许可：https://open.canada.ca/en/open-government-licence-canada — OGL Canada 允许商业再利用但须署名；Canada.ca terms 对非商业复制免费、商业再分发须书面许可；新闻 Atom Feed 与 OGL/网站条款的适用关系需人工确认。
- 署名要求：OGL Canada 署名（待确认）；商业再分发可能需书面许可。
- 第三方/例外：第三方内容、标识、个人数据等例外；Canada.ca 条款可能另行限制。
- robots：api.io.canada.ca/robots.txt=404；www.canada.ca 相关 robots 未逐条核验；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：OGL 与 Canada.ca 条款适用关系不确定；商业再分发可能需书面许可。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：先确认 OGL Canada 是否适用 Atom 新闻 Feed；未确认前禁用。
- 证据链接：https://www.canada.ca/en/news/subscribe-emails.html; https://open.canada.ca/en/open-government-licence-canada; https://www.canada.ca/en/transparency/terms.html; https://api.io.canada.ca/robots.txt
- 备注：官方全国新闻 Atom Feed（pick=1 探测 200 application/xml）；pick=100 为建议配置；未见公开每日额度；商业再分发条款需确认；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.8 `nws_alerts_api` — 美国国家气象局预警 API（NWS）

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`api` / `north_america` / `UTC` / 30 分钟（建议值）。
- 入口与可达性：`https://api.weather.gov/alerts/active`；alerts/active 200 application/geo+json；robots 全站 Disallow:/（已独立复核）。
- 条款/许可：https://www.weather.gov/documentation/services-web-api — API 文档称开放数据、免费用于任何目的、须 User-Agent；速率限制不公开、未来可能需 API key。关键冲突：api.weather.gov/robots.txt 返回 User-agent:* Disallow:/（全站禁止）；启用前必须人工解决。
- 署名要求：请求须带可识别 User-Agent；数据来源标注 NWS/NOAA（待复核）。
- 第三方/例外：第三方内容/标识例外待复核。
- robots：api.weather.gov/robots.txt=200 且 User-agent:* Disallow:/（全站禁止，已独立复核）；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：robots 全站 Disallow 与 API 开放声明冲突，未解决前不得启用。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：因 robots 全站 Disallow，建议保持禁用，必要时向官方澄清或取得许可。
- 证据链接：https://api.weather.gov/alerts/active; https://www.weather.gov/documentation/services-web-api; https://api.weather.gov/robots.txt
- 备注：robots 全站 Disallow 与 API 开放声明冲突，保持 disabled；建议负责人决定是否寻求官方授权/澄清；fetch_interval_min=30 为建议值；未见公开每日额度。
- 负责人结论：**待审查（pending_review）**。

### 3.9 `fema_openfema_api` — FEMA OpenFEMA API

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`api` / `north_america` / `America/New_York` / 30 分钟（建议值）。
- 入口与可达性：`https://www.fema.gov/api/open/v2/DisasterDeclarationsSummaries`；OpenFEMA API 200 application/json。
- 条款/许可：https://www.fema.gov/about/openfema/terms-conditions — OpenFEMA API 实测 200；条款页实测 200 但正文本次未完整提取；检索摘要提及引用端点/访问时间及不得暗示 FEMA 认可。需人工复核。
- 署名要求：引用 OpenFEMA 端点与访问时间，不得暗示 FEMA 认可（待确认）。
- 第三方/例外：第三方素材/标识例外待复核。
- robots：www.fema.gov/robots.txt=403（Akamai 防护）；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：条款正文与 robots 未完全核实；不得暗示 FEMA 认可。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：先人工复核 OpenFEMA 条款与 robots；暂不启用。
- 证据链接：https://www.fema.gov/api/open/v2/DisasterDeclarationsSummaries; https://www.fema.gov/about/openfema/terms-conditions; https://www.fema.gov/robots.txt
- 备注：灾害声明数据非新闻正文；未见公开每日额度；robots/条款未完全核实；保持 disabled；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.10 `sec_press_rss` — SEC 新闻稿 RSS

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `north_america` / `America/New_York` / 30 分钟（建议值）。
- 入口与可达性：`https://www.sec.gov/news/pressreleases.rss`；RSS 200 application/rss+xml；政策/robots 403。
- 条款/许可：https://www.sec.gov/about/website-policies-and-information — RSS 实测 200；政策/robots 请求返回 403；官方检索摘要显示公平访问当前上限 10 请求/秒且须声明 User-Agent；条款原文待人工复核。
- 署名要求：须声明可识别 User-Agent；来源标注 SEC（待复核）。
- 第三方/例外：第三方图片/标识例外待复核。
- robots：www.sec.gov/robots.txt=403；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：政策/robots 403；速率限制；条款需人工核实。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：先人工复核 SEC 政策/robots 与 User-Agent 要求；暂不启用。
- 证据链接：https://www.sec.gov/news/pressreleases.rss; https://www.sec.gov/about/website-policies-and-information; https://www.sec.gov/robots.txt
- 备注：10 请求/秒为速率限制非每日额度；未见公开每日总额度；robots/政策页 403 需人工核实；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.11 `fed_press_rss` — 美联储新闻稿 RSS

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `north_america` / `America/New_York` / 30 分钟（建议值）。
- 入口与可达性：`https://www.federalreserve.gov/feeds/press_all.xml`；RSS 200 text/xml；免责声明页 200。
- 条款/许可：https://www.federalreserve.gov/disclaimer.htm — RSS 实测 200；免责声明实测可读：除另有说明外网站信息属公有领域，请注明 Board 为来源；非 Board 的照片/图形/材料须向原权利人获许可，印章/徽标受保护。
- 署名要求：注明 Board（Federal Reserve）为来源。
- 第三方/例外：非 Board 的照片/图形/材料须向原权利人获许可；印章/徽标受保护。
- robots：www.federalreserve.gov/robots.txt=404；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：公有领域但第三方素材例外；AI 摘要/缓存待确认。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：可作官方新闻稿候选；仍待负责人逐项确认。
- 证据链接：https://www.federalreserve.gov/feeds/press_all.xml; https://www.federalreserve.gov/disclaimer.htm; https://www.federalreserve.gov/robots.txt
- 备注：仅保留三地范围事件；未见公开每日额度；AI 摘要与离线缓存待负责人确认；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.12 `cdc_news_rss` — CDC 新闻室 RSS

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `north_america` / `America/New_York` / 30 分钟（建议值）。
- 入口与可达性：`https://tools.cdc.gov/api/v2/resources/media/132608.rss`；RSS 200 text/xml；条款页可读。
- 条款/许可：https://www.cdc.gov/other/agencymaterials.html — 多数 CDC 内容属公有领域，须署名（如 Source: CDC）、显著声明不构成背书、不得改变实质内容、须说明网站可免费获得；第三方/承包商/州地方/图片/标识例外。“不得改变实质内容”与 AI 摘要可能冲突。
- 署名要求：须署名（如 Source: CDC），显著声明不构成背书，说明网站可免费获得。
- 第三方/例外：第三方/承包商/州地方内容、图片、标识例外。
- robots：tools.cdc.gov/robots.txt=200（feed 路径未禁）；www.cdc.gov/robots.txt=403；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：不得改变实质内容可能与 AI 摘要冲突；第三方例外；正文域名需扩展白名单。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：因不得改变实质内容与 AI 摘要冲突，建议先不启用摘要/分发。
- 证据链接：https://tools.cdc.gov/api/v2/resources/media/132608.rss; https://www.cdc.gov/other/agencymaterials.html; https://tools.cdc.gov/robots.txt; https://www.cdc.gov/robots.txt
- 备注：base_domain 仅覆盖 tools.cdc.gov；正文页面位于 www.cdc.gov 需另行核权/加白名单；AI 摘要与成员分发风险需人工复核；建议 30 分钟；未见公开每日额度。
- 负责人结论：**待审查（pending_review）**。

### 3.13 `ec_press_rss` — 欧盟委员会 Press Corner RSS

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `europe` / `Europe/Brussels` / 30 分钟（建议值）。
- 入口与可达性：`https://ec.europa.eu/commission/presscorner/api/rss?language=en`；RSS 200 application/rss+xml。
- 条款/许可：https://commission.europa.eu/legal-notice_en — RSS 实测 200；Legal notice 可访问但再利用/署名/第三方例外本次未完整提取；需人工复核欧盟委员会再利用政策。
- 署名要求：待复核欧盟委员会再利用政策与署名要求。
- 第三方/例外：第三方内容/标识例外待复核。
- robots：ec.europa.eu/robots.txt=200（规则长，未逐条比对）；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：再利用/署名/第三方例外未完整提取。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：先人工复核欧盟委员会再利用政策；暂不启用。
- 证据链接：https://ec.europa.eu/commission/presscorner/api/rss?language=en; https://commission.europa.eu/legal-notice_en; https://ec.europa.eu/robots.txt
- 备注：仅取三地中欧洲；未见公开每日额度；条款未完整提取；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.14 `gdacs_alerts_rss` — GDACS 灾害警报 RSS

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `asia;north_america;europe` / `UTC` / 60 分钟（建议值）。
- 入口与可达性：`https://www.gdacs.org/xml/rss.xml`；RSS 200 application/xml。
- 条款/许可：https://www.gdacs.org/ — RSS 实测 200；官方 Terms PDF（2025-10）返回 406 未能读取；检索摘要见来源标注 Global Disaster Alert and Coordination System (GDACS)，需人工复核完整条款。
- 署名要求：来源标注 Global Disaster Alert and Coordination System (GDACS)（待确认）。
- 第三方/例外：第三方地图/数据/标识例外待复核。
- robots：www.gdacs.org/robots.txt=200；Disallow 为空但含非标准 Request-rate:1/60 与 Visit-time:0400-0645；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：非标准 robots 速率/时间窗；条款 PDF 未读。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：先解决非标准 robots 与条款；暂不启用。
- 证据链接：https://www.gdacs.org/xml/rss.xml; https://www.gdacs.org/robots.txt; https://www.gdacs.org/
- 备注：建议 fetch_interval_min=60 并人工解释非标准 robots；条款 PDF 406 未读；未见公开每日额度；仅作灾害警报候选。
- 负责人结论：**待审查（pending_review）**。

### 3.15 `pib_press_rss` — 印度新闻信息局（PIB）RSS

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `asia` / `Asia/Kolkata` / 30 分钟（建议值）。
- 入口与可达性：`https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3&reg=48`；RSS 200 text/xml（重定向 Lang=2&reg=48）。
- 条款/许可：https://www.pib.gov.in/ContentPage.aspx?lang=2&menuid=19&reg=48 — RSS 实测 200（重定向至 Lang=2&reg=48）；条款页直连 403，仅官方检索摘要提及免费复制、须准确、显著注明来源、第三方材料除外；需人工复核。
- 署名要求：须准确、显著注明来源；第三方材料除外（依据检索摘要，待复核）。
- 第三方/例外：第三方材料除外。
- robots：www.pib.gov.in/robots.txt=200 但返回 HTML（非有效 robots）；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：条款页 403、robots 非有效；只依据官方检索摘要，需人工核实。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：先人工复核 PIB 条款页；暂不启用。
- 证据链接：https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3&reg=48; https://www.pib.gov.in/ContentPage.aspx?lang=2&menuid=19&reg=48; https://www.pib.gov.in/robots.txt
- 备注：只在亚洲范围使用；条款页 403 未完整核验；未见公开每日额度；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.16 `china_news_service` — 中国新闻网

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`web` / `asia` / `Asia/Shanghai` / 30 分钟（建议值）。
- 入口与可达性：`https://www.chinanews.com.cn/rss/`；RSS 目录页与版权声明 200 text/html；未选定具体 RSS feed。
- 条款/许可：https://www.chinanews.com.cn/news/mianze.html — 版权声明实测 200：带“中新社”电头稿件、cnsphoto/中新网图等须获授权；未经协议授权不得转载、链接、转贴或复制，刊用须书面授权。未获明确许可前禁止采集/摘要/分发。
- 署名要求：未获授权前不得使用；获授权后按授权要求署名。
- 第三方/例外：转载稿/cnsphoto 等第三方图片另受限制。
- robots：www.chinanews.com.cn/robots.txt=200（Allow:/ + 部分路径 Disallow）；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：版权声明要求书面授权；未获许可前禁止采集/摘要/分发。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：保持禁用，除非负责人取得书面授权。
- 证据链接：https://www.chinanews.com.cn/news/mianze.html; https://www.chinanews.com.cn/rss/; https://www.chinanews.com.cn/robots.txt
- 备注：RSS 目录页实测 200 但未选定具体 feed；未获明确许可前禁止处理，默认 disabled；不得进入共享摘要或成员分发；除非负责人取得书面授权，否则保持禁用。
- 负责人结论：**待审查（pending_review）**。

### 3.17 `cna` — CNA（亚洲新闻台）

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `asia` / `Asia/Singapore` / 30 分钟（建议值）。
- 入口与可达性：`https://www.channelnewsasia.com/rssfeeds/8395986`；RSS 200（重定向至 API feed）；条款页 200 HTML。
- 条款/许可：https://www.channelnewsasia.com/rss/rssterms — RSS 实测 200（重定向至 API feed）；RSS 条款页 200 但正文本次未完整抽取；同集团 Mediacorp RSS 条款摘要显示仅限个人非商业使用、不得再分发；需人工复核，未获明确许可前禁止摘要/分发。
- 署名要求：未获明确许可前不得使用；个人非商业限制待复核。
- 第三方/例外：第三方内容/图片；不得再分发（待复核）。
- robots：www.channelnewsasia.com/robots.txt=200；Crawl-delay:10；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：同集团条款摘要仅个人非商业、不得再分发；未获许可前禁止处理。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：保持禁用，除非负责人取得明确许可。
- 证据链接：https://www.channelnewsasia.com/rssfeeds/8395986; https://www.channelnewsasia.com/rss/rssterms; https://www.channelnewsasia.com/robots.txt
- 备注：未获明确许可前禁止处理；RSS 条款正文待复核；Crawl-delay 10 需遵守；默认 disabled。
- 负责人结论：**待审查（pending_review）**。

### 3.18 `fda_press_web` — 美国 FDA 新闻发布

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`web` / `north_america` / `America/New_York` / 30 分钟（建议值）。
- 入口与可达性：`https://www.fda.gov/news-events/fda-newsroom/press-announcements`；入口与 robots 被防护拦截（404 abuse-detection）；条款页可读。
- 条款/许可：https://www.fda.gov/about-fda/about-website/website-policies — 条款页实测可读：除另有说明外网站文字/图形不受版权保护、公有领域；建议注明 FDA（非强制）。新闻发布入口/robots 被自动访问防护拦截（入口 404 abuse-detection），原拟 RSS 地址 404；需人工复核。
- 署名要求：建议注明 FDA（非强制）；待复核。
- 第三方/例外：第三方图片/标识例外。
- robots：www.fda.gov/robots.txt 被自动访问防护拦截（404 apology/abuse-detection）；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：入口与 robots 被防护拦截，无法确认可达与规则；保持禁用。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：保持禁用；待入口可达且条款/robots 明确。
- 证据链接：https://www.fda.gov/about-fda/about-website/website-policies; https://www.fda.gov/news-events/fda-newsroom/press-announcements; https://www.fda.gov/robots.txt
- 备注：仅作为 web 候选；入口与 robots 被拦截，未验证可达；无可用 RSS；保持 disabled；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

### 3.19 `eucouncil_press_rss` — 欧盟理事会新闻稿 RSS

- 类型 / 覆盖地域 / 默认时区 / 建议频率：`rss` / `europe` / `Europe/Brussels` / 30 分钟（建议值）。
- 入口与可达性：`https://www.consilium.europa.eu/en/rss/pressreleases.ashx`；RSS 200 text/xml；新闻列表页与 robots 403。
- 条款/许可：https://www.consilium.europa.eu/en/legal-notice/ — RSS 实测 200；Legal notice 与 robots 均 403 Cloudflare 浏览器挑战；再利用/署名/第三方例外待人工复核。
- 署名要求：待复核欧盟理事会再利用政策与署名要求。
- 第三方/例外：第三方内容/标识例外待复核。
- robots：www.consilium.europa.eu/robots.txt=403（Cloudflare 挑战）；2026-12-27
- 每日免费额度：未查到公开每日额度，待确认（registry 留空）。
- AI 摘要/分发/展示/缓存/外发风险：legal notice/robots 403，条款待复核。 本行八项权限当前均为未授权（采集/摘要/分发/展示/图片/离线缓存/公开网址外发/摘要外发 = false/false/false/restricted/false/false/false/false）。
- 建议（不构成授权）：先人工复核欧盟理事会 legal notice/robots；暂不启用。
- 证据链接：https://www.consilium.europa.eu/en/rss/pressreleases.ashx; https://www.consilium.europa.eu/en/press/press-releases/; https://www.consilium.europa.eu/en/legal-notice/; https://www.consilium.europa.eu/robots.txt
- 备注：新闻列表页 403、RSS 200；条款与 robots 待人工复核；未见公开每日额度；建议 30 分钟。
- 负责人结论：**待审查（pending_review）**。

## 4. 明确排除名单（不接入）

| 来源 | 排除理由 |
| --- | --- |
| NewsAPI 免费版 | 免费版存在 24 小时延迟且仅限开发测试；设计 7.1 明确排除，不列入候选、不接入、不用于自动摘要。 |
| 卫报开放平台（Guardian Open Platform） | 设计 7.1 指明其条款限制 AI 处理，明确排除，不接入自动摘要源。 |
| GDELT 聚合片段（作为正文或摘要来源） | GDELT 仅作热点发现线索并回原发布方重新核权；不得把聚合片段当作全文或摘要原文。GDELT 作为线索 API 单独保留在候选中，但不会直接用于展示/摘要/分发。 |
| 中新网、CNA（在未获明确许可前） | 版权/条款要求授权或限制个人非商业使用、不得再分发；在负责人取得明确许可前禁止采集、摘要、分发，保持 disabled。 |

## 5. 八项权限登记口径

1. `allow_fetch`（采集许可，M0-02 建议新增的独立字段）：当前全部 false。
2. `allow_summary`（AI 摘要处理）：当前全部 false；条款未明确允许 AI 处理或存在“不得改变实质内容”“仅个人非商业使用”等限制时不得开启。
3. `allow_distribution`（向亲友成员分发/推送）：当前全部 false。
4. `display_mode`（展示范围）：当前全部 restricted（full/excerpt/restricted 三选一）；未获明确全文展示授权前不得设为 full。
5. `allow_images`：当前全部 false（第三方图片/标识例外多）。
6. `allow_offline_cache`：当前全部 false。
7. `allow_public_url_share`：当前全部 false。
8. `allow_summary_share`：当前全部 false。

CSV 中 `allow_fetch`、`allow_summary`、`allow_distribution`、`display_mode`、`allow_images`、`allow_offline_cache`、`allow_public_url_share`、`allow_summary_share` 八列逐项登记；M1-02 数据库 `sources` 表另有 `allow_fetch` 字段（默认 false），与 `status`（默认 disabled）、`display_mode`（默认 restricted）共同构成默认关闭基线。

## 6. 负责人审查清单（必须逐项确认后才能进入 M1-03/M1-05）

- [ ] 逐项阅读第 3 节并确认希望进入真实采集的 `code` 清单；**未勾选项继续保持 disabled、所有许可 false**。
- [ ] 对每个拟启用项确认：采集（allow_fetch）、AI 摘要（allow_summary）、分发（allow_distribution）、展示范围（display_mode）、图片（allow_images）、离线缓存（allow_offline_cache）、公开网址外发（allow_public_url_share）、摘要外发（allow_summary_share），并在独立审批记录中签字/留痕。
- [ ] 复核所有 `pending_manual_check` 项：`usgs_quake`、`canada_news_rss`、`fema_openfema_api`、`sec_press_rss`、`ec_press_rss`、`gdacs_alerts_rss`、`pib_press_rss`、`cna`、`fda_press_web`、`eucouncil_press_rss`。
- [ ] 对 `nws_alerts_api` 先解决 robots.txt 全站 `Disallow: /` 与 API 文档的冲突（必要时取得官方澄清/授权），否则保持 disabled。
- [ ] 复核 `nasa_news_rss` 的 SI 特别条款、`cdc_news_rss` 的“不得改变实质内容”与 AI 摘要的冲突、`ecb_press_rss` 的作者署名出版物复制限制、`hk_gnmis_rss` 的不得转售与第三方资料条款。
- [ ] 复核 `china_news_service` 与 `cna`：在取得明确书面许可前保持 disabled；不得绕过许可抓取、摘要或分发。
- [ ] 确认每项每日免费额度；当前所有 `daily_quota_limit` 留空（未见公开每日额度），速率限制（GOV.UK/SEC 10 请求/秒等）不得当作每日额度。
- [ ] 若启用某项，更新 `docs/acceptance/M1.md` 与 `docs/sources/review.md` 的审批记录，并在 `sources` 表设置对应许可、`allow_fetch`、`last_policy_checked_at` 后再进入 M1-03；首次真实请求前仍需人工复核 robots/条款。
- [ ] 确认 GDELT 仅作线索：不得把聚合片段写入正文、AI 摘要或推送；只能回原发布方取材并重新核权。

## 7. 待人工复核的未知项与已知冲突

- **NWS**：`api.weather.gov/robots.txt` 全站 `Disallow: /`，与 API 文档“开放数据免费用于任何目的”冲突；未解决前不得启用。
- **GDACS**：robots 含非标准 `Request-rate:1/60`、`Visit-time:0400-0645`；建议频率 60 分钟并请负责人解释；条款 PDF 返回 406 未读。
- **USGS、FEMA、SEC、EC、PIB、CNA、FDA、EU Council、Canada**：条款或 robots 存在 403/405/自动访问防护/未完整提取；只依据官方检索摘要或入口探测，需人工复核。
- **NASA**：媒体指南含 SI 特别条款与 AI/措辞限制，AI 摘要与再分发风险高。
- **CDC**：“不得改变实质内容”可能与 AI 摘要冲突；正文域名 www.cdc.gov 与 feed 域名 tools.cdc.gov 不同，启用前需安全白名单与条款复核。
- **所有项**：未见公开每日免费额度；首次真实采集前必须完成人工条款核查与 robots 结果确认；来源规则变化应进入 `paused_policy`。

## 8. 与 M1-02 种子及后续任务的衔接

- M1-02 的 `sources` 种子表首批写入 6 个设计点名的核心模板：`gdelt_doc`、`hk_gnmis_rss`、`gov_uk_api`、`usgs_quake`、`nasa_news_rss`、`ecb_press_rss`；全部 `status=disabled`、`allow_fetch=false`、其余许可默认 false、`display_mode=restricted`。其余 13 个候选保留在本登记表，待负责人批准后再通过迁移/管理后台加入并激活。
- 本表可直接作为管理后台来源配置与后续 `sources` 种子扩展的依据；任何字段变更（特别是条款/许可）必须同步更新 `last_policy_checked_at` 并保留脱敏证据。
- M0-02 不包含真实抓取验收：真实链路、额度消耗与模型摘要均保持待验，直到负责人逐项批准并配置真实凭据/测试。
