# AGENTS.md — 本项目（sign_in 签到助手）协作约定

本文件是给所有 AI Agent / 开发者看的项目约定。**每次修改代码后必须按 §1 的清单同步更新，缺一不可。**

---

## 1. 改完代码必须同步更新（硬性，每次都要做）

用户明确要求：**每次修改完代码都要同步更新，不能只改源码就算完。** 完整清单：

### 1.1 打包 exe（只要改了源码就必须重打包）
- 只要动了 `signin/` 下的任何 `.py`，**必须重新打包**并把 `dist/签到助手.exe` 作为交付物 present 给用户：
  ```bat
  py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name "签到助手" app_main.py
  ```
- 必须用带 tkinter 的 `py -3`（裸 `python` 没有 tkinter 也没有 PyInstaller）。
- 打包后用 exe 跑一次冒烟（`platforms` / `run --only X --dry-run`），确认新代码进了产物。
- 注意：`--windowed` exe 管道输出中文是 GBK，乱码属正常现象（用 `iconv -f GBK -t UTF-8` 可读），不是 bug。

### 1.2 同步 dist 配置模板
- 改了 `config.example.json` 必须同步 `cp config.example.json dist/config.example.json`。
- 改了 `dist/使用说明.txt` 涉及的版本/功能说明要与源码一致。
- 记住：**exe 运行读的是 `dist/` 下独立的 config.json 与 `dist/accounts/vault.json`**，源码运行读项目根目录的。两套配置独立，不要误以为"改了根目录=exe 也变了"。若用户要求两边一致，需显式同步两边。

### 1.3 更新 CHANGELOG.md
- 每次功能改动/修复在 `CHANGELOG.md` 顶部追加条目，写清改了什么、验证结果。

### 1.4 更新方案/设计文档
- 涉及多账号等大功能的改动，同步更新 `docs/BATCH_ACCOUNTS_DESIGN.md` 的实施记录与状态。

### 1.5 测试与自检
- 全量测试：`py -3 -m unittest discover -s tests -t .`（裸 python 缺 tkinter 会 error，用 py -3）。
- UI 自检：`py -3 gui_app.py --selftest`（不要触发真实弹窗，selftest 模式已处理）。
- 断言现有测试零回归；新增功能要有对应测试。

### 1.6 工作日志
- 完成实质性改动后，追加到 `.workbuddy/memory/YYYY-MM-DD.md`（append-only，不覆盖）。

---

## 2. README.md：永不更新（2026-11-18 用户明确要求）

- **README.md 以线上 main 版本为准，后续都不要修改它**，也不要把 dev 侧对 README 的改动合进来。
- 冲突处理：任何 dev→main 或跨分支合并，只要 README.md 冲突，一律用线上 main 版本覆盖（blob `c546cadf`，即 origin/main `eb20502` 时 138 行版本，含"学习交流分享"图片），不要用 dev 的 156 行重写版。
- 原因：用户不想再维护这份文档。

---

## 3. 分支约定

- 开发一直在 **dev** 分支，不要切到 main 上改；main 保持与线上 origin/main 一致。
- 合入线上更新方向是 **线上 main → dev**（在 dev 上 `git merge origin/main`），不是 dev→main。
- 不要主动提交/推送，除非用户明确要求。

---

## 4. 架构约定（改代码前先读）

- **注册表驱动**：一个平台 = `signin/platforms/<key>.py` 里定义 `SPEC` 并 `register()`；`platforms/__init__.py` 导入顺序 = 执行/面板顺序。加平台不要改 config/settings/ui/cli（详见 `docs/ADDING_A_PLATFORM.md`）。
- **凭证优先自动读**：`login_state()` 能从本机客户端读就不要让用户填 token；令牌类字段默认 `advanced=True` 兜底。
- **`check()` 说人话**，不写堆栈；`run()` 必须幂等（今天已签返回 `ALREADY`）。
- **零第三方依赖**：HTTP 用 `signin.core.http.Client`（纯标准库 urllib），点击用 `signin.gui`，加密用 `signin.core.aesgcm`/`secrets`。不要引入 WebView / pywebview / selenium 等。
- **凭证不落明文**：明文 token/cookie 不写 config.json / 日志 / history / UI；展示走 `config.redact()`；多账号凭证用 `core/accounts.py` 的 DPAPI 加密 vault。
- **不改平台官方 API 路径/请求头/状态码判定**（各平台模块顶部常量）。

---

## 5. 多账号（v3 凭证快照库）

- 豆包 = `batch_mode="native"`（平台内部批量，**runner 严禁二次展开，否则 M×N 重复签到**）；Trae/Qoder/WorkBuddy = `runner`；MiniMax = `single`（refresh token 一次性，不做多账号）。
- 账号元数据存 config 的 `accounts`，凭证加密存 `accounts/vault.json`（已 gitignore）。
- 主界面「账号管理」按钮（`signin/ui/accounts_view.py`）是一等入口；CLI 用 `accounts --platform X [--add|--remove]`。
- 详见 `docs/BATCH_ACCOUNTS_DESIGN.md`（含真机实测结论）。
