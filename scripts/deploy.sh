```bash
#!/usr/bin/env bash
set -Eeuo pipefail

# AWS configuration
AWS_REGION="ap-southeast-2"
AWS_ACCOUNT_ID="439869877431"
ECR_REPOSITORY="auditpilot"
PARAMETER_NAME="/auditpilot/GOOGLE_API_KEY"

# Docker configuration
CONTAINER_NAME="auditpilot"
APP_PORT="8081"
CONTAINER_PORT="8080"

# Validate build number
BUILD_NUMBER="${1:?Build number is required}"

if [[ ! "$BUILD_NUMBER" =~ ^[A-Za-z0-9._-]+$ ]]; then
    echo "ERROR: Invalid build number" >&2
    exit 2
fi

# ECR image configuration
ECR_REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY}:${BUILD_NUMBER}"

# Retrieve Google API key securely
echo "Retrieving Google API key from AWS SSM..."

export GOOGLE_API_KEY="$(
    aws ssm get-parameter \
        --region "$AWS_REGION" \
        --name "$PARAMETER_NAME" \
        --with-decryption \
        --query 'Parameter.Value' \
        --output text
)"

if [[ -z "$GOOGLE_API_KEY" || "$GOOGLE_API_KEY" == "None" ]]; then
    echo "ERROR: Google API key is empty" >&2
    exit 1
fi

# Authenticate with Amazon ECR
echo "Logging in to Amazon ECR..."

aws ecr get-login-password --region "$AWS_REGION" |
    docker login \
        --username AWS \
        --password-stdin "$ECR_REGISTRY"

# Pull the required image
echo "Pulling Docker image: $IMAGE"
docker pull "$IMAGE"

# Replace the previous AuditPilot container
echo "Removing previous AuditPilot container..."
docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true

# Start AuditPilot
echo "Starting AuditPilot..."
echo "Host port: $APP_PORT"
echo "Container port: $CONTAINER_PORT"

docker run -d \
    --name "$CONTAINER_NAME" \
    --restart unless-stopped \
    -p "${APP_PORT}:${CONTAINER_PORT}" \
    -e GOOGLE_API_KEY \
    -e GOOGLE_GENAI_USE_ENTERPRISE=0 \
    -e PORT="$CONTAINER_PORT" \
    "$IMAGE"

# Check application health
echo "Checking AuditPilot application health..."

for attempt in $(seq 1 30); do
    if curl --fail --silent \
        "http://127.0.0.1:${APP_PORT}/health" >/dev/null; then

        echo "SUCCESS: AuditPilot deployment completed."
        echo "Application URL: http://<EC2-PUBLIC-IP>:${APP_PORT}/"

        unset GOOGLE_API_KEY
        exit 0
    fi

    sleep 5
done

# Display logs if health check fails
echo "ERROR: AuditPilot health check failed."
echo "Displaying container logs..."

docker logs --tail 50 "$CONTAINER_NAME" || true

unset GOOGLE_API_KEY
exit 1
```
