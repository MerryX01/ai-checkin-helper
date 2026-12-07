# 变更记录

## 界面改版：简约牛皮纸风格（2026-12-07，未发布）

- **主题重做**：`signin/ui/theme.py` 换成米棕 / 浅褐的纸感色板（窗纸底 `#EADFCB`、
  卡纸 `#F8F2E4`、牛皮棕 `#8A6A46`、纸面投影 `#D3C0A2`），去掉海洋青蓝与所有荧光强调色。
- **去掉全部装饰动效**：渐变背景、极光光晕、青蓝网格、上升粒子、启动渐显与错峰点亮、
  按钮/卡片悬停过渡、状态呼吸灯、日志闪色、额度看板的旋转字符与整行高亮。
  窗口打开即最终状态，`FxEngine` 不再有任何逐帧任务。
- **纸感细节**：整窗垫一层静态纸纹（1400 个细颗粒 + 16 条横向纤维，固定随机种子，
  只在窗口尺寸变化时重画一次）；平台卡右下露出 3px 柔和投影；留白加大
  （外边距 24px、卡片间距 12px、区块间距 10~14px）。
- **组件回归质朴**：主按钮实色牛皮棕、次按钮浅纸底细描边；卡片开关从 `●/○`
  改成「启用 / 停用」文字；定时行去掉 `⏰/⚠/○` 符号；详情页标题字号收敛；
  输入框聚焦改用 Tk 原生 `highlightcolor`，不再做颜色过渡。
- **响应式**：新增 `_reflow_cards()`，主界面按窗口宽度在 4 / 3 / 2 / 1 列之间自动重排
  （默认 1120px 宽仍是 4 列，最窄 900px 折成 3 列），小屏不再被挤成一条。
- **测试与自检**：`tests/test_ui_task.py` 里写死的旧主题亮绿/亮红色值改为读
  `COLORS["ok"]` / `COLORS["err"]`；全量 275 项测试通过，`gui_app.py --selftest`
  的 UI / HIST / DASH 全 OK。
- exe 已重打包（`dist/签到助手.exe`），`dist/使用说明.txt` 同步新风格与新文案。

## 2.4.2（2026-12-07）

### 修「天天报错、一直失败」：项目搬家后定时任务全部失效 + Trae 用旧令牌

- **根因一：计划任务指向旧路径**。项目从 `桌面\sign_in` 挪到 `桌面\files\sign_in` 后，
  5 条 `SignInDailyCheckin_*` 仍指向旧 exe，每天触发都是 `0x80070002`（找不到文件），
  日志停在 11-27，连续 10 天没有真正执行。
  - 任务已按原时间重建到当前路径（qoder 改到 10:10，活动 10:00 后才放出）；
  - 删掉遗留的「全局一条」`SignInDailyCheckin`，避免每个平台每天被跑两遍；
  - 新增 `run.py repair-tasks [--dry-run]`：只重建「程序路径已不存在」的任务，
    按原运行方式（exe 仍 exe、脚本仍脚本）和原时间恢复；
  - 打开界面时自动静默修复一次，以后再搬文件夹不用手动重设。
- **根因二：Trae 一直用 11-23 的旧凭证快照**。快照令牌没过期但已被平台撤销，
  接口返回 `code=4014`；客户端里的实时令牌其实是好的。
  - 新增 `trae.prefer_live_token()`：JWT 账号标识一致时才换成客户端实时令牌，
    多账号不会串号；
  - `1001/4014` 归为「需配置（重新登录）」而不是「失败」，不再计入失败数。
- **编码坑**：`schtasks /Query` 输出在本机是 UTF-8，原来按 GBK 硬解会让
  「签到助手.exe」变乱码并被误判成路径失效；改成 UTF-8/GBK/OEM 依次尝试。
- **体检显示**：令牌是可选高级项、配置里空着但客户端能自动读时，不再显示「缺凭证」。
- 修一个陈旧的界面测试：定时任务颜色写死成旧主题的亮绿，改成跟 `COLORS["ok"]` 走，
  换主题不用再改测试（当前浅色主题下这条一直红）。
- 全量 275 项测试通过（新增 7 项），UI 自检通过，exe 已重打包。

## 多账号批量签到（2026-11-23，待发布）

- **Trae / Qoder / WorkBuddy 支持多账号批量签到**，豆包保持原有 Profile 批量、MiniMax 维持单账号。
- **凭证快照库**：逐个账号在客户端登录→界面点「抓取当前账号」→只读验证→DPAPI 加密存 `accounts/vault.json`；切换下一个账号重复。签到时从快照逐个执行，不再依赖客户端当前登录的是谁，规避"本机只能登录一个账号"的限制。config 只存账号元数据，明文凭证不落盘。
- **执行链**：平台协议新增 `batch_mode/capture_credential/verify_credential`；runner 按账号展开、失败隔离；豆包标 `native` 防止二次展开导致重复签到；历史按账号汇总。
- **界面/CLI**：主界面底部新增一等入口「账号管理」按钮，打开独立窗口集中展示所有平台账号（抓取/勾选/删除）；账号表显示**真实用户名**（豆包读客户端昵称，如秋心/merryx）+ 账号标识 + **每个账号的今日签到结果**；平台卡片第三行直接显示"N 个账号"；CLI 新增 `accounts --platform X [--add|--remove --account-id]`。
- **账号级签到明细落盘**：`history.append()` 把 `detail.accounts` 写进 jsonl，`today_results()` 读回时保留，账号管理的"今日签到"列能看到每个账号的状态与消息；修掉多账号历史聚合时 `from . import accounts` 的导入错误（应为 `..core`）。
- **签到消息可读化**：账号管理「今日签到」列不再粗暴截断——SSL/网络异常压成"网络波动，稍后重试即可"，有 `message=` 时优先显示平台说明（如 code=9095 显示"当前设备今日已经签到"）；完整原文鼠标悬停 tooltip 展示。
- 全量 268 项测试通过，UI 自检通过。方案见 `docs/BATCH_ACCOUNTS_DESIGN.md`。

## 2.4.1（2026-11-19）

### 进度与状态按当天真实结果显示

- **界面启动即载入当天签到历史**（含定时任务写的记录）：打开就是真实进度，
  不再显示 0/4 等手动跑一次才更新；回到窗口自动重拉当天记录，跨天残留的
  「签到成功」会被当天真实状态顶掉。
- **豆包异步发放确认**：领取受理后延长回读约 1 分钟确认到账（实测额度记录
  这类受理都会到账，只是延迟远超几秒）；确认到报成功，仍不到账如实说
  「异步发放中，稍后再点一次即可确认」，不再误报「活动停止发放」。
- **Qoder「今日已领」按活动日期判定**：campaignKey 带日期（act-YYYYMMDD-xxx），
  领过的活动在列表里留 30 天，不再把昨天的 CLAIMED 误报成今天已签。
- 修一个测试自身缺陷：`test_task_state_query_failure_is_reported` 的断言
  落在 mock 外，会查到本机真实计划任务。全量 208 个通过。

## 2.4.0（2026-11-17）

### 卡片网格界面 + 每个 agent 独立定时任务

按参考设计稿重做界面，并按新的定时模型改造全链路。

- **界面改成 4 列平台卡片网格**（保留海洋青蓝主题，不换成设计图的纯黑）：
  每张卡显示编号、平台名、启用开关、签到状态、账号信息、定时任务状态、
  「立即签到 / 设置」按钮；底部是「全部签到 / 额度看板 / 使用教程」操作栏 + 日志区。
  原来的「左侧列表 + 右侧常驻详情」改成点「设置」弹出该平台的独立设置窗口。
- **定时任务从「全局一条」改成「每个平台一条」**：
  - Windows 任务名 `SignInDailyCheckin_<平台key>`，动作只带 `--only <平台>`；
    每个 agent 能设不同时间，互不干扰。
  - 卡片的定时行直观展示三态：「○ 当前未设置定时任务」/「⏰ 每天 10:10 自动签到」/
    「⚠ 定时任务状态未确认」，点开就是该平台的定时设置窗口（显示当前登记时间与下次运行）。
  - **没勾选启用的平台不能设置定时**——点它的定时行会提示先打开开关，
    从根上解决"一个都没选也能挂任务"。
  - 「立即签到」按钮只跑这一个平台；底部「全部签到」跑所有勾选平台。
- **全链路参数化**：`settings.task_command/remove_task_command/task_info/task_state`
  全部加 `platform`；`config.json` 每个平台下新增 `schedule: {enabled, time}`；
  `install_task.ps1` 加 `-Platform`、`run_hidden.vbs` 透传平台、`run_daily.ps1`
  加 `-Platform` 并转成 `run --only`；CLI 的 `install-task/uninstall-task`
  改用 `--platform` 必填，`check` 逐平台列出任务状态。
- 打包版仍走 `schtasks` 直登 exe（动作带 `--only <平台>`），源码版仍走无黑窗的 vbs 链路。
- 测试：`tests/test_ui_task.py` 重写为网格+三态断言；`test_settings.py` 补按平台任务名、
  `--only` 动作、参数校验、`schedule` 读写用例。全量 197 个通过。

## 2.3.3（2026-11-17）

### 定时任务状态可见化 + 修打包版注册失效

- **修打包版定时任务注册失效（严重）**：exe 目录里没有 `scripts\`，而界面「注册/移除」
  走的却是 `scripts\install_task.ps1` → **在 exe 里点这两个按钮必然失败，定时任务根本挂不上**
  （命令行有 frozen 分支，界面漏了）。现在 `services/settings.task_command()` 统一处理：
  打包态直接用 `schtasks` 把任务登记到 exe 自己（`"签到助手.exe" run --no-notify`），
  源码态仍走 ps1；`cli.py` 也改为复用同一份实现，避免两处逻辑各改各的。
- **③ 区改成状态卡，挂没挂一眼可见**：标题旁新增状态徽章
  「● 已挂载」（绿）/「○ 未挂载」（灰）/「● 查询失败」（红），
  下方详情行显示**下次运行时间**与**上次运行结果**（成功 / 失败），
  取代原先藏在右侧、字号很小的一句「定时任务：…」。
- **按钮语义化**：「移除」改名「取消定时任务」；未挂载时该按钮自动置灰，
  避免点出一个「本来就没挂载」的结果；查询失败时仍允许「注册」做覆盖登记（幂等）。
- **改了时间会提示没生效**：时间框里改了时刻但没重新点「注册」，
  旁边直接写「任务里是 10:10，改点「注册定时任务」才生效」。
- **删掉「试运行」复选框**：正式使用不再需要试运行开关，界面「立即签到」就是真签到；
  命令行 `run --dry-run` 仍保留供排查。
- `services/settings` 新增 `TaskInfo` + `task_info()`：结构化返回
  是否已挂载 / 下次运行 / 上次运行 / 上次结果 / 登记时刻（中英文 schtasks 输出都兼容）。
- 界面队列轮询改为常驻（原先只在签到运行期间消费队列，定时任务状态查询在签到之外，
  消息会滞留）；`uninstall-task` 补上 `--dry-run` 参数，与 `install-task` 对齐。
- 新增 `tests/test_ui_task.py`（6 个界面状态断言）；`tests/test_settings.py` 补 8 个用例
  （frozen 分支、中英文解析、失败与未挂载区分）。全量 193 个通过。

## 2.3.2（2026-11-17）

### 海洋青蓝主题 + 性能护栏

- 删掉能量条（观感差、被当成进度条）；全局配色提亮换向参考稿：海面蓝底、
  电光青 `#6FE3FF`、极光青绿 `#37E0C8`。
- **全窗背景画布**：一块垫底 Canvas 画静态层（海渊渐变、两团同心环极光、淡青网格），
  标题/副标题/版本/打开项目文件夹直接画在背景上，极光衬在标题后面；动效只有
  12 个逐像素去重的上升粒子。静态层只在窗口尺寸变化时重画一次。
- **性能护栏·UIA 拦截**：实测窗口可见时被外部无障碍(UIA/MSAA)客户端持续轮询
  （读屏类软件与「能读屏幕」的 AI 桌面助手），每次轮询 Tk 都要现场重建无障碍树，
  吃掉 30-60% CPU（最小化即 0）。现在默认对 WM_GETOBJECT 返回「无对象」，
  客户端即跳过本窗口；确需读屏在 config.json 设 `"ui": {"accessible": true}`。
  实测拦截后稳态 CPU ≈1%（此前同条件 30-76%）。
- **定位附录**：持续燃烧（窗口可见时 30-60%，与动画无关）用 py-spy 原生栈定位到
  `UiaRaiseAutomationPropertyChangedEvent`（UIAutomationCore，占 46% 样本）——是本机
  运行的读屏类/AI 桌面助手在扫描可见窗口的无障碍树，与本工程代码无关：
  20 行裸 Tk 脚本 + 32 个大字 Label 即可复现 46-61%，最小化立刻归 0。
  本工程侧已做两件事：动效帧内去重（自身负载 ≈1-2%）+ WM_GETOBJECT 拦截护栏。

- 定位方法：py-spy 原生栈采样发现 `UiaRaiseAutomationPropertyChangedEvent`
  占 46% 样本；最小化/可见对照、裸 Tk 大窗口复现（32 个大字 Label 即可复现 50%+）。
## 2.3.1（2026-11-17）

### 动效帧率优化（修「扫光一格一格跳」）

- 根因：旧扫光带速度 ~435px/s，Tk 实际帧率跟不上就整格跳；pulse 每帧都写控件颜色、
  看板行 spinner 每帧重写整行，全部在空耗重绘。
- fx 引擎**帧内去重**：pulse 颜色量化 1/32 步进（值不变不写控件）、spinner/dots 字符不变不写、
  扫光位置取整未跨像素不重绘——单帧零重绘成为常态，TICK 33→40ms。
- 能量条重做：**软彗尾**（亮头 + 4 段渐弱拖尾）替代硬色块，速度 ≤200px/s，位移糊成一道光。
- **软件级启动序列**：窗口渐显同时上滑 24px；能量条「通电」亮彗星一次性扫过；
  平台卡按 90ms 错峰逐张点亮（约 0.9s 完整 opening）。
- fade_in alpha 步进放粗到 10 档（每档都是整窗重新合成，步密反而卡）。
- 看板行 spinner 去重；fx 新增 5 个去重/上滑单测，全量 178 个通过。
## 2.3.0（2026-11-17）

### 全界面科技感主题 + 动效

- 新增 `signin/ui/theme.py`：深空科技色板（深空蓝底 / 电光青蓝主色 / 星云紫辅色 / 荧光状态色），
  `mix()`/`shade()` 是 Tk 无 alpha 环境下唯一的颜色插值入口，`wave()`/`loop()` 是动效时间轴纯函数。
- 新增 `signin/ui/fx.py` 动效引擎：单窗口一个 after() 心跳（≈30fps）驱动全部效果，
  无活动效果不排帧；呼吸 pulse / 过渡 transition（同 key 互斥）/ 旋转字符 spinner /
  执行点阵 dots / 扫光 sweep / 窗口渐显 fade_in；控件销毁静默退场，时钟可注入可无显示单测。
- 主界面（`ui/app.py`）：
  - 标题下能量条——渐变数据总线 + 双色错拍扫光循环；
  - 选中平台卡描边呼吸灯；「已就绪 / 签到成功」状态绿点呼吸；
  - 卡片悬停面/描边提亮过渡；按钮悬停颜色过渡；输入框聚焦描边渐亮、插入光标改主色；
  - 「立即签到」待机呼吸，执行中 ● 点阵 + 快速脉冲；日志新行先闪主色再沉回本色；
  - 窗口打开 alpha 渐显；界面行重排，能量条独立成行。
- 额度看板（`ui/quota.py`）：全量深色；刷新中按钮点阵 + 底栏旋转字符 + 行内旋转指示；
  快照到达整行亮底闪一下再沉回语义色；窗口渐显；关闭即停引擎。
- 修：`task_state()` 的 schtasks 输出按 mbcs 解码（UTF-8 环境下不再炸子进程读取线程）。
- 测试：新增 theme 8 个 + fx 引擎 10 个（FakeRoot/FakeWidget 驱动真引擎，无需显示器），
  全量 173 个通过；`gui_app.py --selftest` UI-OK / DASH-OK。
## 2.2.2（2026-11-17）

### 修复「豆包没成功」的误导提示（2026-11-17 二次修正）

- **2026-11-17 复盘修正**：进一步实测确认本机豆包登录态其实是**个人账号**（额度接口回「个人订阅/免费体验」，历史签到记录正常），之前的「飞书/企业登录态」结论是把**过期的 Cookie 残留**当成了证据——10-28 点过一次「免费用豆包工作」后，`LARK_SUITE_ACCESS_TOKEN`（11-04 已过期）、`LARK_SUITE_DPOP`（10-28 已过期）、`feishu_dpop_keypair`（永不过期的密钥残留）一直留在 Cookies 库里，脚本照单全收才误判。
- 现在**读 Cookie 时按浏览器行为剔除过期项**（`_expired()`），过期的 LARK 残留既不进请求头也不再触发误判；`is_work_account()` 不再把 `feishu_dpop_keypair` 当企业号依据，只认有效的 `LARK_SUITE_ACCESS_TOKEN` / `LARK_SUITE_DPOP` / `has_biz_token=true`。
- 保留对**真**企业登录态的识别（飞书 SSO 账号领不了个人版签到）：只探一次气泡签到，明确说明「没有可领取的签到活动 + 上次成功签到日期 + 换个人账号的方法」。
- **客户端占用登录数据时给出准确提示**：豆包客户端运行时独占 Cookies 库（实测 `WinError 32/13`），之前误报「先去登录一次」；现在重试 3 次，仍占用则提示「完全退出豆包客户端（含托盘）后重试」。
- **「确认中」文案改诚实**：实测领取接口受理（code 0）后平台反复回 `biz_error.code=3`「领取结果确认中」，重试多次、换真实 device_id 均不到账；不再引导「过几分钟再点一次」，改为说明实情并建议在豆包客户端 UI 里手动签一次验证。
- 全量测试 155 个通过。

### 修复额度看板「三处 —」

- **WorkBuddy 今日签到**：接入 `/billing/meter/checkin-activity-status`，读 `today_credit` / `daily_credit` / `streak_days`；今日签到显示 `+100`，明细补「连续签到 / 本周签到 / 活动截止」。
- **豆包余额**：平台只回「已用 `<1`」时，按数学下限显示 `≥199`，同时保留 `已用 <1`，不再空白；仍然不伪造精确余额。
- **豆包今日签到**：飞书/企业登录态显示「无资格」，已签但接口没返回积分时显示「已签」，均不冒充成功金额。
- 新增 `QuotaSnapshot.today_text`，额度明细里对「无资格 / 已签 / 需登录 / 失败」给出人话解释。
- 签到成功后回读 WorkBuddy 状态确认到账；状态读不到时不再把 HTTP 200 包装成「签到成功」。
- 全量测试 150 个通过。

## 2.2.1（2026-11-16）

### 修复「只能全选/全不选」

- 左侧平台小方框之前点击只读取当前值、没有取反，导致单点无效果；现在 `_toggle_enabled` 先翻转再同步配置。
- 新增 `settings.toggle_platform()` 纯逻辑和回归测试；真实控件点击验证：只勾 Trae + Qoder 时，WorkBuddy/豆包正确变为「未启用」。
- 界面提示补充：点小方框单独勾选，点卡片主体只切换设置面板。

### GitHub / exe 迭代

- 增加 `.github/workflows/build-exe.yml`：tag `v*` 自动测试、编译、构建 exe，并创建 Release 附件；也支持手动触发下载 artifact。
- 增加 `scripts/release.ps1`：一条命令同步版本号、跑测试、编译、构建、提交和打标签，`-Push` 可直接推送到 GitHub。
- `dist\签到助手.exe`、`build\`、`config.json`、`logs\` 不进入 git，避免把本机凭证或二进制中间产物提交。
- 全量测试 138 个。

## 2.2.0（2026-11-16）

### 新增「额度看板 / 用量明细」

- 新增 `QuotaSnapshot` 与 `PlatformSpec.quota` 可选回调；四个平台各实现只读额度查询：
  - Qoder：`GET /sash/api/v2/me/usage`，解析 `addOnQuota.total/used/remaining/percentage`。
  - Trae CN：`POST /trae/api/v2/pay/ide_user_ent_usage`，解析 `total_balance`、`usage_summary`、权益包。
  - WorkBuddy：`POST /billing/meter/get-user-resource-summary`，解析 `TotalCredits` 与 `CreditGroups`。
  - 豆包：`POST /alice/commerce/sale/subscription/quota/summary/` + `/alice/ug/campaign/quota/records/`，
    解析活动赠送额度与额度记录。
- 新增主界面「额度看板」窗口：余额、总量、已用、使用率、今日签到、状态一张表；选中平台后在下方看额度构成/记录/数据源。
- 新增 `python run.py quota [--details] [--only ...]` 命令行入口。
- 新增 `logs\checkin_history.jsonl`：记录每天真实签到结果，看板用它稳住「今日签到收益」，不把活动奖励当余额。
- 新增 `tests/test_quota.py`（14 例）与 `tests/test_history.py`（4 例）；全量 137 tests OK。
- 真机看板实测：Trae 602.5 / 1,100（已用 497.5，45.2%）；Qoder 203 / 1,900（已用 1,697，平台返回 89.0%）；
  WorkBuddy 394.45 / 2,912（已用 2,517.55，86.5%）；豆包活动赠送总量 200、已用 `<1`（平台未返回精确剩余，余额显示「—」）。
- `dist\签到助手.exe` 重建为 2.2.0。

## 2.1.2（2026-11-16）

### 豆包：从「拉起客户端」改成真实读取 + 真实领取

- `login_state()` 从 `%LOCALAPPDATA%\Doubao\User Data\Profile 3\Network\Cookies` 读登录 Cookie：
  Chromium v10 密文用本机 `Local State` 主密钥解密，剥掉 32 字节域哈希前缀，再过滤非 ASCII 值。
  `Default\Network\Cookies` 被运行中的豆包独占锁住时，会自动跳过，不阻塞签到。
- 新增真实协议：`POST /alice/ug/campaign/v3/detail/` 读任务面板；`daily_signin` 是 DirectClaim，
  走任务面板同款 `POST /alice/ug/campaign/item/reward/claim/`（`campaign_group_code` + `campaign_item_code`），
  气泡接口 `/alice/ug/campaign/landing/checkin` 作为兜底；领取后**回读任务面板**确认 `checked_in_today=true`，
  确认不了就按未到账上报。
- 三种结果分开报：领取成功（+额度）/ 今日已签 / 当前没有可领取活动或平台仍在「确认中」（SKIPPED）；
  登录失效（710012001）提示重新登录，绝不把"拉起客户端"或空活动当成功。
- 真机结果（2026-11-16）：登录态与任务面板读取成功（`checked_in_today=false`、`reward=400`、
  上次签到 `2026-10-28`）；任务奖励接口受理后返回 `biz_error:3 领取结果确认中`，连续回读仍未到账；
  `Local State` 里该活动 `phase=settled`——平台端当天确实没有完成发奖，程序如实报「跳过 / 未确认到账」。
- 新增 `tests/test_doubao.py`（7 个用例）；旧「启动即签到」契约的测试同步改写，全量 119 tests OK。

## 2.1.1（2026-11-16）

### 修复 Qoder「假成功」

- 真实活动接口是 `https://gateway.qoder.com.cn/sash/api/v1/me/campaigns`，并且必须带
  `Cosy-ClientType: 10`；之前的代码打的是 `openapi.qoder.com.cn`，也缺少这个头，接口返回空活动列表，
  被误判成「今日已签」。
- 解析改为识别真实字段：`claimStatus`（CLAIMABLE / CLAIMED）+ `actionType`（CLAIM_BENEFIT）+ `benefit.amount`，
  不再用不存在的 `status/type`。
- 领取接口 `POST .../campaigns/{campaignId}/claim`，校验返回 `status=CLAIMED`；`replayed=true` 按幂等已领处理。
- 三种结果分开报：「已领取 100 Credits」「今日已领 100 Credits（已到账）」「活动还没放出，10:00 后再试」，
  不再把空列表当成成功。
- 真机验证：领取成功，账户余额 103 → 203 Credits（+100，有效期 30 天）。
- 新增 `tests/test_qoder.py`（8 个用例）覆盖真实响应结构、请求头、幂等与假成功回归。

## 2.1.0（2026-11-16）

### Trae 也能"登录一次就行"

- 新增 `signin/platforms/trae.py` 的登录态读取：
  - 桌面客户端 `storage.json` 的 `iCubeAuthInfo://icube.cloudide` 加密信封：sha512 派生 + AES-128-CBC 解密，校验 64 字节摘要后取出 `token` / `userId`；
    `iCubeAuthInfo://icube-dc:*` 的 key 名就是真实设备号（`x-device-id`）。
  - CLI 登录文件 `~/.trae-cn/trae-jwt-token`、`~/.trae/trae-jwt-token` 作为备用。
  - 多份登录按「有设备号优先 → 令牌最长」挑选，界面上显示 `…账号尾号`。
- `signin/core/aesgcm.py` 扩展为通用 AES：新增 AES-128 密钥扩展、解密块、`cbc_decrypt`（NIST 向量已验证）。
- Trae 签到改走 `checkin_credits/status` + `claim`，请求头补齐客户端同款字段；真机签到成功 +200 积分。
- 「点客户端按钮」降级为默认关闭的兜底项，不再要求校准。

### 打包与分发

- 新增 `app_main.py`：无参数开界面，带参数走命令行；PyInstaller 打成 `dist\签到助手.exe`（单文件、窗口程序、免 Python）。
- `config.ROOT` 兼容 frozen：exe 模式下配置/日志落在 exe 同目录；日志的相对路径也按工程根解析，从别处启动不会乱跑。
- `install-task` 在 exe 模式下直接用 `schtasks` 注册指向 exe 的任务，不再依赖 `scripts\`。
- `dist\` 附带 `使用说明.txt` 与 `config.example.json`。

### 界面

- 左侧新增「全选 / 全不选」，一次勾多个平台批量签到。

## 2.0.0（2026-11-16）

### 核心变化：从"填凭证"改成"登录一次就行"

- 新增 `signin/core/secrets.py`：DPAPI 解保护 + Chromium `v10` AES-GCM 解密 + `state.vscdb` secret 读取。
- 新增 `signin/core/aesgcm.py`：纯 Python AES-256-GCM（只解密），运行时不再依赖 `cryptography`。
- Qoder / WorkBuddy 改为**自动读取本机客户端登录态**，界面上不再有令牌 / Cookie 输入框；读不到才提示"去客户端登录一次"。
- Trae CN 的令牌 / 设备号降级为「显示高级项」里的高级设置，默认走客户端点击；点击实现改为纯 `ctypes`（去掉 pyautogui 依赖）。
- 界面新增「登录状态」区块（实时显示已登录身份 + 刷新按钮）与「显示高级项」开关。

### 工程结构

- 重构为四层包：`core` / `platforms` / `services` / `ui`，平台由注册表驱动，新增平台只写一个模块。
- 新增 `docs/ARCHITECTURE.md`、`docs/ADDING_A_PLATFORM.md`、`docs/TROUBLESHOOTING.md`、`pyproject.toml`。

### 托盘/启动链路

- `scripts/launch_ui.ps1` 修掉探测 bug（`Start-Process -ArgumentList` 不加引号会把 `-c` 的代码拆散，导致"明明有 tkinter 却判没有"）；
  改为写临时探测脚本 + `Start-Process -Wait`，候选 `pyw -3` → `Python312\pythonw.exe` → `pythonw` → `py` → `python`。
- 双击 `启动界面.cmd` 全链路实测通过（日志出现"已启动：pyw -3 gui_app.py"且窗口真的出现）。

### 验证

- 单测 93 例全绿（新增 `tests/test_aesgcm.py`、`tests/test_login.py`）。
- `python -m compileall` 退出 0；`py -3 gui_app.py --selftest` 输出 `UI-OK panels=4 cards=4 scale=2.0 fields=7`。
- 真机签到：WorkBuddy 签到成功；Qoder 读取凭证成功、当天返回"今日已签"。

## 1.0.0

- 四平台签到 + 命令行 + 图形界面 + Windows 定时任务脚本。
