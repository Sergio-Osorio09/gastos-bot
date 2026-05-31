#!/usr/bin/env bash
# Setup del bot de gastos en una VM Ubuntu (Oracle Cloud Always Free).
# Instala dependencias del sistema, crea el venv e instala requirements.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo ">> Instalando dependencias del sistema (python3, venv, pip)..."
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip

echo ">> Creando entorno virtual e instalando dependencias..."
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt

echo ""
echo ">> Dependencias instaladas."
echo ">> Siguientes pasos:"
echo "   1) Crea el archivo .env en: $PROJECT_DIR/.env  (con tus 4 variables)"
echo "   2) Instala el servicio 24/7:  sudo bash deploy/install-service.sh"
