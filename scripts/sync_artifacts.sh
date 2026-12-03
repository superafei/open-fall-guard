#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 <EventsBucketName> [aws-region]"
  echo "Example: $0 my-openfallguard-bucket ca-central-1"
  exit 1
fi

BUCKET="$1"
REGION="${2:-ca-central-1}"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "Syncing artifacts/ (templates & reference images) to s3://${BUCKET}/artifacts/ ..."
aws s3 sync "${REPO_ROOT}/artifacts/" "s3://${BUCKET}/artifacts/" \
  --region "${REGION}" \
  --exclude "README*.md" \
  --exclude "reference_images/README*.md" \
  --exclude ".DS_Store"

echo "Done! Custom templates and reference images are now active immediately (no redeploy needed)."
