#!/usr/bin/env bash
set -Eeuo pipefail

AWS_REGION="ap-southeast-2"
AWS_ACCOUNT_ID="439869877431"
ECR_REPOSITORY="auditpilot"
PARAMETER_NAME="/auditpilot/GOOGLE_API_KEY"
CONTAINER_NAME="auditpilot"
APP_PORT="8080"

BUILD_NUMBER="${1:?Build number is required}"

if [[ ! "$BUILD_NUMBER" =~ ^[A-Za-z0-9._-]+$ ]]; then
    echo "Invalid build number" >&2
    exit 2
fi

ECR_REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY}:${BUILD_NUMBER}"

echo "Retrieving Google API key securely..."
export GOOGLE_API_KEY="$(
    aws ssm get-parameter \
        --region "$AWS_REGION" \
        --name "$PARAMETER_NAME" \
        --with-decryption \
        --query 'Parameter.Value' \
        --output text
)"

if [[ -z "$GOOGLE_API_KEY" ]]; then
    echo "Google API key is empty" >&2
    exit 1
fi

echo "Logging in to Amazon ECR..."
aws ecr get-login-password --region "$AWS_REGION" |
    docker login --username AWS --password-stdin "$ECR_REGISTRY"

echo "Pulling image: $IMAGE"
docker pull "$IMAGE"

echo "Replacing previous container..."
docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true

echo "Starting AuditPilot..."
docker run -d \
    --name "$CONTAINER_NAME" \
    --restart unless-stopped \
    -p "${APP_PORT}:8080" \
    -e GOOGLE_API_KEY \
    -e GOOGLE_GENAI_USE_ENTERPRISE=0 \
    -e PORT=8080 \
    "$IMAGE"

echo "Checking application health..."

for attempt in $(seq 1 30); do
    if curl --fail --silent http://127.0.0.1:8080/health >/dev/null; then
        echo "AuditPilot deployment successful."
        unset GOOGLE_API_KEY
        exit 0
    fi
    sleep 5
done

echo "Health check failed. Container logs:"
docker logs --tail 50 "$CONTAINER_NAME" || true
exit 1
