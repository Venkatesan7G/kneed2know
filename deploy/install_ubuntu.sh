#!/usr/bin/env bash
# Once per machine, on Ubuntu 24.04 or newer, also inside WSL 2: everything that start.sh needs. Asks for your password (sudo).
# The NVIDIA driver is not installed here. On WSL it comes from Windows.
set -euo pipefail
if ! timeout 10 getent hosts archive.ubuntu.com > /dev/null; then
  echo "This machine cannot look up internet addresses, so nothing can be downloaded."
  echo "On WSL, see \"No internet inside WSL\" in the README."
  exit 1
fi
sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq docker.io docker-buildx docker-compose-v2 make git openssl curl gpg python3-venv
if command -v nvidia-smi > /dev/null; then  # lets containers use the graphics card
  curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
    | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#' \
    | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list > /dev/null
  sudo apt-get update -q
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq nvidia-container-toolkit
  sudo nvidia-ctk runtime configure --runtime=docker
  sudo systemctl restart docker
else
  echo "No NVIDIA driver found: start.sh will need the change for machines without a GPU, see the README."
fi
sudo usermod -aG docker "$USER"
echo "DONE. Close this terminal and open a new one, so that you may use Docker. Then: bash deploy/start.sh"
