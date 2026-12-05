#!/bin/bash
# One-time setup on a CloudLab Ubuntu VM.
set -e
sudo apt-get update -y
sudo apt-get install -y python3 python3-reportlab iputils-ping asciinema git
python3 --version
echo "setup done"
