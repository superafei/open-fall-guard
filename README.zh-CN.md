# OpenFallGuard（家庭跌倒守护）

[English](README.md) | **中文**

> **重要声明**：本开源项目只是**辅助性的居家安全原型**，**不是医疗器械**。它不能保证 100% 识别，也不能保证不漏报，**绝不能**替代专业护理、人工看护或紧急电话（911）。

给独居（或白天独自在家）的老人用的 DIY 跌倒提醒系统，重点是：**不会被天天的误报打扰**。

## 它解决什么问题？

很多摄像头跌倒检测经常“狼来了”：老人躺在沙发上、弯腰捡东西、宠物趴在地上，都可能被误判成“跌倒”。误报多了，家人就会开始忽略提醒。

OpenFallGuard 用**两道筛选**：

1. **家里的小主机**上跑一个小程序，看着摄像头画面，只挑出“可能有人躺在地上”的瞬间。这一步便宜，在本地完成。
2. **云端 AI（主模型 + 可选备用模型冗余）** 再看一组**连续 3 张照片**（间隔 1.5 秒）以及你提供的房间参考图，判断是否真的是跌倒。支持任意 **OpenAI 兼容多模态视觉接口** 与 **Amazon Bedrock** 同等自由组合——登录内置的 `/admin/ai` 配置页即可设置（密钥加密存入 **AWS SSM Parameter Store，0 美元/月**）。如配置了备用模型，主模型遇到 502 或任何异常时**自动无缝切换到备用模型**。如果判断不是跌倒，3 张照片会**立刻全部删除**，不会打扰任何人。

如果确实是跌倒，系统会第一时间通过你在 **Channel 1（即时初报通道）** 中选择的方式发出提醒：**纯文本邮件（AWS SNS，免额外配置）**、**带现场内嵌照片的富文本 HTML 邮件（使用你自己的 SMTP 邮箱，发送失败自动回退 SNS）**，或 **即时聊天提醒（Telegram 家庭群直发 3 张照片）**（如果升级通道选了 Pushover，还可自动附带一条免费的 **Pushover Normal** 即时图文推送）。在确认页上你可以选择 **“已确认”** 或 **“误报”**（点击误报并授权后，该图片会归档进你的专属 AI 参考图库，放入后续调用的 prompt 中，越用越准）。

如果 2 分钟内没人处理，系统会启动你在 **Channel 2（升级通道）** 中选择的唯一强提醒方式（电话与 Pushover 互斥，避免重复花钱）：**自动电话外呼**（**Twilio Voice** 或 **AWS End User Messaging Voice**）*或* 可穿透静音模式的 **Pushover 紧急推送**；再过 2 分钟仍未确认则通知**备用家人联系人**。

系统还支持**离线心跳监测**（小主机断电/断网超 60 分钟报警）以及**每周健康简报**（提供多套模板可选，并自动巡检已配置的 Twilio 余额/试用状态、OpenAI 余额、Pushover 与 Telegram 连通性），让家人每周都知道系统运行正常。

## 工作原理

```text
 你的摄像头（Tapo / Reolink，路由器上已禁止它通过 RTSP 将监控视频外发）
        |  通过家里局域网传视频
        v
 家里的小主机（Linux 迷你电脑 / 树莓派 5 / macOS / WSL）
        |-- 每 15 分钟（可选）--> 上报心跳（失联超 60 分钟自动提醒）
        |
        |  “可能有人躺在地上”持续 3 秒以上时触发（本地端宁愿放宽标准，
        |   把最终判断留给云端 AI，在漏报和误报之间取得平衡）
        v   上传连续 3 张照片（间隔 1.5 秒）
 AWS 云端（无服务器，有事才计费）
   |
   +-- AI 结合连续 3 张照片 + artifacts/reference_images/ 参考图一起判断
   |     +-- 不是跌倒  -->  3 张照片立刻全删，不发提醒
   |     +-- 真的跌倒  -->  Channel 1 即时提醒（SMTP 富文本图文邮件 /
   |                         AWS SNS 纯文本邮件 / Telegram；可选叠加 Pushover Normal）
   |                          |
   |         2 分钟内点“已确认”或“误报” --> 取消所有升级提醒（误报可授权沉淀为 AI 参考图）
   |         没人处理                   --> Channel 2 主联系人升级提醒
   |                                        （自动电话 或 Pushover 紧急推送，二选一）
   |         再过 2 分钟仍没人处理       --> 备用家人联系人升级提醒
   |
   +-- 每周日 --> 自动发送每周健康简报 + 各通道服务/余额健康巡检
                  （在 /admin/ai 切换模板，或直接在 artifacts/ 自定义）
```

为什么要明确点击确认按钮才算处理，而不是“打开邮件就算确认”？因为 Apple Mail、Gmail、Outlook 会**自动打开邮件里的链接和图片**来做安全扫描。如果打开链接就取消电话，邮件机器人可能悄悄把真正的紧急呼叫取消掉。所以只有真人点击按钮才算确认——而且即使主联系人已经被呼叫，点按钮也能取消备用联系人的后续外呼。

## 你需要准备什么

| 准备项 | 说明 |
|---|---|
| 支持 **RTSP** 的家用摄像头 | Tapo、Reolink 都便宜好用。在摄像头 App 里开启 RTSP，并记下摄像头的局域网 IP。 |
| 一台 24 小时开机的**家用小主机** | N100 迷你电脑 / 树莓派 5（Linux）、macOS 笔记本，或任意支持 Docker 的主机。 |
| 一个 **AWS 账号** | 后面会创建一个低权限的 IAM 用户。 |
| 小主机上装 **Docker** 或 **Python 3.11+** | 推荐 Docker，或直接在 Linux / macOS / WSL 运行 `./start.sh`（内置 ~9 MB 轻量 ONNX Runtime，无需 PyTorch）。 |
| **AWS CLI** 与 **AWS SAM CLI** *(可选，仅开发者用)* | 使用浏览器 [**CloudFormation 纯鼠标部署**](docs/cloudformation-deploy.zh-CN.md) 时完全无需安装！ |

### 在你的电脑上安装工具（如用 CloudFormation 网页部署可跳过）

- **AWS CLI**：<https://aws.amazon.com/cli/>
- **AWS SAM CLI**：<https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html>
  - Windows：`winget install Amazon.SAM-CLI`
  - macOS：`brew install aws-sam-cli`

装好后检查 `aws --version` 和 `sam --version`，然后运行 `aws configure`。

## 预计每月费用：约 1–2 美元

云端所有服务都是按用量计费，闲置时不收费：

- 平时几乎免费：大多数月份落在 AWS 免费额度内，或只有几分钱。
- 每次摄像头触发提醒（3 张连续照片 + 参考图）：AI 判断只花不到一分钱。
- **AI 与通知通道参数/密钥加密存储（AWS SSM Parameter Store 标准层 `SecureString`）**：**0 美元/月**（默认 AWS 托管 KMS 加密，免 Secrets Manager 月租）。
- **SMTP 富文本邮件（用自己的邮箱）/ AWS SNS / Telegram / 每周健康简报**：0 美元/月。
- **离线心跳监测**：每 15 分钟检查一次，在 AWS 免费额度内约 0–0.01 美元/月。
- **备用联系人升级**：只在无人确认的真实跌倒时多出 3 次状态转换，基本免费。
- **可选自动电话（Twilio 或 AWS Voice）**：需要一个语音号码（少量月租 + 按分钟通话费）。
- **可选 Pushover 紧急推送**：一次性低价买断 App（无电话号码月租），可**穿透静音和勿扰模式**（最推荐在 **iOS** Critical Alerts 或带 Google Push 的海外安卓机上使用；无 Google 推送服务的国产安卓系统后台保活不稳定，更建议用自动电话升级）。

> 小贴士：在 AWS 里设置一个预算提醒（比如每月 5 美元），永远不会有意外账单。

## 快速开始（极简配置流程）

### 第 1 步：部署云端部分

> **方式 A — AWS 网页纯鼠标部署（推荐，零命令行！）**：
> 下载单文件 [`cloud/cloudformation.yaml`](cloud/cloudformation.yaml)，在 AWS CloudFormation 控制台上传后只填 `AlertEmail` 和 `AdminPassword` 点提交即可——支持全球任意区域，并且点一下 Delete 就能**一键彻底清空全部资源**。详见 [**CloudFormation 纯鼠标部署指南**](docs/cloudformation-deploy.zh-CN.md)（更多指南见 [`docs/`](docs/README.zh-CN.md)）。

**方式 B — 开发者命令行（`sam deploy`）**：复制精简配置模板：

```bash
cd cloud
cp samconfig.toml.example samconfig.toml
```

编辑 `cloud/samconfig.toml`，填入：
- `AlertEmail`：接收告警与周报的默认邮箱
- `AdminPassword`：用于登录内置 `/admin/ai` 设置页面的管理员密码

然后一键部署：

```bash
sam build && sam deploy
```

> 记得点开 AWS 发到你邮箱的确认链接，默认/兜底邮件提醒才会生效。

部署完成后从 **Outputs（输出）** 记下：
- `AdminAiConfigUrl`：AI 模型、通知通道、升级方式、一键测试与周报设置的网页地址
- `EventsBucketName`
- `HomeDevicePutOnlyPolicyArn`
- `HeartbeatApiBaseUrl`（仅在设置了 `HeartbeatApiKey` 时需要）

### 第 2 步：在网页里配置 AI、通知通道与周报（0 美元/月 SSM 存储）

在浏览器打开 **`AdminAiConfigUrl`**，用 `AdminPassword` 登录一次即可在一个页面内管理全部核心参数。所有配置与密钥都保存在 **AWS SSM Parameter Store 标准层 `SecureString`（0 美元/月）** 中，**60 秒内自动热生效，无需重新 `sam deploy`**：

1. **1. AI Verification Providers（主/备 AI 模型）**：
   - **OpenAI 兼容接口（`openai`）**：自行填写 **Base URL**（调用 `<Base URL>/chat/completions` 并传入图像）、**Model Name** 与 **API Secret Key**（不内置任何硬编码模型列表或默认 URL）。
   - **Amazon Bedrock（`bedrock`）**：自动走 AWS IAM Role，页面会自动隐藏 Base URL 与 API Key，直接填写 Bedrock 的 **Model Name** 即可；页面也会提示部分 AWS 账号/模型首次使用需在 Bedrock 控制台开通权限或提 AWS 工单。
   - **备用模型（Backup）** 可选，默认关闭（`Disabled`）。
2. **2. Channels（通知与升级通道，底部自带一键测试按钮）**：
   - **Channel 1 — Initial Alert（即时初报通道）**：
     - **Plain-Text Email（AWS SNS — 默认）**：开箱即用，直接发往 `AlertEmail`。
     - **Rich HTML Email（带现场内嵌照片 — SMTP 服务器）**：内置常见邮箱预设（**Gmail**、**163 邮箱**、**QQ 邮箱**、**iCloud**、**Yahoo**、**Fastmail** 或 **自定义**）与端口选择（**`465`** / **`587`**），填入账号与授权码即可发送图文告警卡片（收件人留空默认复用 `AlertEmail`）；若 SMTP 偶发异常会自动回退到 AWS SNS，确保不漏发。
     - **Instant Chat Alert（Telegram）**：填入 Bot Token 与 Chat ID，在家庭群秒发 3 张现场图和家人确认闭环通知。
   - **Channel 2 — Escalation（2 分钟无人确认后的升级通道，单选互斥）**：
     - **Disabled（关闭升级）**
     - **Phone Call — Twilio Voice**（加拿大/北美最方便——填入国际格式手机号如 `+14165550199`、Twilio 号码、Account SID `AC...` 与 Auth Token；内置 Trial 账号降级兼容）
     - **Phone Call — AWS End User Messaging Voice**
     - **Pushover Emergency（穿透静音模式）**：选中后会自动勾选 **`Also send the Pushover Normal Alert in Channel 1`**，在第一阶段即可零额外费用同步发出一条普通级 Pushover 图文提醒。
   - **一键实时测试按钮**：就在第 2 节保存按钮下方，可直接点击 **Send Test Rich HTML Email**、**Send Test Pushover Emergency Alert** 或 **Place Test Twilio Voice Call**，当场验证配置是否可用。
3. **3. Weekly Health Digest（每周健康简报）**：
   - 独立下拉框直接选择模板（简洁版、温暖家人版、详细数据版或关闭），单独保存且不会覆盖 Channel 1/2 设置。
   - 手机号和所有密钥均以 KMS 加密保存在 SSM 中，页面永不回显密钥，密码框留空会自动保留已保存的值。

<details>
<summary>全部云端参数一览（主/备 AI 模型、电话升级、Pushover、Twilio、Webhook、心跳）</summary>

| 分组 | 参数 | 说明 |
|---|---|---|
| 核心通知 | `AlertEmail` | **必填。** 接收提醒、离线通知和每周简报的默认邮箱（也作为 SMTP 默认收件人）。 |
| 核心通知 | `TelegramBotToken`、`TelegramChatId` | 家庭群秒发 3 张现场图 + 家人确认闭环通知（也可在 `/admin/ai` 中管理）。 |
| 核心通知 | `WebhookUrl` | 通用 JSON Webhook（兼容 Discord / Slack / 飞书 / 企业微信 / Home Assistant）。 |
| 核心通知 | `WeeklyDigestTemplate` | `concise`（默认）、`warm_family`、`detailed_metrics`、`off`，或 `artifacts/templates/weekly_digest/` 下的自定义模板名（也可在 `/admin/ai` 中切换）。 |
| AI 校验 | `AdminPassword` | 开启 `/admin/ai` 网页实时管理 AI、通知通道和周报（留空则关闭该页面）。 |
| AI 校验 | `PrimaryAiProvider`、`PrimaryAiModelId`、`PrimaryAiBaseUrl`、`PrimaryAiApiKeyParam` | 主 AI 参数（如未用 `/admin/ai` 网页配置时可在此填写，`openai` 或 `bedrock`）。 |
| AI 校验 | `BackupAiProvider`、`BackupAiModelId`、`BackupAiBaseUrl`、`BackupAiApiKeyParam` | **可选**备用 AI（`none` / `openai` / `bedrock`，通过 `/admin/ai` 或参数配置），主模型出现 502 或任意异常时自动切换。 |
| AI 校验 | `MinConfidence` | 触发告警的最低置信度（默认 `0.75`）。 |
| 升级外呼 | `EscalationWaitSeconds`、`BackupEscalationWaitSeconds` | 主/备等待秒数（默认各 `120` 秒）。 |
| 升级外呼 | `VoiceProvider` | `none`、`aws` 或 `twilio`（推荐直接在 `/admin/ai` 网页中实时管理）。 |
| 升级外呼 | `EmergencyPhoneNumber`、`BackupEmergencyPhoneNumber` | 国际格式主/备电话，例如 `+19025551234`。 |
| 升级外呼 | `VoiceOriginationNumber` | AWS 语音呼出号码（`aws` 模式）。 |
| 升级外呼 | `TwilioAccountSid`、`TwilioAuthToken`、`TwilioFromNumber` | Twilio 凭证与呼出号码（`twilio` 模式）。 |
| 升级外呼 | `PushoverAppToken`、`PushoverUserKey`、`PushoverBackupUserKey` | 穿透静音模式的 Pushover 紧急推送。 |
| 离线监测 | `HeartbeatApiKey`、`HeartbeatTimeoutMinutes` | 填任意 24 位以上随机密钥即开启离线告警（默认失联 `60` 分钟）。 |

</details>

### 第 3 步：给小主机一把“只能上传”的钥匙

在 AWS 控制台里：
1. IAM → 用户 → 新建一个用户，比如 `openfallguard-home`。
2. 给它附加 ARN 为 `HomeDevicePutOnlyPolicyArn` 的策略（仅允许向 `events/*` 上传）。
3. 为这个用户创建访问密钥。

### 第 4 步：启动小主机（Linux / macOS / Docker）

先在 `local/` 目录下复制配置模板并填好最上面 6 行必填项（`local/app.py` 会自动读取同目录 `.env`）。首次启动会自动下载轻量级 **`yolov10n.onnx`** 模型（仅约 9 MB，纯 CPU ONNX Runtime 运行，无需安装 PyTorch）：

#### 方式 A：Docker 运行（推荐用于 Linux 迷你电脑 / 树莓派 5，也兼容 Docker Desktop）

```bash
cd local
cp .env.example .env
# 编辑 local/.env，填好最上面 6 行必填项即可
docker build -t openfallguard-local .
docker run -d --restart unless-stopped --env-file .env openfallguard-local
```

#### 方式 B：一键原生 Python 运行（Linux / macOS / WSL）

```bash
cd local
cp .env.example .env
# 编辑 local/.env，填好最上面 6 行必填项
./start.sh
```
> macOS 防止息屏休眠可改用：`caffeinate -s ./start.sh`。

> **没有硬件 RTSP 摄像头时怎么轻松测试（纯 Linux / WSL 均适用）**：
> - **完全无摄像头（本地视频 / 照片测试）**：直接跑 `./start.sh --test-video sample_fall.mp4`（或 `./start.sh --test-image test.jpg`）离线测 ONNX 检测、驻留触发与 3 连拍逻辑；加上 `--upload` 即可把 3 连拍传到 S3 跑通云端全链路。也可以把 `RTSP_URL` 直接设为本地 `.mp4` 路径循环播放当模拟摄像头。
> - **借用 Windows 笔记本自带摄像头给 WSL/Linux 测**：在 Windows 上运行单文件极轻量的 [MediaMTX](https://github.com/bluenviron/mediamtx)（`mediamtx.exe`）配合 `ffmpeg` 把摄像头推成本地 RTSP 流（`rtsp://<Windows宿主机IP>:8554/cam`），或用旧手机装个免费 RTSP 摄像头 App 连同一 Wi-Fi——走的是与真实 Tapo / Reolink 100% 相同的 RTSP 链路。

### 第 5 步：自行管理模板与 AI 参考图（`artifacts/` 目录）

所有提醒文案、富文本 HTML 邮件模板、每周健康简报模板和 AI 辅助识别图片都统一放在 [`artifacts/`](artifacts/README.zh-CN.md) 目录中：

- `artifacts/rules/local_screening.json`：本地小主机初筛阈值与防抖规则（支持全局默认与按房间独立覆盖）。
- `artifacts/templates/prompts/verify_system.txt`：云端 AI 跌倒校验系统提示词（同步到 S3 即可热更新，无需重新部署）。
- `artifacts/templates/alerts/`：纯文本告警邮件、语音外呼稿、离线与恢复文案模板。
- `artifacts/templates/emails/`：SMTP 富文本 HTML 邮件模板（`fall_alert.html`、`escalation_fallback.html`、`offline_alert.html`、`recovery_alert.html`、`weekly_digest.html`）。
- `artifacts/templates/weekly_digest/`：3 套内置每周健康简报纯文本模板（`concise.txt` 简洁版、`warm_family.txt` 温暖家人版、`detailed_metrics.txt` 详细数据版），也可以新增自己的模板。
- `artifacts/reference_images/`：把房间正常照片（如沙发、床、宠物）放进 `shared/` 或 `<device_id>/`（例如 `living-room-01/`），云端每次调用 AI 都会自动附带这些参考图。详见 [`artifacts/reference_images/README.zh-CN.md`](artifacts/reference_images/README.zh-CN.md)。
- 在告警确认页点击 **“误报”** 并授权后，该误报图片会自动归档至云端 `artifacts/reference_images/false-positives/<device_id>/`，放入后续 AI 调用的 prompt 中持续减少同类误报。

一条命令同步到云端（**立即生效，无需重新部署**）：

- **macOS / Linux**：
  ```bash
  ./scripts/sync_artifacts.sh <EventsBucketName>
  ```
- **Windows（PowerShell）**：
  ```powershell
  aws s3 sync artifacts s3://<EventsBucketName>/artifacts --region ca-central-1 --exclude "*README*.md"
  ```

### 第 6 步：测试一下

1. 先直接在 `/admin/ai` 中点击**一键测试按钮**（测试富文本邮件 / Pushover 紧急推送 / Twilio 语音呼叫），确认各通知通道正常。
2. 再上传一张测试照片跑通端到端 AI 流程：
   ```bash
   aws s3 cp test.jpg s3://<EventsBucketName>/events/living-room-01/test.jpg
   ```
   几秒内你会收到 Channel 1 告警，或看到照片被立即删除（AI 判为非跌倒）。点开确认页测试 **“已确认”** 和 **“误报”** 两个按钮是否正常。

## 隐私

- 只有本地 YOLO 模型判断“可能有异常”时才会截屏上传，不会持续把视频传到云端。
- AI 判断不是跌倒的照片会**立刻全部删除**（包括连拍的所有帧）；其余事件照片 24 小时后自动删除。
- 只有在确认页明确点击 **“误报”** 并授权后，该截图才会被存入你私有桶的 `artifacts/reference_images/false-positives/`（你可随时删除）。
- 区域默认是 `ca-central-1`（加拿大蒙特利尔），满足加拿大数据驻留要求。
- 日志里不会出现照片、摄像头密码、电话号码、Webhook 地址、API 密钥或令牌。

## 已知局限

- 如果家里断网或停电，照片无法传到云端（开启离线心跳监测后，失联 60 分钟会收到提醒）。
- 它不能代替真实环境的测试：在依赖它之前，请先在自己家里试一试。

## 给开发者和 AI Agents

```bash
python3 -m unittest discover -s tests -v
```

- 可使用 `scripts/eval_prompt.py` 对 `artifacts/templates/prompts/verify_system.txt` 进行本地批量图片离线评测。
- 架构、路线图与代码规范见 [AGENTS.md](AGENTS.md)，近期变更记录见 [CHANGELOG.md](CHANGELOG.md)。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源，欢迎自由使用与修改。
