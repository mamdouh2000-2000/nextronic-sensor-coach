#!/usr/bin/env bash
set -e
echo "[1/3] Disabling conflicting bluealsa daemon..."
sudo systemctl stop bluealsa bluealsa-aplay 2>/dev/null || true
sudo systemctl disable bluealsa bluealsa-aplay 2>/dev/null || true
sudo pkill -f bluealsa 2>/dev/null || true

echo "[2/3] Adding user '$USER' to bluetooth & i2c groups..."
sudo usermod -aG bluetooth,i2c "$USER" 2>/dev/null || sudo usermod -aG bluetooth "$USER"

echo "[3/3] Enabling WirePlumber Bluetooth for SSH sessions..."
mkdir -p ~/.config/wireplumber/wireplumber.conf.d
cat << 'WP' > ~/.config/wireplumber/wireplumber.conf.d/51-enable-bt.conf
wireplumber.profiles = {
  main = {
    hardware.bluetooth = required
    monitor.bluez = required
    monitor.bluez.seat-monitoring = disabled
  }
}
WP
echo "[OK] Done! Run 'sudo reboot', connect Bluetooth headset, then launch: bash run_coach.sh"
