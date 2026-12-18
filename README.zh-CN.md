# OpenFallGuard（家庭跌倒守护）

[English](README.md) | **中文**

> **重要声明**：OpenFallGuard 仅作为**辅助性居家安全原型**，**不是医疗器械**。它无法保证 100% 检出率或零漏报，**绝不能**替代专业医疗护理、人工照看或紧急救援电话（911）。

一套隐私优先、可自托管的**居家老人跌倒检测与分级升级告警系统**，采用 **本地 ONNX 初筛 + AWS Serverless 多模态 AI 复核** 的两阶段架构——旨在消除日常误报，云端按量费用仅约 **1–2 美元/月**。

---

## 架构与核心工程设计

```text
RTSP 家用摄像头（仅走局域网，在路由器封禁外网访问）
  │
  ▼  edge/（edge/python/ Docker 或原生 Python，或 edge/android/ 闲置安卓手机 —— ONNX yolov10n ~9 MB）
家庭端侧设备（Edge）──[可选 15 分钟心跳]──► API Gateway ──► HeartbeatFunction（EventBridge 15m 离线巡检 / 周日健康简报）
  │
  │  3 帧连拍（间隔 1.5s）：先传 *_1.jpeg、*_2.jpeg，最后传 *_3.jpg（精准触发 S3 一次）
  ▼
S3 EventsBucket（events/ 24h 自动过期）──► VerifyFunction（Bedrock / OpenAI 兼容 + 可选备用 AI 容灾）
                                             ├── 非跌倒 ──► 立刻删除全部 3 张图
                                             └── 确认跌倒 ──► DynamoDB（EventsTable）
                                                               ├── Channel 1：HTML 图文邮件（SMTP + SNS 兜底）/ Telegram / Webhook
                                                               ├── API Gateway ──► AckFunction（GET 查看 / POST 确认或标记误报）
                                                               └── Step Functions（等 120s + 120s）──► EscalateFunction
                                                                     （Twilio 电话 / AWS 语音 / Pushover 紧急推送 → 备用联系人）

ConfigFunction（/admin/ai）──► AWS SSM Parameter Store（Standard SecureString，$0/月，各 Lambda 60s 缓存热加载）
```

- **两阶段防误报漏斗**：本地仅 ~9 MB 的 ONNX 模型持续筛查局域网 RTSP 流（含 `DwellTracker` 防抖与 `artifacts/rules/local_screening.json` 分设备阈值）。视频流绝不出家门，仅在疑似倒地时上传连续 3 张抓拍，结合房间参考图由云端视觉大模型二次确认。
- **单次触发的多帧连拍协议**：前 2 帧以 `.jpeg` 上传，最后 1 帧以 `.jpg` 上传并携带 `burst-keys` 元数据，保证 S3 的 `.jpg` 触发器只在全部帧就绪后精准调用 `VerifyFunction` **一次**。
- **防扫描误触的确认闭环**：`GET /events/{id}` 严格只读（防止 Apple Mail / Gmail / Outlook 自动预加载链接悄悄取消急救电话），仅真人提交 `POST` 才变更状态：**已确认** 或 **误报**（授权后可自动归档到 `artifacts/reference_images/false-positives/` 持续改进后续 AI 判断）。
- **零闲置费用的热配置与主备容灾**：AI 供应商（`openai` 标准接口 / `bedrock` 及可选备用故障切换）、通知通道、等待时长和密钥统一由 `/admin/ai` 加密存入 **$0/月** 的 **SSM Parameter Store**，所有 Lambda 60 秒内热生效，无需重新部署。
- **零依赖离线单测**：所有 Lambda 与本地检测均通过可注入的 AWS/HTTP/SMTP 客户端解耦，仅靠 Python 标准库即可离线秒跑全部单元测试，无需 AWS 账号。

---

## 仓库目录结构

```text
open-fall-guard/
├── edge/
│   ├── python/                   # 端侧小主机程序（Linux / macOS / WSL / Docker，ONNX YOLOv10n、RTSP、3 帧连拍、心跳）
│   └── android/                  # 端侧闲置安卓手机 App（Kotlin + Compose、Media3 RTSP、ONNX Runtime、S3 SigV4）
├── cloud/
│   ├── template.yaml             # 核心 AWS SAM 模板（唯一事实源）
│   ├── cloudformation.yaml       # 由脚本自动生成的单文件 CloudFormation 发布模板（请勿手改）
│   ├── samconfig.toml.example    # 精简版 SAM 部署配置模板
│   └── src/
│       ├── verify/app.py         # S3 触发 → 参考图 + 3 帧 AI 校验（主备容灾）→ SMTP/SNS/Telegram/Webhook + SFN
│       ├── ack/app.py            # GET 多图确认页 / POST 确认或归档误报
│       ├── config/app.py         # 密码保护的 /admin/ai 配置台 → 读写 SSM SecureString + 一键测试
│       ├── escalate/app.py       # 两阶段主/备联系人升级（Twilio 电话、AWS 语音、Pushover、SNS 兜底）
│       └── heartbeat/app.py      # 设备心跳上报、15 分钟离线检测、周日健康简报 + 外部服务余额巡检
├── artifacts/                    # 可热更新的初筛规则、Prompt、告警/HTML 邮件/周报模板与房间参考图
├── scripts/
│   ├── build_cloudformation.py   # 将 cloud/template.yaml 编译打包为 cloud/cloudformation.yaml
│   ├── sync_artifacts.sh         # 将 artifacts/ 同步至 S3（无需重新部署 SAM）
│   └── eval_prompt.py            # 离线批量视觉 Prompt 准确率评测脚本
├── tests/                        # 离线单元测试（tests/cloud/* 与 tests/edge/*）
└── docs/                         # 面向终端用户的双语详细部署指南（CloudFormation、通知通道、小主机）
```

---

## 快速开始

### 1. 开发者与贡献者（克隆、测试、SAM 部署）

```bash
git clone https://github.com/superafei/open-fall-guard.git
cd open-fall-guard

# 运行全量离线单元测试（纯 Python 标准库，无需 AWS 凭证）
python3 -m unittest discover -s tests -v
```

- **无摄像头离线调试端侧检测**：
  ```bash
  cd edge/python
  ./start.sh --test-video sample_fall.mp4   # 加 --upload 可联动云端全链路，加 --save-dir /tmp/debug 可导出标注框
  ```
- **通过 AWS SAM CLI 部署云端**：
  ```bash
  cd cloud && cp samconfig.toml.example samconfig.toml   # 填写 AlertEmail 与 AdminPassword
  sam build && sam deploy
  ```
- **热同步 Prompt / 模板 / 参考图到 S3**：`./scripts/sync_artifacts.sh <EventsBucketName>`
- **修改 `cloud/template.yaml` 或 `cloud/src/` 后重新生成单文件 CloudFormation**：
  `python3 scripts/build_cloudformation.py && python3 scripts/build_cloudformation.py --check`
- **离线评估 Prompt 改动效果**：`python3 scripts/eval_prompt.py --help`

完整 SAM 参数表、模板同步校验规则与 PR 规范见 [**CONTRIBUTING.md**](CONTRIBUTING.md)；架构约定与编码规范见 [**AGENTS.md**](AGENTS.md)。

### 2. 直接部署使用（Release 成品，无需本地构建）

如果你只想直接部署运行最新稳定版，无需克隆代码或安装 SAM CLI：

1. **云端**：下载 [`openfallguard-cloudformation.yaml`](https://github.com/superafei/open-fall-guard/releases/latest/download/openfallguard-cloudformation.yaml)，在 **AWS CloudFormation → Create stack** 上传并填写 `AlertEmail` 与 `AdminPassword`，确认邮箱里的 SNS 订阅，再点击输出里的 `Step3` 链接创建小主机专用上传凭证。
2. **后台配置**：打开 CloudFormation **Outputs** 中的 `AdminAiConfigUrl`，配置视觉 AI 模型（OpenAI 兼容或 Bedrock）、Channel 1（SMTP 图文邮件 / SNS / Telegram）与 Channel 2（Twilio / AWS 电话 / Pushover 紧急推送），并用内置测试按钮即时验证。
3. **端侧设备（Edge）** *（支持 `edge/python/` 小主机/Docker，或使用闲置安卓手机运行 `edge/android/`，详见[安卓端指南](docs/android-edge-setup.zh-CN.md)）*：直接拉取多架构 GHCR 镜像（支持 `linux/amd64` 与 `linux/arm64`，已内置 ONNX 模型）：
   ```bash
   curl -fsSL https://raw.githubusercontent.com/superafei/open-fall-guard/main/edge/python/.env.example -o .env
   # 编辑 .env 填入 6 行必填项
   docker run -d --name openfallguard-edge --restart unless-stopped \
     --log-opt max-size=10m --log-opt max-file=3 --env-file .env \
     ghcr.io/superafei/open-fall-guard-local:latest
   ```

详细图文步骤、各通知通道申请方法与一键删栈清理说明见 [**docs/README.zh-CN.md**](docs/README.zh-CN.md)。

---

## 成本、隐私与已知局限

- **成本（约 1–2 美元/月）**：全按量计费 AWS 无服务器组件（Lambda / DynamoDB / S3 / Step Functions / EventBridge）+ `$0/月` SSM `SecureString`；单次 AI 校验不到 1 美分。可选升级项：Pushover 为一次性买断 App；Twilio / AWS 语音外呼需少量号码月租与按分钟通话费。
- **隐私底线**：RTSP 视频流仅在局域网流转；非跌倒照片立刻删除；已确认事件照片 24 小时自动过期；日志绝不输出 PII、密钥、手机号或摄像头密码。
- **已知局限**：云端告警依赖家中供电与宽带（建议启用 15 分钟心跳检测以在失联 60 分钟时报警）。正式依赖前请务必在真实家居环境中充分测试。

---

## 文档导航

| 文档 | 适用对象与内容 |
|---|---|
| [**CONTRIBUTING.md**](CONTRIBUTING.md) | 开发者环境、SAM CLI 部署、全量参数表、离线测试与 PR 指南 |
| [**AGENTS.md**](AGENTS.md) | 核心架构决策、编码规则、Git 提交规范与路线图 |
| [**docs/README.zh-CN.md**](docs/README.zh-CN.md) | 终端用户分步指南：[CloudFormation 部署](docs/cloudformation-deploy.zh-CN.md)、[通知与升级通道](docs/channels-setup.zh-CN.md)、[小主机与摄像头](docs/home-box-setup.zh-CN.md) |
| [**artifacts/README.zh-CN.md**](artifacts/README.zh-CN.md) | 自定义 Prompt、告警/HTML 邮件/周报模板、本地初筛阈值与 [房间参考图](artifacts/reference_images/README.zh-CN.md) |
| [**CHANGELOG.md**](CHANGELOG.md) | 变更日志与版本升级记录 |

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
