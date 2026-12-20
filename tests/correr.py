"""Corre todas las pruebas (tests/test_*.py) y resume el resultado.

Uso:  python tests/correr.py        (desde la raíz del proyecto, con el venv)
Sale con código 1 si alguna falla. No toca Google Sheets, Gmail ni Telegram: todo es simulado
y los archivos de estado se escriben en carpetas temporales. Los datos de prueba son inventados.
"""
import os
import sys
import glob
import subprocess

AQUI = os.path.dirname(os.path.abspath(__file__))

def main():
    archivos = sorted(glob.glob(os.path.join(AQUI, "test_*.py")))
    entorno = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONWARNINGS="ignore")
    # Valores de prueba: nunca los reales del .env
    entorno.update({"TELEGRAM_TOKEN": "", "TELEGRAM_CHAT_ID": "1", "GOOGLE_CREDENTIALS_JSON": "{}",
                    "MI_CELULAR": "900000001", "TITULAR_NOMBRE": "Juan Carlos Perez Gomez"})
    malos = []
    for ruta in archivos:
        nombre = os.path.basename(ruta)
        r = subprocess.run([sys.executable, ruta], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=entorno, cwd=AQUI)
        oks = r.stdout.count("\nOK") + r.stdout.startswith("OK")
        if r.returncode == 0:
            print(f"  ok    {nombre} ({oks} comprobaciones)")
        else:
            malos.append(nombre)
            print(f"  FALLA {nombre}")
            detalle = [l for l in (r.stdout + r.stderr).splitlines() if l.startswith("FAIL") or "Error" in l]
            for linea in detalle[-15:]:
                print(f"        {linea}")
    print(f"\n{len(archivos) - len(malos)}/{len(archivos)} archivos de prueba pasan.")
    return 1 if malos else 0

if __name__ == "__main__":
    sys.exit(main())
