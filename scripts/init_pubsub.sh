#!/bin/sh
set -eu

EMULATOR_HOST="${PUBSUB_EMULATOR_HOST:-pubsub-emulator:8085}"
PROJECT_ID="${GCP_PROJECT_ID:-aegis-ops-local}"
BASE_URL="http://${EMULATOR_HOST}/v1/projects/${PROJECT_ID}"
WORKER_BASE_URL="${WORKER_BASE_URL:-http://host.docker.internal:8001}"

echo "Waiting for Pub/Sub emulator at ${EMULATOR_HOST}..."
until curl -sf "http://${EMULATOR_HOST}" >/dev/null 2>&1; do
  sleep 1
done
echo "Pub/Sub emulator is ready."

create_topic() {
  TOPIC="$1"
  echo "Creating topic: ${TOPIC}"
  curl -sf -X PUT "${BASE_URL}/topics/${TOPIC}" -H "Content-Type: application/json" -d '{}' >/dev/null || true
}

create_subscription() {
  SUB="$1"
  PAYLOAD="$2"
  echo "Creating subscription: ${SUB}"
  curl -sf -X PUT "${BASE_URL}/subscriptions/${SUB}" -H "Content-Type: application/json" -d "${PAYLOAD}" >/dev/null || true
}

create_topic "incidents-created"
create_topic "incident-approved"
create_topic "incidents-dlq"

# Dead-letter inspection subscription (pull)
create_subscription "incidents-dlq-sub" \
  "{\"topic\":\"projects/${PROJECT_ID}/topics/incidents-dlq\",\"ackDeadlineSeconds\":60}"

# Push subscription for agent-worker incident triage/investigation
create_subscription "incidents-worker-sub" \
  "{\"topic\":\"projects/${PROJECT_ID}/topics/incidents-created\",\"pushConfig\":{\"pushEndpoint\":\"${WORKER_BASE_URL}/v1/pubsub/incidents\"},\"ackDeadlineSeconds\":300,\"deadLetterPolicy\":{\"deadLetterTopic\":\"projects/${PROJECT_ID}/topics/incidents-dlq\",\"maxDeliveryAttempts\":5}}"

# Push subscription for deterministic executor (both LOW risk and APPROVED actions)
create_subscription "incident-executor-sub" \
  "{\"topic\":\"projects/${PROJECT_ID}/topics/incident-approved\",\"pushConfig\":{\"pushEndpoint\":\"${WORKER_BASE_URL}/v1/pubsub/approved\"},\"ackDeadlineSeconds\":120,\"deadLetterPolicy\":{\"deadLetterTopic\":\"projects/${PROJECT_ID}/topics/incidents-dlq\",\"maxDeliveryAttempts\":5}}"

echo "Pub/Sub emulator topics and subscriptions initialized."
