# 通知与升级通道配置指南

[English](channels-setup.md) | **中文**

> **重要声明**：OpenFallGuard 仅作为辅助性居家安全原型，**不是医疗器械**，绝不能替代专业护理、人工看护或紧急电话（911）。

所有通知渠道与 2 分钟升级方式都在你的 **`/admin/ai`** 设置页（CloudFormation `Outputs` 中的 `AdminAiConfigUrl`）内可视化配置。所有密钥加密存储在 **AWS SSM Parameter Store（标准层，0 美元/月）**，保存后 60 秒内自动生效，无需重新部署。

<img src="images/admin-ai-channels.png" alt="OpenFallGuard Channels 通知与升级通道设置页" width="680" />

---

## Channel 1 — 即时初报通道（确认跌倒后立刻触发）

三选一作为首选即时提醒通道：

### 方式 A：纯文本邮件（AWS SNS — 默认）
- 使用部署 CloudFormation 时填写的 `AlertEmail`，零额外配置。
- **必做步骤**：打开邮箱的**收件箱和垃圾箱（Spam / Junk）**，找到 *"AWS Notification - Subscription Confirmation"* 邮件并手动点击 **Confirm subscription**。
- **强烈建议**：即使你下面配置了自己的 SMTP 或 Telegram，也务必先点一次 AWS SNS 确认订阅——当 SMTP 服务器偶发故障时，系统会自动回退到 AWS SNS 兜底发信。

### 方式 B：带现场内嵌照片的富文本 HTML 邮件（SMTP 服务器）
通过你自己的邮箱发送排版清晰、内嵌现场抓拍照片的告警卡片和彩色每周健康简报。

1. 在 `/admin/ai` → **2. Channels** → **Channel 1** 下拉选择 **Rich HTML Email (SMTP Server)**。
2. 在 **SMTP Host** 中选择你的邮箱服务商（会自动匹配端口）：
   - **Gmail（`smtp.gmail.com`，端口 `465`）**：先开启 Google 账号两步验证，然后前往 **Google 账号 → 安全性 → 应用专用密码（App passwords）** 生成 16 位应用密码填入（不要填普通登录密码）。
   - **163 邮箱（`smtp.163.com`，端口 `465`）**：网页版登录 → **设置 → POP3/SMTP/IMAP** → 开启 **IMAP/SMTP 服务**，复制生成的**授权码**。注意 **From Email** 留空或与 163 邮箱用户名保持完全一致。
   - **QQ 邮箱（`smtp.qq.com`，端口 `465`）**：网页版登录 → **设置 → 账户 → POP3/IMAP/SMTP** → 开启 **IMAP/SMTP 服务** 并获取 16 位**授权码**。注意 **From Email** 留空或与 QQ 邮箱用户名一致。
   - **iCloud（`smtp.mail.me.com`，端口 `587`）**：前往 [account.apple.com](https://account.apple.com/) → **App 专用密码** 生成一个密码。
   - **Yahoo（`smtp.mail.yahoo.com`，端口 `465`）/ Fastmail（`smtp.fastmail.com`，端口 `465`）/ 自定义 SMTP**：在对应邮箱安全设置中生成应用密码/授权码即可。
3. **Recipient Email(s)**：留空默认发给 `AlertEmail`，也可以用英文逗号分隔填多个家人的邮箱。
4. 点击 **Save** 保存，然后点击下方 **Send Test Rich HTML Email** 立即实测。

<img src="images/hero-alert-email.jpg" alt="手机收到的富文本 HTML 跌倒告警邮件效果" width="340" />

### 方式 C：即时聊天提醒（Telegram 家庭群）
将连续 3 张现场抓拍直发到 Telegram 家庭群，并附带确认按钮和家人处理后的闭环通知。

1. 打开 Telegram 搜索 **`@BotFather`**，发送 `/newbot` 按提示创建机器人，复制 **Bot Token**。
2. 建一个家庭群，把刚建好的机器人拉进群。
3. 在群里随便发一句话（例如 `hello`）。
4. 浏览器打开 `https://api.telegram.org/bot<你的BOT_TOKEN>/getUpdates`，找到 `"chat":{"id":-100...}`，其中带负号 `-` 的数字就是 **Telegram Chat / Family Group ID**。
5. 将两项填入 `/admin/ai` 并点击 **Save**。
6. *（可选）* 还可同时填写 **Generic Webhook URL**（兼容 Discord / Slack / 飞书 / 企业微信 / Home Assistant）。

---

## Channel 2 — 升级强提醒通道（2 分钟无人确认后触发）

如果 2 分钟内没有人在确认页点击 **已确认（Confirm）** 或 **误报（False Positive）**，系统会通过你在 Channel 2 选择的唯一方式强提醒（单选互斥，避免重复花钱）：

<!-- SCREENSHOT: docs/images/ack-confirm-page.png -->

### 方式 A：自动语音电话 — Twilio Voice *（加拿大 / 北美最推荐）*
先呼叫主联系人电话，若再过 2 分钟仍无人确认，自动呼叫备用联系人电话。

1. 前往 [twilio.com](https://www.twilio.com/) 注册账号。
2. **试用账号（Trial）与正式付费版的区别**：
   - **试用账号**只能拨打你在控制台手动验证过的手机号（**Verified Caller IDs**），接通前会播放 Twilio 试用语音提示，且会限制自定义播报内容（OpenFallGuard 已内置降级兼容，保证测试电话能打通，每周健康简报也会提醒你当前处于 Trial 模式）。
   - **正式居家守护使用**时，建议升级为按量付费账号（充值约 20 美元即可用很久；加拿大/美国号码月租约 1.15 美元，只有真触发紧急呼叫时才按约 0.014 美元/分钟计费）。
3. 在 **Twilio 控制台 → Phone Numbers → Buy a number** 购买一个支持 **Voice** 的加拿大或美国号码（例如 `+14165550100`）。
4. 在 **Twilio 控制台首页** 复制：
   - **Account SID**（以 `AC...` 开头）
   - **Auth Token**
5. 在 `/admin/ai` → **Channel 2** 选择 **Phone Call — Twilio Voice**，按国际格式（E.164，带国家码如 `+19025551234`，不含空格和横杠）填入：
   - **Primary Phone** 与可选的 **Backup Phone**
   - **Twilio From Number**（你刚购买的呼出号码）
   - **Twilio Account SID** 与 **Twilio Auth Token**
6. 点击 **Save**，再点击下方的 **Place Test Twilio Voice Call**，几秒内手机就会响铃验证！

### 方式 B：Pushover 紧急推送 *（可穿透手机静音 / 勿扰模式）*
如果不想每月租电话号码，Pushover 是一次性低价买断 App（按 iOS / Android 平台买断，无月租），非常省心。

> **手机系统提醒**：Pushover 紧急推送（`priority=2`）在 **iOS**（在 iOS 设置 → 通知 → Pushover 中开启 *重要警告 / Critical Alerts*）以及**带 Google Play 推送（FCM）的海外安卓手机**上非常可靠；若家人使用的是**无 Google 推送服务的国产安卓系统**，后台保活容易被杀，更建议改用 **Twilio 语音电话**。

1. 手机安装 **Pushover** App 并在 [pushover.net](https://pushover.net/) 注册登录。
2. 在网页控制台复制 **Your User Key**（如有备用联系人也可填对方的 User Key）。
3. 向下滚动到 **Your Applications** → 点击 **Create an Application/API Token**，名称填 `OpenFallGuard`，复制生成的 **API Token/Key**（即 `Pushover App Token`）。
4. 在 `/admin/ai` → **Channel 2** 选择 **Pushover Emergency**，粘贴 App Token 和 User Key。
   - 默认会勾选 **`Also send the Pushover Normal Alert in Channel 1`**：零额外费用，在第一阶段即时提醒时也会同步发一条带现场照片的普通级 Pushover 推送。
5. 点击 **Save**，再点击 **Send Test Pushover Emergency Alert**（收到响铃后在 Pushover App 里点 **Acknowledge** 停止重复提醒）。

### 方式 C：自动语音电话 — AWS End User Messaging Voice
如果希望语音外呼完全留在 AWS 体系内：
1. 在 **AWS End User Messaging** 控制台申请一个支持语音的 Long Code 号码（支持美东 `us-east-1`、美西 `us-west-2`、加拿大 `ca-central-1` 等区域）。
2. 在 `/admin/ai` → **Channel 2** 选择 **Phone Call — AWS End User Messaging Voice**，填入国际格式的主/备手机号与 AWS 呼出号码。

---

## 配置完成自测清单

在 `/admin/ai` 保存设置后：
1. 点击页面底部的实时测试按钮（**Send Test Rich HTML Email** / **Send Test Pushover Emergency Alert** / **Place Test Twilio Voice Call**）；
2. 确认手机或邮箱顺利收到提醒；
3. 继续阅读 [**家用小主机与摄像头配置指南**](home-box-setup.zh-CN.md) 接入摄像头！
