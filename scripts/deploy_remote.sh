#!/usr/bin/env bash
set -Eeuo pipefail

: "${AWS_REGION:?AWS_REGION must be set}"
: "${BUILD_NUMBER:?BUILD_NUMBER must be set}"

INSTANCE_ID="i-0f7e65e0893e0642a"

if [[ ! "$BUILD_NUMBER" =~ ^[A-Za-z0-9._-]+$ ]]; then
    echo "Invalid BUILD_NUMBER" >&2
    exit 2
fi

echo "Checking AWS identity..."
aws sts get-caller-identity

echo "Checking EC2 instance..."
aws ec2 describe-instances \
    --region "$AWS_REGION" \
    --instance-ids "$INSTANCE_ID" \
    --query 'Reservations[].Instances[].{ID:InstanceId,State:State.Name}' \
    --output table

echo "Preparing deployment script..."
DEPLOY_SCRIPT_B64="$(base64 -w 0 scripts/deploy.sh)"

REMOTE_COMMAND="mkdir -p /opt/auditpilot && printf '%s' '$DEPLOY_SCRIPT_B64' | base64 -d > /opt/auditpilot/deploy.sh && chmod 700 /opt/auditpilot/deploy.sh && /opt/auditpilot/deploy.sh '$BUILD_NUMBER'"

echo "Sending deployment command through SSM..."

PARAMETERS_JSON="$(
    python3 -c 'import json,sys; print(json.dumps({"commands":[sys.argv[1]]}))' "$REMOTE_COMMAND"
)"

COMMAND_ID="$(
    aws ssm send-command \
        --region "$AWS_REGION" \
        --instance-ids "$INSTANCE_ID" \
        --document-name AWS-RunShellScript \
        --parameters "$PARAMETERS_JSON" \
        --query 'Command.CommandId' \
        --output text
)"

echo "SSM Command ID: $COMMAND_ID"

for attempt in $(seq 1 60); do
    STATUS="$(
        aws ssm get-command-invocation \
            --region "$AWS_REGION" \
            --command-id "$COMMAND_ID" \
            --instance-id "$INSTANCE_ID" \
            --query 'Status' \
            --output text 2>/dev/null || true
    )"

    echo "Deployment status: ${STATUS:-Pending}"

    case "$STATUS" in
        Success)
            echo "AuditPilot deployment completed successfully."
            exit 0
            ;;
        Failed|Cancelled|TimedOut|Cancelling)
            break
            ;;
    esac

    sleep 5
done

aws ssm get-command-invocation \
    --region "$AWS_REGION" \
    --command-id "$COMMAND_ID" \
    --instance-id "$INSTANCE_ID" \
    --query '{Status:Status,StandardError:StandardErrorContent,StandardOutput:StandardOutputContent}' \
    --output json >&2 || true

exit 1
