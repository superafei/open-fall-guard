# OpenFallGuard（家庭跌倒守护）

[English](README.md) | **中文**

> **重要声明**：本开源项目只是**辅助性的居家安全原型**，**不是医疗器械**。它不能保证 100% 识别，也不能保证不漏报，**绝不能**替代专业护理、人工看护或紧急电话（911）。

给独居（或白天独自在家）的老人用的 DIY 跌倒提醒系统，重点是：**不会被天天的误报打扰**。

## 它解决什么问题？

很多摄像头跌倒检测经常"狼来了"：老人躺在沙发上、弯腰捡东西、宠物趴在地上，都可能被误判成"跌倒"。误报多了，家人就会开始忽略提醒。

OpenFallGuard 用**两道筛选**：

1. **家里的小主机**上跑一个小程序，看着摄像头画面，只挑出"可能有人躺在地上"的瞬间。这一步便宜，在本地完成。
2. **云端 AI（Amazon Bedrock）** 再看一组**连续 3 张照片**（间隔 1.5 秒），能看出动作变化（包括慢慢滑倒、软倒），判断是否真的是跌倒。如果不是，3 张照片会**立刻全部删除**，不会打扰任何人。

如果确实是跌倒，你会收到一封带照片的邮件。如果 2 分钟内没人确认，系统会**升级提醒**（通过 AWS 或 Twilio 自动打电话，和/或发送可穿透静音模式的 **Pushover 紧急推送**）。如果再过 2 分钟仍然没人确认，系统会自动联系你的**备用家人联系人**。

系统还支持可选的**离线心跳监测**：如果家里小主机断电或断网超过 1 小时，你会收到离线邮件提醒。

## 工作原理

```text
 你的摄像头（Tapo / Reolink，路由器上已禁止它访问外网）
        |  通过家里局域网传视频
        v
 家里的小主机（树莓派 5 / 迷你电脑，跑一个 Docker 容器）
        |-- 每 15 分钟（可选）--> 上报心跳（失联超 60 分钟自动邮件提醒）
        |
        |  只有"可能有人躺在地上"持续 3 秒以上才会
        v   上传连续 3 张照片（间隔 1.5 秒）
 AWS 云端（无服务器，有事才计费）
   |
   +-- AI 判断连续 3 张照片
   |     +-- 不是跌倒  -->  3 张照片立刻全删，不发提醒
   |     +-- 真的跌倒  -->  发邮件（带照片和"我已看到"按钮）
   |                          |
   |         2 分钟内点按钮  -->  取消所有外呼
   |         没人点          -->  主联系人自动电话 / Pushover 紧急推送
   |                          |
   |         再过 2 分钟没人点 -->  备用联系人自动电话 / Pushover 紧急推送
```

为什么要点按钮，而不是"打开邮件就算确认"？因为 Apple Mail、Gmail、Outlook 会**自动打开邮件里的链接和图片**来做安全扫描。如果打开链接就取消电话，邮件机器人可能悄悄把真正的紧急呼叫取消掉。所以只有真人点击按钮才算确认——而且即使主联系人已经被呼叫，点按钮也能取消备用联系人的后续外呼。

## 你需要准备什么

| 准备项 | 说明 |
|---|---|
| 支持 **RTSP** 的家用摄像头 | Tapo、Reolink 都便宜好用。在摄像头 App 里开启 RTSP，并记下摄像头的局域网 IP。 |
| 一台 24 小时开机的**家用小主机** | 树莓派 5 或 N100 迷你电脑。 |
| 一个 **AWS 账号** | 后面会创建一个低权限的 IAM 用户。 |
| 小主机上装 **Docker** | 不想用 Docker 的话，装 Python 3.11 也行。 |
| 你自己电脑上装 **AWS CLI** 和 **AWS SAM CLI** | SAM CLI 是一个小的命令行工具，用来帮你一键部署云端部分，安装方法见下面。 |

### 在你的电脑上安装工具（只需一次）

- **AWS CLI**：<https://aws.amazon.com/cli/>
- **AWS SAM CLI**：<https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html>
  - Windows：`winget install Amazon.SAM-CLI`
  - macOS：`brew install aws-sam-cli`

装好后检查：`aws --version` 和 `sam --version`。

然后运行 `aws configure`，填入一个有部署权限的 IAM 用户的访问密钥（第一次尝试用管理员用户最省事）。

## 预计每月费用：约 1–2 美元

云端所有服务都是按用量计费，闲置时不收费（没有要一直开着的服务器）。

- 平时几乎免费：大多数月份落在 AWS 免费额度内，或只有几分钱。
- 每次摄像头触发提醒（3 张连续照片），AI 判断只花不到一分钱。
- **离线心跳监测**：每 15 分钟检查一次（每月约 2,880 次轻量 Lambda 调用），在 AWS 免费额度内基本为 0–0.01 美元/月。
- **备用联系人升级**：只在真正无人确认的跌倒时多出 3 次 Step Functions 状态转换，基本免费。
- **可选自动电话（AWS 或 Twilio）**：自动打电话需要一个 AWS 语音号码或 Twilio 号码，通常有**少量月租**加按分钟计的通话费，请以所在地区的官方最新价格为准。
- **可选 Pushover 紧急推送**：省去电话号码月租的低成本方案（Pushover 仅需一次性的低价 App 买断费用），可在 iOS / Android 上**穿透静音和勿扰模式**响铃。
- 如果电话和 Pushover 都不配置，系统会改发一封紧急的二次邮件。

> 小贴士：在 AWS 里设置一个预算提醒（比如每月 5 美元），这样永远不会有意外账单。

## 快速开始

### 第 1 步：开通 AI 模型

在 AWS 控制台切换到区域 **加拿大（中部）`ca-central-1`**，打开 **Amazon Bedrock → Model access（模型访问）**，开通 **Amazon Nova Lite**。

### 第 2 步：部署云端部分（约 10 分钟）

```bash
cd cloud
sam build
sam deploy --guided
```

向导会问几个问题。只有 `AlertEmail` 是必填项，其余均为可选项（直接回车用默认值即可）：

| 问题 | 怎么填 |
|---|---|
| `AlertEmail` | 接收跌倒提醒和离线通知的邮箱。**AWS 会发一封确认邮件给你，必须点里面的确认链接**，否则收不到提醒。 |
| `EscalationWaitSeconds` | 等多久才通知主联系人（默认 `120` 秒）。 |
| `BackupEscalationWaitSeconds` | 主联系人升级后再等多久通知备用联系人（默认 `120` 秒）。 |
| `VoiceProvider` | 语音外呼通道：`aws`（默认，AWS End User Messaging Voice）或 `twilio`（Twilio Voice）。 |
| `EmergencyPhoneNumber`、`BackupEmergencyPhoneNumber` | **可选。** 主联系人和备用联系人的国际格式电话号码，例如 `+19025551234`。 |
| `VoiceOriginationNumber` | **可选（`aws` 模式）。** 你的 AWS 语音呼出号码。 |
| `TwilioAccountSid`、`TwilioAuthToken`、`TwilioFromNumber` | **可选（`twilio` 模式）。** 你的 Twilio 凭证与呼出号码。 |
| `PushoverAppToken`、`PushoverUserKey`、`PushoverBackupUserKey` | **可选。** Pushover 紧急推送凭证（支持主联系人和可选备用联系人，可穿透静音模式）。 |
| `HeartbeatApiKey`、`HeartbeatTimeoutMinutes` | **可选。** 自定义一段随机密钥（建议 24 位以上）即可开启小主机离线监测（默认失联 `60` 分钟报警）；留空则关闭。 |

部署完成后会打印 **Outputs（输出）**，请记下：

- `EventsBucketName`：存照片的桶名
- `HomeDevicePutOnlyPolicyArn`：给小主机用的一条权限策略
- `HeartbeatApiBaseUrl`：（仅在你设置了 `HeartbeatApiKey` 时需要）

### 第 3 步：给小主机一把"只能上传"的钥匙

小主机在 AWS IAM 里应该**只能做一件事**：上传照片。在 AWS 控制台里：

1. IAM → 用户 → 新建一个用户，比如 `openfallguard-home`。
2. 给它附加 ARN 为 `HomeDevicePutOnlyPolicyArn` 的策略。
3. 为这个用户创建访问密钥。

即使小主机被偷了，这把钥匙也读不了、删不了任何东西。

### 第 4 步：启动小主机

在小主机上创建文件 `local/.env`：

```bash
RTSP_URL=rtsp://摄像头用户名:摄像头密码@192.168.1.50:554/stream1
S3_BUCKET=<第 2 步得到的 EventsBucketName>
DEVICE_ID=living-room-01
AWS_REGION=ca-central-1
AWS_ACCESS_KEY_ID=<第 3 步得到的>
AWS_SECRET_ACCESS_KEY=<第 3 步得到的>

# 可选：开启离线心跳监测（每 15 分钟上报一次）
HEARTBEAT_API_BASE_URL=<第 2 步得到的 HeartbeatApiBaseUrl>
HEARTBEAT_API_KEY=<你在第 2 步填写的 HeartbeatApiKey>
```

然后运行：

```bash
cd local
docker build -t openfallguard-local .
docker run -d --restart unless-stopped --env-file .env openfallguard-local
```

不想用 Docker？可以 `cd local && pip install -r requirements.txt && python3 app.py`（先在终端里设好同样的环境变量）。

可选调整（加到 `.env` 里）：

- `BURST_FRAMES`：每次提醒上传的连拍张数（默认 `3`；设为 `1` 可切回单张模式）
- `BURST_INTERVAL_SECONDS`：连拍间隔秒数（默认 `1.5`）
- `DWELL_SECONDS`：人要躺多久才触发上传（默认 `3` 秒）
- `COOLDOWN_SECONDS`：两次上传的最短间隔（默认 `30` 秒）
- `ASPECT_RATIO_THRESHOLD`：人看起来要多"扁"（默认 `1.15`）
- `HEARTBEAT_INTERVAL_SECONDS`：心跳上报间隔秒数（默认 `900`，即 15 分钟）

### 第 5 步：测试一下

用你自己平时的管理员账号，往桶里上传一张"人躺在地上"的照片（不要用小主机的钥匙）：

```bash
aws s3 cp test.jpg s3://<EventsBucketName>/events/living-room-01/test.jpg
```

几秒内，你应该会收到提醒邮件（AI 认为是跌倒），或者照片从桶里消失（AI 认为不是跌倒）。再用邮件里的按钮试一下"取消电话"页面是否正常。

## 让 AI 更准（可选）

你可以告诉 AI 每个房间的情况，减少误判，比如"床在左边，小狗睡在地毯上"。在 DynamoDB 的 `DevicesTable` 表里添加一条记录（AWS 控制台 → DynamoDB → 表 → 浏览项目）：

| 字段 | 示例 |
|---|---|
| `device_id`（要和 `DEVICE_ID` 一致） | `living-room-01` |
| `room_name` | `客厅` |
| `home_context_note` | `沙发在右边，一只小狗经常趴在地上。` |
| `reference_image_keys` | 最多 3 张房间正常状态的照片，例如 `references/living-room-normal.jpg`（把照片上传到桶的 `references/` 目录下） |

## 隐私

- 只有"可能有异常"时才会拍照上传，不会持续把视频传到云端。
- AI 判断不是跌倒的照片会**立刻全部删除**（包括连拍的所有帧）；其余照片 24 小时后自动删除。
- 区域默认是 `ca-central-1`（加拿大蒙特利尔），满足加拿大数据驻留要求。
- 日志里不会出现照片、摄像头密码、电话号码、API 密钥或令牌。

## 已知局限

- 初筛依据是人体外框形状（"看起来扁"），摄像头角度特殊或被家具遮挡时可能漏报。
- 如果家里断网或停电，照片无法传到云端（开启离线心跳监测后，失联 60 分钟会收到邮件提醒）。
- 它不能代替真实环境的测试：在依赖它之前，请先在自己家里试一试。

## 给开发者

```bash
python3 -m unittest discover -s tests -v
```

架构和代码规范见 [AGENTS.md](AGENTS.md)。
