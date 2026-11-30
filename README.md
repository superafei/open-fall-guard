# OpenFallGuard

**English** | [中文](README.zh-CN.md)

> **IMPORTANT DISCLAIMER**: This open-source project is an **auxiliary home safety prototype**, **NOT a medical device**. It cannot guarantee 100% detection accuracy or zero missed alerts, and must **never** replace professional medical care, human supervision, or emergency services (911).

A DIY fall alert for an elderly family member living at home, built so you are **not woken up by false alarms**.

## What problem does this solve?

Camera-based fall detectors often cry wolf: a person lying on the sofa, bending down, or a pet on the floor can all look like a "fall". After a few weeks of false alarms, families start ignoring them.

OpenFallGuard uses **two passes**:

1. **A small program on a mini PC at home** watches your camera and only picks out "someone might be lying on the floor". This is cheap and runs locally.
2. **Cloud AI (Amazon Bedrock)** then looks at that one photo and decides if it is a real fall. If not, the photo is **deleted immediately** and nobody is bothered.

If it *is* a real fall, you get an email with a photo. If nobody confirms within 2 minutes, the system **phones you**.

## How it works

```text
 Your camera (Tapo / Reolink, internet blocked at the router)
        |  video over your home network
        v
 Home box (Raspberry Pi 5 / mini PC, runs one Docker container)
        |  only when "someone may be on the floor" for 3+ seconds
        v   uploads ONE photo
 AWS (serverless, you pay only when something happens)
   |
   +-- AI checks the photo
   |     +-- Not a fall  -->  photo deleted, no alert
   |     +-- Real fall   -->  email with photo + "I've seen it" button
   |                               |
   |             you press the button within 2 min  -->  call cancelled
   |             nobody presses it                  -->  automatic phone call
```

Why a button instead of "opened the email = confirmed"? Apple Mail, Gmail and Outlook **automatically open links and images** to scan them. If opening the link cancelled the call, an email robot could silently cancel a real emergency. So only an actual button press counts.

## What you need

| Item | Notes |
|---|---|
| A home camera with **RTSP** support | Tapo / Reolink are popular and cheap. Enable RTSP in the camera app and note the camera's local IP address. |
| An always-on **home box** | Raspberry Pi 5 or a small N100 mini PC. |
| An **AWS account** | You will create a low-privilege IAM user (see below). |
| **Docker** on the home box | Or Python 3.11 if you prefer not to use Docker. |
| **AWS CLI** and **AWS SAM CLI** on your laptop | SAM CLI is a small command-line tool that deploys the cloud part for you. See installation below. |

### Install the tools on your laptop (one time)

- **AWS CLI**: <https://aws.amazon.com/cli/>
- **AWS SAM CLI**: <https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html>
  - Windows: `winget install Amazon.SAM-CLI`
  - macOS: `brew install aws-sam-cli`

Check they work: `aws --version` and `sam --version`.

Then run `aws configure` and enter the access key of an IAM user that is allowed to deploy (an admin user is the simplest for a first try).

## Expected monthly cost: about US$1–2

Everything in the cloud is pay-per-use, and nothing is billed while idle (no servers to run).

- Normal days: almost free. Most months fall inside AWS free tiers or cost a few cents.
- Each camera alert costs a fraction of a cent for the AI check.
- **Optional**: automatic phone calls need an AWS voice phone number, which usually has a **small monthly rental fee** plus a per-minute call fee. Prices and availability depend on your region, so please check the current AWS pricing page. If you skip it, the system sends an urgent second email instead of calling.

> Tip: set an AWS Budget alert (for example, US$5/month) so you are never surprised.

## Quickstart

### Step 1. Turn on the AI model

In the AWS console, switch to region **Canada (Central) `ca-central-1`**, open **Amazon Bedrock → Model access**, and enable **Amazon Nova Lite**.

### Step 2. Deploy the cloud part (about 10 minutes)

```bash
cd cloud
sam build
sam deploy --guided
```

The wizard asks a few questions. The important ones:

| Question | What to enter |
|---|---|
| `AlertEmail` | The email that should receive alerts. **AWS will email you a confirmation link; you must click it**, otherwise no alerts arrive. |
| `EscalationWaitSeconds` | How long to wait before phoning (default `120` seconds). |
| `EmergencyPhoneNumber`, `VoiceOriginationNumber` | **Optional.** Phone numbers in international format, e.g. `+19025551234`. Leave blank to use email only. |

When it finishes it prints **Outputs**. Write down:

- `EventsBucketName`: the name of your photo bucket
- `HomeDevicePutOnlyPolicyArn`: a permission the home box will use

### Step 3. Give the home box a key (upload-only)

The home box should be able to do **one thing only**: upload photos. In the AWS console:

1. IAM → Users → create a user, e.g. `openfallguard-home`.
2. Attach the policy whose ARN is `HomeDevicePutOnlyPolicyArn`.
3. Create an access key for that user.

Even if the home box is stolen, the key cannot read or delete anything.

### Step 4. Start the home box

On the home box, create a file `local/.env`:

```bash
RTSP_URL=rtsp://camera-user:camera-password@192.168.1.50:554/stream1
S3_BUCKET=<EventsBucketName from step 2>
DEVICE_ID=living-room-01
AWS_REGION=ca-central-1
AWS_ACCESS_KEY_ID=<from step 3>
AWS_SECRET_ACCESS_KEY=<from step 3>
```

Then:

```bash
cd local
docker build -t openfallguard-local .
docker run -d --restart unless-stopped --env-file .env openfallguard-local
```

Prefer no Docker? `cd local && pip install -r requirements.txt && python3 app.py` (set the same variables in your shell first).

Optional tuning (add to `.env`): `DWELL_SECONDS` (how long someone must stay down, default 3), `COOLDOWN_SECONDS` (minimum gap between uploads, default 30), `ASPECT_RATIO_THRESHOLD` (how "flat" a person must look, default 1.15).

### Step 5. Test it

Upload any photo of a person lying on the floor to your bucket (with your normal admin login, not the home key):

```bash
aws s3 cp test.jpg s3://<EventsBucketName>/events/living-room-01/test.jpg
```

Within a few seconds you should either get an alert email (if the AI thinks it is a fall), or the photo disappears from the bucket (if it does not). Use the email's button to check that the "cancel call" page works.

## Make the AI more accurate (optional)

You can tell the AI about each room so it makes fewer mistakes, for example "the bed is on the left, the dog sleeps on the rug". Add an item to the `DevicesTable` DynamoDB table (AWS console → DynamoDB → Tables → Explore items):

| Field | Example |
|---|---|
| `device_id` (must match `DEVICE_ID`) | `living-room-01` |
| `room_name` | `Living Room` |
| `home_context_note` | `The sofa is on the right. A small dog often lies on the floor.` |
| `reference_image_keys` | list of up to 3 photos of the normal room, e.g. `references/living-room-normal.jpg` (upload them to the bucket under `references/`) |

## Privacy

- Photos are only taken when something *might* be wrong, never streamed to the cloud.
- Photos judged not to be a fall are **deleted right away**; everything else is auto-deleted after 24 hours.
- The region defaults to `ca-central-1` (Montreal) for Canadian data residency.
- Logs do not contain photos, phone numbers or tokens.

## Known limitations

- Detection is based on a person's shape ("looks flat"), so unusual camera angles can cause misses.
- A single photo cannot show motion, so very slow slides to the floor may be missed.
- The phone call goes to one number only. There is no backup contact yet.
- This has not replaced real-world testing: try it in your own home before relying on it.

## For developers

```bash
python3 -m unittest discover -s tests -v
```

See [AGENTS.md](AGENTS.md) for the architecture and coding rules.
