#!/usr/bin/env bash
set -euo pipefail

# Bootstrap an Ubuntu AWS Free Tier EC2 instance (t3.micro / t2.micro) with 4 GB swap and Docker.
if ! swapon --show | grep -q '/swapfile'; then
  echo "Creating 4 GB swap file..."
  sudo fallocate -l 4G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  if ! grep -q '/swapfile' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
  fi
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "Installing Docker Engine and Compose plugin..."
  curl -fsSL https://get.docker.com | sudo sh
  sudo systemctl enable --now docker
fi

echo "AWS Free Tier host ready (Swap + Docker configured)."
