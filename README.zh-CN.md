# OpenFallGuard（家庭跌倒守护）

[English](README.md) | **中文**

> **重要声明**：本开源项目只是**辅助性的居家安全原型**，**不是医疗器械**。它不能保证 100% 识别，也不能保证不漏报，**绝不能**替代专业护理、人工看护或紧急电话（911）。

给独居（或白天独自在家）的老人用的 DIY 跌倒提醒系统，重点是：**不会被天天的误报打扰**。

## 它解决什么问题？

很多摄像头跌倒检测经常"狼来了"：老人躺在沙发上、弯腰捡东西、宠物趴在地上，都可能被误判成"跌倒"。误报多了，家人就会开始忽略提醒。

OpenFallGuard 用**两道筛选**：

1. **家里的小主机**上跑一个小程序，看着摄像头画面，只挑出"可能有人躺在地上"的瞬间。这一步便宜，在本地完成。
2. **云端 AI（Amazon Bedrock）** 再看一组**连续 3 张照片**（间隔 1.5 秒）以及你提供的房间参考图，判断是否真的是跌倒。如果不是，3 张照片会**立刻全部删除**，不会打扰任何人。

如果确实是跌倒，系统会第一时间把 **3 张照片直接发到 Telegram 家庭群**（同时支持邮件与通用 Webhook）。在确认页上你可以选择 **“已确认”** 或 **“误报”**（点击误报并授权后，该图片会归档进你的专属 AI 参考图库，放入后续调用的 prompt 中，越用越准）。如果 2 分钟内没人处理，系统自动升级至可穿透静音模式的 **Pushover 紧急推送** 和/或 **自动电话**（AWS 或 Twilio），再过 2 分钟仍未确认则通知**备用家人联系人**。

系统还支持**离线心跳监测**（小主机断电/断网超 60 分钟报警）以及**每周健康简报**（提供多套模板供选择，每周报一次平安）。

## 工作原理

```text
 你的摄像头（Tapo / Reolink，路由器上已禁止它访问外网）
        |  通过家里局域网传视频
        v
 家里的小主机（树莓派 5 / 迷你电脑，跑一个 Docker 容器）
        |-- 每 15 分钟（可选）--> 上报心跳（失联超 60 分钟自动提醒）
        |
        |  只有"可能有人躺在地上"持续 3 秒以上才会
        v   上传连续 3 张照片（间隔 1.5 秒）
 AWS 云端（无服务器，有事才计费）
   |
   +-- AI 结合连续 3 张照片 + artifacts/reference_images/ 参考图一起判断
   |     +-- 不是跌倒  -->  3 张照片立刻全删，不发提醒
   |     +-- 真的跌倒  -->  Telegram 家庭群（直发 3 图）+ 邮件 + Webhook
   |                          |
   |         2 分钟内点“已确认”或“误报” --> 取消所有外呼（误报可授权沉淀为 AI 参考图）
   |         没人处理                   --> 主联系人自动电话 / Pushover 紧急推送
   |         再过 2 分钟仍没人处理       --> 备用联系人自动电话 / Pushover 紧急推送
   |
   +-- 每周日 --> 自动发送每周健康简报（3 套内置模板可选，可在 artifacts/ 自行编辑）
```

为什么要点按钮，而不是"打开邮件就算确认"？因为 Apple Mail、Gmail、Outlook 会**自动打开邮件里的链接和图片**来做安全扫描。如果打开链接就取消电话，邮件机器人可能悄悄把真正的紧急呼叫取消掉。所以只有真人点击按钮才算确认——而且即使主联系人已经被呼叫，点按钮也能取消备用联系人的后续外呼。

## 你需要准备什么

| 准备项 | 说明 |
|---|---|
| 支持 **RTSP** 的家用摄像头 | Tapo、Reolink 都便宜好用。在摄像头 App 里开启 RTSP，并记下摄像头的局域网 IP。 |
| 一台 24 小时开机的**家用小主机** | 树莓派 5 或 N100 迷你电脑。 |
| 一个 **AWS 账号** | 后面会创建一个低权限的 IAM 用户。 |
| 小主机上装 **Docker** | 不想用 Docker 的话，装 Python 3.11 也行。 |
| 你自己电脑上装 **AWS CLI** 和 **AWS SAM CLI** | SAM CLI 用来一键部署云端部分。 |

### 在你的电脑上安装工具（只需一次）

- **AWS CLI**：<https://aws.amazon.com/cli/>
- **AWS SAM CLI**：<https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html>
  - Windows：`winget install Amazon.SAM-CLI`
  - macOS：`brew install aws-sam-cli`

装好后检查 `aws --version` 和 `sam --version`，然后运行 `aws configure`。

## 预计每月费用：约 1–2 美元

云端所有服务都是按用量计费，闲置时不收费：

- 平时几乎免费：大多数月份落在 AWS 免费额度内，或只有几分钱。
- 每次摄像头触发提醒（3 张连续照片 + 参考图）：AI 判断只花不到一分钱。
- **Telegram / Webhook / 每周健康简报**：0 美元/月。
- **离线心跳监测**：每 15 分钟检查一次，在 AWS 免费额度内约 0–0.01 美元/月。
- **备用联系人升级**：只在无人确认的真实跌倒时多出 3 次状态转换，基本免费。
- **可选自动电话（AWS 或 Twilio）**：需要一个语音号码（少量月租 + 按分钟通话费）。
- **可选 Pushover 紧急推送**：一次性低价买断 App（无电话号码月租），可在 iOS / Android 上**穿透静音和勿扰模式**。

> 小贴士：在 AWS 里设置一个预算提醒（比如每月 5 美元），永远不会有意外账单。

## 快速开始（极简配置流程）

### 第 1 步：开通 AI 模型

在 AWS 控制台切换到区域 **加拿大（中部）`ca-central-1`**，打开 **Amazon Bedrock → Model access（模型访问）**，开通 **Amazon Nova Lite**。

### 第 2 步：部署云端部分（免 20 次交互问答）

不用在 `sam deploy --guided` 里一路狂敲回车，直接复制精简配置模板：

```bash
cd cloud
cp samconfig.toml.example samconfig.toml
```

编辑 `cloud/samconfig.toml`，填入你的 `AlertEmail`（**唯一必填项**）。建议顺手填上 `TelegramBotToken` 和 `TelegramChatId` 实现家庭群秒级看图，并按喜好选择 `WeeklyDigestTemplate`（`concise` 简洁版、`warm_family` 温暖家人版、`detailed_metrics` 详细数据版，或 `off` 关闭）。

然后一键部署：

```bash
sam build && sam deploy
```

> 记得点开 AWS 发到你邮箱的确认链接，邮件提醒才会生效。

部署完成后从 **Outputs（输出）** 记下：
- `EventsBucketName`
- `HomeDevicePutOnlyPolicyArn`
- `HeartbeatApiBaseUrl`（仅在设置了 `HeartbeatApiKey` 时需要）

<details>
<summary>全部可选云端参数一览（电话升级、Pushover、Twilio、Webhook、心跳）</summary>

| 分组 | 参数 | 说明 |
|---|---|---|
| 核心通知 | `AlertEmail` | **必填。** 接收提醒、离线通知和每周简报的邮箱。 |
| 核心通知 | `TelegramBotToken`、`TelegramChatId` | 家庭群秒发 3 张现场图 + 家人确认闭环通知。 |
| 核心通知 | `WebhookUrl` | 通用 JSON Webhook（兼容 Discord / Slack / 飞书 / 企业微信 / Home Assistant）。 |
| 核心通知 | `WeeklyDigestTemplate` | `concise`（默认）、`warm_family`、`detailed_metrics`、`off`，或 `artifacts/templates/weekly_digest/` 下的自定义模板名。 |
| 升级外呼 | `EscalationWaitSeconds`、`BackupEscalationWaitSeconds` | 主/备等待秒数（默认各 `120` 秒）。 |
| 升级外呼 | `VoiceProvider` | `aws`（默认）或 `twilio`。 |
| 升级外呼 | `EmergencyPhoneNumber`、`BackupEmergencyPhoneNumber` | 国际格式主/备电话，例如 `+19025551234`。 |
| 升级外呼 | `VoiceOriginationNumber` | AWS 语音呼出号码（`aws` 模式）。 |
| 升级外呼 | `TwilioAccountSid`、`TwilioAuthToken`、`TwilioFromNumber` | Twilio 凭证与呼出号码（`twilio` 模式）。 |
| 升级外呼 | `PushoverAppToken`、`PushoverUserKey`、`PushoverBackupUserKey` | 穿透静音模式的 Pushover 紧急推送。 |
| 离线监测 | `HeartbeatApiKey`、`HeartbeatTimeoutMinutes` | 填任意 24 位以上随机密钥即开启离线告警（默认失联 `60` 分钟）。 |

</details>

### 第 3 步：给小主机一把"只能上传"的钥匙

在 AWS 控制台里：
1. IAM → 用户 → 新建一个用户，比如 `openfallguard-home`。
2. 给它附加 ARN 为 `HomeDevicePutOnlyPolicyArn` 的策略（仅允许向 `events/*` 上传）。
3. 为这个用户创建访问密钥。

### 第 4 步：启动小主机

```bash
cd local
cp .env.example .env
# 编辑 local/.env，填好最上面 6 行必填项即可
docker build -t openfallguard-local .
docker run -d --restart unless-stopped --env-file .env openfallguard-local
```

不想用 Docker？可以 `cd local && pip install -r requirements.txt && python3 app.py`。

### 第 5 步：自行管理模板与 AI 参考图（`artifacts/` 目录）

所有提醒文案、每周健康简报模板和 AI 辅助识别图片都统一放在 [`artifacts/`](artifacts/README.md) 目录中：

- `artifacts/templates/alerts/`：告警邮件、语音外呼稿、离线与恢复文案模板。
- `artifacts/templates/weekly_digest/`：3 套内置每周健康简报模板（`concise.txt` 简洁版、`warm_family.txt` 温暖家人版、`detailed_metrics.txt` 详细数据版），也可以新增自己的模板。
- `artifacts/reference_images/`：把房间正常照片（如沙发、床、宠物）放进 `shared/` 或 `<device_id>/`（例如 `living-room-01/`），云端每次调用 AI 都会自动附带这些参考图。
- 在告警确认页点击 **“误报”** 并授权后，该误报图片会自动归档至云端 `artifacts/reference_images/false-positives/<device_id>/`，放入后续 AI 调用的 prompt 中持续减少同类误报。

一条命令同步到云端（**立即生效，无需重新部署**）：

```bash
./scripts/sync_artifacts.sh <EventsBucketName>
```

### 第 6 步：测试一下

```bash
aws s3 cp test.jpg s3://<EventsBucketName>/events/living-room-01/test.jpg
```

几秒内你会收到告警（Telegram / 邮件 / Webhook），或看到照片被立即删除（AI 判为非跌倒）。点开确认页测试 **“已确认”** 和 **“误报”** 两个按钮是否正常。

## 隐私

- 只有"可能有异常"时才会拍照上传，不会持续把视频传到云端。
- AI 判断不是跌倒的照片会**立刻全部删除**（包括连拍的所有帧）；其余事件照片 24 小时后自动删除。
- 只有在确认页明确点击 **“误报”** 并授权后，该截图才会被存入你私有桶的 `artifacts/reference_images/false-positives/`（你可随时删除）。
- 区域默认是 `ca-central-1`（加拿大蒙特利尔），满足加拿大数据驻留要求。
- 日志里不会出现照片、摄像头密码、电话号码、Webhook 地址、API 密钥或令牌。

## 已知局限

- 初筛依据是人体外框形状（"看起来扁"），摄像头角度特殊或被家具遮挡时可能漏报。
- 如果家里断网或停电，照片无法传到云端（开启离线心跳监测后，失联 60 分钟会收到提醒）。
- 它不能代替真实环境的测试：在依赖它之前，请先在自己家里试一试。

## 给开发者

```bash
python3 -m unittest discover -s tests -v
```

架构和代码规范见 [AGENTS.md](AGENTS.md)。
