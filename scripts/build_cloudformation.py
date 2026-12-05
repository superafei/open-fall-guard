#!/usr/bin/env python3
"""Generate single-file cloud/cloudformation.yaml from cloud/template.yaml.

The generated template can be uploaded directly in the AWS CloudFormation Web Console
(zero CLI, zero SAM, zero CloudShell, zero multi-region S3 buckets). During stack
Create/Update an inline StackLifecycleFunction pulls the 5 pure-Python Lambdas and
artifacts templates directly from GitHub; during stack Delete it empties the events
storage and removes runtime /openfallguard/* SSM parameters for clean 1-click removal.
"""

import argparse
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
SAM_TEMPLATE_PATH = REPO_ROOT / "cloud" / "template.yaml"
CFN_TEMPLATE_PATH = REPO_ROOT / "cloud" / "cloudformation.yaml"
MAX_INLINE_BYTES = 4096

# Keep strictly under CloudFormation's 4,096-byte ZipFile limit.
STACK_LIFECYCLE_CODE = '''import io,json,urllib.request,zipfile
def _cfn(ev,ctx,st,data=None,rsn=""):
 b=json.dumps({"Status":st,"Reason":rsn or getattr(ctx,"log_stream_name","ok"),"PhysicalResourceId":ev.get("PhysicalResourceId") or "ofg-lc","StackId":ev.get("StackId",""),"RequestId":ev.get("RequestId",""),"LogicalResourceId":ev.get("LogicalResourceId","StackLifecycle"),"Data":data or {}}).encode()
 urllib.request.urlopen(urllib.request.Request(ev["ResponseURL"],data=b,method="PUT",headers={"content-type":"","content-length":str(len(b))}),timeout=15).read()
def _pages(fn,k,it="NextToken",ot="NextToken",**kw):
 tok=None
 while True:
  r=fn(**({**kw,it:tok} if tok else kw))
  yield from r.get(k,[])
  tok=r.get(ot)
  if not tok: break
def _sync(p,lmb,s3,op):
 u=f"{p['SourceRepoUrl'].rstrip('/')}/archive/{(p.get('SourceRef') or 'main').strip()}.zip"
 with op(urllib.request.Request(u,headers={"User-Agent":"OFG/1.0"}),timeout=45) as r: raw=r.read()
 fns,bkt,nu,ns=p["Functions"],p["EventsBucketName"],0,0
 with zipfile.ZipFile(io.BytesIO(raw)) as zf:
  for i in zf.infolist():
   if i.is_dir() or "/" not in i.filename: continue
   rel=i.filename.split("/",1)[1]
   for k,fn in fns.items():
    if rel==f"cloud/src/{k}/app.py":
     buf=io.BytesIO()
     with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as oz: oz.writestr("app.py",zf.read(i.filename))
     lmb.update_function_code(FunctionName=fn,ZipFile=buf.getvalue()); nu+=1
   if rel.startswith(("artifacts/templates/","artifacts/rules/")) and not rel.endswith(".md"):
    ct="text/html" if rel.endswith(".html") else ("application/json" if rel.endswith(".json") else "text/plain")
    s3.put_object(Bucket=bkt,Key=rel,Body=zf.read(i.filename),ContentType=ct); ns+=1
 if nu<len(fns): raise RuntimeError(f"Updated {nu}/{len(fns)} functions")
 return nu,ns
def _welcome(p,sns,rt):
 t,em=p.get("AlertTopicArn",""),p.get("AlertEmail","").strip().lower()
 if not t or rt!="Create" or not p.get("WelcomeMessage"): return "skipped"
 try:
  ok=any(x.get("Protocol")=="email" and x.get("Endpoint","").strip().lower()==em and x.get("SubscriptionArn","") not in ("","PendingConfirmation") for x in _pages(sns.list_subscriptions_by_topic,"Subscriptions",TopicArn=t))
  if ok: sns.publish(TopicArn=t,Subject="OpenFallGuard Ready — Settings Link & Next Steps",Message=p["WelcomeMessage"]); return "sent"
 except Exception: pass
 return "not_confirmed_yet"
def _clean(p,s3,ssm,iam):
 bkt=p.get("EventsBucketName","")
 if bkt:
  try:
   ks=[{"Key":x["Key"]} for x in _pages(s3.list_objects_v2,"Contents","ContinuationToken","NextContinuationToken",Bucket=bkt)]
   for i in range(0,len(ks),1000): s3.delete_objects(Bucket=bkt,Delete={"Objects":ks[i:i+1000],"Quiet":True})
  except Exception: pass
 try:
  ns=[x["Name"] for x in _pages(ssm.get_parameters_by_path,"Parameters",Path="/openfallguard",Recursive=True)]
  for i in range(0,len(ns),10): ssm.delete_parameters(Names=ns[i:i+10])
 except Exception: pass
 u=p.get("HomeBoxUserName","")
 if u and iam is not None:
  try:
   for k in iam.list_access_keys(UserName=u).get("AccessKeyMetadata",[]): iam.delete_access_key(UserName=u,AccessKeyId=k["AccessKeyId"])
  except Exception: pass
def handle_lifecycle(ev,ctx,clients=None,opener=None,responder=None):
 rt,p,sf=ev.get("RequestType","Create"),ev.get("ResourceProperties") or {},responder or _cfn
 try:
  if clients is None:
   import boto3; clients=(boto3.client("lambda"),boto3.client("s3"),boto3.client("ssm"),boto3.client("sns"),boto3.client("iam"))
  lmb,s3,ssm,sns,iam=(clients if len(clients)==5 else (*clients,None))
  if rt=="Delete": _clean(p,s3,ssm,iam); sf(ev,ctx,"SUCCESS",{"Status":"Cleaned up"}); return {"status":"deleted"}
  nu,ns=_sync(p,lmb,s3,opener or urllib.request.urlopen)
  d={"FunctionsUpdated":str(nu),"TemplatesSynced":str(ns),"WelcomeEmail":_welcome(p,sns,rt)}
  sf(ev,ctx,"SUCCESS",d); return d
 except Exception as exc: sf(ev,ctx,"FAILED",rsn=f"{type(exc).__name__}: {exc}"); raise
def lambda_handler(event,context): return handle_lifecycle(event,context)
'''

CFN_INTERFACE_BLOCK = """Metadata:
  AWS::CloudFormation::Interface:
    ParameterGroups:
      - Label:
          default: 1. Required Settings (Fill only these 2 fields to get started)
        Parameters:
          - AlertEmail
          - AdminPassword
      - Label:
          default: 2. Source Code (Keep defaults unless using your own GitHub fork or release tag)
        Parameters:
          - SourceRepoUrl
          - SourceRef
          - CodeSyncNonce
      - Label:
          default: 3. Optional / Advanced (Normally configured later in the /admin/ai Web UI)
        Parameters:
          - PrimaryAiProvider
          - PrimaryAiModelId
          - PrimaryAiBaseUrl
          - PrimaryAiApiKeyParam
          - BackupAiProvider
          - BackupAiModelId
          - BackupAiBaseUrl
          - BackupAiApiKeyParam
          - MinConfidence
          - EscalationWaitSeconds
          - BackupEscalationWaitSeconds
          - VoiceProvider
          - EmergencyPhoneNumber
          - BackupEmergencyPhoneNumber
          - VoiceOriginationNumber
          - TwilioAccountSid
          - TwilioAuthToken
          - TwilioFromNumber
          - PushoverAppToken
          - PushoverUserKey
          - PushoverBackupUserKey
          - TelegramBotToken
          - TelegramChatId
          - WebhookUrl
          - WeeklyDigestTemplate
          - HeartbeatApiKey
          - HeartbeatTimeoutMinutes
"""

EXTRA_PARAMETERS_BLOCK = r"""  SourceRepoUrl:
    Type: String
    Default: https://github.com/superafei/open-fall-guard
    AllowedPattern: '^https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/?$'
    Description: Public GitHub repository URL to fetch OpenFallGuard code and templates from (defaults to official repo)
  SourceRef:
    Type: String
    Default: main
    AllowedPattern: "^[A-Za-z0-9._/-]+$"
    Description: Git branch or release tag to deploy (e.g. main or v0.1.0)
  CodeSyncNonce:
    Type: String
    Default: "1"
    Description: Change this value (e.g. to 2) when updating the stack in CloudFormation to pull the latest code from GitHub
"""

CFN_OUTPUTS_BLOCK = """Outputs:
  AdminAiConfigUrl:
    Description: Your OpenFallGuard Settings web page (sign in with your AdminPassword)
    Value: !Sub "https://${AckHttpApi}.execute-api.${AWS::Region}.amazonaws.com/prod/admin/ai"
  EventsBucketName:
    Description: Private cloud storage name used in your home box configuration
    Value: !Ref EventsBucket
  Step1:
    Description: Step 1 — Confirm your alert email subscription
    Value: "Check your AlertEmail Inbox AND Spam/Junk folder right now, and manually click 'Confirm subscription' in the AWS confirmation email (required for fall alerts and as your automatic fallback even if you configure SMTP later)."
  Step2:
    Description: Step 2 — Configure AI & notification channels
    Value: "Open AdminAiConfigUrl above and sign in with your AdminPassword to choose your AI provider, notification channels, and 2-minute escalation."
  Step3:
    Description: Step 3 — Generate & save your home box upload credential (account & upload-only permission are already set up; open this link and click Create)
    Value: !Sub "https://console.aws.amazon.com/iam/home#/users/details/${HomeDeviceUser}?section=security_credentials"
"""


def _indent_block(text: str, spaces: int) -> str:
    prefix = " " * spaces
    return "\n".join((prefix + line) if line else "" for line in text.splitlines())


def build_lifecycle_resources_yaml() -> str:
    code_bytes = len(STACK_LIFECYCLE_CODE.encode("utf-8"))
    if code_bytes > MAX_INLINE_BYTES:
        raise ValueError(f"STACK_LIFECYCLE_CODE is {code_bytes} bytes, exceeding {MAX_INLINE_BYTES}-byte limit")

    indented_code = _indent_block(STACK_LIFECYCLE_CODE.rstrip("\n"), 8)
    return (
        "  StackLifecycleFunction:\n"
        "    Type: AWS::Serverless::Function\n"
        "    Properties:\n"
        "      Handler: index.lambda_handler\n"
        "      Timeout: 120\n"
        "      InlineCode: |\n"
        f"{indented_code}\n"
        "      Policies:\n"
        "        - Statement:\n"
        "            - Effect: Allow\n"
        "              Action:\n"
        "                - lambda:UpdateFunctionCode\n"
        "              Resource:\n"
        "                - !GetAtt VerifyFunction.Arn\n"
        "                - !GetAtt AckFunction.Arn\n"
        "                - !GetAtt ConfigFunction.Arn\n"
        "                - !GetAtt EscalateFunction.Arn\n"
        "                - !GetAtt HeartbeatFunction.Arn\n"
        "            - Effect: Allow\n"
        "              Action:\n"
        "                - s3:ListBucket\n"
        "              Resource: !Sub \"arn:${AWS::Partition}:s3:::${AWS::StackName}-events-${AWS::AccountId}-${AWS::Region}\"\n"
        "            - Effect: Allow\n"
        "              Action:\n"
        "                - s3:PutObject\n"
        "                - s3:DeleteObject\n"
        "              Resource: !Sub \"arn:${AWS::Partition}:s3:::${AWS::StackName}-events-${AWS::AccountId}-${AWS::Region}/*\"\n"
        "            - Effect: Allow\n"
        "              Action:\n"
        "                - ssm:GetParametersByPath\n"
        "                - ssm:DeleteParameters\n"
        "              Resource: !Sub \"arn:${AWS::Partition}:ssm:${AWS::Region}:${AWS::AccountId}:parameter/openfallguard*\"\n"
        "            - Effect: Allow\n"
        "              Action:\n"
        "                - sns:ListSubscriptionsByTopic\n"
        "                - sns:Publish\n"
        "              Resource: !Ref AlertTopic\n"
        "            - Effect: Allow\n"
        "              Action:\n"
        "                - iam:ListAccessKeys\n"
        "                - iam:DeleteAccessKey\n"
        "              Resource: !GetAtt HomeDeviceUser.Arn\n"
        "\n"
        "  StackLifecycle:\n"
        "    Type: Custom::StackLifecycle\n"
        "    DependsOn:\n"
        "      - EventsBucket\n"
        "      - AlertEmailSubscription\n"
        "      - HomeDeviceUser\n"
        "      - VerifyFunction\n"
        "      - AckFunction\n"
        "      - ConfigFunction\n"
        "      - EscalateFunction\n"
        "      - HeartbeatFunction\n"
        "    Properties:\n"
        "      ServiceToken: !GetAtt StackLifecycleFunction.Arn\n"
        "      SourceRepoUrl: !Ref SourceRepoUrl\n"
        "      SourceRef: !Ref SourceRef\n"
        "      CodeSyncNonce: !Ref CodeSyncNonce\n"
        "      EventsBucketName: !Sub \"${AWS::StackName}-events-${AWS::AccountId}-${AWS::Region}\"\n"
        "      AlertTopicArn: !Ref AlertTopic\n"
        "      AlertEmail: !Ref AlertEmail\n"
        "      HomeBoxUserName: !Ref HomeDeviceUser\n"
        "      AdminAiConfigUrl: !Sub \"https://${AckHttpApi}.execute-api.${AWS::Region}.amazonaws.com/prod/admin/ai\"\n"
        "      HomeDevicePutOnlyPolicyArn: !Ref HomeDevicePutOnlyPolicy\n"
        "      WelcomeMessage: !Sub |\n"
        "        Welcome to OpenFallGuard! Your cloud setup is ready.\n"
        "\n"
        "        1. Open your Settings page (sign in with the AdminPassword you entered during setup):\n"
        "        https://${AckHttpApi}.execute-api.${AWS::Region}.amazonaws.com/prod/admin/ai\n"
        "\n"
        "        2. Generate your home box upload credential:\n"
        "        We have already created your dedicated upload-only home box account and attached its upload-only permission for your private cloud storage.\n"
        "        To keep your private credential out of plain text, simply open the link below, click Create to generate a credential, and save it for your home box:\n"
        "        https://console.aws.amazon.com/iam/home#/users/details/${HomeDeviceUser}?section=security_credentials\n"
        "\n"
        "        Home Box Account: ${HomeDeviceUser}\n"
        "        Private Cloud Storage Name: ${AWS::StackName}-events-${AWS::AccountId}-${AWS::Region}\n"
        "\n"
        "        This is an automated message — please do not reply to this email.\n"
        "        Disclaimer: Auxiliary home safety prototype only — not a medical device or replacement for 911.\n"
        "      Functions:\n"
        "        verify: !Ref VerifyFunction\n"
        "        ack: !Ref AckFunction\n"
        "        config: !Ref ConfigFunction\n"
        "        escalate: !Ref EscalateFunction\n"
        "        heartbeat: !Ref HeartbeatFunction\n"
    )


def generate_cloudformation_yaml(sam_text: str, source_ref: str = "main") -> str:
    clean_ref = str(source_ref or "main").strip() or "main"
    if not re.match(r"^[A-Za-z0-9._/-]+$", clean_ref):
        raise ValueError(f"Invalid SourceRef value: {clean_ref!r}")
    header = (
        "# AUTO-GENERATED from cloud/template.yaml via scripts/build_cloudformation.py — DO NOT EDIT BY HAND.\n"
        "# Point-and-click AWS CloudFormation template (upload directly in AWS Console -> CloudFormation -> Create stack).\n"
    )

    # 1. Replace Metadata ParameterGroups with streamlined point-and-click grouping
    text, n_meta = re.subn(
        r"^Metadata:\n.*?(?=^Parameters:\n)",
        CFN_INTERFACE_BLOCK + "\n",
        sam_text,
        count=1,
        flags=re.MULTILINE | re.DOTALL,
    )
    if n_meta != 1:
        raise ValueError("Could not locate Metadata block in cloud/template.yaml")

    # 2. Insert SourceRepoUrl / SourceRef / CodeSyncNonce parameters right before Globals:
    extra_params = re.sub(
        r"(^  SourceRef:\n    Type: String\n    Default: )main$",
        rf"\g<1>{clean_ref}",
        EXTRA_PARAMETERS_BLOCK,
        count=1,
        flags=re.MULTILINE,
    )
    text, n_params = re.subn(
        r"^Globals:\n",
        extra_params + "\nGlobals:\n",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if n_params != 1:
        raise ValueError("Could not locate Globals block in cloud/template.yaml")

    # 3. Replace local CodeUri: src/<name>/ with placeholder InlineCode
    placeholder = (
        "      InlineCode: |\n"
        "        def lambda_handler(event, context):\n"
        "            return {'statusCode': 503, 'body': 'Initializing OpenFallGuard code...'}"
    )
    text, n_code = re.subn(
        r"^      CodeUri: src/[a-z]+/$",
        placeholder,
        text,
        flags=re.MULTILINE,
    )
    if n_code != 5:
        raise ValueError(f"Expected 5 Lambda CodeUri entries in cloud/template.yaml, found {n_code}")

    # 4. Insert StackLifecycleFunction + Custom::StackLifecycle and replace Outputs with streamlined 5-item view
    lifecycle_yaml = build_lifecycle_resources_yaml()
    text, n_out = re.subn(
        r"^Outputs:\n.*\Z",
        lifecycle_yaml + "\n" + CFN_OUTPUTS_BLOCK,
        text,
        count=1,
        flags=re.MULTILINE | re.DOTALL,
    )
    if n_out != 1:
        raise ValueError("Could not locate Outputs block in cloud/template.yaml")

    return header + text


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Generate single-file CloudFormation template from cloud/template.yaml")
    parser.add_argument("--check", action="store_true", help="Fail if output file is out of date")
    parser.add_argument("--source-ref", default="main", help="Default Git branch or release tag for SourceRef (default: main)")
    parser.add_argument("--output", default=str(CFN_TEMPLATE_PATH), help="Output YAML path (default: cloud/cloudformation.yaml)")
    args = parser.parse_args(argv)

    sam_text = SAM_TEMPLATE_PATH.read_text(encoding="utf-8")
    cfn_text = generate_cloudformation_yaml(sam_text, source_ref=args.source_ref)
    out_path = Path(args.output)

    if args.check:
        existing = out_path.read_text(encoding="utf-8") if out_path.is_file() else ""
        if existing != cfn_text:
            print(f"ERROR: {out_path} is out of date. Run: python3 scripts/build_cloudformation.py")
            return 1
        print(f"OK: {out_path} is up to date (inline lifecycle code: {len(STACK_LIFECYCLE_CODE.encode('utf-8'))} bytes)")
        return 0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(cfn_text, encoding="utf-8")
    try:
        rel_out = out_path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        rel_out = out_path
    print(
        f"Generated {rel_out} "
        f"(SourceRef={args.source_ref}, inline lifecycle code: {len(STACK_LIFECYCLE_CODE.encode('utf-8'))}/{MAX_INLINE_BYTES} bytes)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
