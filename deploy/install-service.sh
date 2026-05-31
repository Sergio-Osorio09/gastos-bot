#!/usr/bin/env bash
# Registra el bot como servicio systemd para que corra 24/7 y se reinicie solo.
# Uso:  sudo bash deploy/install-service.sh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE_USER="${SUDO_USER:-$(whoami)}"

if [ ! -f "$PROJECT_DIR/.env" ]; then
  echo "ERROR: falta $PROJECT_DIR/.env — crea ese archivo con tus 4 variables antes de continuar."
  exit 1
fi

echo ">> Instalando servicio gastos-bot (usuario: $SERVICE_USER, dir: $PROJECT_DIR)..."
sed -e "s|__PROJECT_DIR__|$PROJECT_DIR|g" -e "s|__USER__|$SERVICE_USER|g" \
  "$PROJECT_DIR/deploy/gastos-bot.service" | sudo tee /etc/systemd/system/gastos-bot.service > /dev/null

sudo systemctl daemon-reload
sudo systemctl enable --now gastos-bot

echo ""
echo ">> Servicio instalado y arrancado. Estado:"
sudo systemctl status gastos-bot --no-pager || true
echo ""
echo ">> Ver logs en vivo:   journalctl -u gastos-bot -f"
echo ">> Reiniciar:          sudo systemctl restart gastos-bot"
echo ">> Detener:            sudo systemctl stop gastos-bot"
