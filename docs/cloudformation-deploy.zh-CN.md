# 通过 AWS CloudFormation 纯鼠标零命令行部署

[English](cloudformation-deploy.md) | **中文**

> **重要声明**：OpenFallGuard 仅作为辅助性居家安全原型，**不是医疗器械**，绝不能替代专业护理、人工看护或紧急电话（911）。

OpenFallGuard 的**云端部分**不需要安装 AWS CLI、AWS SAM CLI 或 Git，也不需要敲任何命令（之后启动家里的小主机仍需按指南运行几条命令）。只需要下载 1 个模板文件（`openfallguard-cloudformation.yaml`），在 AWS 网页控制台上传即可部署——支持**全球任意 AWS 区域**，并在删除堆栈时内置了自动清理逻辑。

## 第 1 步：下载单文件模板

点击直接下载最新正式版模板：[**`openfallguard-cloudformation.yaml`**](https://github.com/superafei/open-fall-guard/releases/latest/download/openfallguard-cloudformation.yaml)（每个正式版已自动将 `SourceRef` 锁定到对应发布标签）。

## 第 2 步：在 AWS 网页上传模板并创建

1. 浏览器登录 [AWS 管理控制台](https://console.aws.amazon.com/)。
2. 在**右上角区域选择器**选中 **`Canada (Central) ca-central-1`**（或你偏好的任意标准 AWS 区域）。
3. 在顶部搜索栏输入 **CloudFormation** 并点开。
4. 点击 **Create stack（创建堆栈）** → **With new resources (standard)**。
5. 在 *Specify template* 处选择 **Upload a template file（上传模板文件）** → 选中刚下载的 `openfallguard-cloudformation.yaml` → 点击 **Next**。

![上传 OpenFallGuard CloudFormation 模板](images/cfn-upload-template.png)

6. 填入 Stack name（例如 `open-fall-guard`）。
7. 在最顶部的 **1. Required Settings** 里，**只需要填这 2 格**：
   - **`AlertEmail`**：接收告警和每周健康简报的邮箱；
   - **`AdminPassword`**：你自己设定的强密码（用于登录后续的 `/admin/ai` 设置网页）。
   - *（下面其他参数全部保持默认即可，AI 模型、邮箱、Pushover 或电话升级都会在部署好之后的 `/admin/ai` 网页里可视化配置。）*

![只需填写 AlertEmail 与 AdminPassword 两项](images/cfn-parameters.png)

8. 连续点击 **Next** → **Next**。
9. 滚到确认页最底部，勾选 **全部权限确认复选框**（IAM 资源与 `CAPABILITY_AUTO_EXPAND`），点击 **Next / Submit（提交）**。

![勾选权限确认复选框并继续](images/cfn-acknowledge-submit.png)

## 第 3 步：去邮箱手动点一下订阅确认（记得看垃圾箱！）

点击 **Submit** 后不久，AWS 会给你的 `AlertEmail` 发一封标题为 **“AWS Notification - Subscription Confirmation”** 的确认邮件。

- **请立刻查看你的收件箱和垃圾箱（Spam / Junk）**，打开邮件并**手动点击 “Confirm subscription”**；
- 只有手动点过确认之后，AWS SNS 邮件提醒才会生效（即使你后面配置了自己的 SMTP，它也会继续作为自动兜底通道）。

<img src="images/sns-confirm-email.png" alt="AWS SNS 邮件订阅确认" width="480" />

## 第 4 步：查看 Outputs（输出）页

等堆栈状态变成绿色 **`CREATE_COMPLETE`** 后，切到 **Outputs** 标签页，里面只保留最精简的 5 项：

![CloudFormation Outputs 输出页](images/cfn-outputs.png)

- **`AdminAiConfigUrl`**：点开即可进入你的 `/admin/ai` 设置网页。
- **`EventsBucketName`**：家用小主机配置 `S3_BUCKET` 时要填的云端私有存储名。
- **`Step1`**：提醒检查收件箱**和垃圾箱（Spam / Junk）**并手动点击 *"Confirm subscription"*，激活后续告警与周报邮件（即使后续配了 SMTP，它也会作为自动兜底通道）。
- **`Step2`**：打开上面的 **`AdminAiConfigUrl`** 并用 `AdminPassword` 登录，配置 AI 模型、通知通道和 2 分钟升级方式。详见 [**通知与升级通道配置指南**](channels-setup.zh-CN.md)。
- **`Step3`**：直达已为你建好并绑好仅上传权限的小主机 IAM 账号页面。凭证不会放进 CloudFormation 输出或邮件中；点开后点击 **Create access key**，选择 **Other** → **Next** → **Create access key**，然后点击 **Download .csv file** 安全保存你的凭证，再按 [**家用小主机与摄像头配置指南**](home-box-setup.zh-CN.md) 配置到 `.env`。

![选择 Other 用途并点 Next](images/iam-create-credential-usecase.png)

![点击 Download .csv file 安全保存凭证](images/iam-retrieve-credential.png)

> **AWS 控制台小提醒（区域切换）**：AWS IAM 属于全局服务（Global）。从 IAM 页面切回 CloudFormation 时，控制台有时会自动跳回其他区域（例如美西）。回到 CloudFormation 时记得核对右上角区域是否仍是刚才建栈的区域。

## 后续一键更新到最新版（同样零命令行）

1. 打开 **CloudFormation** → 选中 `open-fall-guard` → 点击 **Update（更新）**；
2. 选择 **Use existing template（使用现有模板）** → 点击 **Next**；
3. 把 **`CodeSyncNonce`** 从 `1` 改成 `2`（或把 **`SourceRef`** 改成新的发布版本号）；
4. 点 **Next** → **Next** → 勾选确认框 → **Submit**，系统会自动从 GitHub 拉取最新代码和模板覆盖更新。

## 删除云端堆栈（内置自动清理）

如果将来不再使用 OpenFallGuard，需要移除云端资源：

1. 打开 **CloudFormation** → 选中 `open-fall-guard` → 点击 **Delete（删除）** 并确认；
2. 删除堆栈时，内置清理程序会尝试**清空云端照片存储空间**、**删除 `/admin/ai` 写入的 `/openfallguard/*` 配置和密钥**，并**清理你在小主机账号上生成的上传凭证**，随后移除其余云端资源；
3. 等待几分钟后，请在 CloudFormation 控制台确认堆栈已成功删除。
