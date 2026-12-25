#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="$APP_DIR/backups/obsolete_sensor_integration_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"
FOUND=0
for file in sensor_hub.py hardware_reference.json; do
  if [[ -f "$APP_DIR/$file" ]]; then
    mv "$APP_DIR/$file" "$BACKUP_DIR/$file"
    echo "Moved obsolete $file to $BACKUP_DIR/"
    FOUND=1
  fi
done
if [[ "$FOUND" -eq 0 ]]; then
  rmdir "$BACKUP_DIR"
  echo "No obsolete sensor-integration files found."
else
  echo "Old files were backed up, not deleted."
fi
