# OpenFallGuard

**English** | [中文](README.zh-CN.md)

> **IMPORTANT DISCLAIMER**: This open-source project is an **auxiliary home safety prototype**, **NOT a medical device**. It cannot guarantee 100% detection accuracy or zero missed alerts, and must **never** replace professional medical care, human supervision, or emergency services (911).

A DIY fall alert for an elderly family member living at home, built so you are **not woken up by false alarms**.

## What problem does this solve?

Camera-based fall detectors often cry wolf: a person lying on the sofa, bending down, or a pet on the floor can all look like a "fall". After a few weeks of false alarms, families start ignoring them.

OpenFallGuard uses **two passes**:

1. **A small program on a mini PC at home** watches your camera and only picks out "someone might be lying on the floor". This is cheap and runs locally.
2. **Cloud AI (Amazon Bedrock)** then looks at a short **3-photo sequence** (spaced 1.5 seconds apart) so it can see motion—including slow slides or slumps—and decide if it is a real fall. If not, all photos are **deleted immediately** and nobody is bothered.

If it *is* a real fall, you get an email with the photos. If nobody confirms within 2 minutes, the system **escalates** (phone call via AWS or Twilio, and/or a silent-mode-bypassing **Pushover Emergency** alert). If still unacknowledged after another 2 minutes, it automatically alerts your **backup family contact**.

It also includes an optional **offline heartbeat monitor**: if the home box loses power or internet for more than an hour, you get an email alert.

## How it works

```text
 Your camera (Tapo / Reolink, internet blocked at the router)
        |  video over your home network
        v
 Home box (Raspberry Pi 5 / mini PC, runs one Docker container)
        |-- every 15 min (optional) --> heartbeat ping (alerts if silent > 60 min)
        |
        |  only when "someone may be on the floor" for 3+ seconds
        v   uploads a 3-photo burst (1.5s apart)
 AWS (serverless, you pay only when something happens)
   |
   +-- AI checks the 3-photo sequence
   |     +-- Not a fall  -->  all 3 photos deleted immediately, no alert
   |     +-- Real fall   -->  email with photos + "I've seen it" button
   |                               |
   |             you press the button within 2 min  -->  all calls cancelled
   |             nobody presses it                  -->  primary phone call / Pushover Emergency
   |                               |
   |             still no button press after +2 min -->  backup contact phone call / Pushover
```

Why a button instead of "opened the email = confirmed"? Apple Mail, Gmail and Outlook **automatically open links and images** to scan them. If opening the link cancelled the call, an email robot could silently cancel a real emergency. So only an actual button press counts—and pressing it after the primary alert also cancels the backup contact call.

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
- Each camera alert (3-photo sequence) costs a fraction of a cent for the AI check.
- **Offline heartbeat monitor**: checks every 15 minutes (~2,880 tiny Lambda runs/month), effectively US$0.00–$0.01/month within AWS free tiers.
- **Backup contact escalation**: adds 3 Step Functions transitions only on real unacknowledged falls (effectively US$0.00/month).
- **Optional voice calls (AWS or Twilio)**: automatic phone calls require an AWS voice phone number or a Twilio number, which usually has a **small monthly rental fee** plus a per-minute call fee. Check current AWS / Twilio pricing for your region.
- **Optional Pushover Emergency Priority**: a low-cost alternative to monthly phone rental fees (Pushover is a small one-time app purchase) that **bypasses silent / Do Not Disturb mode** on iOS and Android.
- If you skip both phone calls and Pushover, the system sends an urgent follow-up email instead.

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

The wizard asks a few questions. Only `AlertEmail` is required; everything else is optional and can be left at its default:

| Question | What to enter |
|---|---|
| `AlertEmail` | The email that should receive alerts and offline notices. **AWS will email you a confirmation link; you must click it**, otherwise no alerts arrive. |
| `EscalationWaitSeconds` | Seconds to wait before alerting the primary contact (default `120`). |
| `BackupEscalationWaitSeconds` | Seconds to wait after primary escalation before alerting the backup contact (default `120`). |
| `VoiceProvider` | `aws` (default, AWS End User Messaging Voice) or `twilio` (Twilio Voice). |
| `EmergencyPhoneNumber`, `BackupEmergencyPhoneNumber` | **Optional.** Primary and backup phone numbers in international format, e.g. `+19025551234`. |
| `VoiceOriginationNumber` | **Optional (`aws`).** Your AWS Voice origination phone number. |
| `TwilioAccountSid`, `TwilioAuthToken`, `TwilioFromNumber` | **Optional (`twilio`).** Your Twilio credentials and caller number. |
| `PushoverAppToken`, `PushoverUserKey`, `PushoverBackupUserKey` | **Optional.** Pushover credentials for silent-mode-bypassing Emergency Priority alerts (primary and optional backup user). |
| `HeartbeatApiKey`, `HeartbeatTimeoutMinutes` | **Optional.** Any random secret string (e.g. 24+ characters) to turn on offline home-box monitoring (default timeout `60` minutes). Leave blank to disable. |

When it finishes it prints **Outputs**. Write down:

- `EventsBucketName`: the name of your photo bucket
- `HomeDevicePutOnlyPolicyArn`: a permission the home box will use
- `HeartbeatApiBaseUrl`: (only needed if you set `HeartbeatApiKey`)

### Step 3. Give the home box a key (upload-only)

The home box should be able to do **one thing only** in AWS IAM: upload photos. In the AWS console:

1. IAM → Users → create a user, e.g. `openfallguard-home`.
2. Attach the policy whose ARN is `HomeDevicePutOnlyPolicyArn`.
3. Create an access key for that user.

Even if the home box is stolen, this key cannot read or delete anything.

### Step 4. Start the home box

On the home box, create a file `local/.env`:

```bash
RTSP_URL=rtsp://camera-user:camera-password@192.168.1.50:554/stream1
S3_BUCKET=<EventsBucketName from step 2>
DEVICE_ID=living-room-01
AWS_REGION=ca-central-1
AWS_ACCESS_KEY_ID=<from step 3>
AWS_SECRET_ACCESS_KEY=<from step 3>

# Optional: enable offline heartbeat monitoring (pings every 15 min)
HEARTBEAT_API_BASE_URL=<HeartbeatApiBaseUrl from step 2>
HEARTBEAT_API_KEY=<the HeartbeatApiKey you chose in step 2>
```

Then:

```bash
cd local
docker build -t openfallguard-local .
docker run -d --restart unless-stopped --env-file .env openfallguard-local
```

Prefer no Docker? `cd local && pip install -r requirements.txt && python3 app.py` (set the same variables in your shell first).

Optional tuning (add to `.env`):

- `BURST_FRAMES`: photos uploaded per alert (default `3`; set `1` for single-photo mode)
- `BURST_INTERVAL_SECONDS`: spacing between burst photos in seconds (default `1.5`)
- `DWELL_SECONDS`: how long someone must stay down before uploading (default `3`)
- `COOLDOWN_SECONDS`: minimum gap between uploads (default `30`)
- `ASPECT_RATIO_THRESHOLD`: how "flat" a person must look (default `1.15`)
- `HEARTBEAT_INTERVAL_SECONDS`: seconds between heartbeat pings (default `900` = 15 min)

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
- Photos judged not to be a fall are **deleted right away** (all frames in the burst); everything else is auto-deleted after 24 hours.
- The region defaults to `ca-central-1` (Montreal) for Canadian data residency.
- Logs do not contain photos, camera passwords, phone numbers, API keys, or tokens.

## Known limitations

- Initial screening looks at a person's bounding-box shape ("looks flat"), so unusual camera angles or furniture blocking the view can cause misses.
- If the home internet or power goes out, fall photos cannot reach the cloud (the optional offline heartbeat monitor alerts you after 60 minutes of silence).
- This has not replaced real-world testing: try it in your own home before relying on it.

## For developers

```bash
python3 -m unittest discover -s tests -v
```

See [AGENTS.md](AGENTS.md) for the architecture and coding rules.
