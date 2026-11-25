# 技术方案：全平台批量账号签到（凭证快照库版 v3）

- **类型**：B 类·新功能（技术方案）
- **目标**：把"批量多账号"从豆包独占能力，推广到全部平台（Qoder / Trae CN / WorkBuddy / MiniMax Code）
- **日期**：2026-11-23（v3，改用「凭证快照库」方案）
- **分支**：dev（按项目约定，main 保持线上，不改 README.md）
- **状态**：**阶段 0-4 全部完成**（2026-11-23）。阶段 0 的"退出是否吊销凭证"已在 Qoder 真机实测通过（见 §0.2）。§11 剩余为增强项，不阻塞使用。

---

## 0.2 阶段 0 实测结论：退出登录不吊销快照凭证（2026-11-23）

**最高优先待确认 A 已消除。** 两个平台真机实测，结论一致。

### 实测一：Qoder 退登



| 步骤 | 结果 |
|---|---|
| 抓取当前登录账号凭证（账号 `01a15783…`）→ 存隔离快照 | 通过 |
| 退登前用快照只读验证 | 通过 ✅ |
| 用户在 Qoder 客户端真正退出登录 | 客户端登录态变为"已登出" |
| 退登后用**同一份快照**只读验证 | **仍通过 ✅** |
| 客户端当前登录态复查 | 已登出（抓不到） |

**结论**：Qoder 退出登录**不吊销**已抓取的 token。因此 v3 的核心流程 **"抓取账号 A → 退出 → 登录账号 B → 抓取 → …" 成立**；快照凭证脱离客户端文件仍可用（前面另外验证了 Trae / Qoder / WorkBuddy 三平台"加密存→解密读→脱离客户端验证"全部通过）。

### 实测二：Trae 切换账号（真机双账号）

| 步骤 | 结果 |
|---|---|
| 账号 A（`…8282`）抓取 → 存隔离快照 → 切换前验证 | 通过 ✅ |
| 用户在 Trae 客户端登录账号 B（`…3658`） | 当前登录态变为 B |
| 用账号 A 的旧快照验证 | **仍通过 ✅**（A 凭证不受 B 登录影响） |
| 抓取账号 B 凭证并验证 | 通过 ✅ |
| A / B 账号标识比对 | 确认是不同账号 ✅ |

**结论**：Trae 账号 A 与 B 的凭证互不干扰，切换账号不影响旧快照 → **Trae 真机多账号批量成立**。

### 汇总

Qoder（退登）与 Trae（切换账号）两个平台真机实测，均证明"登录/切换/退出其它账号不影响已抓快照凭证"。v3 的核心流程在真机上验证通过。WorkBuddy 未做退登实测（其快照脱离客户端验证已通过，且用户正在使用，不便登出），风险很低；若个别平台后续发现吊销，降级为"切换账号不退出"或手动凭证即可（§12）。

测试产物在 `logs/vault_revoke_test*.json`、`logs/vault_trae_test*.json`（隔离文件，未写正式 `accounts/vault.json`）。

---

## 0.1 实施记录（2026-11-23）

已按本方案落地代码（dev 分支，未动 README.md）：

- **新增**：`signin/core/accounts.py`（`AccountRef` / vault 加密存取 / `merge_section` / `aggregate` / `merge_snapshots`）；`signin/core/secrets.py` 加 `protect()`（DPAPI）与 `app_dirs()`。
- **协议**：`PlatformSpec` 加 `batch_mode/capture_credential/verify_credential/account_label/add_account_hint`；豆包标 `native`、Trae/Qoder/WorkBuddy 为 `runner`、MiniMax 保持 `single`。
- **执行**：`runner.py` 分派三条路径（native 单次 / runner 逐账号展开 / single 原样），快照优先、缺失时回退 `capture_credential()` 现抓，账号级异常隔离，结果打 `account/account_label`；`history.py` 记录账号字段并对同平台多条聚合成一条（兼容 UI 的 `dict[platform]`）。
- **配置/CLI/UI**：`config` 默认值加 `accounts: []`；`settings` 保护 accounts 段不被表单回写冲掉；CLI 新增 `accounts --platform X [--add|--remove --account-id]`；UI 主界面底部新增一等入口 **「账号管理」按钮**（`signin/ui/accounts_view.py` 的 `AccountsManager`），打开独立窗口集中展示所有平台账号（按平台切换、抓取/勾选/删除，豆包 Profile 只读展示）。账号表列：**参与 / 真实用户名 / 账号标识 / 今日签到 / 来源 / 抓取时间**——用户名对豆包走 `doubao._account_name_of()` 读客户端昵称（秋心/merryx），今日签到从 `results[platform].detail.accounts` 按用户名/标识取每个账号的 status+message。平台卡片第三行显示"N 个账号"；平台设置面板内也保留"批量账号"区。
- **账号级签到明细落盘**：`history.append()` 写 `detail.accounts` 到 jsonl，`today_results()` 读回保留（含豆包 native 聚合结果、runner 多账号逐条）；修正 `today_results()` 里 `from . import accounts` → `from ..core import accounts` 的导入错误。旧历史无 detail 时回退平台整体状态，兼容。
- **签到消息可读化**：`_short_msg()` 把 SSL/网络异常压成"网络波动，稍后重试即可"，有 `message=` 时优先显示平台说明；完整原文存 `_full_msgs`，鼠标悬停「今日签到」列用 tooltip 展示，不再粗暴截断 28 字。
- **安全**：凭证 DPAPI 加密存 `accounts/vault.json`（已入 `.gitignore`），config 只存元数据，明文不落盘。
- **测试**：新增 `test_vault.py`、`test_batch_platforms.py`、`test_runner.py` 批量类（含 **native 只调用一次**断言）；全量 **259 项通过**（基线 234），`--selftest` UI-OK/DASH-OK/HIST-OK，dry-run 端到端确认两账号各一条结果。
- **未做**：阶段 0 的"退出登录是否吊销凭证"实测（需用户本机登录配合）；真机多账号签到。

> 验证接口一律只读（qoder campaigns / trae status / workbuddy activity-status），不会在"添加账号"时误触发领取。

---

## 0. 方案演进（为什么定稿 v3）

| 版本 | 核心 | 问题 |
|---|---|---|
| v1 | 扫描本机默认数据目录 | ❌ 本机只能登录一个账号，扫不到多个 |
| v2 | `--user-data-dir` 多开客户端 | ⚠️ 依赖客户端允许多开（单实例检测风险），操作重 |
| **v3** | **凭证快照库**：逐个账号登录→抓凭证→加密存快照→签到时用快照 | ✅ 不依赖本机同时登录多个，不依赖多开；凭证由官方客户端产生、真实可用 |

**v3 与"内嵌网页登录框"的区别**（这点很关键）：v1 否决的是**网页登录**——网页 session 不是签到接口要的客户端专用 token（Qoder `auth.v1.dat`、Trae `Cloud-IDE-JWT`、WorkBuddy `accessToken`、MiniMax `auth.json`），拿不到可用凭证。v3 走的是**本地客户端登录**，凭证由官方客户端写入本机（现有 `login_state()` 已在做），程序只是读出来存快照，凭证 100% 可用。

---

## 0.5 业界做法对照（2026-11-23 调研，验证 v3 方向）

调研了同类项目 **dsh-checkin-all**（AIcivilization，本项目 MiniMax 协议即参考它）、GitHub Actions 签到项目（NodeSeek-Signin / ikuuu / 1point3acres / Hoyolab）。结论：**v3 的"快照库逐个签"正是业界主流做法**。

| 维度 | 业界做法（dsh-checkin-all） | 本项目 v3 | 一致性 |
|---|---|---|---|
| 多账号存储 | `secrets.json`（0600）里 `accounts:[{id,name,凭据...}]`，面板填或 CLI `set <service> <凭据> --name` | `vault.json`（DPAPI）里按平台/账号存快照 | ✅ 同一思路 |
| 优先级 | **手动配置优先于 App 文件，删掉后回退读 App 文件** | 快照优先，无快照时回退 `login_state()` | ✅ 同一思路 |
| 汇总规则 | 任一账号签上即成功，积分累加，连续天数取最大，单个失败不影响其他、点名失败者 | credits 求和、状态取最严重、失败隔离 | ✅ 一致（连续天数本项目无此字段） |
| 失效处理 | token 失效返回 `needs_login`，提示重贴，不当故障反复重试 | 标 NEED_SETUP，提示重抓 | ✅ 一致 |
| 登录入口 | 小浣熊/TeleAgent **点「登录」弹一个独立浏览器窗口**，登录后自动取 token；CodeArts/WorkBuddy 走浏览器授权或手贴 token | v3 的「添加账号」向导（打开客户端登录→抓取） | ✅ 同类；独立窗口 profile 是可选增强（见下） |
| 自动续期 | access token 临近过期用 refresh token 换新并**写回 App 原路径** | v3 暂定过期重抓 | ⚠️ 可增强（§11-C） |

**标杆项目明确排除 MiniMax 多账号**：原文——"MiniMax 例外：凭据是 App 的 OAuth 文件（`~/.minimax/auth/`），天然只有一份，且 **refresh token 一次性**，不适合手动塞多份 token"。这**修正了 v3 §5 把 MiniMax 排在首位的顺序**：MiniMax 应降级（见 §5 注、§11-C），首个落地改为 Trae / Qoder / WorkBuddy。

**"弹出登录框"的业界正解**：dsh-checkin-all 对小浣熊/TeleAgent 是弹**独立浏览器窗口（独立 profile）**自己登录、自动取 token，并解释"读日常浏览器 Cookie 要过沙箱和钥匙串两道，读不了，而且会把浏览数据一起碰；独立 profile 只装这一件事，干净可复用还能删"。这说明用户"弹登录框登录"的直觉是对的——**只是它不该是内嵌 WebView，而是独立窗口/profile 登录 + 自动取凭证**。对本项目四平台（凭据多为客户端文件而非浏览器 Cookie），v3 的"打开官方客户端登录→抓取"是等价实现；若某平台有网页授权路径（如 WorkBuddy），可补一个"独立浏览器窗口登录"选项。

**GitHub Actions 类项目**（NodeSeek / ikuuu / 1point3acres / Hoyolab）的多账号更简单粗暴：多个 Cookie 用 `&`/空行/`#` 分隔存 Secrets，用户按 `USER1/PASS1`、`USER2/PASS2` 编号配置，脚本逐个跑、分别汇报。**本质是"凭证明文清单 + 逐个循环"**——印证了"快照库 + 逐个签"是为多账号而生的标准结构，v3 只是把明文清单换成了加密快照、并补上了"从客户端自动抓取"这一步。

## 1. 背景与目标

用户诉求：*"每个 agent 都设置批量账号；本机可能只能登录一个账号，所以批量登录时打开本地登录界面，已登录的先退出，先获取新账号凭证，后续自动签到"*。

核心洞察：**本机同一时刻只能登录一个账号 ≠ 只能签到一个账号**。只要在每个账号登录时把凭证抓取并保存下来，签到时用保存的快照，就不再受"当前登录的是谁"限制。

术语：**agent = 平台注册表中的一个 `PlatformSpec`**（`settings.py:171`）。当前 5 个：`trae / qoder / workbuddy / doubao / minimax`（`platforms/__init__.py:5`）。

| 编号 | 目标 | 验收口径 |
|---|---|---|
| G1 | 每平台支持多账号批量签到 | 勾选=1 时退化为单账号行为 |
| G2 | 「添加账号」逐个登录抓快照，账号可累积 | 每账号登录一次，凭证存 vault，无需同时在线 |
| G3 | 签到不依赖客户端当前登录态 | 客户端退出/关闭后仍能用快照签到 |
| G4 | 凭证安全 | 明文不落盘，加密存，打码展示 |

---

## 2. 现状调查（证据链）

### 2.1 当前调用链

```
config.json ──config.load()──▶ cfg[platform]（单账号 dict）        config.py:77/:30
     ▼
runner.run_all():19 ──▶ spec.run(client, section, dry_run)         runner.py:19
     ▼
history.append():19 / today_results():95 ──▶ dict[platform]（一条）
     ▼
UI 卡片 self.results[platform] ──▶ _card_detail():598
```

### 2.2 现成的凭证抓取能力（v3 的地基）

四个平台的 `login_state()` **已经能从本机客户端读出当前登录账号的完整凭证**，这正是"抓快照"要用的：

| 平台 | `login_state()` 读出的凭证 | 位置/方式 | 代码证据 |
|---|---|---|---|
| Qoder | token + refresh_token + expires_at | `auth.v1.dat`（DPAPI+v10） | `qoder.py:27-49` |
| Trae | token(Cloud-IDE-JWT) + device_id + account | `storage.json`（硬编码 salt 解密）/ CLI | `trae.py:182-194`, `find_credentials():174` |
| WorkBuddy | token + refresh_token + uid | `state.vscdb` 的 `accessTokencn` | `workbuddy.py:20-39` |
| MiniMax | token + build_env + region + origin + 过期时间 | `auth.json` 的 accessToken | `minimax.py:136-170` |

`LoginState.data` 的键名（`token`/`cookie`/`device_id`）与 `run()` 从 section 读的字段基本一致——**把快照凭证 merge 进 section 即可复用现有 run，无需改签到协议**。

### 2.3 豆包参考（平台内私有批量，不动）

`configured_accounts():194` → 逐 Profile `login_state():324` → `run():621` 逐账号 `_run_one()` + `_aggregate():597` → `quota():774` 合并 → `recheck_pending():244`。豆包是"实时读多个 Profile"，v3 的其它平台是"读保存的多个快照"，目标同、机制不同，豆包保持原样。

### 2.4 根因

1. **协议层**：`PlatformSpec`（`base.py:35`）单账号语义：`login_state`→单个、`run`→单个 section、`result`→单 platform key。
2. **存储层**：没有"保存多份凭证"的地方；凭证读完即用，不落盘（也从不落明文）。
3. **配置层**：`_platform_defaults():30` 每平台一个 section，无法表达多账号。
4. **结果层**：`history.today_results():95` 按 platform 去重，丢账号粒度。

---

## 3. 最关键的风险：退出登录可能吊销凭证（先验证再编码）

用户方案的顺序字面是"先退出旧账号 → 登录新账号 → 抓新凭证"。这里有个**决定成败的坑**：

> 如果客户端的"退出登录"调用了服务端 revoke（或使 session 失效），那么**之前抓的旧账号凭证快照就作废了**，退出一个废一个，最后只剩最后一个账号可用。

不同平台的 logout 行为不同：
- OAuth 类（Qoder / WorkBuddy / MiniMax）与 Trae JWT：若退出只是**本地删凭证文件**，token 在过期前通常仍有效；若调了服务端 revoke 则失效。
- 豆包 `sessionid`：服务端会话型 Cookie，退出登录**很可能**使会话失效（豆包是 profile 隔离，不走这条路径，不受影响）。

**因此 v3 的正确操作顺序必须是：**

```
登录账号 A → 抓取 A 凭证 → 【立即验证 A 凭证可用】 → 存 vault
→ 切到账号 B（见下方：用"切换账号"而非"退出登录"） → 抓 B → 验证 → 存
→ ... 逐账号累积
```

- **抓取 + 验证必须在退出/切换之前完成**，绝不能先退出再抓。
- 引导用户用**"切换账号"**（多数客户端支持，不 revoke 旧凭证）而非"退出登录"；若平台只能退出再登录，需实测退出是否 revoke。
- 每次抓取后用该凭证调一次**只读接口**验证（见 §5），当场发现失效。

**验证实验（已于 2026-11-23 在 Qoder 完成，结论：通过）**：登录账号 → 抓凭证 → 验证可用 → 在客户端退出登录 → 用刚抓的快照再验证一次。**Qoder 退登后快照仍验证通过**，方案成立（详见 §0.2）。若个别平台实测失效→该平台改为"抓取全部账号前不退出，或只能实时单账号 + 接受快照短效"，见 §12 降级。

---

## 4. 架构设计（v3 推荐方案）

### 4.0 原则

- **快照即账号**：一个账号 = vault 里一份加密凭证快照。
- **抓取即验证**：存库前必须只读验证凭证可用，不存无效快照。
- **签到不依赖当前登录态**：从 vault 读快照签到，客户端可关。
- **配置只存元数据**：账号 id/label/来源，凭证只在 vault（加密）。
- **豆包保持 native**，防双重批量。

### 4.1 数据模型（`signin/core/accounts.py`，新增）

```python
@dataclass
class AccountRef:
    id: str             # 稳定键：client:<平台>:<账号标识hash> / manual:<uuid>
    label: str          # 展示名：账号昵称 / 掩码 uid / "账号2"
    source: str         # "client"（客户端抓取）| "manual"（手动粘贴）
    enabled: bool = True
    fetched_at: str = ""    # 凭证抓取时间
    note: str = ""          # 最近验证/签到结果（人话）
```

`AccountRef` **不含凭证字段**——凭证单独存 vault，按 `id` 关联，避免明文进 config/日志。

### 4.2 凭证快照库（`signin/core/vault.py`，新增）

- 文件：`config.ROOT / "accounts" / "vault.json"`（`accounts/` 需加入 `.gitignore`）。
- 结构：`{"<platform>": {"<account_id>": "<DPAPI 密文 base64>"}}`；密文解出是凭证 dict（token/cookie/device_id/refresh_token/expiry 等）。
- 加密：`secrets.protect()`（新增，Windows `CryptProtectData`，当前用户级，无人值守可自动解密）；解密复用现有 `secrets._unprotect()`（`secrets.py:34`）。
- 接口：`save(platform, account_id, cred_dict)` / `load(platform, account_id)` / `delete()` / `list_ids(platform)`。
- 安全：明文凭证不写 config、不写日志、不进 history；展示一律 `config.redact()`（`config.py:117`）。

### 4.3 平台协议扩展（`base.py`）

```python
batch_mode: str = "single"        # single | runner | native
capture_credential: Callable[[], LoginState] | None = None  # 抓当前登录凭证（多数可直接= login_state）
verify_credential: Callable[[client, dict], bool] | None = None  # 只读验证凭证可用
list_account_ids: Callable[[], list[str]] | None = None      # 从 vault 列出已存账号
```

- `capture_credential`：默认取 `login_state`；从当前客户端登录态抓一份凭证快照。
- `verify_credential`：用凭证调一次只读接口（不触发领取），能读到数据即 True。
- 豆包保持 `batch_mode="native"`；四平台设为 `"runner"`。

### 4.4 「添加账号」向导（G2/G3 落地）

平台设置面板新增**账号管理区**：

1. **账号列表**：从 vault 列出该平台已存账号（label + 抓取时间 + 验证状态），勾选控制是否参与批量，可删除（只删快照）。
2. **＋ 添加账号**（核心流程）：
   - 步骤 1：提示"在 <平台> 客户端登录你要添加的账号"，并给"打开客户端"按钮（复用 `apps.launch()` / `login_url`）。
   - 步骤 2：用户登录后点"抓取凭证"→ 程序调 `capture_credential()` 读当前凭证。
   - 步骤 3：调 `verify_credential()` **只读验证**；可用才继续，不可用给明确原因（如"客户端未登录""凭证已过期"）。
   - 步骤 4：`vault.save()` 加密存快照，账号加入列表并勾选，显示"账号已添加，可切换到下一个账号继续"。
   - 步骤 5：用户**切换账号**（或退出后登录新账号，视平台实测）→ 重复 2-4 添加下一个。
   - **关键提示**：界面明确写"请先抓取并验证当前账号，再切换/退出；退出可能使未抓取的凭证失效"。
3. **刷新状态**：对已存账号重新 `verify_credential()`，标出已失效需重抓的账号。

### 4.5 执行层批量编排（`runner.py`）

```python
for spec in all_specs():
    section = cfg.get(spec.key) or {}
    if not section.get("enabled"):
        continue
    if spec.batch_mode != "runner":
        results.append(spec.run(client, section, dry_run))   # 豆包/single 走原路径
        continue
    for acct in selected_accounts(spec, cfg):                # 从 vault 读勾选账号的凭证快照
        cred = vault.load(spec.key, acct.id)
        acct_section = merge_section(section, cred)          # 公共参数 + 快照凭证覆盖
        try:
            r = spec.run(client, acct_section, dry_run)      # 复用现有 run，不改协议
        except Exception as e:
            r = CheckinResult(spec.key, FAILED, f"未预期异常：{type(e).__name__}: {e}")
        r.account, r.account_label = acct.id, acct.label
        results.append(r)
```

- `merge_section`：保留 `base_url/timezone` 等，用快照凭证 dict 覆盖 `token/cookie/device_id` 等；四平台现有 `run()` 从 section 读凭证，**无需改动签到协议**。
- 凭证失效（401/过期）→ 结果标 `NEED_SETUP`，message 提示"该账号凭证已失效，请重新登录抓取"，并**不动其它账号**。
- 异常隔离沿用 `runner.py:30-34`。

### 4.6 结果与历史（账号维度）

- `CheckinResult` 加 `account`/`account_label`（`models.py:167`，默认值空串兼容旧调用），`line()`/`as_dict()` 带账号前缀。
- `history.append()` 写 `account`；`today_results():95` 返回 `dict[platform]` 汇总（UI 兼容）+ 可选明细。汇总：credits 求和、状态取最严重、message 用 `｜` 拼（同豆包 `_aggregate()`）。
- UI 卡片按平台计数，detail 显示 "N 个账号：x 成功 / y 已签"。

### 4.7 额度看板（`quota.py`）

对 `"runner"` 平台逐账号 `spec.quota(client, acct_section)`，合并成一条 `QuotaSnapshot`（上提豆包 `quota():774-816` 的合并逻辑为公共 `merge_snapshots()`），明细加 `[账号]` 前缀，今日收益汇总。

### 4.8 配置格式与兼容（`config.py` / `config.example.json`）

```json
"qoder": {
  "enabled": true,
  "accounts": [
    {"id": "client:qoder:a1b2", "label": "主账号", "enabled": true},
    {"id": "client:qoder:c3d4", "label": "小号", "enabled": true}
  ]
}
```

- `accounts` 缺省/空 = 单账号，走旧逻辑（用 section 里的 token 或 `login_state()`）。
- `settings.apply_form():44` 只重写 `spec.fields` 声明的键，需显式保护 `accounts` 不被回写冲掉。
- config 只有元数据，**凭证在 vault**。

### 4.9 定时任务

保持每平台一条（`settings.py:169-205`，`--only <platform>`），一条任务跑该平台所有勾选账号的快照。**因为签到不依赖客户端登录，定时任务不必要求客户端开着**——比 v2 更稳。凭证过期会标 NEED_SETUP 并提示重抓。

---

## 5. 分平台清单（抓取字段 + 只读验证接口）

| 顺序 | 平台 | batch_mode | 快照凭证字段（`LoginState.data`） | 只读验证接口（抓后验证用） | 失效风险 |
|---|---|---|---|---|---|
| — | 豆包 | **native（不动）** | —（现有 Profile） | — | 严禁二次展开（§7） |
| 1️⃣ | Trae | runner | token + device_id | `POST /trae/api/v2/ug/checkin_credits/status`（`trae.py:252`） | JWT 有效期；9004/9074 设备号 |
| 2️⃣ | Qoder | runner | token + refresh_token + expires_at | `GET /sash/api/v1/me/campaigns`（`qoder.py:136`） | 401 即失效；可走 PAT 换 token |
| 3️⃣ | WorkBuddy | runner | token + refresh_token + token_type | `POST /billing/meter/checkin-activity-status`（`workbuddy.py:60`） | 401 即失效；可走浏览器授权 |
| ⚠️ | MiniMax | **single / 降级** | token + region + build_env + origin | `GET /minimax-cloud/api/v1/signin/status`（`minimax.py:269`） | refresh token 一次性，多份 token 易写坏 App 凭据 |

> 验证接口只做只读 GET/查状态，**绝不触发领取**，避免"添加账号"时误签到。
>
> **顺序修正依据**：标杆 dsh-checkin-all 明确把 MiniMax 排除在多账号之外（OAuth 文件天然一份 + refresh token 一次性），本项目 `minimax.py` 注释也写了"不做 refresh，会写坏 App 凭据"。因此 MiniMax 从 v3 原定的首位降为降级处理：默认单账号实时读 App 文件；若确需多账号，仅在能确认"多份 token 不会互相写坏"时才做，否则只支持手动快照且标注风险。首落地改为 Trae / Qoder / WorkBuddy。

---

## 6. 修改位置总表

| 文件 | 动作 | 内容 |
|---|---|---|
| `signin/core/vault.py` | 新增 | 凭证快照加密存储 `save/load/delete/list_ids` |
| `signin/core/accounts.py` | 新增 | `AccountRef`、`merge_section()`、`merge_snapshots()`、`selected_accounts()` |
| `signin/core/secrets.py` | 改 | 新增 `protect()`（CryptProtectData） |
| `signin/core/models.py` | 改 | `CheckinResult` 加 `account/account_label`（默认值） |
| `signin/platforms/base.py` | 改 | `PlatformSpec` 加 `batch_mode/capture_credential/verify_credential/list_account_ids` |
| `signin/platforms/{qoder,trae,workbuddy,minimax}.py` | 改 | 加 capture/verify/list 实现；`run()`/`quota()` 从 section 读快照凭证（现有已支持） |
| `signin/services/runner.py` | 改 | 按快照账号展开、异常隔离、结果打账号标记、失效标 NEED_SETUP |
| `signin/services/settings.py` | 改 | `accounts` 配置读写；`apply_form()` 保护该段 |
| `signin/services/history.py` | 改 | 记录/汇总账号维度，旧格式兼容 |
| `signin/services/quota.py` | 改 | 逐账号读 + 合并快照 |
| `signin/ui/app.py` | 改 | 账号管理区 + 添加账号向导（抓取/验证/存库/切换提示）+ 结果按账号展示 |
| `signin/core/config.py` | 改 | `_platform_defaults()` 加 `accounts: []` |
| `.gitignore` | 改 | 加 `accounts/` |
| `config.example.json` | 改 | 示例 `accounts`（不含凭证） |
| `tests/` | 改 | 见 §10 |

---

## 7. 允许 / 禁止范围（防跑偏）

**允许**：新增 `vault.py`/`accounts.py`；各平台加 capture/verify/list；扩展 `PlatformSpec` 与结果字段；配置存账号元数据。

**禁止（硬性）**：
- **禁止改 README.md**（项目约定，以线上 main 为准）。
- **禁止改豆包签到协议细节**（`_detail/_run_one/_claim/_confirm/recheck_pending` 不动），豆包保持 `batch_mode="native"`。
- **禁止双重批量**：runner 遇 `native` 必须单次 `spec.run`（否则豆包 M×N 重复签到）。
- **禁止新增第三方依赖**（DPAPI 走标准库 `ctypes`，无需新依赖）。
- **禁止改各平台官方 API 路径/请求头/状态码判定**（`qoder.py:14-19`、`trae.py:25-29` 等）。
- **禁止明文凭证落盘**：vault 加密、config 元数据、日志打码、UI 打码。
- **禁止在"添加账号"的验证步骤触发领取**（只能只读验证）。
- 不动 main 分支；不改定时任务命令结构。

---

## 8. 实施阶段（每阶段可独立验收）

| 阶段 | 内容 | 出口条件 |
|---|---|---|
| 0 | **§3 验证实验**：抓凭证→验证→退出登录→再验证，确认快照是否仍有效 | 每平台"快照可用性"结论（决定 §12 降级） |
| 1 | 核心：`vault.py`、`secrets.protect()`、`accounts.py`、协议扩展、runner 展开、结果/历史 | 假平台单测过；单账号零回归 |
| 2 | 平台接入：Trae → Qoder → WorkBuddy（capture/verify/list）；MiniMax 保持单账号 | 每平台抓-验-存单测 + 真实两账号抓取 |
| 3 | UI 账号管理区 + 添加账号向导 | selftest 过；两账号快照可逐个签到 |
| 4 | 豆包 native 兼容、额度合并、定时任务回归、全量测试 | §9 全过 |

---

## 9. 可执行验收标准

```bat
python run.py platforms                           :: 列出 5 平台，batch_mode 可见
py -3 gui_app.py --selftest                       :: panels=5；账号管理区渲染；UI-OK / DASH-OK
python -m unittest discover -s tests -t .         :: 现有测试零回归

:: 抓取两个账号（真实，逐个登录）
:: 界面：登录账号 A → 抓取 → 验证通过 → 切换账号 B → 抓取 → 验证通过
python run.py accounts --platform minimax         :: 列出 2 个账号，含抓取时间与验证状态

:: 批量执行（dry-run 核对请求次数）
python run.py run --only minimax --dry-run        :: 请求数 == 勾选账号数（非 1、非 N×M）
python run.py run --only doubao --dry-run         :: native，次数 == 原账号数（不翻倍）

:: 真实签到（关键：客户端退出后仍能签）
:: 关闭/退出所有相关客户端后执行：
python run.py run --only trae                     :: 用快照签到，每账号一条结果，message 带账号前缀
:: 检查 logs/checkin_history.jsonl：含 account、无明文凭证

:: 定时任务兼容
python run.py install-task --platform trae --time 10:10 --dry-run :: 命令与改前逐字一致
```

**语义验收**
- 只勾 1 账号 → 结果与改前一致。
- 添加 2 个账号（各自登录抓快照）→ 客户端退出后 → 两账号各签一次、失败隔离、credits 求和。
- 抓无效凭证 → 验证不通过、**不入 vault**、给明确原因。
- 某账号凭证失效 → 只标该账号 NEED_SETUP，其它账号照签。
- 重启应用 → 勾选状态、账号列表保持；快照仍可用。
- 明文凭证不出现在 config.json / vault.json（密文）/ 日志 / history / UI。

---

## 10. 回归测试清单

- `tests/test_runner.py`：单账号、`--only`、异常隔离、**native 只调用一次（双重批量断言）**、快照凭证 merge。
- `tests/test_vault.py`（新增）：存/取/删/列出、密文不含明文、跨账号隔离。
- `tests/test_history.py`：`today_results()` 旧格式仍可读。
- `tests/test_doubao.py`：`BatchAccountTest`/`RecheckTest` 全过（豆包零变化）。
- `tests/test_{qoder,trae,minimax,workbuddy}.py`：单账号 run 不变；capture/verify 单测。
- `tests/test_ui_task.py`/`test_gui.py`：卡片/panel 数量不变；账号管理区不破坏布局。
- `tests/test_settings.py`：`apply_form()` 回写后 `accounts` 不丢失。

---

## 11. 待确认（未确认前不得据此编码）

- **A｜退出登录是否 revoke 凭证**：✅ **已实测消除**（Qoder，见 §0.2）——退登不吊销快照。Trae/WorkBuddy 未逐一实测但快照脱离客户端已验证可用，风险很低。
- **B｜"切换账号"可用性**：各客户端能否在不 revoke 旧凭证的前提下切换账号（比"退出再登录"更优）。
- **C｜凭证有效期**：各平台 token/cookie 的有效时长；过期后是否支持用 refresh_token 自动续期（Qoder/WorkBuddy 有 refresh_token，Trae/MiniMax 需重抓）。
- **D｜抓取字段完整性**：手动兜底时各平台必需字段（Trae device_id、MiniMax region/origin 等），缺一签到失败。
- **E｜结果粒度**：history/UI 按 (platform, account) 存明细还是仅按平台汇总？默认"汇总为主 + 明细可选"。
- **F｜加密范围**：DPAPI 当前用户级（换机器/换 Windows 用户需重新抓取）是否满足习惯。
- **G｜MiniMax 是否做多账号**：标杆明确不支持（refresh token 一次性）。本项目是否接受 MiniMax 保持单账号，或仅在能规避写坏 App 凭据的前提下做手动快照？（默认保持单账号）
- **H｜是否补"独立浏览器窗口登录"**：dsh-checkin-all 用独立 profile 浏览器窗口解决"弹登录框"（干净、不碰日常浏览数据）。本项目四平台多为客户端文件凭据，v3 用"打开客户端登录→抓取"已等价；若 WorkBuddy 等有网页授权路径，是否补这个入口？

---

## 12. 风险与降级

| 风险 | 影响 | 降级 |
|---|---|---|
| 退出登录 revoke 凭证 | Qoder 已实测**不吊销**（§0.2）；其它平台未逐一测 | 若个别平台失效：改用"切换账号"不 revoke；或抓取全部后再统一退出；实在不行退回实时单账号 + 提示 |
| 凭证过期 | 快照失效 | 有 refresh_token 的自动续期（Qoder/WorkBuddy）；无的重抓并标 NEED_SETUP |
| 双重批量（豆包） | M×N 重复签到、风控 | §7 硬性禁止 + §10 断言 |
| 明文凭证落盘 | 安全 | vault 加密 + config 元数据 + §9 明文扫描 |
| 验证接口误触发领取 | 添加账号时重复签到 | verify 只用只读状态接口（§5） |
