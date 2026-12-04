# OpenFallGuard Artifacts（模板与 AI 参考图目录）

[English](README.md) | **中文**

这个目录把**提醒文案模板**、**SMTP 富文本 HTML 邮件模板**、**每周健康简报模板**、**AI 提示词**和**AI 识别参考图**独立出来，方便你按自家习惯自行编辑和管理，无需改代码。

## 目录结构

```text
artifacts/
├── rules/
│   └── local_screening.json            # 本地小主机初筛规则阈值（全局默认 + 按房间覆盖）
├── templates/
│   ├── prompts/                        # 云端 AI 校验提示词（可热更新，无需重新部署）
│   │   └── verify_system.txt           # 跌倒识别 System Prompt（必须保留 JSON 输出格式要求）
│   ├── alerts/                         # 各类纯文本告警与语音/通知文案模板
│   │   ├── fall_alert.txt              # 首次跌倒提醒（AWS SNS / Telegram / Webhook）
│   │   ├── escalation_voice.txt        # 电话语音播报稿（AWS Voice / Twilio）
│   │   ├── escalation_fallback.txt     # 未配置电话/Pushover 时的紧急兜底邮件
│   │   ├── offline_alert.txt           # 家用小主机离线提醒
│   │   └── recovery_alert.txt          # 家用小主机恢复上线提醒
│   ├── emails/                         # 富文本 HTML 邮件模板（配置 SMTP 后自动使用）
│   │   ├── fall_alert.html             # 跌倒告警卡片（默认通过 CID 内嵌现场照片）
│   │   ├── escalation_fallback.html    # 超时未确认的紧急兜底 HTML 邮件
│   │   ├── offline_alert.html          # 家用小主机离线 HTML 邮件
│   │   ├── recovery_alert.html         # 家用小主机恢复上线 HTML 邮件
│   │   └── weekly_digest.html          # 带状态色块的每周健康简报 HTML 邮件
│   └── weekly_digest/                  # 每周健康简报纯文本模板（多套可选）
│       ├── concise.txt                 # 简洁版（默认）
│       ├── warm_family.txt             # 温暖家人版
│       └── detailed_metrics.txt        # 详细数据版
└── reference_images/                   # AI 辅助识别参考图（每次调用 OpenAI / Bedrock 自动附带）
    ├── shared/                         # 通用参考图（所有摄像头共用，例如宠物、地毯）
    ├── <device_id>/                    # 指定房间参考图，例如 living-room-01/
    └── false-positives/<device_id>/    # 确认页点“误报”并授权后自动归档到这里
```

> 参考图放置建议详见 [reference_images/README.zh-CN.md](reference_images/README.zh-CN.md)。

## 同步到云端（一条命令）

修改任意模板，或往 `reference_images/` 放入房间正常照片后，执行：

- **macOS / Linux**：
  ```bash
  ./scripts/sync_artifacts.sh <你的 EventsBucketName>
  ```
- **Windows（PowerShell）**：
  ```powershell
  aws s3 sync artifacts s3://<你的 EventsBucketName>/artifacts --region ca-central-1 --exclude "*README*.md"
  ```

云端 Lambda 会优先读取 S3 中 `artifacts/` 下的自定义文件，**立即生效，无需重新 `sam deploy`**；如果还没同步过，则自动回退到内置默认模板。

## 切换每周健康简报模板

直接在 **`/admin/ai`** 设置页的 **第 3 节（Weekly Health Digest）** 下拉框中切换即可（也可在部署参数中设置 `WeeklyDigestTemplate`，不含 `.txt`）：

- `concise`（默认）：简洁版
- `warm_family`：温暖家人版
- `detailed_metrics`：详细数据版
- `off`：关闭每周健康简报
- 或你自己新建的任意模板名（例如在 `artifacts/templates/weekly_digest/my_style.txt` 创建后设为 `my_style`）
