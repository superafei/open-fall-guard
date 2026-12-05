# Zero-CLI AWS Deployment via CloudFormation (Point & Click)

**English** | [中文](cloudformation-deploy.zh-CN.md)

> **Disclaimer**: OpenFallGuard is an auxiliary home safety prototype only — **NOT a medical device**, and must never replace professional care or emergency services (911).

You do **not** need to install AWS CLI, AWS SAM CLI, Git, or type a single command to set up the **cloud part** of OpenFallGuard (starting your local home box later still takes a few commands). Everything on AWS runs inside the web console using one template file (`cloud/cloudformation.yaml`), works in **any AWS region**, and includes built-in cleanup when you delete the stack.

## Step 1. Download the single template file

Download [`cloud/cloudformation.yaml`](https://raw.githubusercontent.com/superafei/open-fall-guard/main/cloud/cloudformation.yaml) (right-click → *Save Link As...* → save as `cloudformation.yaml`).

## Step 2. Upload and create the stack in AWS Console

1. Sign in to the [AWS Management Console](https://console.aws.amazon.com/).
2. In the **top-right region selector**, choose **`Canada (Central) ca-central-1`** (or your preferred region).
3. Search for **CloudFormation** in the top search bar and open it.
4. Click **Create stack** → **With new resources (standard)**.
5. Under *Specify template*, choose **Upload a template file** → **Choose file** → select `cloudformation.yaml` → click **Next**.
6. Enter a Stack name (for example, `open-fall-guard`).
7. Under **1. Required Settings**, fill in **only these 2 fields**:
   - **`AlertEmail`**: your email address for fall alerts and weekly health digests.
   - **`AdminPassword`**: a strong password you choose to protect your `/admin/ai` Settings web page.
   - *(Leave all other fields at their defaults — you will configure your AI model, email/chat, and phone/Pushover escalation comfortably inside the `/admin/ai` web page later.)*
8. Click **Next** → **Next**.
9. At the bottom of the review page, check the **two acknowledgement boxes** (*IAM resources* and *CAPABILITY_AUTO_EXPAND*) and click **Submit**.

## Step 3. Confirm your email right away (check Spam / Junk too!)

Within ~15 seconds of clicking **Submit**, AWS sends a confirmation email titled **"AWS Notification - Subscription Confirmation"** to your `AlertEmail`.

- **Please check your Inbox AND your Spam / Junk folder**, open that email, and **manually click "Confirm subscription"**.
- If you click **Confirm subscription** while the stack is finishing (~2–3 minutes), OpenFallGuard will immediately detect that your email is confirmed and send you a follow-up **Welcome Email** containing your Settings link and next steps.

## Step 4. Check the Outputs tab

Once the stack status turns green (**`CREATE_COMPLETE`**), open the **Outputs** tab — you will see just 5 clean items:

- **`AdminAiConfigUrl`**: Direct link to your `/admin/ai` Settings web page.
- **`EventsBucketName`**: Your private cloud storage name (used in your home box configuration).
- **`Step1`**: Reminds you to check your Inbox **and Spam/Junk folder** and manually click *"Confirm subscription"* so future fall alerts and weekly digests arrive (also acts as your automatic fallback even if you later configure SMTP).
- **`Step2`**: Open **`AdminAiConfigUrl`** and sign in with your `AdminPassword` to choose your AI verification provider, alert email/chat channel, and 2-minute escalation method.
- **`Step3`**: Direct link to your pre-created upload-only home box account (permission already attached). Credentials are never placed into CloudFormation outputs or emails — open this link, click **Create** to generate your credential, save it securely, and configure it in `local/.env`.

## Updating to the latest version later (zero CLI)

1. Open **CloudFormation** → select your `open-fall-guard` stack → click **Update**.
2. Choose **Use existing template** → click **Next**.
3. Change **`CodeSyncNonce`** from `1` to `2` (or set **`SourceRef`** to a new release tag).
4. Click **Next** → **Next** → check the acknowledgement boxes → click **Submit**. Your cloud functions and templates will automatically refresh from GitHub.

## Deleting the Cloud Stack (Built-In Cleanup)

If you ever stop using OpenFallGuard and want to remove the cloud resources:

1. Open **CloudFormation** → select your `open-fall-guard` stack → click **Delete** → confirm **Delete**.
2. During stack deletion, OpenFallGuard's built-in cleanup attempts to **empty your private cloud storage**, **remove saved `/openfallguard/*` settings & secrets**, and **delete upload credentials on the home-box IAM account** before CloudFormation removes the remaining resources.
3. After a few minutes, check the CloudFormation console to confirm the stack was deleted successfully.
