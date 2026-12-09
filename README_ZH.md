# moto-global-flasher

[English README](README.md)

一个**零第三方依赖、跨平台（Windows / macOS / Linux）**的 Python 3 命令行工具，用于安全刷入摩托罗拉 / 联想官方线刷包（`flashfile.xml`）、修改软件渠道（如 `teleu`）并安全回锁 Bootloader。

> **真机实测通过**：国行拯救者 Legion Y70 2026（`avr` / `XT2611-1`）在 macOS 上刷入海外版 Motorola Edge 70 Max 官方欧版固件（`XT2611-3` / `TELEU` / `RETEU`），成功改渠道为 `teleu` 并回锁 Bootloader（`flashing_locked`），支持官方 OTA 更新与完整 Play 认证。

---

## ⚠️ 动手前必读：3 条防变砖红线

1. **打算回锁的话，刷完固件后绝对不能让手机开机进系统**
   - 手机刷完必须**继续停留在 Fastboot 界面**，直接改渠道 + 清数据 + 回锁。
   - 本工具在 `flash` 阶段会**强制跳过所有重启指令**，同时保留 `fb_mode_clear`，从根上避免“刷完自动开机再回锁导致硬砖”。
   - 如果不小心进过系统了，**千万别直接回锁**，必须先不重启地完整重刷一遍后再回锁。
2. **只能平刷或升级，绝对不能降级（防回滚保护）**
   - 目标固件的 Android 大版本与内部版本号必须 **大于或等于** 手机当前系统版本，降级刷入会触发防回滚导致变砖。
3. **刷机只要有一步报错，绝对不要回锁**
   - 脚本遇错立刻停止；只有全部步骤 0 报错跑完才会生成验收凭证 `.moto_flash_receipt.json`，`relock` 阶段会自动核验该凭证。
4. **数据清除与免责声明**
   - 解锁与回锁都会清空手机全部数据，请提前完整备份。刷机存在固有风险，请确认每一步信息无误后再操作，操作风险由使用者自行承担。

---

## 核心特性

- **全平台免装依赖**：仅使用 Python 3 标准库，Windows / macOS / Linux 通用。
- **内置 macOS ADB 连接修复**：在较新 macOS 上如果默认 USB 后端识别不到设备（常见报错 `e00002c7`），自动切 `ADB_LIBUSB=1` 重试。
- **自动拼接解锁数据**：自动去掉 `fastboot oem get_unlock_data` 输出中的 `(bootloader)` 前缀和换行，直接生成可复制到摩托罗拉官网的单行字符串。
- **双重完整性校验**：支持直接传入官方 `.zip` 包，自动执行全包 CRC32 校验 + 对照 `flashfile.xml` 逐文件计算 MD5 校验，错一个字节立即中止。
- **回锁防呆闸门**：核对机型代号与 Android 大版本、写入软件渠道后回读 UTAG 确认生效、校验零报错刷机凭证、二次确认后才执行 `fastboot oem lock`。

---

## 准备工作

1. **Python 3.8+**
2. **安装 Google 官方 Platform Tools（`adb` 和 `fastboot`）**：
   - **macOS**：`brew install android-platform-tools`
   - **Linux (Debian/Ubuntu)**：`sudo apt install adb fastboot`（推荐从官网下最新版）
   - **Windows**：下载 [Android SDK Platform Tools](https://developer.android.com/tools/releases/platform-tools) 解压到如 `C:\platform-tools`，并安装 Motorola USB 驱动；运行脚本时可通过 `--tools-dir C:\platform-tools` 指定目录。
3. **手机设置**：
   - 打开「设置 → 关于手机」，连续点击「版本号」8 次开启开发者选项；
   - 进入「开发者选项」，打开 **OEM 解锁** 和 **USB 调试**；
   - *（提示：刚拆封的新机或刚回锁的手机，OEM 解锁开关可能会变灰，联网正常使用 7–10 天后会自动恢复。）*
4. **下载与你的机型代号一致的官方全量线刷包（`.zip`）**，确保版本不低于手机当前版本。

---

## 使用方法

### 方式一：新手交互式向导（一步步跟着提示走）

```bash
python3 moto_flasher.py wizard
```

### 方式二：分步子命令（推荐，更清晰可控）

#### 第 1 步：无损体检 + 提取解锁数据（不改手机、不丢数据）

```bash
python3 moto_flasher.py check --reboot-bootloader --get-unlock-data
```

把终端输出的单行解锁数据复制到 [摩托罗拉官方解锁页面](https://en-us.support.motorola.com/app/standalone/bootloader/unlock-your-device-b)，验证通过后在邮箱查收解锁码。

#### 第 2 步：解锁 Bootloader（会清空手机全部数据）

```bash
python3 moto_flasher.py unlock --code 你的解锁码
```

发送命令后注意看手机屏幕，用**音量键**选中确认解锁，按**电源键**确认。解锁成功后让手机继续停留在 Fastboot 界面即可。

#### 第 3 步：单独校验固件完整性（可选，不连手机也能先验包）

```bash
python3 moto_flasher.py verify --firmware /固件路径/firmware.zip
```

#### 第 4 步：校验并零重启刷入固件

```bash
python3 moto_flasher.py flash --firmware /固件路径/firmware.zip
```

- 自动校验 zip CRC32 与每个分区镜像的 MD5；
- 对比当前设备代号和系统版本，防止刷错包或降级；
- 实时打印 `[17/60]` 刷机进度与完整日志，遇错立刻停止；
- 刷完**不会重启**，并生成 `.moto_flash_receipt.json` 验收记录。

#### 第 5 步：修改软件渠道 + 回锁 Bootloader

```bash
python3 moto_flasher.py relock --carrier teleu --receipt /解压目录/.moto_flash_receipt.json
```

- 默认将软件渠道写入 `teleu`（欧版可稳定收 OTA；若刷回国行可传 `--carrier retcn`）并回读 UTAG 确认写入成功；
- 清空 `userdata`、`metadata`、`cache`；
- 输入 `RELOCK` 确认后发送 `fastboot oem lock`，在手机屏幕上按**音量键 + 电源键**确认，回读确认 `flashing_locked` 后重启进入全新系统。

---

## Windows 用户提示

如果没有把 `platform-tools` 加入环境变量，直接用 `--tools-dir` 指定，并建议把固件解压到 C 盘短英文路径：

```powershell
python moto_flasher.py --tools-dir C:\platform-tools flash --firmware C:\Downloads\firmware.zip --extract-dir C:\moto_rom
```

---

## 运行本地单元测试

```bash
python3 -m unittest discover -s tests -v
```

---

## 开源协议

[MIT](LICENSE)
