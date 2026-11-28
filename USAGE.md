# 使用说明

## 准备

1. **核对机型与固件**：确认机身为 **Panasonic DC-S5 一代（MC801），固件 2.9**。工具在写入前会逐项校验原厂指令字节，固件不匹配会自动拒绝执行。
2. **进入临时 USB 服务模式**：
   - 关机后，同时按住 **回放键** 与 **AF/AE LOCK 键** 开机。
   - 用 USB 数据线连接 Windows 电脑，确认出现设备 ID `04DA:2370`（组合键方法参考 [s5-unlocker](https://github.com/rileydeacon/s5-unlocker)）。
   - 让相机停在任意主菜单页（按 `MENU/SET` 进入菜单）。
3. **绑定 WinUSB 驱动（仅首次需要）**：
   - 使用 [Zadig](https://zadig.akeo.ie/) 为 `04DA:2370` 绑定 **WinUSB** 驱动；若列表未显示设备，勾选 `Options → List All Devices`。
4. **安装 Python 依赖**：
   - 需要 Windows 端 Python 3.10+（实测使用 Python 3.12）以及 `Pillow`：

```powershell
python -m pip install -r .\requirements.txt
```

5. **验证连接（只读）**：

```powershell
python .\menu_bg_cli.py status
```

> 随包附带的 `s5svc.py` 仅依赖 Python 标准库与 Windows 原生 WinUSB；如需指定外部 `s5svc.py`，可设置环境变量 `LUMIX_S5SVC`。每次仅运行一个服务模式会话，避免多窗口同时读写 USB。

---

## 图形界面使用（推荐）

双击 `启动菜单背景工具.bat` 或运行 `python .\menu_bg_gui.py`：

1. **选图与清晰度**：
   - 点 `选图...` 选择 PNG / JPG / WEBP / BMP。
   - 支持 `自动裁透明边`、`去纯白底色`、`锁宽高比`。
   - **纹理边长**（`96–360px`）与 **色数**（`96–256`）决定上传耗时（USB `0x9C` 写入速率约 `160 B/s`，界面会自动估算预计写入时间；单张纹理像素上限 `131,072`，压缩后上限 `63,488 B`）。
2. **全菜单自由排版**：
   - 直接在左侧 `720×480` 菜单预览图里**按住拖动**改位置、拖动**右下角蓝块**改大小；也可用右侧滑块精调（支持负坐标和超出画面的放大裁切）。
   - 快捷按钮：`铺满全屏`、`全屏居中`、`铺满列表`、`右下角`。
3. **覆盖范围、不透明度与滤波**：
   - **普通/背景 %** 与 **选中行 %**：分别调节未选中区域与黄色选中行的背景不透明度。
   - **覆盖整个菜单页（含左栏与标题）**：勾选后铺满整个菜单页（含左大类栏、二级子栏、顶部标题栏与短页空行）；取消勾选切回仅右侧列表区。
   - **滤波（`0 / 1 / 2`）**：控制 OpenVG 硬件将小纹理放大到屏幕时的插值质量：
     - `0`（`VG_IMAGE_QUALITY_NONANTIALIASED`）：最近邻，最快但小图放大略锐利/有像素感；
     - `1`（`VG_IMAGE_QUALITY_FASTER`）：快速平滑插值，柔化锯齿且流畅；
     - `2`（`VG_IMAGE_QUALITY_BETTER`）：最高质量平滑滤波。
4. **菜单文字与图标配色（未选中状态）**：
   - 预览画布下方可分别点击色块独立修改：
     - `左大类图标`（最左侧相机/录像/齿轮/扳手/人像/回放未选中图标）
     - `二级子栏图标`（第二列未选中子图标及其小页点）
     - `顶部标题/页码`（顶部页面标题文字、顶部图标与右上角页码）
     - `列表普通文字`（右侧列表未选中行的项名与 `ON`/`OFF` 等参数值）
   - 所有**选中/高亮色**（红/蓝/绿/紫大类高亮、黄底黑字选中行、焦点在子栏时的黄色标题等）均保持原厂不变。
   - 提供快捷配色（`全白清晰`、`冰蓝亮色`、`暖金亮色`、`樱粉亮色`）、`同步配色 (秒生效)` 与 `还原原厂色`。
5. **部署、热换图与实时同步**：
   - 点击 **「部署 / 热换图到相机」**：首次自动安装 `MBG3` 全屏引擎并上传纹理；已装状态下再点即为**在线热换图**（无需重启，无句柄泄漏）。
   - 已部署后，点击 **「同步位置 / 大小 / 透明度 / 配色 (秒生效)」**（或勾选自动同步），修改排版、透明度、全屏开关、滤波与配色均无需重传图片，瞬间生效。
   - **日常开关机热重启（不拔电池）**：引擎会在重新开机后进入菜单的首帧自动恢复四路自定义配色并重传保留在 `0x87C10000` 的背景图，无需重新连接电脑；若仅修改了配色未放壁纸，工具也会自动安装零干扰的 `mode=0` 守护引擎确保热重启后文字不会变透明。
6. **暂停、恢复与安全卸载**：
   - `暂停隐藏` / `开启显示` 可瞬时关闭或恢复背景图。
   - `安全卸载` 会在相机当前 OpenVG 上下文中销毁纹理、还原全部自定义配色、恢复全部 6 处原厂指令并把引擎 RAM 清回 `0xFF`。

---

## 命令行使用

```powershell
# 查看相机连接状态、钩子状态、绘制计数与当前配色
python .\menu_bg_cli.py status

# 部署或热换图（全屏覆盖）
python .\menu_bg_cli.py deploy --image .\your_wallpaper.png --tex-size 192 --colors 160 --x 0 --y 0 --w 720 --h 480 --opacity 0.50 --selected-opacity 0.40

# 仅覆盖右侧列表区
python .\menu_bg_cli.py deploy --image .\your_sticker.png --x 398 --y 132 --w 216 --h 203 --opacity 0.35 --selected-opacity 0.15 --list-only

# 单独修改未选中文字/图标颜色（自动清 OpenVG 旧字形缓存）
python .\menu_bg_cli.py colors --cat "#FFFFFF" --sub "#7DD3FC" --title "#FFE066" --list "#FFFFFF"

# 还原原厂文字/图标配色
python .\menu_bg_cli.py colors --reset

# 安全卸载并恢复原厂菜单
python .\menu_bg_cli.py uninstall
```

---

## 彻底恢复与常见问题

- **彻底恢复原厂**：点击 GUI「安全卸载」或运行 `python .\menu_bg_cli.py uninstall`；或者直接**取出电池并断开外部供电**（电源开关热重启可能保留 RAM，拔电池冷启动可 100% 清除所有易失 RAM 改动）。
- **服务模式闲置断开（`GetLastError=121`）**：临时服务模式闲置约 4–7 分钟可能休眠或断开 USB，唤醒相机或重新进入服务模式后再点「刷新状态」即可。
- **卸载时提示超时**：安全卸载需要在菜单绘制回调中释放 OpenVG 纹理句柄，请确保相机屏幕当前停在菜单界面（必要时轻按方向键触发一次重绘）。

---

## 从源码重新编译 ARM 载荷

项目已在 `payloads/` 目录附带编译并实机验证通过的二进制文件，日常使用无需 GCC。
如需修改 `src/menu_bg_engine.c` 或 `src/menu_bg_trampoline.S` 后重新编译，需安装 GNU Arm Embedded 工具链（实测使用 xPack GNU Arm Embedded GCC 15.2.1）：

```powershell
# 若 arm-none-eabi-gcc 已在 PATH 中：
python .\src\build_payload.py

# 或显式指定工具链 bin 目录（也可用环境变量 ARM_NONE_EABI_BIN）：
python .\src\build_payload.py --toolchain-bin "C:\path\to\arm-none-eabi\bin"
```

构建脚本会自动校验所有 4 段二进制长度、符号地址以及 6 处单半字原子 `BL` 补丁约束，并在 `payloads/` 生成新的 `.bin` 与 `menu_bg_meta.json`（中间 `.o`/`.elf` 放在 `.build/` 中）。
