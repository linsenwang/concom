# Controller Companion

在 macOS 上用手柄移动鼠标、滚动、发送快捷键和打开快捷菜单。已附 Xbox Series X、Nintendo Switch Pro 和 8BitDo Ultimate 2C Wireless 的个人配置。

<p>
  <img src="docs/menu-light.jpg" width="340" alt="浅色毛玻璃快捷菜单">
  <img src="docs/menu-dark.jpg" width="340" alt="深色毛玻璃快捷菜单">
</p>

## 日常使用

- 双击 **启动手柄.command**。装有 PM2 时在后台运行，进程名沿用 `xbox`。没有 PM2 时请保留终端窗口，按 Control+C 停止。
- 双击 **配置手柄.command**。离线也能选手柄和配置层。已经配对的蓝牙手柄可以开机后点「连接蓝牙」。首次配对请在 macOS 系统设置里完成。
- 按住 **Y** 调出快捷菜单。Xbox 和 8BitDo 用左摇杆，Switch Pro 用十字键。**回中执行，先松 Y 取消**。菜单会出现在鼠标所在屏幕，外观跟随系统。
- 保存用 **⌘S**。配置窗口在前台时暂停控制输出，可在「预览菜单」里用鼠标或手柄检查方向。切回其他应用并松开按键、摇杆回中后恢复控制。运行中的服务自动读取修改，读取失败会保留上一次生效的配置。
- 新手柄或硬件编号不对时点「完整映射」。按提示录入，S 跳过，退格返回。跳过的按键不会写入新映射。只有确认保存才会替换硬件段，已有动作和设置会保留。也可以运行 `python main.py --map`。

## 改绑一个实体键

配置页和菜单预览跟随 macOS 深浅外观。连接手柄后，点击左侧虚拟键，再按一下要绑定的实体键。也可在右侧选择按键后点「绑定实体键」。若实体键已被占用，窗口会提示是否交换，未确认前保留原映射。单键绑定对所有配置层生效，各层的动作保持不变。

- 看手柄图下方的绑定结果，按 **⌘S** 保存。保存前可以点「撤销绑定」逐次回退。
- 按 **Esc**、切走窗口或等待 12 秒可取消录入。只想调整动作时，可使用右侧的按键列表。
- 单击左、右摇杆对应按下摇杆的 L3、R3。重新指定摇杆移动的轴编号请用「完整映射」。

[深色模式与单键绑定截图](docs/config-dark.jpg)

## 连接与省电

默认在 macOS 识别到已配置手柄后自动激活，蓝牙意外断开后继续等待。一次控制一台。没有手柄时会持续等待，空闲计时从激活开始。

| 配置项 | 默认值 | 作用 |
| --- | --- | --- |
| `settings.idle_timeout` | `600` | 连续空闲秒数。设为 `0` 关闭超时 |
| `settings.idle_action` | `"standby"` | 尝试断开蓝牙后保留服务等待重连。选「断开并退出」或填 `"exit"` 恢复原来的退出行为 |
| `settings.poll_interval` | `0.002` | 操控时的采样周期，单位为秒。界面用 Hz 设置，500 Hz 对应 0.002 秒。静止 1 秒后降至至多 100 Hz |

蓝牙操作使用 `blueutil`，会核对设备名称和连接状态。多个同名候选、工具不可用或有线连接时不会强制断开。待机模式下仍连接的手柄可直接按键恢复。蓝牙断开后的物理关机由手柄固件决定。退出模式下即使断开失败，也会退出服务并返回 75，需再次启动才能控制。

## 安装和命令行

使用 Python 3.10 或更高版本，配置和映射窗口需要 Tk。首次使用时，在「系统设置 → 隐私与安全性」里按 macOS 提示给实际运行程序的终端或 Python 授予辅助功能和蓝牙访问权限。语音动作另需 Hammerspoon 和 CapsWriter。

```sh
python -m pip install -r requirements.txt
brew install blueutil              # 可选，控制蓝牙连接和断开
npm install -g pm2                 # 可选，后台管理
python main.py --check             # 检查依赖是否存在、读取所有配置
python main.py                     # 直接前台运行
python main.py --config            # 打开编辑器
python main.py --controller "Nintendo Switch Pro Controller"
python main.py --connect "Xbox Series X Controller"  # 只请求连接已配对的手柄
python main.py --idle-timeout 300 --idle-action exit
```

超时秒数的优先顺序为命令行、环境变量 `CC_IDLE_TIMEOUT`、手柄配置。临时调试输入可用 `CC_DEBUG_INPUT=1 python main.py`。快捷启动脚本和 PM2 依次查找 `CC_PYTHON`、项目的 `.venv/bin/python`、用户目录的 `miniconda3/bin/python` 和 `python3`。

```sh
pm2 start ecosystem.config.js --only xbox
pm2 logs xbox --lines 30
pm2 stop xbox
python -m unittest discover -s tests -b
```

配置放在项目目录的 `profile_*.json`。按键和菜单写法见 [常见操作速查](COMMON_ACTIONS.md)。命令动作会以当前用户身份执行 shell 命令，导入他人的配置前请检查其中的 `command`。旧版 `map_*.json` 只在缺少对应配置时用于迁移。
