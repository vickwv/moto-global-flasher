# 防变砖原理与疑难排错大全

本手册汇总了国行摩托罗拉 / 联想机型（以 **拯救者 Legion Y70 2026 / `avr`** 刷欧版 **Motorola Edge 70 Max** 为实测范例）在跨区线刷与回锁过程中最容易踩的坑和解决办法。

---

## 1. 为什么“刷完开机进系统后再回锁”一定会变砖？

国行机器跨区刷入国际版官方固件后，如果处于未锁状态就先开机进了 Android 系统，系统初始化会往底层持久分区写入与当前状态相关的校验与区域信息；此时再回去锁 Bootloader，开机底层校验（AVB / Verified Boot）会判定状态不一致，直接报 `No OS found` 或 `Your device is corrupt`，严重时连 Fastboot 都无法再次解锁，变成彻底硬砖。

- **铁律**：打算回锁的话，**刷完固件后绝对不能重启进系统**。直接留在 Fastboot 界面 → 写入渠道 `teleu` → 清空 `userdata`/`metadata`/`cache` → 执行 `fastboot oem lock`。
- **万一不小心开机进系统了**：**绝对不要直接回锁！** 重新进入 Fastboot，完整再跑一遍 `moto_flasher.py flash`（不重启），然后再跑 `relock`。

---

## 2. 防回滚（Anti-Rollback）版本号到底怎么看？

不仅跨 Android 大版本降级会变砖，**同一个 Android 大版本内刷回更旧的构建号一样可能触发防回滚变砖**。以实测的 `avr` 固件为例：

| 手机当前版本 | 准备刷入的目标固件 | 是否安全？ |
| --- | --- | --- |
| `W3WWL36.65-48-7`（Android 16） | `W3WW36.65-25-3-4`（Android 16） | ❌ **严禁刷入（`-25` < `-48`，降级高危）** |
| `W3WWL36.65-48-7`（Android 16） | `W3WW36.65-64-4`（Android 16） | ✅ **安全（`-64` > `-48`，升级）** |
| `W3WWL36.65-48-7`（Android 16） | `A171WWH.15-43`（Android 17） | ✅ **安全（跨大版本升级 17 > 16）** |
| `A171WWH.15-43`（Android 17） | `W3WW36.65-64-4`（Android 16） | ❌ **严禁刷入（大版本降级 16 < 17）** |

> **新机重要提醒**：手机刚拆封连网时，**先别急着点国行系统更新**，等看清楚国际版最新固件版本再动手。

---

## 3. 开发者选项里的「OEM 解锁」是灰色的怎么办？

- **刚拆封的新机** 或 **刚回锁 Bootloader 的手机**，「OEM 解锁」开关变灰属于摩托罗拉官方服务器激活校验机制，不是故障。
- **解决办法**：插卡或连稳定 Wi-Fi，正常开机联网使用 **7–10 天**，服务器校验同步后开关会自动变亮（手动改手机系统时间无效）。

---

## 4. 摩托罗拉官网填完解锁数据，“Can my device be unlocked?” 没反应？

常见原因排查：
1. 复制拼接时混入了多余空格、换行或残留的 `(bootloader)` 字样——请直接使用 `moto_flasher.py check --get-unlock-data` 自动拼好的单行字符串。
2. 未登录摩托罗拉账号，或浏览器广告拦截/隐私插件拦截了官网接口请求（换无痕模式重试）。
3. 少数海外运营商合约机（如部分美版运营商机）被官方永久禁止解锁。

---

## 5. 三大操作系统连接排错

### macOS：手机插上了但 `adb devices` 为空（`e00002c7`）
- 在较新 macOS（如 Apple Silicon 机型）上，即便系统 USB 树里已经出现了 `ADB Interface@0`，`adb` 默认的 IOKit 后端仍常报 `usb_osx.cpp:168 Unable to create an interface plug-in (e00002c7)`。
- **本工具已内置自动修复**：检测到 macOS 无设备时会自动执行 `adb kill-server` 并切换 `ADB_LIBUSB=1` 重连。手动调试也可以运行：
  ```bash
  adb kill-server && ADB_LIBUSB=1 adb devices -l
  ```
- **线材建议**：用手机原装线或靠谱数据线直插 Mac 机身接口；若 Apple Silicon 机型上 `fastboot` 偶发卡住，可换一根 USB-A 转 C 线配简单转接头。

### Windows：`waiting for device` 或“秒刷完”假成功
- **Fastboot 卡在 `waiting for device`**：说明缺少 Motorola USB / Fastboot 驱动。装好官方驱动，或在设备管理器里找到带黄色感叹号的 Android/Fastboot 设备手动更新驱动。
- **传统工具出现几秒跑完的“秒刷”**：多由固件解压路径过深、在非 C 盘、含中文或空格导致。本工具遇错立停、不会假成功，同时建议在 Windows 上把 `--extract-dir` 设为 `C:\moto_rom`。

### Linux：`no permissions` 权限报错
<a id="linux-udev-权限配置"></a>
添加 Motorola（`22b8`）与 Lenovo（`17ef`）的 udev 规则：

```bash
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="22b8", MODE="0666", GROUP="plugdev"' | sudo tee /etc/udev/rules.d/51-motorola.rules
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="17ef", MODE="0666", GROUP="plugdev"' | sudo tee -a /etc/udev/rules.d/51-motorola.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

执行后重新插拔一次 USB 数据线即可。

---

## 6. 为什么刚执行完 `fastboot oem config carrier teleu`，`getvar ro.carrier` 还是旧值？

这是正常现象：
- `fastboot oem config carrier teleu` 是把 `teleu` 写入底层的 **UTAG 持久配置区**；
- `fastboot getvar ro.carrier` 显示的是“当前这次进 Fastboot 时启动加载的旧值”，要等重启后新系统启动才会加载生效；
- 想确认是否写入成功，执行只读命令 `fastboot oem config carrier`，看到 `<value>teleu</value>` 就说明已经写进去了。**千万不要为了看 `getvar ro.carrier` 变化而提前重启！** 回锁重启进系统后，用 `post-check` 就能看到 `ro.carrier=teleu`。

---

## 7. 刷完后解锁 / 回锁提示 `FAILED (remote: '')`？

新版摩托罗拉 Bootloader 执行 `fastboot oem unlock` 和 `fastboot oem lock` 时，**手机屏幕上会弹出确认界面**，大约 45 秒内未按**音量键 + 电源键**确认就会自动超时拒绝并返回 `FAILED (remote: '')`。这不会损坏手机，盯着手机屏幕重新跑一次并及时按键确认即可。

---

## 8. 将来想刷回国行（`retcn`）怎么操作？

1. 等待联网使用 7–10 天，让开发者选项里的「OEM 解锁」重新变亮并打开。
2. 用之前留存的官方解锁码重新解锁 Bootloader。
3. 从国内渠道获取**版本不低于当前国际版**的官方国行线刷包（同样严禁降级！注：lolinet 的 `avr` 目录目前不含国行 `RETCN` 包）。
4. 使用 `moto_flasher.py flash` 零重启刷完国行包。
5. 使用 `moto_flasher.py relock --carrier retcn --receipt <凭证路径>` 改回 `retcn` 并回锁。

---

## 9. 国内日常使用国际版（`TELEU`）的取舍

- **优势**：界面干净无广告、完整 Google 服务与 Play Protect 认证、海外 App 与通知推送不延迟、支持 Android Auto、保留旁路充电、银行 App 正常。
- **取舍**：不再自带国行 ZUI/MYUI 的本土功能（如内置应用双开、NFC 门禁卡模拟、内置通话录音与本地骚扰拦截等）；Google Play、FCM 推送与官方 OTA 检查在国内需要科学上网环境。
