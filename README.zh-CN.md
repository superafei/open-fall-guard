# OpenFallGuard（家庭跌倒守护）

[English](README.md) | **中文**

> **重要声明**：本开源项目只是**辅助性的居家安全原型**，**不是医疗器械**。它不能保证 100% 识别，也不能保证不漏报，**绝不能**替代专业护理、人工看护或紧急电话（911）。

一套隐私优先、可自托管的**居家老人跌倒提醒系统**——专为普通家庭设计：**不被日常误报打扰**，每月云端费用仅约 **1–2 美元**，**云端部署可在 AWS 网页控制台纯鼠标完成（无需命令行）**；启动家里的小主机仍需按指南执行几条命令。

---

## 为什么做 OpenFallGuard？

很多摄像头跌倒检测动不动就“狼来了”：老人躺在沙发上、弯腰捡东西、宠物趴在地上都会触发误报，久而久之家人就会麻木忽略。

OpenFallGuard 采用**两道把关 + 分级升级**：

1. **家里小主机本地初筛**：轻量程序（仅 ~9 MB ONNX 模型，树莓派 / 迷你电脑即可流畅运行）在局域网内监控摄像头，只挑出“可能有人倒在地上”的瞬间。视频流绝不上传云端。
2. **云端 AI 二次确认（主模型 + 可选备用容灾）**：结合连续 **3 张现场抓拍**（间隔 1.5 秒）与你提供的房间参考图判断是否真的跌倒。支持任意 **OpenAI 兼容视觉接口** 或 **Amazon Bedrock**。如果不是跌倒，**3 张照片立刻全删**，不打扰任何人。
3. **即时提醒 → 2 分钟未处理自动升级**：
   - **Channel 1（即时提醒）**：带现场内嵌照片的富文本 HTML 邮件（用自己的 SMTP 邮箱，发信失败自动回退 AWS SNS）、纯文本邮件（AWS SNS）或 Telegram 家庭群（还可附带免费 Pushover 普通级图文推送）。
   - **防误触确认页**：真人点 **已确认**（取消外呼）或 **误报**（取消外呼，并可授权将该截图存入私有参考图库，帮助 AI 识别类似场景）。
   - **Channel 2（2 分钟无人确认后升级）**：**自动电话外呼**（Twilio Voice 或 AWS Voice）*或* 可穿透静音模式的 **Pushover 紧急推送**；再过 2 分钟仍无人响应则通知备用家人。
4. **省心巡检**：支持可选的**小主机离线心跳提醒**（断电/断网超 60 分钟通知）以及**每周健康简报**（附带 Twilio / OpenAI / Pushover / Telegram 服务与余额自动健康检查）。

## 工作原理

```text
 你的家用摄像头（Tapo / Reolink，在路由器上禁止其连接外网）
        |  仅在家里局域网传输 RTSP 视频
        v
 家里的小主机（N100 迷你电脑 / 树莓派 5 / macOS / Docker）
        |-- 每 15 分钟（可选）--> 上报心跳（失联超 60 分钟自动提醒）
        |
        |  “可能有人倒在地上”持续 3 秒以上
        v   上传连续 3 张抓拍照片（间隔 1.5 秒）
 AWS 云端（无服务器架构，有事才计费）
   |
   +-- 云端 AI 结合 3 张照片 + 你的房间参考图一起判断
   |     +-- 不是跌倒  -->  3 张照片立刻全删，不发提醒
   |     +-- 真的跌倒  -->  Channel 1 即时提醒（图文邮件 / SNS / Telegram）
   |                               |
   |         2 分钟内点“已确认”或“误报” --> 取消所有升级外呼
   |         没人处理                   --> Channel 2 升级提醒
   |                                        （自动电话 或 Pushover 紧急推送）
   |         再过 2 分钟仍没人处理       --> 通知备用家人联系人
   |
   +-- 每周日 --> 自动发送每周健康简报 + 各通知/AI 服务余额巡检
```

*（为什么要手动点按钮才算确认？因为 Apple Mail、Gmail、Outlook 会自动后台预加载邮件里的链接和图片做安全扫描，必须由真人点击按钮才能防止邮件机器人把真正的急救电话悄悄取消。）*

## 你需要准备什么 & 预计费用

| 准备项 | 说明 |
|---|---|
| 一台便宜的 **RTSP 摄像头** | Tapo / Reolink 都很合适。在摄像头 App 里打开 RTSP，并在路由器上禁止它访问互联网。 |
| 一台 24 小时开机的**家用小主机** | N100 迷你电脑、树莓派 5，或任意常开的 Linux / macOS / Docker 主机。 |
| 一个 **AWS 账号** | **全球任意 AWS 区域**均可直接部署（推荐 `ca-central-1` 加拿大蒙特利尔，数据本地驻留）。 |

**预计每月费用：约 1–2 美元**（全按量计费，闲置几乎零成本）：
- **设置与密钥加密存储（AWS SSM Parameter Store）**：**0 美元/月**（KMS 加密）。
- **邮件（SMTP / AWS SNS）、Telegram、每周健康简报、离线心跳**：**约 0–0.01 美元/月**。
- **AI 视觉校验**：每次疑似触发不到 1 美分。
- **可选升级通道**：Pushover 紧急推送为一次性低价买断 App（最推荐 iOS 与支持 Google 推送的安卓）；Twilio / AWS 语音外呼需少量号码月租 + 按分钟通话费。
- *小贴士：在 AWS 里设一个每月 5 美元的预算提醒，永远不会有意外账单。*

---

## 快速开始（纯鼠标零命令行部署）

### 第 1 步：在浏览器部署云端（无需命令行）

1. 下载单文件模板：[**`cloud/cloudformation.yaml`**](https://raw.githubusercontent.com/superafei/open-fall-guard/main/cloud/cloudformation.yaml)（右键 → *链接另存为...*）。
2. 登录 **AWS 控制台 → CloudFormation → Create stack → Upload a template file**，上传 `cloudformation.yaml`，**只需要填 2 格**：
   - **`AlertEmail`**：接收告警和每周健康简报的邮箱。
   - **`AdminPassword`**：你自设的强密码，用于登录配置网页。
3. 勾选底部两个确认框，点击 **Submit（提交）**。
4. **立刻去邮箱点确认订阅**：检查你的**收件箱和垃圾箱（Spam / Junk）**，找到 *"AWS Notification - Subscription Confirmation"* 并手动点击 **Confirm subscription**（这是接收 AWS SNS 告警的必要步骤；即使你后面配置了自己的 SMTP，它也会作为自动兜底通道）。

> 需要手把手详细步骤与后续一键更新说明？见 [**CloudFormation 纯鼠标部署指南**](docs/cloudformation-deploy.zh-CN.md)。

### 第 2 步：在网页里点选配置 AI 模型与通知通道

等堆栈变为绿色 **`CREATE_COMPLETE`** 后，打开 **Outputs（输出）** 标签页，点开 **`AdminAiConfigUrl`** 并用 `AdminPassword` 登录。所有修改 60 秒内自动生效，**无需重新部署**：

1. **AI Verification Providers（视觉 AI 模型）**：填写任意 OpenAI 兼容接口的 Base URL、Model Name 和 API Key，或直接选择 **Amazon Bedrock**（自动走 AWS IAM 角色）；可选配第二个备用模型实现故障自动切换。
2. **Channels（通知与升级通道）**：
   - **Channel 1（即时提醒）**：默认 **AWS SNS** 开箱即用，也可切换到 **SMTP 富文本图文邮件**（内置 Gmail / 163 / QQ / iCloud / Yahoo / Fastmail 预设，发信失败自动回退 SNS）或 **Telegram**。
   - **Channel 2（2 分钟升级）**：按需单选 **Twilio 电话外呼**、**AWS 语音外呼** 或 **Pushover 紧急推送**（支持免费在 Channel 1 叠加一条普通级 Pushover 图文推送）。
   - 保存后可直接点击下方的 **Test Email / Test Pushover / Test Twilio Call** 一键实测！
3. **Weekly Health Digest（每周健康简报）**：下拉选择喜欢的简报风格（简洁版、温暖家人版、详细数据版或关闭）。

### 第 3 步：生成小主机上传凭证（credential）

点击 CloudFormation **Outputs** 里的 **`Step3`** 链接——系统已经帮你**自动建好了**专属的仅上传 IAM 账号并挂好了最小权限策略（仅允许向 `events/*` 上传照片）。凭证不会放进 CloudFormation 输出或邮件中；请在 IAM 页面点击 **Create** 生成后安全保存，再按第 4 步的小主机指南配置到 `local/.env`。

### 第 4 步：启动家里的小主机

复制 `local/.env.example` 为 `local/.env`，填好最上面 6 行（摄像头 `RTSP_URL`、`Outputs` 里的 `EventsBucketName`、你的 `AWS_REGION` 以及第 3 步保存的 credential），然后启动：

- **Docker 运行（推荐用于迷你电脑 / 树莓派 5）**：
  ```bash
  cd local && cp .env.example .env
  # 编辑 local/.env 填入你的 6 行配置
  docker build -t openfallguard-local .
  docker run -d --restart unless-stopped --env-file .env openfallguard-local
  ```
- **原生 Python 一键启动（Linux / macOS / WSL）**：
  ```bash
  cd local && cp .env.example .env
  ./start.sh   # macOS 防止息屏可用：caffeinate -s ./start.sh
  ```

> *手头还没有摄像头？* 可以直接用任意本地视频片段先试跑：`./start.sh --test-video sample_fall.mp4`（加上 `--upload` 可直接测通云端完整报警流程）。

### 不想用了？删除云端堆栈

随时打开 **AWS CloudFormation**，选中你的 Stack 点击 **Delete（删除）**。删除堆栈时，内置清理程序会尝试清空云端照片存储、删除 `/openfallguard/*` 运行时配置与密钥，并清理小主机账号上的上传凭证；删除完成后请在 CloudFormation 控制台确认堆栈已成功删除。

---

## 详细指南与进阶自定义

- [**CloudFormation 网页部署、更新与删除堆栈指南**](docs/cloudformation-deploy.zh-CN.md)
- [**全部实用操作指南（`docs/`）**](docs/README.zh-CN.md)
- [**自定义 AI 提示词、邮件模板与本地初筛阈值（`artifacts/`）**](artifacts/README.zh-CN.md)
- [**添加房间正常参考图以进一步降低误报（`artifacts/reference_images/`）**](artifacts/reference_images/README.zh-CN.md)

## 隐私保护与已知局限

- **本地优先**：监控视频流绝不离开家里局域网，只在本地疑似触发时上传 3 张抓拍图。
- **自动销毁**：AI 判为非跌倒的照片立刻全部删除；已确认事件照片 24 小时后自动过期删除。误报图片仅在你手动点击 **误报** 明确授权后才归档到私有参考文件夹。
- **日志脱敏**：日志绝不记录照片、摄像头密码、手机号、API 密钥、Webhook 地址或令牌。
- **已知局限**：家中停电或断网时抓拍图无法上传云端（建议开启离线心跳，失联 60 分钟自动提醒）。正式依赖前请务必在真实家居环境中充分实测。

## 参与开发与贡献

如果你是开发者，想跑单元测试、用 AWS SAM CLI 调试部署、用 `eval_prompt.py` 评估提示词或提交 PR：

- [**CONTRIBUTING.md**](CONTRIBUTING.md) — 开发者环境、SAM CLI 部署、全量参数表、单元测试、离线视频/摄像头测试与 PR 规范。
- [**AGENTS.md**](AGENTS.md) — 架构设计、编码规范与路线图。
- [**CHANGELOG.md**](CHANGELOG.md) — 版本变更日志。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源，欢迎自由使用与修改。
