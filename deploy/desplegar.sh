#!/usr/bin/env bash
# Despliega el código a la VM: pruebas -> respaldo -> copia -> reinicio -> verificación.
# Si los servicios no quedan bien, vuelve solo a la versión anterior.
#
# Uso (desde la raíz del proyecto, en Git Bash o Linux):
#   bash deploy/desplegar.sh             despliega el último commit (exige el árbol limpio)
#   bash deploy/desplegar.sh --forzar    despliega aunque haya cambios sin commit
#   bash deploy/desplegar.sh --revertir  vuelve a la versión del último respaldo
#
# Configuración en deploy/vm.conf (no se sube a git; ver deploy/vm.conf.example).
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"
[ -f deploy/vm.conf ] || { echo "Falta deploy/vm.conf (copia deploy/vm.conf.example y complétalo)."; exit 1; }
# shellcheck source=/dev/null
source deploy/vm.conf
: "${VM:?Falta VM en deploy/vm.conf}" "${CLAVE:?Falta CLAVE en deploy/vm.conf}"
DIR="${DIR:-/home/ubuntu/gastos-bot}"
SSH=(ssh -i "$CLAVE" -o ConnectTimeout=15 "$VM")
MODO="${1:-}"

paso() { echo; echo ">> $*"; }

remoto_reiniciar_y_verificar() {
  "${SSH[@]}" "bash -s" <<EOF
set -e
sudo systemctl restart gastos-bot gastos-email
sleep 25
fallo=0
for s in gastos-bot gastos-email; do
  if [ "\$(systemctl is-active \$s)" != "active" ]; then echo "   \$s NO está activo"; fallo=1; fi
done
errores=\$(sudo journalctl -u gastos-bot -u gastos-email --since "-30s" --no-pager | grep -ci "traceback" || true)
if [ "\$errores" != "0" ]; then echo "   Hay \$errores traceback(s) en los logs:"; sudo journalctl -u gastos-bot -u gastos-email --since "-30s" --no-pager | grep -i -A3 "traceback" | tail -20; fallo=1; fi
exit \$fallo
EOF
}

restaurar() {  # $1 = carpeta de respaldo en la VM
  "${SSH[@]}" "set -e; cd '$DIR' && cp '$1'/src/*.py src/ && cp '$1'/requirements.txt . && echo '   Restaurado $1'"
}

if [ "$MODO" = "--revertir" ]; then
  ULTIMO=$("${SSH[@]}" "ls -1d '$DIR'/backups/*/ 2>/dev/null | sort | tail -1")
  [ -n "$ULTIMO" ] || { echo "No hay respaldos en $DIR/backups"; exit 1; }
  paso "Volviendo a $ULTIMO"
  restaurar "${ULTIMO%/}"
  remoto_reiniciar_y_verificar && echo "Listo: versión anterior en marcha." || { echo "Los servicios no quedaron bien, revisa la VM."; exit 1; }
  exit 0
fi

# 1. Pruebas
paso "Corriendo pruebas"
PY=venv/Scripts/python.exe; [ -x "$PY" ] || PY=venv/bin/python
"$PY" tests/correr.py || { echo "Hay pruebas que fallan: no se despliega."; exit 1; }

# 2. Árbol limpio (lo desplegado = un commit)
VERSION=$(git rev-parse --short HEAD)
if [ -n "$(git status --porcelain -- src requirements.txt)" ]; then
  if [ "$MODO" != "--forzar" ]; then
    echo "Hay cambios sin commit en src/ o requirements.txt. Haz commit primero o usa --forzar."
    exit 1
  fi
  VERSION="$VERSION+cambios-locales"
fi

# 3. Respaldo en la VM (código, estado y .env); se guardan los 10 últimos
SELLO=$(date +%Y%m%d-%H%M%S)
RESPALDO="$DIR/backups/$SELLO"
paso "Respaldando la versión actual en $RESPALDO"
"${SSH[@]}" "set -e; cd '$DIR'; mkdir -p '$RESPALDO/src'; cp src/*.py '$RESPALDO/src/'; cp requirements.txt '$RESPALDO/'; \
  cp -p *.json '$RESPALDO/' 2>/dev/null || true; cp .env '$RESPALDO/.env'; chmod 600 '$RESPALDO/.env'; \
  ls -1d backups/*/ | sort | head -n -10 | xargs -r rm -rf"

# 4. Copia del código (src/ completo + requirements.txt)
paso "Copiando código (versión $VERSION)"
REQ_ANTES=$("${SSH[@]}" "md5sum '$DIR/requirements.txt' | cut -d' ' -f1")
tar czf - src/*.py requirements.txt | "${SSH[@]}" "tar xzf - -C '$DIR' && echo '$VERSION' > '$DIR/VERSION'"
REQ_DESPUES=$("${SSH[@]}" "md5sum '$DIR/requirements.txt' | cut -d' ' -f1")
if [ "$REQ_ANTES" != "$REQ_DESPUES" ]; then
  paso "requirements.txt cambió: instalando dependencias"
  "${SSH[@]}" "cd '$DIR' && ./venv/bin/pip install -q -r requirements.txt"
fi

# 5. Reinicio y verificación (con vuelta atrás automática)
paso "Reiniciando servicios y verificando"
if remoto_reiniciar_y_verificar; then
  echo; echo "Desplegado: versión $VERSION. Respaldo anterior: $RESPALDO"
else
  paso "Algo salió mal: volviendo a la versión anterior"
  restaurar "$RESPALDO"
  remoto_reiniciar_y_verificar || true
  echo "Se restauró la versión anterior. Revisa los errores de arriba."
  exit 1
fi
