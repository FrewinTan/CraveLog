#!/usr/bin/env bash
set -euo pipefail

# Resolve paths from the project root, regardless of where you run this script.
cd "$(dirname "${BASH_SOURCE[0]}")/.."

for topic in post.ingested food.saved; do
  docker compose -f kafka/compose.yaml exec -T kafka \
    /opt/kafka/bin/kafka-topics.sh \
    --bootstrap-server localhost:9092 \
    --create \
    --if-not-exists \
    --topic "$topic" \
    --partitions 1 \
    --replication-factor 1
done