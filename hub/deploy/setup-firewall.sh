#!/usr/bin/env bash
# Firewall for the hub laptop. The SSH rules come first and no rule is removed, so a
# running SSH session survives.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "run as root: sudo bash $0" >&2
    exit 1
fi

ufw status verbose
ufw allow from 10.10.10.1 to any port 22 proto tcp
ufw allow from 192.168.100.0/24 to any port 22 proto tcp
ufw allow from 100.64.0.0/10 to any port 22 proto tcp
ufw allow from 10.10.10.1 to any port 8765,8766,8775,8776 proto tcp
ufw default deny incoming
ufw default allow outgoing
ufw --force enable
ufw status verbose
