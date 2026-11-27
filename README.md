# Lumix DC-S5 菜单背景图片与字体/图标配色定制工具

为 **Panasonic DC-S5 一代（MC801，固件 2.9）** 提供原厂 **OpenVG 硬件队列** 菜单背景自定义与未选中文字/图标独立调色工具，附带 Windows 图形化界面（GUI）与命令行工具（CLI）。

所有改动仅驻留在机身易失 RAM，不写入闪存；使用「安全卸载」或拔电池彻底断电后即完全恢复原厂菜单。
<img width="320" height="241" alt="68b6681d031779f359139ae21eb71ad9_720" src="https://github.com/user-attachments/assets/73b7eebf-0725-498c-b1a6-3ed160bc1c06" />
<img width="320" height="241" alt="f12cfd73deaa8763174b94ba74ee15d4_720" src="https://github.com/user-attachments/assets/851c4b25-7760-4d7f-ae68-64fcfb29de90" />
<img width="320" height="241" alt="642323982d2b344c42f2cd2cbccb749e_720" src="https://github.com/user-attachments/assets/a779bdb8-0b6e-4442-9363-884ded0be8c9" />




## 适用范围与已验证条件

| 项目 | 已验证条件 |
| --- | --- |
| 机身与固件 | Panasonic DC-S5 一代（MC801），固件 2.9 |
| 通信方式 | Windows、Python 3.12+、WinUSB，临时服务模式 USB `04DA:2370` |
| 渲染方式 | 原厂 OpenVG 1.1 硬件绘制队列（非 CPU 写显存），操作流畅度接近原厂无图 |
| 覆盖范围 | 全部标准列表菜单（照片、录像、自定义齿轮、设置扳手、我的菜单、回放菜单及标准列表子菜单），不影响取景画面、Q 菜单与回放看图 |
| 显示输出 | 动态读取 `0x0B14C7AC` 布局缩放矩阵，LCD 与 EVF 取景器均正常显示 |
| 生命周期 | 驻留易失 RAM；日常开关机热重启自动恢复壁纸与配色，拔电池冷启动后彻底恢复原厂 |

## 核心功能

- **整页自由摆放与无缝全屏覆盖（`MBG3`）**：
  - 支持在 `720×480` 菜单坐标系下自由拖动与缩放（含负坐标与超画面放大裁切），可一键 `铺满全屏`、`全屏居中`、`铺满列表` 或 `右下角`。
  - 完整覆盖顶部标题栏、最左侧大类图标栏、二级子栏、右侧列表行以及 2–5 行短页下方的空行区域，菜单文字、图标与分割线自动叠加在背景图上方。
  - 可随时一键切换「覆盖整个菜单页」与「仅右侧列表区」。
- **开关机热重启自动恢复**：
  - DC-S5 不拔电池开关机（热重启）时，固件会重置运行期调色板 `0x0B37430C` 并重建 OpenVG 上下文。
- **热换图与调参**：
  - 支持 PNG / JPG / WEBP / BMP，内置「自动裁透明边」「去纯白底色」「锁宽高比」、纹理边长 `96–360px`（`≤ 131,072` 像素）与 `96–256` 色 LZ 压缩。
  - 首次部署后，无需重启相机即可在线热替换图片；调整位置、宽高、普通/选中行不透明度、OpenVG 缩放滤波质量（`0/1/2`）与四路配色支持实时生效，无需重传图片。
- **所见即所得 GUI 与预设管理**：
  - 左侧 1:1 预览画布实时呈现菜单前景文字/图标、透明度和四路配色效果，支持保存与读取多套预设。
  - 一键 `开启显示`、`暂停隐藏`、`还原原厂色` 与 `安全卸载`（自动销毁 OpenVG 纹理、还原配色、恢复全部 6 处原子调用点并清空 RAM）。

## 快速开始

1. 先按 [使用说明](USAGE.md#准备) 让相机进入临时服务模式（USB `04DA:2370`）并绑定 WinUSB，安装合适的Python依赖。

2. 启动图形界面（双击 `启动菜单背景工具.bat` 或命令行运行）：

```powershell
python .\menu_bg_gui.py
```

3. 在左侧选图并拖动排版、调整透明度和配色，保持相机停在任意主菜单页，点击 **「部署 / 热换图到相机」** 即可。

注意：写入时要停留在菜单界面

命令行用法、调色命令、回滚与自行编译载荷见 [使用说明](USAGE.md)。
全部已探明固件地址、调用链、OpenVG 接口、色表与缓存机制详见 [技术文档与内存地址参考](docs/TECHNICAL.md)。

## 目录结构

| 路径 | 说明 |
| --- | --- |
| [`menu_bg_gui.py`](menu_bg_gui.py) | Windows Tkinter 图形界面（所见即所得排版、四路取色预览、预设与一键部署/卸载） |
| [`menu_bg_cli.py`](menu_bg_cli.py) | 命令行入口（`status` / `deploy` / `colors` / `uninstall`） |
| [`menu_bg_core.py`](menu_bg_core.py) | 核心控制器：图片量化/预乘/LZ 编码、6 钩子部署热换图、缓存一致读写与 UI 调色 API |
| [`s5svc.py`](s5svc.py) | 随包提供的 Windows WinUSB 服务模式通信模块（纯 ctypes，无需额外 USB 库） |
| [`启动菜单背景工具.bat`](启动菜单背景工具.bat) | Windows 双击快捷启动脚本 |
| [`src/`](src/) | ARM Cortex-A9 Thumb-2 独立 OpenVG 引擎源码（`menu_bg_engine.c`、`menu_bg_trampoline.S`、`menu_bg.ld`、`build_payload.py`） |
| [`payloads/`](payloads/) | 预编译好的 4 段 ARM 载荷二进制与元数据（`menu_bg_meta.json`），日常使用无需安装 GCC |
| [`assets/menu_backdrop.png`](assets/menu_backdrop.png) | GUI 预览使用的 S5 原厂菜单底图 |
| [`USAGE.md`](USAGE.md) | 详细使用指南（服务模式、GUI/CLI、滤波选项说明、卸载回滚与重新构建） |
| [`docs/TECHNICAL.md`](docs/TECHNICAL.md) | 完整逆向文档（全部已探明内存地址、函数表、钩子架构、色表与缓存机制、实机验证记录） |

## 风险提示与免责声明

- 本项目仅针对 **Panasonic DC-S5 一代（MC801）固件 2.9** 验证；**切勿**在其他机型或其他固件版本上直接写入，否则指令与内存地址不匹配会导致死机或异常（脚本在写入前会校验原始指令字节，不匹配时会自动中止）。
- 所有修改均位于易失 RAM，不触碰相机闪存（Flash/NAND）。如遇任何异常，取出电池并断开外部供电即可彻底恢复原厂状态。
- 本项目仅供技术研究与个人定制学习，使用风险由使用者自行承担。
