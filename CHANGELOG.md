# Changelog

## v0.7.3 — 2026-12-15

- 将交付方式改为可独立解压运行的 Full 完整包，包含全部程序模块、已发布数据及模板；修复单独运行早期 Update 增量包时缺少 core.py 的交付问题。
- 启动器在安装依赖和打开网页之前检查关键模块、合约/默认费用数据及首次使用模板；列出缺失或空文件，并提示使用完整包。
- 新增完整包构建脚本与全新解压的真实 Streamlit 界面验证，隔离原仓库导入路径，防止测试从开发目录借用缺失模块。
- 完整包使用单层 FCT 目录，明确排除本机账户参数、行情湖、报告、日志、环境和凭据；保留上一版主力网页搜索与排版。
- 修正完整包验证中发现的代码搜索跨字段误匹配：输入 rb 不再因 br 与 br2701 拼接而误筛出丁二烯橡胶；工作台与离线网页同步修复。

## v0.7.2 — 2026-12-14

- 下载的 HTML 在“选择主力合约”上方增加文字搜索，中文品种名、字母代码、具体合约号输入即筛选；与表格搜索同步，兼容大小写、全角和多余空白，保持原有报价卡与表格排版。
- HTML 报价下拉、成本表、统计及来源/审计行统一只包含本次行情中已确认的主力合约；移除全部合约入口及相应数据。缺少主力依据时显示空状态，不回退到全合约。
- 搜索无结果时清除旧金额和话术并禁用复制；清空搜索恢复可用选项，仍匹配的选择保持稳定。
- 导出按钮更名为“下载主力报价网页”，同步更新演示网页与升级说明；旧下载文件需重新导出后获得新功能。

## v0.7.1 — 2026-12-14

- “快速报价”和“一手成本一览”各增加就近搜索入口；中文品种名、字母代码、具体合约号均可定位，两处查询同步，兼容大小写、全角及多余空白。保留有效的具体合约选择，空结果清除旧报价，清空查询恢复列表。
- 修复 Windows 将 GitHub ZIP 解压在多层长目录下时，项目 `.venv` 内 lxml 资源路径超过系统限制、依赖安装失败而网页无法启动的问题。
- 新增标准库启动引导，将环境放在 `%LOCALAPPDATA%\FCT\v\<短标识>`；按项目和 Python 环境隔离，以 requirements 内容判断是否重装，失败不写成功标记、不启动服务。
- 启动窗口从 VERSION 读取版本号；继续只由 Streamlit 打开一次浏览器。旧项目环境和用户数据保留，不修改 Windows 注册表。
- 使用已验证的 Streamlit 1.68+ 并关闭首次启动的可选邮箱提示，避免首次运行停在等待输入。
- 增加长中文路径、失败重试、依赖变化的回归覆盖，以及 Windows / Python 3.13 的真实 lxml 安装与本地服务启动专项。

## v0.7.0 — 2026-12-14

- 随附2026-12-14采集的839个标准月份合约/89品种/六市场公开快照（费率资料2026-12-11、来源价格2026-12-14）；旧seed保留，历史报告只选择当时可用费率。18条大商所月均价合约明确不在当前支持范围。新增LI氢氧化锂合约规格，并统一郑商所三/四位月份展示。

- 重做为“先锋 · 一手成本”：主屏突出先锋开仓元/手、交易所开仓元/手、可输入价格的报价卡及简短客户话术；日期、费率规则、PDF 档案、日志与更新操作移至末尾。
- 默认以同一具体合约的交易所开仓费 × 5 估算先锋开仓费；倍数可调整，界面与导出共用计算口径。保留旧 PDF 与人工账户参数，不将估算策略写成已核验公司标准。
- 平昨和平今使用各自的交易所规则，不用开仓费用填补缺项；固定费缺价格也可计算，比例费缺价格时留空。历史保证金不冒充当前公司一手保证金。
- 修复 AKShare 比例小数与万分之费率重复换算，兼容新旧手续费接口；兼容 Unicode `‱` 与中文“万分之”，比例收费的“元”演算文本不叠加为固定费。
- 新缓存增加显式格式/单位标识，旧版 AKShare 缓存需要重新更新；拒绝未来费率倒套历史报价，保留失败/覆盖不足时的数据边界及来源日期。
- 新增纯离线 HTML 版面：报价复制、搜索、交易所过滤、主力/全合约切换；源数据与全部字段保留在末尾审计折叠区。
- 更新升级说明与离线验证流程；沿用 Python 3.11/3.12 CI，并纳入新报价模块及 Streamlit 离线界面验证依赖。

## v0.6.6-rc1 — 2026-11-13

- Added the four CZCE SO sunflower-oil futures launch contracts (SO2705/2707/2709/2711); 20 tonnes/lot, RMB 1/ton tick, RMB 20/tick; exchange launch margin reference 8%, launch day bands ±7% (first day ±14%).
- Source-backed official listing open / ordinary close / close-today exchange fee one ten-thousandth. Exchange fee is never copied into the broker default; SO remains broker fee and broker margin pending until Pioneer confirms.
- SO visible in offline listing/catalogues even without CNEquity market data; no fabricated settlement price, OI, or continuous contract. Existing 88-product 2026-11-02 broker PDF unchanged.
- Unit tests for effective date, proper contract size, 4-contract scope, official fee calculation and no pre-launch backfilling.


## [0.6.0-rc1] - 2026-11-09

- Prefer incremental derivatives daily update after initial small-window backfill; retain manual short-window repair without bypassing upstream limits.
- Distinguish CNEquity futures-bar capture failures from independent derivates quality-gate results (including unverified exits).
- Show per-exchange/day data counts, latest dates, upstream provenance and missing/zero open-interest counts; preserve DCE Sina coverage warning.
- Add six-market, exact-trade-day, contract-level exchange margin CSV import with source attribution. Prevent reusing old manual exchange margins on the next trading day.
- Add reviewed default-account close-today fee CSV import with effective date, verified date, provenance and explicit free-fee support; without evidence, close-today amount and intraday round-trip stay unquoted.
- Extend Streamlit UI/exports with margin source, fee validation status and imported parameters. No client-specific account identifiers or credentials are stored.
- Offline regression expanded to 19 tests; live exchange accessibility and broker account pricing **not verified**.

# 版本记录（Changelog）

## v0.6.5-rc1 — 2026-11-11

- 新增六市场逐合约交易所开仓/平昨/平今费率第三方参考（AKShare futures_comm_info）、独立日期缓存与免费刷新。
- 在主力合约首页并排展示交易所开仓参考费、先锋默认费、理论毛差、倍数，导出HTML/CSV同步；特殊合约严格匹配，0费率及过期来源必须注明。
- 交易所第三方参考不是核实的官方结算费，毛差不是公司利润；新增日期与计费单位回归测试。

## v0.6.4-rc1 — 2026-11-11

- 核对先锋2026-11-02版PDF共88条收费标准；与现有 data/company_fees.csv 逐行一致（无臆造的更新）。
- 主力合约首页新增高亮“★先锋默认手续费/手（PDF）”、收费规则及PDF更新日期；区别于已有账户本地覆盖费率。
- HTML/CSV同步增加收费字段、日期和来源；88品种离线收费速查与CSV导出。
- 不推定平今手续费，保障基金仍单列；新增回归测试。
  
## v0.6.3-rc1 — 2026-11-10

- 修复主力合约 HTML/Streamlit 首页保证金仍为横杠的显示问题：缺少当日核验值时，直接在前排展示带历史日期标记的旧档费率和一手情景估算。
- 增加可审计来源和版本号，保持原始核验字段不变；静态导出文件需要重新生成。
- 增加自动化回归测试覆盖豆一历史参考回退、当日参数优先、旧手工值标记和导出视图。

## v0.6.2-rc2 — 2026-11-10

- 从此前工作簿恢复 619 条交易所历史保证金样本，覆盖 87 个期货品种；同时录入先锋期货官网 2026-03-20 公布的 87 条品种级公司历史保证金率。
- 默认主力合约视图展示历史率、来源日期、历史率×当前结算价的一手情景金额；同合约快照优先，缺失时回退同品种历史众数并标注范围。
- 未核验的当日交易所或公司保证金继续显示待核，不得用旧日期冒充实时结算值。

## v0.5.1 — 2026-11-10

- 修复 Windows `启动工作台.bat` 启动后打开两个相同工作台页面的问题：移除额外 PowerShell 浏览器调用，只让 Streamlit 自动打开一次（`--server.headless false`）。
- 增加启动脚本离线回归测试，保持行情与手续费计算代码不变。


## v0.6.1-rc1 — 2026-11-10

- 郑商所官方合约参考、按交易日严格筛选的大商所第三方保证金参考备用路线；不冒充交易所结算保证金。
- 根据先锋 2026-03-09 公告为部分品种增加独立的**历史公告加点情景估算**，明确与公司当日实际保证金分列。
- 新增同一交易日、逐合约的公司默认保证金核验 CSV 导入与数据源标注；以前的公司覆盖项继续保留但标示未按日核验。
- 新增离线测试和大商所免费官方门户 API 申请说明。

## v0.5.0 — 2026-11-09

- 主力合约日报：按同一结算日的最大持仓量选择具体可交易合约。
- CNEquity 免费逐合约行情本地采集与缺口诊断（需在实际网络环境验证）。
- 引入先锋期货 2026-11-02 默认手续费基准，计算开仓、平昨参考、平今核验及双边保障基金。
- 保留全合约筛选、客户端成交价/手数速算、HTML 和 CSV 导出。
- 建立私有 GitHub 仓库准备结构、自动化离线测试、忽略本地数据与账户配置。

> 版本标签代表代码版本，不代表交易所参数或公司费率当天有效。

- 在工作台首页内置离线87品种历史保证金参考总览与CSV导出，独立于行情更新成功与否。
