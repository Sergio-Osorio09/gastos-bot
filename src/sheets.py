import os
import json
import time
from datetime import datetime, timedelta
import gspread
from google.oauth2.service_account import Credentials

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

SPREADSHEET_ID = os.environ.get("SPREADSHEET_ID")
HOJA_NOMBRE = "Movimientos"

# Encabezados, en el orden de columnas A..K
ENCABEZADOS = [
    "Fecha", "Hora", "Tipo", "Categoría", "Cuenta", "Método de pago",
    "Monto", "Descripción", "Observaciones", "Mes", "Año",
]

EMOJIS_CAT = {
    "Alimentación": "🍽️", "Transporte": "🚌", "Servicios": "💡", "Salud": "💊",
    "Educación": "📚", "Entretenimiento": "🎮", "Ropa": "👕", "Otros": "📦",
    "Sueldo": "💼", "Inversiones": "📈", "Negocios": "🏪", "Ahorro": "🐷",
}
EMOJIS_TIPO = {"Ingreso": "💰", "Gasto": "💸", "Ahorro": "🐷"}
EMOJIS_CUENTA = {"BCP": "🏦", "Interbank": "💳", "Efectivo": "💵"}

# Nombre de mes en español, fijo (NO depende del locale del sistema operativo).
MESES_ES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
    7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
}

def mes_actual(dt=None) -> str:
    """Devuelve el mes en formato fijo 'Mayo 2026', igual en cualquier sistema."""
    dt = dt or datetime.now()
    return f"{MESES_ES[dt.month]} {dt.year}"

def _con_reintentos(operacion, intentos=3, espera=1.0):
    """Ejecuta una operación de red; si falla por error transitorio, reintenta."""
    ultima_exc = None
    for i in range(intentos):
        try:
            return operacion()
        except Exception as e:
            ultima_exc = e
            if i < intentos - 1:
                time.sleep(espera * (i + 1))
    raise ultima_exc

def get_sheet():
    creds_json = os.environ.get("GOOGLE_CREDENTIALS_JSON")
    creds_dict = json.loads(creds_json)
    creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
    client = gspread.authorize(creds)
    return client.open_by_key(SPREADSHEET_ID).worksheet(HOJA_NOMBRE)

# ── Escritura ───────────────────────────────────────────────────────────────

def registrar_movimiento(fecha, hora, tipo, categoria, cuenta, metodo, monto, descripcion, observaciones="") -> bool:
    """Columnas: Fecha|Hora|Tipo|Categoría|Cuenta|Método de pago|Monto|Descripción|Observaciones|Mes|Año"""
    try:
        sheet = _con_reintentos(get_sheet)
        fila = [fecha, hora, tipo, categoria, cuenta, metodo, monto, descripcion,
                observaciones, mes_actual(), datetime.now().year]
        sheet.append_row(fila, value_input_option="RAW")
        return True
    except Exception as e:
        print(f"Error al registrar: {e}")
        return False

# ── Lectura / helpers ─────────────────────────────────────────────────────────

def obtener_todos():
    sheet = _con_reintentos(get_sheet)
    return _con_reintentos(lambda: sheet.get_all_records())

def _monto(r) -> float:
    try:
        return float(r.get("Monto", 0) or 0)
    except (ValueError, TypeError):
        return 0.0

def _filtrar_mes(regs):
    objetivo = mes_actual().strip().lower()
    return [r for r in regs if str(r.get("Mes", "")).strip().lower() == objetivo]

def _por_tipo(regs, tipo):
    return [r for r in regs if str(r.get("Tipo", "")).strip().lower() == tipo.lower()]

def _gastos_por_categoria(gastos):
    por = {}
    for r in gastos:
        c = str(r.get("Categoría", "Otros")) or "Otros"
        por[c] = por.get(c, 0) + _monto(r)
    return por

def obtener_gastos_mes():
    """Gastos del mes actual (para gráficos)."""
    return _por_tipo(_filtrar_mes(obtener_todos()), "Gasto")

# ── Resúmenes ───────────────────────────────────────────────────────────────

def obtener_resumen_mes() -> str:
    """Mini-dashboard del mes: ingresos, gastos, ahorro, saldo, % ahorro, desglose."""
    try:
        regs = _filtrar_mes(obtener_todos())
        if not regs:
            return f"📭 No hay movimientos en *{mes_actual()}*."

        gastos_l = _por_tipo(regs, "Gasto")
        ingresos = sum(_monto(r) for r in _por_tipo(regs, "Ingreso"))
        gastos = sum(_monto(r) for r in gastos_l)
        ahorro = sum(_monto(r) for r in _por_tipo(regs, "Ahorro"))
        saldo = ingresos - gastos
        pct = (ahorro / ingresos * 100) if ingresos > 0 else 0

        L = [f"📊 *Resumen de {mes_actual()}*\n"]
        L.append(f"💰 Ingresos: S/ {ingresos:.2f}")
        L.append(f"💸 Gastos: S/ {gastos:.2f}")
        L.append(f"🐷 Ahorro: S/ {ahorro:.2f}")
        L.append(f"⚖️ Saldo (ing−gas): S/ {saldo:.2f}")
        L.append(f"📈 % de ahorro: {pct:.0f}%")

        if gastos_l:
            L.append("\n*Gastos por categoría:*")
            for c, v in sorted(_gastos_por_categoria(gastos_l).items(), key=lambda x: -x[1]):
                e = EMOJIS_CAT.get(c, "📦")
                p = (v / gastos * 100) if gastos > 0 else 0
                L.append(f"{e} {c}: S/ {v:.2f} ({p:.0f}%)")
            por_cuenta = {}
            for r in gastos_l:
                cu = str(r.get("Cuenta", "")) or "—"
                por_cuenta[cu] = por_cuenta.get(cu, 0) + _monto(r)
            L.append("\n*Gastos por cuenta:*")
            for cu, v in sorted(por_cuenta.items(), key=lambda x: -x[1]):
                L.append(f"{EMOJIS_CUENTA.get(cu, '💳')} {cu}: S/ {v:.2f}")

        L.append(f"\n📝 {len(regs)} movimientos")
        return "\n".join(L)
    except Exception as e:
        print(f"Error resumen mes: {e}")
        return "❌ No se pudo obtener el resumen."

def _formatear_periodo(movs, titulo) -> str:
    if not movs:
        return f"📭 No hay movimientos en *{titulo}*."
    gastos_l = _por_tipo(movs, "Gasto")
    ingresos = sum(_monto(r) for r in _por_tipo(movs, "Ingreso"))
    gastos = sum(_monto(r) for r in gastos_l)
    ahorro = sum(_monto(r) for r in _por_tipo(movs, "Ahorro"))

    L = [f"📊 *{titulo}*\n"]
    L.append(f"💰 Ingresos: S/ {ingresos:.2f}  ·  💸 Gastos: S/ {gastos:.2f}  ·  🐷 Ahorro: S/ {ahorro:.2f}")
    if gastos_l:
        L.append("\n*Gastos por categoría:*")
        for c, v in sorted(_gastos_por_categoria(gastos_l).items(), key=lambda x: -x[1]):
            e = EMOJIS_CAT.get(c, "📦")
            p = (v / gastos * 100) if gastos > 0 else 0
            L.append(f"{e} {c}: S/ {v:.2f} ({p:.0f}%)")
    L.append(f"\n📝 {len(movs)} movimientos")
    return "\n".join(L)

def obtener_resumen_dia() -> str:
    try:
        hoy = datetime.now().strftime("%d/%m/%Y")
        movs = [r for r in obtener_todos() if str(r.get("Fecha", "")).strip() == hoy]
        return _formatear_periodo(movs, f"Hoy {hoy}")
    except Exception as e:
        print(f"Error dia: {e}")
        return "❌ No se pudo obtener el resumen de hoy."

def obtener_resumen_semana() -> str:
    try:
        hoy = datetime.now()
        hace7 = hoy - timedelta(days=7)
        movs = []
        for r in obtener_todos():
            try:
                f = datetime.strptime(str(r.get("Fecha", "")), "%d/%m/%Y")
                if hace7 <= f <= hoy:
                    movs.append(r)
            except Exception:
                continue
        return _formatear_periodo(movs, "Últimos 7 días")
    except Exception as e:
        print(f"Error semana: {e}")
        return "❌ No se pudo obtener el resumen."

def obtener_total_categoria(categoria: str) -> str:
    try:
        objetivo = mes_actual().strip().lower()
        movs = [
            r for r in obtener_todos()
            if str(r.get("Mes", "")).strip().lower() == objetivo
            and str(r.get("Categoría", "")).strip().lower() == categoria.lower()
        ]
        e = EMOJIS_CAT.get(categoria, "📦")
        if not movs:
            return f"{e} Sin movimientos en *{categoria}* este mes."
        total = sum(_monto(r) for r in movs)
        L = [f"{e} *{categoria} — {mes_actual()}*\n"]
        for r in movs[-12:]:
            L.append(f"• {r.get('Fecha','')} — S/ {_monto(r):.2f} — {r.get('Cuenta','')} — {r.get('Descripción','')}")
        if len(movs) > 12:
            L.append(f"_...y {len(movs)-12} más_")
        L.append(f"\n💰 *Total: S/ {total:.2f}* ({len(movs)} mov.)")
        return "\n".join(L)
    except Exception as e:
        print(f"Error categoria: {e}")
        return "❌ No se pudo obtener el detalle."

def obtener_resumen_cuenta(cuenta: str) -> str:
    try:
        movs = [r for r in _filtrar_mes(obtener_todos())
                if str(r.get("Cuenta", "")).strip().lower() == cuenta.lower()]
        return _formatear_periodo(movs, f"{cuenta} — {mes_actual()}")
    except Exception as e:
        print(f"Error cuenta: {e}")
        return "❌ No se pudo obtener el resumen."

def obtener_resumen_cuenta_desde(cuenta: str, fecha_desde_str: str) -> str:
    try:
        anio = datetime.now().year
        desde = datetime.strptime(f"{fecha_desde_str}/{anio}", "%d/%m/%Y")
        hoy = datetime.now()
        movs = []
        for r in obtener_todos():
            if str(r.get("Cuenta", "")).strip().lower() != cuenta.lower():
                continue
            try:
                f = datetime.strptime(str(r.get("Fecha", "")), "%d/%m/%Y")
                if desde <= f <= hoy:
                    movs.append(r)
            except Exception:
                continue
        return _formatear_periodo(movs, f"{cuenta} desde {fecha_desde_str}")
    except Exception as e:
        print(f"Error cuenta desde: {e}")
        return "❌ Formato de fecha incorrecto. Usa DD/MM. Ejemplo: /bcp 01/05"

def obtener_total_gastado_cuenta_mes(cuenta: str) -> float:
    try:
        movs = [r for r in _por_tipo(_filtrar_mes(obtener_todos()), "Gasto")
                if str(r.get("Cuenta", "")).strip().lower() == cuenta.lower()]
        return sum(_monto(r) for r in movs)
    except Exception:
        return 0.0

# ── Edición / borrado por fila ─────────────────────────────────────────────────

def obtener_ultimos(n=5):
    """Últimos n movimientos como lista de (fila_en_sheet, registro_dict), del más reciente al más antiguo."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _con_reintentos(lambda: sheet.get_all_values())
        if len(todos) < 2:
            return []
        enc = todos[0]
        res = []
        for fila in range(len(todos), 1, -1):
            res.append((fila, dict(zip(enc, todos[fila - 1]))))
            if len(res) >= n:
                break
        return res
    except Exception as e:
        print(f"Error ultimos: {e}")
        return []

def fila_ultimo():
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _con_reintentos(lambda: sheet.get_all_values())
        return len(todos) if len(todos) >= 2 else None
    except Exception:
        return None

def borrar_fila(fila: int) -> tuple:
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _con_reintentos(lambda: sheet.get_all_values())
        if fila < 2 or fila > len(todos):
            return False, "Ese movimiento ya no existe."
        info = " | ".join(str(v) for v in todos[fila - 1][:8])
        _con_reintentos(lambda: sheet.delete_rows(fila))
        return True, info
    except Exception as e:
        print(f"Error borrar fila: {e}")
        return False, str(e)

def borrar_ultimo() -> tuple:
    fila = fila_ultimo()
    if not fila:
        return False, "No hay movimientos registrados."
    return borrar_fila(fila)

def editar_fila(fila: int, tipo, categoria, cuenta, metodo, monto, descripcion, observaciones="") -> tuple:
    """Edita una fila conservando su Fecha y Hora; recalcula Mes y Año según la fecha."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _con_reintentos(lambda: sheet.get_all_values())
        if fila < 2 or fila > len(todos):
            return False, "Ese movimiento ya no existe."
        fecha = todos[fila - 1][0]
        hora = todos[fila - 1][1] if len(todos[fila - 1]) > 1 else ""
        try:
            dt = datetime.strptime(fecha, "%d/%m/%Y")
            mes, anio = mes_actual(dt), dt.year
        except Exception:
            mes, anio = mes_actual(), datetime.now().year
        nuevos = [fecha, hora, tipo, categoria, cuenta, metodo, monto, descripcion, observaciones, mes, anio]
        _con_reintentos(lambda: sheet.update(
            range_name=f"A{fila}:K{fila}", values=[nuevos], value_input_option="RAW"))
        return True, "ok"
    except Exception as e:
        print(f"Error editar fila: {e}")
        return False, str(e)
