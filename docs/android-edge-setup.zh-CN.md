# 闲置安卓手机端侧部署与 Phase 0 快速验证指南

[English](android-edge-setup.md) | **中文**

> **重要声明**：OpenFallGuard 仅作为**辅助性居家安全原型**，**不是医疗器械**。它无法保证 100% 检出率或零漏报，**绝不能**替代专业医疗护理、人工照看或紧急救援电话（911）。

无需额外购买树莓派 5 或 N100 小主机，你可以直接把家里淘汰的**闲置安卓手机**变成 OpenFallGuard 家庭端侧主机：手机连在家里 Wi-Fi，通过局域网 RTSP 拉取摄像头副码流，在手机本地运行 ~9 MB 的 `yolov10n.onnx` 初筛模型，并复用现有的 AWS Serverless 云端后端（**零云端改造、零额外云端费用**）。

---

## 1. 闲置安卓手机建议配置

| 项目 | 最低要求 | 推荐配置 |
|---|---|---|
| 系统版本 | Android 8.0（API 26） | Android 10–14（64 位 `arm64-v8a`） |
| 处理器与内存 | 64 位 ARM，3 GB RAM | 骁龙 6xx/7xx/8xx 或同级芯片，4 GB+ RAM |
| 网络连接 | 与摄像头同局域网 Wi-Fi | 5 GHz Wi-Fi 或 USB-C 转有线网口 |
| 长期通电安全 | 普通 5V/1A–2A 充电头，摘掉厚手机壳散热 | 强烈建议开启系统 **80% 充电保护**（如三星“保护电池”/ Pixel 自适应充电）或配合智能插座定时充放电，防止旧锂电池长期满电鼓包 |

> **关键技巧（一定要用副码流！）**：摄像头 RTSP 地址请优先填写**低清副码流**（如 Tapo 的 `.../stream2`，640×360 或 720p），不要用 2K/4K 主码流。YOLO 输入尺寸本身就是 640×640，用副码流准确率几乎不变，但能大幅降低 Wi-Fi 负载、解码发热和耗电。

---

## 2. Phase 0：正式长期运行前的快速验证（Go / No-Go）

在把某台闲置手机投入 24/7 值守之前，强烈建议先用这台目标真机完成快速可行性验证。

### 路径 A（最推荐）：直接安装原生 Debug APK 验证
1. 用 Android Studio 打开 `edge/android/` 目录直接安装调试版（或直接在 GitHub Actions CI 页面下载 `openfallguard-edge-debug-apk` 构建产物安装到闲置手机）。
2. 进入 **Tuning → Run ONNX Self-Test Benchmark**，实测该手机运行 `yolov10n.onnx` 的单帧平均耗时。
3. 进入 **Setup**，点击右上角 **Paste `.env`** 粘贴你的配置（或手动填 6 个必填项），依次点击 **Test RTSP + ONNX** 和 **Test Heartbeat**，确认能看到带人体检测框的实时画面且心跳返回 `200 OK`。
4. 回到 **Dashboard → Start Monitoring**，锁屏插电进行 **12–24 小时过夜耐力测试**。

### 路径 B（可选）：30 分钟零安卓代码 Termux 摸底
如果你手头没有 Android Studio，只想在 30 分钟内先测这台旧手机的芯片算力和 RTSP 连通性：
1. 从 F-Droid 安装 **Termux**（不要用 Google Play 上的过期旧版）。
2. 在 Termux 中启动 Ubuntu PRoot：
   ```bash
   pkg update && pkg install -y proot-distro
   proot-distro install ubuntu
   proot-distro login ubuntu
   ```
3. 直接运行仓库现有的 Python 端侧程序做算力自检：
   ```bash
   apt update && apt install -y python3 python3-venv python3-pip libgl1 libglib2.0-0
   git clone https://github.com/superafei/open-fall-guard.git
   cd open-fall-guard/edge/python && ./start.sh --self-test
   ```
   *（注：Termux 只能测芯片推理速度和 RTSP 连通性，无法代替原生 App 的锁屏后台保活测试；长期部署前仍请通过路径 A 的过夜测试。）*

### Phase 0 通过标准（Go / No-Go 清单）

| 验证项 | 合格标准（Pass） | 不达标时的处理建议 |
|---|---|---|
| **ONNX 推理速度** | 单帧 ≤ 300 ms（可流畅跑 2–3 FPS） | 在 **Tuning** 中将 `Sample Rate` 降到 `1.5–2.0 FPS`，或更换稍新的闲置手机 |
| **RTSP 拉流稳定** | 10 秒内首帧出图（自动 TCP→UDP 协商）并正常画框 | 检查摄像头 RTSP 开关与同局域网连通性，改用 `/stream2` 副码流 |
| **锁屏过夜保活** | 锁屏插电 12–24 小时后仍持续上报 15 分钟心跳 | 按下方第 4 节完成厂商省电白名单设置 |
| **电池温度控制** | 连续运行电池温度长期低于 42°C | 拆掉手机壳、立式通风摆放、开启 `Motion-diff gate`、采样降为 `2.0 FPS` |
| **云端全链路闭环** | 模拟躺地触发 3 帧连拍上传 → AI 复核 → 收到邮件/Telegram 告警 | 核对 `AWS_ACCESS_KEY_ID`、`EVENTS_BUCKET` 及 `/admin/ai` 配置 |

---

## 3. 五分钟配置上线

1. 先按 [AWS CloudFormation 网页部署指南](cloudformation-deploy.zh-CN.md) 完成云端部署，获取 `Step3` 的 6 项凭证（以及可选的 `HeartbeatApiUrl` 和 `HeartbeatApiKey`）。
2. 打开 **OpenFallGuard Edge → Setup**：
   - **快捷方式**：点击 **Paste `.env`**，直接粘贴现有的 `edge/python/.env` 内容即可一键填满所有表单。
   - 所有敏感凭证（摄像头密码、AWS 密钥、心跳 Key）均通过 Android Keystore `EncryptedSharedPreferences` 加密保存在本机，绝不打印到日志。
3. 点击 **Save Configuration**，再点击 **Test RTSP + ONNX** 确认拉流和人形框准确无误。
4. 如需无人值守，勾选 **Auto-start monitoring on phone reboot**（断电重启后自动恢复值守）。
5. 切回 **Dashboard**，点击 **Start Monitoring** 开始守护。

---

## 4. 防止国产/OEM 系统后台杀进程（24/7 稳定关键）

不同品牌安卓系统对锁屏后台管控极严，投入使用前请务必逐项设置：

1. 在 App 首页点击 **Battery Opt.**，将 OpenFallGuard Edge 设为**无限制 / 不优化电池**。
2. 按手机品牌补充保活设置（参考 [dontkillmyapp.com](https://dontkillmyapp.com/)）：
   - **Pixel / 原生安卓**：应用信息 → 应用电池用量 → **不受限制**。
   - **三星（One UI）**：设置 → 电池 → 后台使用限制 → 加入**从不休眠的应用**；同时开启**保护电池（80% 充电上限）**。
   - **小米 / 红米 / POCO（MIUI / 澎湃 OS）**：应用信息 → 省电策略选**无限制** + 开启**自启动** + 多任务界面**下拉加锁**。
   - **华为 / 荣耀 / OPPO / 一加 / vivo**：关闭该应用的自动电量管理，手动开启**允许后台活动**与**允许自启动**。
3. **务必开启心跳监控（`HEARTBEAT_API_URL` + `HEARTBEAT_API_KEY`）**：万一闲置手机意外重启、Wi-Fi 断开或被系统强杀，云端 `HeartbeatFunction` 会在失联 60 分钟后第一时间通知家人排查。

---

## 5. 内置防过热与电池保护

为避免旧手机长期插电发热或电池鼓包，后台服务内置了带迟滞区间的温控保护：
- **< 42°C（`NORMAL`）**：按设定的 `SAMPLE_FPS`（默认 `3.0 FPS`）运行，并配合 `Motion-diff gate` 在静止房间自动跳过重复 ONNX 推理以省电降温。
- **≥ 42°C（`THROTTLED`）**：自动降频至 `1.0 FPS`，直到电池温度回落到 `40°C` 以下。
- **≥ 46°C（`PAUSED`）**：自动暂停 ONNX 推理并在常驻通知栏发出高温提示，冷却至 `40°C` 以下后自动恢复。
