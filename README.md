# CastFerry · 码渡

把算力留给 NAS，把画面交给电视。

CastFerry 是一套自托管的 DLNA 投屏中继，包含运行在 Linux 主机上的 Docker 服务和 Android TV 播放器。它适合这样的场景：手机能投 4K 视频，电视或投影仪却只能流畅硬解 1080p。CastFerry 让 NAS 先把视频缩到合适的尺寸，再交给电视播放。

```mermaid
flowchart LR
    A[手机视频 App] -->|DLNA 播放地址| B[CastFerry 服务端]
    B -->|探测片源| C{适合直接播放？}
    C -->|是| D[复制视频流]
    C -->|否| E[FFmpeg / Intel VAAPI 转码]
    D --> F[HLS + AAC]
    E --> F
    F --> G[CastFerry TV]
    G -->|进度和控制| B
```

例如，3840×1608 的 HEVC 宽银幕片源，使用默认配置可转成 1920×804 的 H.264 视频。画面保留原始比例，电视端无需解码 4K。

[快速开始](#快速开始) · [遥控器](#遥控器) · [输出设置](#输出设置) · [Jellyfin](#接入-jellyfin) · [故障排查](#故障排查)

## 适用范围

- **发送端**：能在投屏菜单中选择标准 DLNA MediaRenderer、提供可访问 HTTP(S) 媒体地址的应用。
- **服务端**：Linux、Docker Engine 和 Compose v2。默认部署使用 Intel 核显、iHD 驱动及可用的 DRM 渲染节点。建议先确认硬件支持所需的解码和编码格式。
- **播放端**：Android TV、电视盒子或投影仪，Android 8.0 及以上。支持遥控器和局域网自动发现。
- **边界**：每个实例同时处理一路，新的投屏会替换上一路。电视端支持保存多个实例，一次选择一个。AirPlay、Miracast、DRM 解密、登录态转发和厂商私有投屏协议不在支持范围内。

> [!WARNING]
> **仅在可信的家庭局域网使用。** 服务使用主机网络和明文 HTTP，没有用户认证。允许网段内的设备可以控制播放、查看媒体信息、获取当前播放地址，并让 NAS 请求任意 HTTP(S) 地址，包括内网与回环地址。不要向公网、访客网络或不可信客户端开放。建议使用防火墙限制来源，并设置 `TV_IP`。该变量只限制设置写入，不限制其他控制接口。

## 快速开始

### 1. 在 NAS 上配置

克隆仓库后，在项目根目录运行以下命令。请先确认 `/dev/dri` 下的实际设备名称。

```sh
ls -l /dev/dri
stat -c '%g' /dev/dri/renderD128
cp .env.example .env
```

编辑 `.env`。**必须填写 `LAN` 和 `RENDER_GID`**，其他项目可保留默认值。

| 变量 | 含义 |
| --- | --- |
| `LAN` | 手机和电视可访问的 NAS 局域网 IPv4 地址，不含端口和掩码 |
| `LAN_PREFIX` | 允许访问的本地网络前缀长度，默认 24，按实际子网调整 |
| `RENDER_DEVICE` | 宿主机 Intel 渲染节点，默认 `/dev/dri/renderD128` |
| `RENDER_GID` | 上面 `stat` 输出的数字组 ID，必须与所选节点对应 |
| `TV_IP` | 可写入设置的电视 IPv4 地址，留空允许整个已配置网段修改 |
| `RECEIVER_NAME` | 初始投屏名称，默认 CastFerry。多台 NAS 可分别命名 |
| `LIBVA_DRIVER_NAME` | VAAPI 驱动，默认 `iHD` |
| `CODEC` / `MBPS` / `COPY` | 初始视频编码、目标码率和直通策略，默认 `h264`、`12`、`yes` |

启动并检查硬件能力：

```sh
docker compose config -q
docker compose up -d --build
docker compose exec -T castferry vainfo --display drm --device /dev/dri/renderD128
docker compose exec -T castferry python test_cast.py status
```

查看 `vainfo` 是否列出所需格式的解码入口 `VLD` 和编码入口 `EncSlice` 或 `EncSliceLP`。容器以非 root 用户运行，只映射一个渲染节点。转码分片使用内存临时目录，偏好设置保存在 Docker 命名卷 `preferences` 中。

### 2. 构建和安装电视端

在开发电脑上准备 Python 3.10+、JDK 17、Android SDK Platform 30、Build Tools 34.0.0 和 Platform Tools。将 JDK 和 `adb` 加入 PATH，设置 `ANDROID_HOME` 或 `ANDROID_SDK_ROOT`。已装 Android SDK 命令行工具时可运行：

```sh
sdkmanager "platforms;android-30" "build-tools;34.0.0" "platform-tools"
python build_tv.py
```

Windows 也可以运行 `./build.ps1`。脚本在用户目录的 `.android` 下创建并复用项目专用调试密钥，输出签名并校验过的 `CastFerry.apk`。这是本地调试构建，请勿把调试密钥用于正式发行或提交到仓库。

启用电视 ADB 并授权。将下方占位符替换为 `adb devices` 中的目标设备编号。

```sh
adb devices
adb -s <DEVICE_SERIAL> install -r CastFerry.apk
adb -s <DEVICE_SERIAL> shell am start -n org.castferry.tv/.CastFerryActivity
```

### 3. 投屏

1. 保持电视端在前台，等待首页显示「已连接」。也可选择「切换服务端」手动输入 NAS 的 IPv4 地址。
2. 在手机视频 App 里点投屏，选中电视首页显示的服务端名称。媒体由 NAS 拉取，手机负责控制播放。
3. 按遥控器下键查看进度、缓冲和倍速。离开电视端后 NAS 可能继续转码，结束观看时请在控制栏选择「停止」。

## 遥控器

| 按键 | 播放时的操作 |
| --- | --- |
| 确定 | 控制栏隐藏时暂停或继续，显示时执行选中操作 |
| 下 | 展开控制栏，选择进度、倍速、音量、状态、输出、服务端或停止 |
| 上 / 菜单 | 打开实时状态 |
| 左 / 右 | 控制栏隐藏时快退或快进 10 秒，长按加速。控制栏显示时移动焦点 |
| 音量 / 静音 | 调节播放器音量。系统可能优先处理实体按键 |
| 返回 | 收起控制栏，或取消尚未提交的快进快退 |

倍速范围为 0.5× 至 2×。播放器、带宽和转码速度都会影响实际效果。直播和部分临时签名地址不支持跳转。片名从 DLNA 元数据读取，缺失时显示平台或主机名。

## 输出设置

首页或控制栏中的「输出与性能」可调整当前服务端。电视端按 Android MediaCodec 报告的硬件能力筛选选项。声明值不保证所有片源都能流畅播放。

| 设置 | 可选值或行为 |
| --- | --- |
| 视频 | H.264 / HEVC，最大 480p、720p 或 1080p，保留宽高比 |
| 帧率 | 24、25、30、50 或 60 fps 上限 |
| 码率 | 2–40 Mbps 目标码率，直通模式不限制瞬时峰值 |
| 音频 | AAC 双声道，48 kHz，96 / 128 / 192 / 256 kbps |
| 直通 | 编码、分辨率、帧率、色彩和平均码率都满足条件时复制视频流，音频仍转为 AAC |
| 性能 | 限制 FFmpeg 可用 CPU 核数，选择是否允许软件编码回退。核数限制不等同于整机 CPU 百分比上限 |

优先使用 VAAPI 硬解、缩放和硬编。初始化失败时尝试软件解码加硬编，允许回退时还可使用 CPU 编码。HDR 片源可能需要软件色调映射，性能取决于硬件。

设置会保存在 NAS，优先于首次启动的环境变量。新参数在下一次播放或跳转时生效，也可选择「从当前进度重新应用输出配置」。修改接收端名称后，手机可能需要刷新设备列表。

### 如何读状态面板

- **CPU / 核显视频 / 容器内存**分别对应整机 CPU、当前 FFmpeg 进程的 Intel 视频引擎负载、容器内存。没有可用的驱动计数时显示横线。
- **已生成 / 余量**表示 NAS 已经备好的分片终点，以及它领先播放位置的秒数。电视播放器缓冲等待会单独提示。
- **处理速度**来自 FFmpeg。电视持续上报进度时，NAS 提前生成约 13 秒后暂停生产，余量低于 8 秒再继续。缓存充足时短暂的低负载或速度变化属于预期行为。

## 接入 Jellyfin

下表中的 `<LAN>` 是 NAS 的局域网 IPv4 地址。

| 地址 | 用途 |
| --- | --- |
| `http://<LAN>:18765/CastFerry.m3u` | 动态生成的单频道列表，可添加到 Jellyfin 的 M3U 直播源 |
| `http://<LAN>:18765/live.m3u8` | 当前 HLS 直播流，可用 VLC 验证 |
| `http://<LAN>:18765/status` | JSON 运行状态 |
| `http://<LAN>:18765/desc.xml` | DLNA 设备描述 |

HLS 只在有可用播放分片时存在，切源后可能需要重新打开。Jellyfin 必须能从允许的网段访问 NAS。

## 故障排查

| 现象 | 检查项 |
| --- | --- |
| 手机搜不到 | 确认 `LAN`、`LAN_PREFIX`、UDP 1900 组播和无线客户端隔离设置 |
| 电视搜不到 | 检查 UDP 18766 广播和 TCP 18765，或手动添加 NAS 地址 |
| 设置保存失败 | 检查 `TV_IP`、电视实际地址和命名卷写权限 |
| 有设备但没画面 | 检查是否为标准 DLNA 投屏、片源是否过期、是否需要登录或 DRM，查看容器日志 |
| 无硬件加速 | 核对渲染节点、组 ID、iHD 驱动和 `vainfo` 输出。默认 Compose 需要实际存在的设备节点 |
| 升级后连接失败 | 电视端与服务端请使用同一版本。旧测试版的包名、发现协议和设置卷与公开版不同，需要分别安装和部署 |

## 开发和验证

Python 单元测试仅使用标准库：

```sh
python -m unittest discover -v
```

在 NAS 项目目录检查服务、发现和日志：

```sh
docker compose ps
docker compose exec -T castferry python test_cast.py discover
docker compose logs --tail 50 castferry
```

可选的 `sh smoke.sh` 会生成 HEVC 和 H.264 合成测试片，要求核显支持 HEVC 硬编。**会替换当前投屏，请在空闲时运行。** 之后用 `docker compose exec -T castferry python test_cast.py hls` 测试直通，或用 `Stop` 停止。重启容器会清除测试片。提交问题时请先移除日志里的真实地址、片名和访问令牌。

更新代码后执行 `docker compose up -d --build`。停止服务使用 `docker compose down`，保留配置卷。

## 许可证

项目代码使用 [MIT License](LICENSE)。FFmpeg、Intel 媒体驱动和 Android SDK 等第三方组件遵循各自的许可证。
