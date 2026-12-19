# OpenFallGuard 文档中心（Docs）

[English](README.md) | **中文**

> **重要声明**：OpenFallGuard 仅作为辅助性居家安全原型，**不是医疗器械**，绝不能替代专业护理、人工看护或紧急电话（911）。

这里汇总面向部署与日常使用的手把手操作指南（How-To）。

## 操作指南

| 指南 | 内容说明 |
|---|---|
| [通过 AWS CloudFormation 网页部署云端](cloudformation-deploy.zh-CN.md) | 在 AWS 网页控制台上传 1 个正式版模板（`openfallguard-cloudformation.yaml`）即可完成云端部署——云端无需命令行、全球任意区域可用，删除堆栈时内置自动清理逻辑。 |
| [通知与升级通道配置指南](channels-setup.zh-CN.md) | 手把手配置 Gmail / 163 / QQ / iCloud 富文本 SMTP 邮件、AWS SNS 兜底订阅、Telegram 家庭群、Twilio Voice 自动电话（含北美号码与试用/付费说明）、Pushover 紧急推送与 AWS 语音外呼。 |
| [端侧小主机（Edge Python / Docker）与 RTSP 摄像头配置指南](home-box-setup.zh-CN.md) | Tapo / Reolink 摄像头开启 RTSP 与路由器断外网、直接拉取 GHCR 预构建双架构 Docker 镜像（或 `edge/python/start.sh`）、无摄像头本地视频测试与常见问题排查。 |
| [闲置安卓手机端侧部署与 Phase 0 快速验证指南](android-edge-setup.zh-CN.md) | 用淘汰的闲置安卓手机（`edge/android/`）替代树莓派 / N100 小主机——Phase 0 快速验证清单、国产/OEM 后台保活与 80% 充电保护、一键粘贴 `.env` 配置指南。 |

## 相关参考文档

- [项目主页 README](../README.zh-CN.md) — 架构原理、预计月费（约 1–2 美元）与快速开始。
- [Artifacts 资源目录说明](../artifacts/README.zh-CN.md) — 自定义 AI 提示词、告警/富文本 HTML 邮件模板、每周健康简报、本地初筛规则（`artifacts/rules/local_screening.json`）与参考图。
- [AI 参考图放置指南](../artifacts/reference_images/README.zh-CN.md) — 如何为每个房间添加基准图与管理误报反馈图。
- [贡献者指南 CONTRIBUTING](../CONTRIBUTING.md) — 开发者环境、SAM CLI 部署、单元测试与 PR 规范。
- [变更记录 CHANGELOG](../CHANGELOG.md) — 近期功能更新与升级说明。
