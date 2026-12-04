# 通过 AWS CloudFormation 纯鼠标零命令行部署

[English](cloudformation-deploy.md) | **中文**

> **重要声明**：OpenFallGuard 仅作为辅助性居家安全原型，**不是医疗器械**，绝不能替代专业护理、人工看护或紧急电话（911）。

整个云端部署**不需要安装 AWS CLI、AWS SAM CLI 或 Git，也不需要敲任何一行命令**。只需要下载 1 个模板文件（`cloud/cloudformation.yaml`），在 AWS 网页控制台里点几下鼠标即可完成部署——支持**全球任意 AWS 区域**，而且将来不想用时支持在网页里**点一下 Delete 一键彻底清空所有资源**。

## 第 1 步：下载单文件模板

右键另存为下载 [`cloud/cloudformation.yaml`](https://raw.githubusercontent.com/superafei/open-fall-guard/main/cloud/cloudformation.yaml)（保存为 `cloudformation.yaml`）。

## 第 2 步：在 AWS 网页上传模板并创建

1. 浏览器登录 [AWS 管理控制台](https://console.aws.amazon.com/)。
2. 在**右上角区域选择器**选中 **`Canada (Central) ca-central-1`**（或你偏好的任意区域）。
3. 在顶部搜索栏输入 **CloudFormation** 并点开。
4. 点击 **Create stack（创建堆栈）** → **With new resources (standard)**。
5. 在 *Specify template* 处选择 **Upload a template file（上传模板文件）** → 选中刚下载的 `cloudformation.yaml` → 点击 **Next**。
6. 填入 Stack name（例如 `open-fall-guard`）。
7. 在最顶部的 **1. Required Settings** 里，**只需要填这 2 格**：
   - **`AlertEmail`**：接收告警和每周健康简报的邮箱；
   - **`AdminPassword`**：你自己设定的强密码（用于登录后续的 `/admin/ai` 设置网页）。
   - *（下面其他参数全部保持默认即可，AI 模型、邮箱、Pushover 或电话升级都会在部署好之后的 `/admin/ai` 网页里可视化配置。）*
8. 连续点击 **Next** → **Next**。
9. 滚到确认页最底部，勾选 **两个权限确认复选框**（IAM 资源与 `CAPABILITY_AUTO_EXPAND`），点击 **Submit（提交）**。

## 第 3 步：去邮箱手动点一下订阅确认（记得看垃圾箱！）

点击 **Submit** 后大约 15 秒，AWS 会给你的 `AlertEmail` 发一封标题为 **“AWS Notification - Subscription Confirmation”** 的确认邮件。

- **请立刻查看你的收件箱和垃圾箱（Spam / Junk）**，打开邮件并**手动点击 “Confirm subscription”**；
- 只有你显性点过确认之后，才能收到后续的告警邮件和部署完成欢迎邮件（如果在建栈这 2–3 分钟内就点完确认，建栈结束瞬间就能直接收到带配置指引的欢迎邮件）。

## 第 4 步：查看 Outputs（输出）页

等堆栈状态变成绿色 **`CREATE_COMPLETE`** 后，切到 **Outputs** 标签页：

- **`Step1CheckEmailFirst`** 与 **`Step2EmailConfirmationStatus`**：会明确提醒你检查收件箱/垃圾箱，并直接显示实时确认状态——**`CONFIRMED`**（已确认，欢迎邮件已发）或 **`PENDING`**（尚未确认，请先去邮箱点确认链接）。
- **`AdminAiConfigUrl`**：点开它并用刚才设的 `AdminPassword` 登录，即可配置 AI 模型、通知通道和升级方式。
- **`Step3HomeBoxCredentialNote`**：说明如何在 AWS IAM 网页里为家用小主机创建专属上传账号、绑定 **`HomeDevicePutOnlyPolicyArn`** 并自己保存好该 **credential**（我们刻意不以明文形式帮你传递或保存该 credential，更安全）。

## 后续一键更新到最新版（同样零命令行）

1. 打开 **CloudFormation** → 选中 `open-fall-guard` → 点击 **Update（更新）**；
2. 选择 **Use existing template（使用现有模板）** → 点击 **Next**；
3. 把 **`CodeSyncNonce`** 从 `1` 改成 `2`（或把 **`SourceRef`** 改成新的发布版本号）；
4. 点 **Next** → **Next** → 勾选确认框 → **Submit**，系统会自动从 GitHub 拉取最新代码和模板覆盖更新。

## 一键彻底销毁所有资源（不想用时点一下就清零）

如果将来不再使用，想彻底清掉所有云端资源、杜绝任何残留或费用：

1. 打开 **CloudFormation** → 选中 `open-fall-guard` → 点击 **Delete（删除）** 并确认；
2. 模板内置的清理程序会在删栈时**自动清空你的云端照片存储空间**，并**删除 `/admin/ai` 运行时写入的所有 `/openfallguard/*` 配置和密钥**，随后 CloudFormation 一次性把全部云端资源彻底删干净（不会出现“存储非空删不掉”的报错，也没有孤儿配置残留）。
3. *（如果你之前在 IAM 网页手动创建过小主机上传账号 `openfallguard-home`，顺手去 IAM 网页把它也删掉即可。）*
