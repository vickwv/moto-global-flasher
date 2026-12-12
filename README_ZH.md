# moto-global-flasher

[![Cross-Platform Tests](https://github.com/vickwv/moto-global-flasher/actions/workflows/ci.yml/badge.svg)](https://github.com/vickwv/moto-global-flasher/actions/workflows/ci.yml)
[![skills.sh](https://www.skills.sh/b/vickwv/moto-global-flasher)](https://www.skills.sh/vickwv/moto-global-flasher/moto-global-flasher)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-blue)
![Python](https://img.shields.io/badge/python-3.8%2B%20(零依赖)-green)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

[🌐 中文文档页](https://vickwv.github.io/project/moto-global-flasher/) · [skills.sh 技能主页](https://www.skills.sh/vickwv/moto-global-flasher/moto-global-flasher) · [English Docs](https://vickwv.github.io/project/moto-global-flasher/en/) · [English README](README.md) · [中文防变砖与排错大全](docs/SAFETY_AND_TROUBLESHOOTING_ZH.md) · [真机实测博文](https://vickwv.github.io/2026/12/12/legion-y70-2026-global-rom-moto-flasher/)

## 这个工具具体能干啥？

`moto-global-flasher` 是一个**全平台（Windows / macOS / Linux）免装依赖的命令行工具**，专门用来帮你把**国行摩托罗拉 / 联想手机安全刷成官方国际版系统（Global ROM），并安全回锁 Bootloader、保留官方 OTA 更新**——不再被 Windows 专属工具（如 Moto Flash Pro）绑死。

### 具体能帮你做这 4 件事：

1. **国行手机无痛转官方国际版（支持回锁 BL + 官方 OTA）**
   - **真机全流程实测通过**：国行 **拯救者 Legion Y70 2026**（`avr` / `XT2611-1`，出厂 `W3WWL36.65-48-7`）在 **macOS** 上直接刷成硬件同源的海外版 **Motorola Edge 70 Max** 欧版系统（`XT2611-3` / `W3WW36.65-64-4`），改软件渠道为 `teleu` 并回锁 Bootloader（`verifiedbootstate=green`、`flash.locked=1`、`vbmeta=locked`），**已实测正常收到并升级官方 10 月安全补丁 OTA（`W3WWS36.65-64-4-1`）**。
   - **刷完得到的效果**：纯净多国语言系统、完整 Google 服务与 Play 认证（银行 App / Google Pay 正常）、解决通知延迟、支持 Android Auto、保留旁路充电（Bypass Charging）。
2. **一条龙自动跑完“体检 → 解锁 → 下包 → 校验 → 线刷 → 改渠道 → 回锁 → 验收”**
   - **前置体检（`doctor`）**：开刷前一键检查 Python、`adb`/`fastboot` 版本、系统 USB / Linux `udev` 规则和磁盘空间。
   - **无损读机 & 拼解锁串（`check` / `unlock`）**：不改机读取设备代号与版本，自动把 `get_unlock_data` 拼成可直接粘贴到摩托罗拉官网的单行字符串，引导完成解锁。
   - **查包 & 断点下载（`catalog` / `download`）**：列出镜像站固件目录，支持 HTTP 断点续传下载 12GB+ 官方线刷包。
   - **双重验包 & 零重启线刷（`verify` / `export-script` / `flash`）**：做 `.zip` 全包 CRC32 + 逐文件 MD5 校验，可导出独立 `.sh`/`.bat` 脚本，按 `flashfile.xml` 逐条刷入且**强制不重启**。
   - **改渠道回锁 & 开机体检（`relock` / `post-check`）**：写入 `teleu`（或刷回国行用 `retcn`）并回读 UTAG 确认生效、清数据、安全回锁，开机后一键核查型号、渠道、`green` 校验、锁定状态与基带。
3. **自动帮你挡住最容易“手滑变硬砖”的坑**
   - **杜绝“刷完误开机再回锁变砖”**：刷机强制剥离重启命令，同时保留 `fb_mode_clear`。
   - **高版本刷低版本（防回滚）双重防线**：自动比对 Android 大版本和构建号元组；检测到降级必须手动输入 `DOWNGRADE` 二次确认，且**降级后直接封死禁止回锁**（按设备序列号记录，不传 `--receipt` 也绕不过）。
   - **先快检、后耗时，拒绝半残回锁**：0.5 秒内先查连接、解锁状态、电压、代号与版本（直接免解压读 `.zip` 内 `flashfile.xml`），全通过才解压 12GB；刷机失败立刻作废旧凭证，回锁完成后凭证一次性失效。
4. **也支持这些扩展用法**
   - 刷完国际版**先不回锁体验几天**，满意后再重刷一遍回锁；
   - 将来想退回国行时，用同样工具配合 `--carrier retcn` **安全刷回国行并回锁**；
   - 通用支持**绝大多数使用官方 `flashfile.xml` 线刷包的摩托罗拉 / 联想手机**（不仅限于 Y70 2026）。

### 这个工具不能干什么（边界说明）
- **不能**强行破解运营商合约机或官方禁止解锁的 Bootloader（必须通过摩托罗拉官网合法获取解锁码）；
- **不能**跳过新机或刚回锁后 7–10 天的 `OEM 解锁` 开关变灰冷却期；
- **不能**用来刷第三方魔改 ROM / TWRP / Root（仅面向官方原厂签名线刷包）。

---

## ⚠️ 动手前必读：4 条防变砖红线

1. **打算回锁 Bootloader，刷完固件后绝对不能让手机开机进系统**
   - 刷机结束后手机必须**停留在 Fastboot 刷机界面**，直接改渠道 + 清数据 + 回锁。
   - 本工具在 `flash` 阶段会**强制剥离所有重启指令**，同时保留 `oem fb_mode_clear`（避免开机卡在刷机界面）。
   - 如果刷完不小心进过系统了，**千万不要直接回锁**！必须重新完整刷一遍（不重启），再执行回锁。
2. **高版本刷低版本必须二次确认，且绝对禁止回锁（防回滚保护 Anti-Rollback）**
   - 不仅跨大版本降级（Android 17 → 16）风险极高，**同大版本内降级（例如 `W3WWL36.65-48-7` → `W3WW36.65-25-3-4`）同样极易触发防回滚变砖**。
   - 本工具检测到高版本刷低版本时，会强制询问用户是否确认继续（需手动输入 `DOWNGRADE`），并在验收凭证中永久写入 `relock_allowed: false`——**后续 `relock` 与 `wizard` 第 4 步将严格禁止回锁 Bootloader**。
3. **刷机过程只要有一步报错，绝对不能回锁**
   - 本工具遇到任何一步返回非 0 退出码都会立刻停住；只有 100% 全部步骤 0 报错跑完，才会生成绑定当前设备序列号的验收凭证 `.moto_flash_receipt.json`，供 `relock` 阶段强制核验。
4. **数据清空与免责声明**
   - 解锁和回锁都会彻底清空手机全部数据，请提前备份。刷机有风险，请逐项核对终端输出后再确认执行，操作后果由使用者自行承担。

---

## 为什么用它替代 Windows 图形化刷机工具？

| 痛点 / 风险 | 传统工具常见问题 | `moto-global-flasher` 的解决方案 |
| --- | --- | --- |
| **系统限制** | Moto Flash Pro 仅支持 Windows `.exe` | 纯 Python 3 标准库，**Windows / macOS / Linux 全平台通用** |
| **路径坑导致“秒刷完”** | 路径太深/非 C 盘/含中文导致几秒跑完却没真刷进去 | 直接解析 `flashfile.xml` 逐条执行，每条报错立停，实时显示字节进度与剩余时间 |
| **忘记取消“自动重启”** | 手滑忘了取消勾选，开机后再回锁直接变硬砖 | 强制不执行 `reboot`，生成带序列号锁定的验收凭证后才允许 `relock` |
| **固件损坏静默刷入** | 12GB 压缩包下载少几个字节没发现，刷一半挂掉 | 先做 `.zip` 全包 **CRC32 校验**，再对照 `flashfile.xml` 逐文件做 **MD5 校验** |
| **同大版本误选旧包** | 只看都是 Android 16，误刷旧补丁触发防回滚 | 自动解析并比较 Android 大版本 + 构建号数字元组（如 `64-4` vs `48-7`） |
| **macOS ADB 识别失败** | 新版 macOS 报 `usb_osx.cpp e00002c7` 找不到手机 | 自动检测并切 `ADB_LIBUSB=1` 重启服务，无需手敲环境变量 |
| **Linux / Windows 驱动排查** | 卡在 `waiting for device` 或 `no permissions` 一头雾水 | 自动输出对应系统的 `udev` 规则命令或驱动排查指引 |
| **多台手机插错锁错机** | 回锁没核对设备，把另一台手机锁了 | 检测到多台 Fastboot 设备直接拦截；`relock` 强制核对凭证里的设备序列号 |

---

## 准备工作

### 1. 安装 Python 3.8+ 和官方 Platform Tools（`adb` / `fastboot`）

- **macOS**：
  ```bash
  brew install android-platform-tools
  ```
- **Linux（Debian / Ubuntu）**：
  ```bash
  sudo apt install adb fastboot
  ```
  *（若遇到 `no permissions`，见 [Linux udev 权限配置](docs/SAFETY_AND_TROUBLESHOOTING_ZH.md#linux-udev-权限配置)。）*
- **Windows**：
  1. 下载 Google 官方 [Android SDK Platform Tools](https://developer.android.com/tools/releases/platform-tools)，解压到简短纯英文路径如 `C:\platform-tools`。
  2. 安装 Motorola 官方 USB 驱动，确保设备管理器在 Fastboot 模式下没有黄色感叹号。
  3. 如果没配环境变量，运行命令时加 `--tools-dir C:\platform-tools` 即可。

### 2. 获取工具（支持 AI Agent Skill 一键安装、免安装直跑或全局 CLI）

- **方式一：安装为 AI Agent Skill（推荐！让 Claude Code / Codex / Cursor / Antigravity 直接带你安全刷机）**：
  ```bash
  npx skills add vickwv/moto-global-flasher
  ```
  装好后，直接对你的 AI 助手说一句：“**帮我把拯救者 Y70 2026 / 摩托罗拉手机刷成国际版并安全回锁**”，AI 会严格按 [`SKILL.md`](SKILL.md) 里的防变砖流程带你一步步体检、拿解锁码、校验刷机和回锁。
- **方式二：零依赖直接运行（Windows / macOS / Linux）**：
  ```bash
  git clone https://github.com/vickwv/moto-global-flasher.git
  cd moto-global-flasher
  python3 moto_flasher.py --help
  ```
- **方式三：安装成全局命令行 `moto-flasher`**：
  ```bash
  pip install git+https://github.com/vickwv/moto-global-flasher.git
  moto-flasher --help
  ```

### 3. 手机端准备

1. **新机拆封先别点“系统更新”**：避免国行升到比国际版固件还新的版本，触发防回滚。
2. 电量充到 **60% 以上**（工具在刷机前会拦截电压 `< 3800 mV` 的低电量设备）。
3. 打开「设置 → 关于手机」，连续点击「版本号」8 次开启**开发者选项**。
4. 进入「开发者选项」，打开 **OEM 解锁（OEM Unlocking）** 和 **USB 调试（USB Debugging）**。
   - *说明：新机刚激活或刚回锁后，OEM 解锁开关可能呈灰色不可点，保持联网正常开机使用 **7–10 天** 会自动变亮。*

---

## 11 大子命令速查

| 命令 | 作用 | 会改动手机吗？ |
| --- | --- | --- |
| `doctor` | 一键检测前置工具（Python、`adb`、`fastboot` 路径与版本号、系统 USB/udev、磁盘剩余空间） | 否（只读体检） |
| `check` | 只读体检设备版本/电量，自动提取并拼好单行解锁数据 | 否（完全无损） |
| `catalog` | 列出镜像站可用官方固件（默认 lolinet `avr` 目录） | 否 |
| `download` | 支持断点续传、磁盘空间检查与实时速度/ETA 的固件下载 | 否 |
| `verify` | 不连手机离线做 `.zip` CRC32 + 逐镜像 MD5 校验 | 否 |
| `export-script` | 导出可人工逐行审核的独立无重启脚本（`.sh` + `.bat`） | 否 |
| `unlock` | 使用官网拿到的解锁码解锁 Bootloader | **是（清空数据）** |
| `flash` | 双重校验 + 防回滚检查 + 零重启全量线刷 + 生成验收凭证 | **是** |
| `relock` | 写入软件渠道（`teleu`）+ UTAG 回读验证 + 清数据 + 回锁 BL | **是（清空数据）** |
| `post-check` | 开机后一键体检（渠道、`green` 校验、回锁状态、基带） | 否（只读验收） |
| `wizard` | 交互式向导，按步骤一步步引导新手走完 | 按步骤确认 |

---

## 完整操作流程（以 Legion Y70 2026 刷欧版并回锁为例）

### 第 0 步：先做前置环境体检（`doctor`）

```bash
python3 moto_flasher.py doctor
```

会自动检查 Python、`adb` / `fastboot` 是否安装及版本是否过老（建议 `>= 33.0`）、是否来自同一套 Platform Tools、系统 USB / Linux `udev` 规则以及当前磁盘剩余空间（建议 `>= 30 GiB`）。

### 第 1 步：无损体检 & 提取官方解锁数据

```bash
python3 moto_flasher.py check --reboot-bootloader --get-unlock-data
```

1. 记下终端打印的当前 **Android 版本** 和 **内部版本号**（例如 `16` / `W3WWL36.65-48-7`）。
2. 复制终端拼好的单行字符串，打开 [摩托罗拉官方解锁页面](https://en-us.support.motorola.com/app/standalone/bootloader/unlock-your-device-b) 登录并点击验证；确认收到官方邮件里的 **20 位解锁码** 后再继续。

### 第 2 步：挑选并下载固件（绝不降级！）

查看 `TELEU` 渠道固件清单：

```bash
python3 moto_flasher.py catalog --channel TELEU
```

选择**版本号高于或等于当前系统**的固件包（例如当前是 `W3WWL36.65-48-7`，可选 `W3WW36.65-64-4` 或 Android 17 `A171WWH.15-43`，**绝不能选更老的 `-25-3-4`**）：

```bash
python3 moto_flasher.py download \
  --url "https://mirrors.lolinet.com/firmware/lenomola/2026/avr/official/TELEU/XT2611-3_AVR_RETEU_16_W3WW36.65-64-4_subsidy-DEFAULT_regulatory-DEFAULT_cid50_CFC.xml.zip" \
  --output-dir ./rom
```

### 第 3 步：解锁 Bootloader（会清空全部数据）

```bash
python3 moto_flasher.py unlock
```

*(默认通过隐藏密码框安全输入解锁码，避免在终端历史或 AI 对话里暴露；也支持环境变量 `MOTO_UNLOCK_CODE` 或 `--code`。)*

发送指令后**盯着手机屏幕**：出现确认画面时，约 45 秒内按**音量键**选中确认解锁，再按**电源键**确认。解锁成功后手机会直接停在 Fastboot 界面，**无需重启回桌面**，直接进第 4 步。

### 第 4 步：校验并零重启全量线刷

```bash
python3 moto_flasher.py flash --firmware ./rom/XT2611-3_AVR_RETEU_16_W3WW36.65-64-4_subsidy-DEFAULT_regulatory-DEFAULT_cid50_CFC.xml.zip
```

*(Windows 用户建议加 `--tools-dir C:\platform-tools --extract-dir C:\moto_rom`。)*

刷机全程约 3–6 分钟，终端会实时显示百分比与预计剩余时间（`[17/60 | 24.3% | ETA 4m12s]`），**期间千万别碰手机和拔数据线**。全部 0 报错跑完后，手机会停在 Fastboot 界面，并生成 `.moto_flash_receipt.json`。

> **刷完后的两条路线：**
> - **路线 A（直接回锁）**：手机保持不动，直接执行第 5 步。
> - **路线 B（先不回锁体验半天，最稳妥）**：手动执行 `fastboot oem config carrier teleu && fastboot reboot` 先开机测 5G/信号/常用软件；确定满意要回锁时，重新进 Fastboot，**完整再跑一遍第 4 步（不重启）**，然后再跑第 5 步。

### 第 5 步：修改软件渠道（`teleu`）并安全回锁

```bash
python3 moto_flasher.py relock --carrier teleu
```

*(刷机状态会自动按设备序列号保存在 `~/.moto-global-flasher/` 并在回锁后标记为已消费，无需手敲长路径；若最后一次刷机失败、属于降级刷入，或程序检测到手机在刷完后已经误开机进入安卓系统（ADB），均会自动作废凭证并强制拦截禁止回锁。)*

脚本会依次完成：核对验收凭证与设备序列号 → 写入 `teleu` 并回读 UTAG 验证生效 → 清空 `userdata`/`metadata`/`cache` → 二次确认后发送 `fastboot oem lock`（在手机屏幕上按**音量键 + 电源键**确认）→ 验证 `flashing_locked` 后重启进全新国际版系统！

### 第 6 步：开机后一键验收

完成首次开机向导、打开 USB 调试后运行：

```bash
python3 moto_flasher.py post-check --expected-carrier teleu
```

全绿 `[PASS]` 即代表刷机、渠道切换、官方绿色启动校验、回锁状态和基带全部完美落地！

---

## 软件渠道对照表（为什么用 `teleu` 不用 `reteu`？）

| 渠道值 | 含义 | 建议 |
| --- | --- | --- |
| `teleu` | 欧洲运营商通用渠道（与 `RETEU` 共用同一套欧版镜像） | **国行刷欧版（`avr`）首选**，已实测可稳定收到官方 OTA |
| `reteu` | 欧洲零售渠道 | 国行跨区改 `reteu` 经常收不到官方 OTA 推送 |
| `retail` | 通用零售渠道 | 仅刷对应 `RETAIL` 目录包时使用 |
| `retcn` | 国行零售渠道 | 将来需要刷回国行包时使用（`--carrier retcn`） |

---

## 实测机型兼容矩阵与真机验收日志

| 原机型号（国行/源） | 目标国际版型号 | 代号 | 实测升级与 OTA 路径 | 软件渠道 | 回锁与 OTA 状态 |
| --- | --- | --- | --- | --- | --- |
| **拯救者 Legion Y70 2026** (`XT2611-1`) | **Motorola Edge 70 Max** (`XT2611-3`) | `avr` (`avr_cn` → `avr_g`) | `W3WWL36.65-48-7` (A16) → `W3WW36.65-64-4` (A16) → **实测 OTA `W3WWS36.65-64-4-1`**（10月补丁） | `teleu` | ✅ 已回锁（`green`）+ OTA 实测通过（macOS） |
| 其他采用 `flashfile.xml` 的摩托罗拉/联想机型 | 同代号官方包 | 代号一致 | 任意 **≥ 当前版本** 的官方包 | 对应渠道 | 欢迎[提交实测机型报告](https://github.com/vickwv/moto-global-flasher/issues/new?template=report-tested-device.yml) |

### 安全状态机流程图

```mermaid
flowchart LR
    A["doctor\n检测 Python/adb/fastboot/磁盘"] --> B["check\n只读体检 & 拼接 unlock_data"]
    B --> C["unlock\n摩托罗拉官方解锁码"]
    C --> D["flash（先快检）\n核对 BL、电压、代号与防回滚"]
    D --> E{"是否检测到\n高刷低降级？"}
    E -- "否（平刷/升级）" --> F["CRC32 + MD5 双校验\n零重启线刷\n按序列号保存状态"]
    E -- "是（输入 DOWNGRADE）" --> G["允许降级刷入\nrelock_allowed = false\n强制保持 BL 解锁"]
    F --> H["relock --carrier teleu\n回读 UTAG + 清数据 + 回锁"]
    H --> I["post-check\ngreen + locked + teleu + 基带"]
```

### 真机 `post-check` 实测验收输出（已脱敏）

```text
$ python3 moto_flasher.py post-check --expected-carrier teleu

=== POST-FLASH VERIFICATION REPORT ===
  [PASS] Model / OS                    : motorola edge 70 max (Android 16, W3WWS36.65-64-4-1)
         -> Security patch: 2026-10-01
  [PASS] Build Fingerprint             : motorola/avr_g/avr:16/W3WWS36.65-64-4-1/c9a7f-8fbf58:user/release-keys
         -> Official release-keys signature
  [PASS] Software Channel (ro.carrier) : teleu
         -> Matches expected 'teleu'
  [PASS] Verified Boot State           : green
         -> Green = official locked boot chain
  [PASS] Bootloader Lock               : flash.locked=1, vbmeta=locked
         -> Bootloader is relocked (Play Integrity / banking apps ready)
  [PASS] Baseband / Modem              : M8845_DE90_31.179.01.104.17R
         -> Modem firmware active
```

---

## 常见问题（FAQ）

### Q：没有 Windows 电脑，能直接用 Mac 或 Linux 给拯救者 Y70 2026 / 摩托罗拉刷国际版吗？
**完全可以。** 传统工具 Moto Flash Pro 只有 Windows 版，而 `moto-global-flasher` 是纯 Python 3 零依赖工具，原生支持 **macOS / Linux / Windows**，直接解析 `flashfile.xml` 做双重校验并安全刷入，反而比图形工具更可控、不假刷。

### Q：为什么国行刷欧版后 `reteu` 收不到 OTA，一定要改成 `teleu`？
虽然 `RETEU/` 和 `TELEU/` 目录放的是同一套欧版镜像（`XT2611-3_AVR_RETEU_*`），但摩托罗拉更新服务器会按手机持久区的 `carrier` 软件渠道分发 OTA。在 `avr`（拯救者 Y70 2026 / Edge 70 Max）上实测改成 `teleu` 后已正常收到并升级官方 OTA（`W3WW36.65-64-4` → `W3WWS36.65-64-4-1`），而 `reteu` 在国行跨区机器上常收不到推送。

### Q：怎么回锁 Bootloader 才不会报 `No OS found` 或变硬砖？
记住两条铁律：① 刷完固件后**绝不能先开机进系统再回锁**，必须停在 Fastboot 直接改渠道 + 清数据 + 回锁；② 只能平刷或升级，**降级刷入绝对禁止回锁**。本工具已将这两条铁律做成自动状态机防线。

### Q：拯救者 Y70 2026 刷完国际版并回锁后，OTA、银行 App 和旁路充电都正常吗？
**全部正常。** 真机实测验收确认：`ro.boot.verifiedbootstate=green`、`ro.boot.flash.locked=1`、`vbmeta=locked`，Google Play 通过设备认证，银行 App、Android Auto、旁路充电和官方 OTA 更新均正常可用。

### Q：新机或刚回锁后，「OEM 解锁」开关是灰色的点不了怎么办？
这是摩托罗拉官方服务器激活机制，联网保持开机正常使用 **7–10 天** 会自动变亮，手动改系统时间无效。

### Q：macOS 插上手机已经开了 USB 调试，为什么 `adb devices` 还是空的？
新版 macOS 上 `adb` 默认的 IOKit 后端常报 `usb_osx.cpp:168 e00002c7`。本工具已内置自动切换 `ADB_LIBUSB=1` 重连，无需手动折腾。

### Q：高版本刷低版本（比如 Android 17 退 16，或同大版本刷旧包）可以吗？能回锁吗？
降级存在防回滚风险，且**降级后回锁几乎必变硬砖**。本工具检测到降级会强制要求输入 `DOWNGRADE` 二次确认，并在刷完后按设备序列号永久锁定禁止回锁。

### Q：其他人怎么一键用 AI 助手加载这个 Skill 来刷机？
本仓库根目录内置标准 [`SKILL.md`](SKILL.md)，任何人只要在终端运行 `npx skills add vickwv/moto-global-flasher`，就能安装到 Claude Code、Codex、Cursor、Antigravity 等 AI 编程/终端助手，直接让 AI 全程代劳并守护安全红线。

---

## 更多细节与疑难排错

详见专门的排错与防变砖手册：[docs/SAFETY_AND_TROUBLESHOOTING_ZH.md](docs/SAFETY_AND_TROUBLESHOOTING_ZH.md)（包含新机 OEM 变灰、官网按钮不亮、macOS/Windows/Linux 连接排查、刷回国行流程、欧版日常使用差异等全部细节）。

## 运行单元测试

```bash
python3 -W error::ResourceWarning -m unittest discover -s tests -v
```

## 致谢与参考

特别感谢 YouTube 博主 **[Martheus](https://www.youtube.com/watch?v=dHgfbxHqV6E)**（`@cmartheus`）分享的原始实测视频教程、避坑经验（不提前重启、防回滚提醒、实测 `teleu` 渠道收 OTA 及安全退回国行），本项目正是在其方案基础上整理的跨平台自动化实现：

- 原始 YouTube 视频教程：**[How To Flash Global ROM on Legion Y70 2026 (Motorola Edge 70 Max) ANY Motorola](https://www.youtube.com/watch?v=dHgfbxHqV6E)**

同时也感谢 **lolinet** 固件镜像站维护者以及 XDA / 摩托罗拉社区的开源贡献者。

## 开源协议

[MIT](LICENSE)
