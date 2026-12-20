"""Pruebas de la reutilización de la conexión a Google Sheets."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ["GOOGLE_CREDENTIALS_JSON"] = "{}"
import sheets

fallos = 0
def check(cond, msg):
    global fallos
    print(("OK   " if cond else "FAIL ") + msg)
    fallos += 0 if cond else 1

# Google simulado: cuenta cuántas veces se abre la hoja; los datos viven "en Google".
EN_GOOGLE = [sheets.ENCABEZADOS[:], ["21/12/2026", "08:00", "Gasto", "BCP", "Yape", 5, "Pan", "", "Diciembre 2026", 2026]]
aperturas = []
falla_lectura = [0]
class Hoja:
    def __init__(self): aperturas.append(self)
    def get_all_records(self):
        if falla_lectura[0]:
            falla_lectura[0] -= 1
            raise ConnectionError("conexion reiniciada")
        return [dict(zip(EN_GOOGLE[0], r)) for r in EN_GOOGLE[1:]]
class Libro:
    def worksheet(self, nombre): return Hoja()
class Cliente:
    def open_by_key(self, k): return Libro()
sheets.Credentials.from_service_account_info = staticmethod(lambda d, scopes=None: object())
sheets.gspread.authorize = lambda creds: Cliente()
sheets.time.sleep = lambda s: None
reloj = [1000.0]
sheets.time.time = lambda: reloj[0]

sheets.obtener_todos(); sheets.obtener_todos(); sheets.obtener_todos()
check(len(aperturas) == 1, f"3 consultas abren la hoja una sola vez (abrió {len(aperturas)})")

EN_GOOGLE.append(["21/12/2026", "09:00", "Gasto", "BN", "Tarjeta débito", 30, "KFC", "Auto-email", "Diciembre 2026", 2026])
check(len(sheets.obtener_todos()) == 2 and len(aperturas) == 1,
      "Lo que escribe otro proceso (el lector) aparece al instante: los datos no se guardan en memoria")

falla_lectura[0] = 1
regs = sheets.obtener_todos()
check(len(regs) == 2, "Un error de red se reintenta y la consulta igual responde")
sheets.obtener_todos()
check(len(aperturas) == 2, "Tras un error, la siguiente consulta abre una conexión nueva")

reloj[0] += sheets.CONEXION_MAX_SEG - 1; sheets.obtener_todos()
check(len(aperturas) == 2, "Antes de una hora reusa la conexión")
reloj[0] += 2; sheets.obtener_todos()
check(len(aperturas) == 3, "Pasada una hora la reabre por precaución")

falla_lectura[0] = 5
try:
    sheets.obtener_todos(); lanzo = False
except ConnectionError:
    lanzo = True
check(lanzo and sheets._conexion["hoja"] is None, "Si Google sigue caído, avisa el error y no deja una conexión rota guardada")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
