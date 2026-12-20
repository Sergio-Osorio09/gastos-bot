"""Pruebas de las fechas reales, las columnas Origen / Op banco / Ref y la migración del Sheet."""
import os, sys, re, io, contextlib
from datetime import date
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ.setdefault("GOOGLE_CREDENTIALS_JSON", "{}")
import sheets, migracion, email_watcher as ew

fallos = 0
def check(cond, msg):
    global fallos
    print(("OK   " if cond else "FAIL ") + msg)
    fallos += 0 if cond else 1

# ── 1. Fechas ──
s = sheets.fecha_celda("01/01/2026")
check(s == 46023 and isinstance(s, int), f"01/01/2026 -> número de serie 46023 ({s})")
check(sheets.fecha_txt(46023) == "01/01/2026" and sheets.fecha_txt("46023") == "01/01/2026"
      and sheets.fecha_txt(46023.0) == "01/01/2026", "Número de serie -> dd/mm/aaaa")
check(sheets.fecha_txt("2026-01-01") == "01/01/2026" and sheets.fecha_txt("1/2/2026") == "01/02/2026",
      "ISO y d/m/aaaa -> dd/mm/aaaa")
check(sheets.fecha_txt("") == "" and sheets.fecha_txt("hola") == "hola" and sheets.fecha_celda("hola") == "hola"
      and sheets.fecha_txt("15") == "15", "Lo que no es fecha queda igual")
check(all(sheets.fecha_txt(sheets.fecha_celda(f)) == f for f in ("29/02/2028", "31/12/2026", "10/07/2026")),
      "Ida y vuelta texto -> serie -> texto")

# ── 2. Observaciones viejas <-> columnas nuevas ──
R = "T20261215123456789012"
casos = {
    "Auto-email · Op 8903653": ("Correo", "8903653", "", ""),
    f"Auto-email · Op 0709270 · Ref {R}": ("Correo", "0709270", "", R),
    "Auto-email · Tarj. ****1234": ("Correo", "", "Tarj. ****1234", ""),
    f"Auto-email · Op 1 · Tarj. ****1 · Ref {R}": ("Correo", "1", "Tarj. ****1", R),
    "Atajo": ("Atajo", "", "", ""), "Ajuste de saldo": ("Cuadre", "", "", ""),
    "Ingreso fijo": ("Ingreso fijo", "", "", ""), "": ("Manual", "", "", ""),
    f"Ref {R}": ("Manual", "", "", R), f"me presto · Ref {R}": ("Manual", "", "me presto", R),
    "cumple de mama": ("Manual", "", "cumple de mama", ""),
}
for obs, esperado in casos.items():
    sep = sheets.separar_obs(obs)
    check(sep == esperado and sheets.obs_legada(*sep) == obs, f"'{obs}' -> {sep}")

# ── 3. Hoja que se comporta como Google (valores crudos + formato de la columna A) ──
class Libro:
    def __init__(self, hoja): self.hojas = [hoja]
    def worksheets(self): return self.hojas
    def duplicate_sheet(self, sid, insert_sheet_index=None, new_sheet_name=None):
        copia = HojaGoogle([f[:] for f in self.hojas[0].celdas]); copia.title = new_sheet_name
        copia.fecha_formato = self.hojas[0].fecha_formato; self.hojas.append(copia)
class HojaGoogle:
    def __init__(self, filas):
        self.celdas = [list(f) for f in filas]; self.fecha_formato = False
        self.title, self.id, self.row_count = "Movimientos", 0, 988
        self.spreadsheet = Libro(self); self.escrituras = 0
    def _ver(self, v, col):
        if col == 0 and self.fecha_formato and isinstance(v, (int, float)):
            return sheets.fecha_txt(v)
        return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
    def get_all_values(self):
        ancho = max(len(f) for f in self.celdas)
        return [[self._ver(v, i) for i, v in enumerate(f)] + [""] * (ancho - len(f)) for f in self.celdas]
    def _poner(self, rango, valores):
        m = re.match(r"([A-Z])(\d+)", rango); c0, r0 = ord(m[1]) - 65, int(m[2])
        for di, fila in enumerate(valores):
            f = self.celdas[r0 - 1 + di]; f += [""] * (c0 + len(fila) - len(f))
            for dj, v in enumerate(fila): f[c0 + dj] = v
    def batch_update(self, data, raw=True):
        self.escrituras += 1
        for d in data: self._poner(d["range"], d["values"])
    def format(self, rango, fmt): self.fecha_formato = fmt["numberFormat"].get("type") == "DATE"
    def get(self, rango, value_render_option=None): return [[f[0]] for f in self.celdas[1:]]
    def append_row(self, fila, value_input_option=None):
        self.celdas.append(list(fila)); n = len(self.celdas)
        return {"updates": {"updatedRange": f"Movimientos!A{n}:M{n}"}}
    def append_rows(self, filas, value_input_option=None):
        n0 = len(self.celdas) + 1
        for f in filas: self.celdas.append(list(f))
        return {"updates": {"updatedRange": f"Movimientos!A{n0}:M{len(self.celdas)}"}}
    def delete_rows(self, i): del self.celdas[i - 1]
    def update(self, range_name, values, value_input_option=None): self._poner(range_name, values)

# Escribir: fecha real y Op como texto (con su cero)
hoja = HojaGoogle([sheets.ENCABEZADOS[:]]); hoja.fecha_formato = True
sheets.get_sheet = lambda: hoja
ref = sheets.registrar_movimiento("20/12/2026", "10:00", "Gasto", "BCP", "Yape", 15.0, "Pan", "", fuente=sheets.FUENTE_CORREO, op="0709270")
check(isinstance(hoja.celdas[1][0], int) and hoja.celdas[1][10:] == ["Correo", "0709270", ""], "Se escribe la fecha como número de serie y Op como texto")
r = sheets.obtener_todos()[0]
check(r["Fecha"] == "20/12/2026" and r["Op banco"] == "0709270" and r["Monto"] == 15 and r["Año"] == 2026,
      f"Leer: Fecha dd/mm/aaaa, Op con su cero, Monto y Año números ({r['Fecha']}, {r['Op banco']}, {r['Monto']})")
check(ref == (2, sheets.huella(hoja.get_all_values()[1])), "La huella devuelta coincide con la fila leída")
check(ew._ya_en_sheet({"op": "0709270", "movs": []}, sheets.obtener_todos())
      and not ew._ya_en_sheet({"op": "709270", "movs": []}, sheets.obtener_todos()), "Anti-duplicados por 'Op banco' (exacto)")

# Fila escrita fuera del rango con formato (Google la mostraría como número): igual se lee bien
hoja.fecha_formato = False
check(hoja.get_all_values()[1][0] == "46376" and sheets.obtener_todos()[0]["Fecha"] == "20/12/2026"
      and sheets._localizar(sheets._leer(hoja), 2, ref[1]) == 2, "Fecha sin formato (número) se lee igual y los botones funcionan")

# ── 4. Migración de una hoja con el formato viejo ──
VIEJO = sheets.ENCABEZADOS[:10]
filas_viejas = [VIEJO,
    ["10/07/2026", "17:31", "Gasto", "BCP", "Tarjeta débito", 4.5, "TAMBO", "Auto-email · Op 8903653", "Julio 2026", 2026],
    ["11/07/2026", "09:00", "Transferencia", "BN", "Yape", -60, "Transferencia a BCP", f"Auto-email · Op 0709270 · Ref {R}", "Julio 2026", 2026],
    ["11/07/2026", "09:00", "Transferencia", "BCP", "Yape", 60, "Transferencia desde BN", f"Auto-email · Op 0709270 · Ref {R}", "Julio 2026", 2026],
    ["12/07/2026", "13:10", "Gasto", "BN", "Tarjeta débito", 30, "KFC", "Auto-email · Tarj. ****1234", "Julio 2026", 2026],
    ["", "", "", "", "", "", "", "", "", ""],
    ["13/07/2026", "08:00", "Gasto", "Efectivo", "Efectivo", 1.5, "Pasaje", "", "Julio 2026", 2026],
]
hoja = HojaGoogle(filas_viejas); sheets.get_sheet = lambda: hoja
antes = hoja.get_all_values()
huellas_viejas = {n: sheets._md5(antes[n - 1], sheets._COLS_HUELLA_LEGADA) for n in range(2, 8)}

with contextlib.redirect_stdout(io.StringIO()) as out:
    cod = migracion.main([])
check(cod == 0 and hoja.escrituras == 0 and "Simulacro" in out.getvalue() and len(hoja.spreadsheet.hojas) == 1,
      "Simulacro: no escribe nada ni crea respaldo")
check("Origen: Correo 4, Manual 1" in out.getvalue() and "con cero a la izquierda: 2" in out.getvalue(), "Simulacro resume lo que cambiaría")

with contextlib.redirect_stdout(io.StringIO()) as out:
    cod = migracion.main(["--aplicar"])
desp = hoja.get_all_values()
check(cod == 0 and "verificada" in out.getvalue(), "Migración aplicada y verificada")
check(len(hoja.spreadsheet.hojas) == 2 and hoja.spreadsheet.hojas[1].title.startswith("Respaldo Movimientos")
      and hoja.spreadsheet.hojas[1].get_all_values() == antes, "Antes de escribir guarda una copia de la pestaña")
check(desp[0] == sheets.ENCABEZADOS, "Encabezados nuevos: Origen, Op banco, Ref")
check(desp[3][:10] == antes[3][:7] + ["", "Julio 2026", "2026"] and desp[3][10:] == ["Correo", "0709270", R],
      f"Transferencia: Observaciones libre, Op con su cero, Ref en su columna ({desp[3]})")
check(desp[4][7] == "Tarj. ****1234" and desp[6][10] == "Manual" and desp[5] == [""] * 13, "Notas se quedan; fila en blanco intacta")
check(all(isinstance(f[0], int) for f in hoja.celdas[1:] if f[1]) and [f[0] for f in desp[1:]] == [f[0] for f in antes[1:]],
      "Fechas reales que se ven igual que antes")
check(all(sheets._localizar(sheets._leer(hoja), n, h) == n for n, h in huellas_viejas.items() if antes[n - 1][1]),
      "Los botones de notificaciones anteriores a la migración siguen encontrando su fila")
check(ew._ya_en_sheet({"op": "8903653", "movs": []}, sheets.obtener_todos()), "Anti-duplicados reconoce las filas migradas")
ok, info = sheets.borrar_fila(3, huellas_viejas[3])
check(ok and len(hoja.celdas) == 5 and all(f[2] != "Transferencia" for f in hoja.celdas[1:]),
      "Borrar una transferencia migrada borra su pareja (por la columna Ref)")
with contextlib.redirect_stdout(io.StringIO()) as out:
    cod = migracion.main(["--aplicar"])
check(cod == 0 and "ya está migrada" in out.getvalue() and len(hoja.spreadsheet.hojas) == 2, "Correrla otra vez no hace nada")

# Problemas: no migra
try:
    migracion.planear([["Fecha", "Hora"]]); raro = False
except ValueError:
    raro = True
check(raro, "Encabezados inesperados -> no migra")
p = migracion.planear([VIEJO, ["hola", "1", "Gasto", "BCP", "x", 1, "d", "", "Julio 2026", 2026, "algo"]])
check(any("no reconocida" in x for x in p["problemas"]) and any("después de la columna J" in x for x in p["problemas"]),
      "Fecha no reconocida o datos en K:M -> problemas, no migra")

# Si la verificación falla, deshace
hoja = HojaGoogle(filas_viejas); sheets.get_sheet = lambda: hoja
antes = hoja.get_all_values()
original = migracion.aplicar
def aplicar_con_error(ws, valores, plan):
    original(ws, valores, plan); ws.celdas[2][6] = "CAMBIADO"
migracion.aplicar = aplicar_con_error
with contextlib.redirect_stdout(io.StringIO()) as out:
    cod = migracion.main(["--aplicar"])
migracion.aplicar = original
hoja.celdas[2][6] = antes[2][6]  # lo que "rompió" la prueba
check(cod == 1 and "deshago" in out.getvalue() and hoja.get_all_values() == [f + [""] * 3 for f in antes],
      "Si algo no cuadra, deja A, H y K:M como estaban")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
