#!/usr/bin/env bash
# Setup del bot de gastos en una VM Ubuntu (Oracle Cloud Always Free).
# Instala dependencias del sistema, crea el venv e instala requirements.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo ">> Instalando Python 3.12 (en Ubuntu 22.04 viene del PPA deadsnakes)..."
sudo apt-get update -y
if ! command -v python3.12 >/dev/null; then
  sudo apt-get install -y software-properties-common
  sudo add-apt-repository -y ppa:deadsnakes/ppa
  sudo apt-get update -y
fi
sudo apt-get install -y python3.12 python3.12-venv

echo ">> Creando entorno virtual e instalando dependencias..."
python3.12 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt

echo ""
echo ">> Dependencias instaladas."
echo ">> Siguientes pasos:"
echo "   1) Crea el archivo .env en: $PROJECT_DIR/.env  (con tus 4 variables)"
echo "   2) Instala los servicios 24/7:  sudo bash deploy/install-service.sh"
