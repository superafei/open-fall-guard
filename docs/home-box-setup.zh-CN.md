# 家用小主机与 RTSP 摄像头配置指南

[English](home-box-setup.md) | **中文**

> **重要声明**：OpenFallGuard 仅作为辅助性居家安全原型，**不是医疗器械**，绝不能替代专业护理、人工看护或紧急电话（911）。

家用小主机（N100 迷你电脑、树莓派 5 或任意常开的 Linux/macOS 机器）通过仅 **~9 MB 的轻量 ONNX 模型（`yolov10n.onnx`）** 在局域网内监控摄像头。监控视频流绝不离开家庭局域网——只有在本地筛查出“可能有人倒在地上”时，才会上传 3 张抓拍照片到你的云端私有存储。

---

## 1. 准备 RTSP 摄像头（并建议在路由器断其外网）

市面上任意支持标准 **RTSP** 的平价插电夜视摄像头都适用，以下两个品牌在北美和国内都很常见：

### TP-Link Tapo（例如 C110 / C200 / C210）
1. 先用 Tapo App 把摄像头连上家里 Wi-Fi。
2. 进入摄像头 → **设备设置 → 高级设置 → 摄像头账号（Camera Account）**，新建一个本地用户名和密码（注意这与你的 TP-Link 云账号不同）。
3. 在 **设备信息** 里记下摄像头的局域网 IP（例如 `192.168.1.50`），建议顺手在家里路由器上给它设一个 **DHCP 静态 IP 绑定**，防止断电重启后 IP 变动。
4. 你的 RTSP 地址格式：
   - 主码流（高清）：`rtsp://<用户名>:<密码>@192.168.1.50:554/stream1`
   - 子码流（更省 CPU）：`rtsp://<用户名>:<密码>@192.168.1.50:554/stream2`

<!-- SCREENSHOT: docs/images/camera-rtsp-settings.png -->

### Reolink（例如 E1 Pro / E1 Zoom / RLC 系列）
1. 在 Reolink App 或网页端进入 **设置 → 网络 → 高级 → 服务器设置**，开启 **RTSP**（端口 `554`）。
2. 在路由器上绑定静态局域网 IP（例如 `192.168.1.51`）。
3. 你的 RTSP 地址格式：
   - 主码流：`rtsp://<用户名>:<密码>@192.168.1.51:554/h264Preview_01_main`
   - 子码流：`rtsp://<用户名>:<密码>@192.168.1.51:554/h264Preview_01_sub`

### 隐私最佳实践：在路由器上禁止摄像头联网
开启 RTSP 后，进入家里路由器后台（家长控制 / 访问控制 / 防火墙），**禁止该摄像头的 MAC 或 IP 访问外网**。摄像头依然可以通过局域网把 RTSP 画面传给小主机，同时彻底隔绝外部云端访问。

---

## 2. 准备 `.env` 配置文件（6 行必填）

在小主机上下载配置模板并填好最上面 6 行：

```bash
curl -fsSL https://raw.githubusercontent.com/superafei/open-fall-guard/main/edge/python/.env.example -o .env
nano .env
```

填入你的配置：
```dotenv
RTSP_URL=rtsp://camera-user:camera-password@192.168.1.50:554/stream1
S3_BUCKET=<CloudFormation Outputs 中的 EventsBucketName>
DEVICE_ID=living-room-01
AWS_REGION=ca-central-1
AWS_ACCESS_KEY_ID=<通过 CloudFormation Step3 链接生成的凭证>
AWS_SECRET_ACCESS_KEY=<通过 CloudFormation Step3 链接生成的凭证>
```

> 请确认 **`AWS_REGION`** 与你部署 CloudFormation 堆栈所在的区域完全一致（例如 `ca-central-1`、`us-west-2`、`us-east-1`）。

---

## 3. 启动家用小主机

### 方式 A：直接拉取预构建双架构 Docker 镜像 *（推荐）*
同时支持 **x86_64（`linux/amd64`，N100 迷你电脑）** 与 **ARM64（`linux/arm64`，树莓派 5 / Apple Silicon）**，且已内置 ~9 MB `yolov10n.onnx` 模型——无需 `git clone`，也无需本地 `docker build`：

```bash
docker run -d \
  --name openfallguard-local \
  --restart unless-stopped \
  --log-opt max-size=10m \
  --log-opt max-file=3 \
  --env-file .env \
  ghcr.io/superafei/open-fall-guard-local:latest
```

查看运行日志确认摄像头连接成功：
```bash
docker logs -f openfallguard-local
```
看到下面两行即表示正常运行：
```text
[INFO] RTSP stream opened using transport=tcp
[INFO] Home watcher started for device_id=living-room-01 source=rtsp://***@192.168.1.50:554/stream1 model=yolov10n.onnx burst_frames=3 interval=1.5s
```

<!-- SCREENSHOT: docs/images/home-box-running-logs.png -->

#### 后续升级小主机 Docker 镜像
```bash
docker pull ghcr.io/superafei/open-fall-guard-local:latest
docker rm -f openfallguard-local
docker run -d --name openfallguard-local --restart unless-stopped \
  --log-opt max-size=10m --log-opt max-file=3 \
  --env-file .env \
  ghcr.io/superafei/open-fall-guard-local:latest
```

### 方式 B：原生 Python 一键启动（Linux / macOS / WSL）
如果不使用 Docker，克隆仓库后直接运行：

```bash
cd edge/python
cp .env.example .env
# 编辑 .env 填入 6 行必填项
./start.sh
```
*（macOS 运行时建议使用 `caffeinate -s ./start.sh` 防止系统休眠。）*

---

## 4. 手头没有摄像头时的离线测试方法

无需硬件摄像头，直接用本地视频或图片就能验证本地初筛与云端完整链路：

```bash
cd local
# 验证 ONNX 模型并测试本机 CPU 推理耗时
./start.sh --self-test

# 用本地视频离线测试检测与 3 连拍触发（不上传云端）
./start.sh --test-video sample_fall.mp4 --save-dir /tmp/debug

# 触发后直接上传到云端测试完整告警链路
./start.sh --test-video sample_fall.mp4 --upload
```

---

## 5. 常见问题排查

| 现象 | 原因与解决方法 |
|---|---|
| `Unable to open video source` | 检查摄像头 IP、RTSP 账号密码（密码若含 `@` 等特殊字符需 URL 编码为 `%40`），确认小主机与摄像头在同一局域网。 |
| 出现 `461 (Unsupported transport)` 后显示 `RTSP stream opened using transport=udp` | 正常自动降级！对端 RTSP 服务不支持 TCP，程序已自动切到 UDP 拉流。真实的 Tapo / Reolink 摄像头均原生支持 TCP。 |
| 报错 `S3_BUCKET environment variable is required` | 检查 `.env` 中的键名必须是 `S3_BUCKET=...`（不是 `EVENTS_BUCKET`），并确认 `--env-file .env` 路径正确。 |
| 上传时报错 `AccessDenied` | 确认凭证是在 CloudFormation `Step3` 预建的 IAM 账号上生成的，且 `AWS_REGION` 与 `S3_BUCKET` 与你的 CloudFormation 堆栈一致。 |
| 沙发或床附近误触发偏多 | 把老人正常躺在沙发/床上的房间照片放到 `artifacts/reference_images/<device_id>/`，或在确认页点击 **False Positive（误报）**。详见 [`artifacts/reference_images/README.zh-CN.md`](../artifacts/reference_images/README.zh-CN.md)。 |
