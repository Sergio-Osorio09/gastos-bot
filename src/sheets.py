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
HOJA_NOMBRE = "Gastos"

EMOJIS = {
    "comida": "🍽️",
    "transporte": "🚌",
    "entretenimiento": "🎮",
    "servicios": "💡",
    "salidas": "🎉",
    "otros": "📦",
}

EMOJIS_TARJETA = {
    "bcp": "🏦",
    "interbank": "💳",
    "efectivo": "💵",
}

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
    """Ejecuta una operación de red; si falla por error transitorio, reintenta.
    Útil para tirones momentáneos de la API de Google (auth, conexión, lectura)."""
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

def registrar_gasto(fecha, hora, categoria, monto, tarjeta, descripcion) -> bool:
    """
    Columnas: Fecha | Hora | Categoría | Monto | Tarjeta | Descripción | Mes
    """
    try:
        sheet = _con_reintentos(get_sheet)
        fila = [fecha, hora, categoria.capitalize(), monto, tarjeta.upper(), descripcion, mes_actual()]
        # RAW: guarda los valores como texto literal; evita que Sheets convierta
        # "Mayo 2026" o la fecha a un formato distinto que luego no coincida al filtrar.
        sheet.append_row(fila, value_input_option="RAW")
        return True
    except Exception as e:
        print(f"Error al registrar: {e}")
        return False

def obtener_todos_los_gastos():
    """Columnas esperadas: Fecha, Hora, Categoría, Monto, Tarjeta, Descripción, Mes"""
    sheet = _con_reintentos(get_sheet)
    return _con_reintentos(lambda: sheet.get_all_records())

def obtener_gastos_mes():
    """Registros del mes actual (para gráficos y reportes)."""
    return _filtrar_mes(obtener_todos_los_gastos())

def _filtrar_mes(registros):
    objetivo = mes_actual().strip().lower()
    return [r for r in registros if str(r.get("Mes", "")).strip().lower() == objetivo]

def _filtrar_tarjeta(registros, tarjeta):
    return [r for r in registros if r.get("Tarjeta", "").lower() == tarjeta.lower()]

def _formatear_resumen_categorias(gastos, titulo) -> str:
    if not gastos:
        return f"📭 No hay gastos en *{titulo}*."

    total = sum(float(r.get("Monto", 0)) for r in gastos)
    por_categoria = {}
    for r in gastos:
        cat = r.get("Categoría", "Otros")
        por_categoria[cat] = por_categoria.get(cat, 0) + float(r.get("Monto", 0))

    lineas = [f"📊 *{titulo}*\n"]
    for cat, subtotal in sorted(por_categoria.items(), key=lambda x: -x[1]):
        emoji = EMOJIS.get(cat.lower(), "📦")
        porcentaje = (subtotal / total * 100) if total > 0 else 0
        lineas.append(f"{emoji} {cat}: S/ {subtotal:.2f} ({porcentaje:.0f}%)")

    lineas.append(f"\n💰 *Total: S/ {total:.2f}*")
    lineas.append(f"📝 {len(gastos)} transacciones")
    return "\n".join(lineas)

def obtener_resumen_mes() -> str:
    try:
        registros = obtener_todos_los_gastos()
        gastos = _filtrar_mes(registros)

        if not gastos:
            return f"📭 No hay gastos en *{mes_actual()}*."

        total = sum(float(r.get("Monto", 0)) for r in gastos)
        por_categoria = {}
        por_tarjeta = {}
        for r in gastos:
            cat = r.get("Categoría", "Otros")
            tar = r.get("Tarjeta", "EFECTIVO").upper()
            monto = float(r.get("Monto", 0))
            por_categoria[cat] = por_categoria.get(cat, 0) + monto
            por_tarjeta[tar] = por_tarjeta.get(tar, 0) + monto

        lineas = [f"📊 *Resumen de {mes_actual()}*\n"]
        lineas.append("*Por categoría:*")
        for cat, subtotal in sorted(por_categoria.items(), key=lambda x: -x[1]):
            emoji = EMOJIS.get(cat.lower(), "📦")
            porcentaje = (subtotal / total * 100) if total > 0 else 0
            lineas.append(f"{emoji} {cat}: S/ {subtotal:.2f} ({porcentaje:.0f}%)")

        lineas.append("\n*Por tarjeta:*")
        for tar, subtotal in sorted(por_tarjeta.items(), key=lambda x: -x[1]):
            emoji = EMOJIS_TARJETA.get(tar.lower(), "💳")
            lineas.append(f"{emoji} {tar}: S/ {subtotal:.2f}")

        lineas.append(f"\n💰 *Total: S/ {total:.2f}*")
        lineas.append(f"📝 {len(gastos)} transacciones")
        return "\n".join(lineas)
    except Exception as e:
        print(f"Error resumen mes: {e}")
        return "❌ No se pudo obtener el resumen."

def obtener_resumen_semana() -> str:
    try:
        registros = obtener_todos_los_gastos()
        hoy = datetime.now()
        hace_7_dias = hoy - timedelta(days=7)

        gastos = []
        for r in registros:
            try:
                fecha = datetime.strptime(r.get("Fecha", ""), "%d/%m/%Y")
                if hace_7_dias <= fecha <= hoy:
                    gastos.append(r)
            except:
                continue

        return _formatear_resumen_categorias(gastos, "Últimos 7 días")
    except Exception as e:
        print(f"Error resumen semana: {e}")
        return "❌ No se pudo obtener el resumen."

def obtener_total_categoria(categoria: str) -> str:
    try:
        registros = obtener_todos_los_gastos()
        objetivo_mes = mes_actual().strip().lower()
        gastos = [
            r for r in registros
            if str(r.get("Mes", "")).strip().lower() == objetivo_mes
            and r.get("Categoría", "").lower() == categoria.lower()
        ]

        if not gastos:
            return f"{EMOJIS.get(categoria, '📦')} Sin gastos en *{categoria}* este mes."

        total = sum(float(r.get("Monto", 0)) for r in gastos)
        emoji = EMOJIS.get(categoria.lower(), "📦")

        lineas = [f"{emoji} *{categoria.capitalize()} — {mes_actual()}*\n"]
        for r in gastos[-10:]:
            tar = r.get("Tarjeta", "EFECTIVO")
            lineas.append(f"• {r['Fecha']} — S/ {float(r['Monto']):.2f} — {tar} — {r['Descripción']}")

        if len(gastos) > 10:
            lineas.append(f"_...y {len(gastos)-10} más_")

        lineas.append(f"\n💰 *Total: S/ {total:.2f}* ({len(gastos)} gastos)")
        return "\n".join(lineas)
    except Exception as e:
        print(f"Error categoria: {e}")
        return "❌ No se pudo obtener el detalle."

def obtener_resumen_tarjeta(tarjeta: str) -> str:
    try:
        registros = obtener_todos_los_gastos()
        gastos = _filtrar_tarjeta(_filtrar_mes(registros), tarjeta)
        nombre = "BCP (débito)" if tarjeta == "bcp" else "Interbank (crédito)" if tarjeta == "interbank" else "Efectivo"
        return _formatear_resumen_categorias(gastos, f"{nombre} — {mes_actual()}")
    except Exception as e:
        print(f"Error resumen tarjeta: {e}")
        return "❌ No se pudo obtener el resumen."

def obtener_resumen_tarjeta_desde(tarjeta: str, fecha_desde_str: str) -> str:
    try:
        registros = obtener_todos_los_gastos()
        # Parsear fecha "DD/MM" → agregar año actual
        anio = datetime.now().year
        fecha_desde = datetime.strptime(f"{fecha_desde_str}/{anio}", "%d/%m/%Y")
        hoy = datetime.now()

        gastos = []
        for r in _filtrar_tarjeta(registros, tarjeta):
            try:
                fecha = datetime.strptime(r.get("Fecha", ""), "%d/%m/%Y")
                if fecha_desde <= fecha <= hoy:
                    gastos.append(r)
            except:
                continue

        nombre = "BCP (débito)" if tarjeta == "bcp" else "Interbank (crédito)" if tarjeta == "interbank" else "Efectivo"
        titulo = f"{nombre} desde {fecha_desde_str}"
        return _formatear_resumen_categorias(gastos, titulo)
    except Exception as e:
        print(f"Error resumen tarjeta desde: {e}")
        return "❌ Formato de fecha incorrecto. Usa DD/MM. Ejemplo: /bcp 01/05"

def obtener_total_gastado_tarjeta_mes(tarjeta: str) -> float:
    try:
        registros = obtener_todos_los_gastos()
        gastos = _filtrar_tarjeta(_filtrar_mes(registros), tarjeta)
        return sum(float(r.get("Monto", 0)) for r in gastos)
    except:
        return 0.0

def editar_ultimo_gasto(categoria, monto, tarjeta, descripcion) -> tuple:
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _con_reintentos(lambda: sheet.get_all_values())
        if len(todos) < 2:
            return False, "No hay gastos registrados."
        return editar_fila(len(todos), categoria, monto, tarjeta, descripcion)
    except Exception as e:
        print(f"Error editar: {e}")
        return False, str(e)

def borrar_ultimo_gasto() -> tuple:
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _con_reintentos(lambda: sheet.get_all_values())
        if len(todos) < 2:
            return False, "No hay gastos registrados."
        return borrar_fila(len(todos))
    except Exception as e:
        print(f"Error borrar: {e}")
        return False, str(e)

def obtener_resumen_dia() -> str:
    """Resumen de los gastos de HOY."""
    try:
        registros = obtener_todos_los_gastos()
        hoy = datetime.now().strftime("%d/%m/%Y")
        gastos = [r for r in registros if str(r.get("Fecha", "")).strip() == hoy]
        return _formatear_resumen_categorias(gastos, f"Hoy {hoy}")
    except Exception as e:
        print(f"Error resumen dia: {e}")
        return "❌ No se pudo obtener el resumen de hoy."

def obtener_ultimos(n=5):
    """Devuelve los últimos n gastos como lista de (fila_en_sheet, registro_dict),
    del más reciente al más antiguo. fila_en_sheet es 1-based (incluye encabezado)."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _con_reintentos(lambda: sheet.get_all_values())
        if len(todos) < 2:
            return []
        encab = todos[0]
        resultado = []
        for fila in range(len(todos), 1, -1):  # de la última fila hasta la 2
            registro = dict(zip(encab, todos[fila - 1]))
            resultado.append((fila, registro))
            if len(resultado) >= n:
                break
        return resultado
    except Exception as e:
        print(f"Error obtener ultimos: {e}")
        return []

def borrar_fila(fila: int) -> tuple:
    """Borra una fila específica (1-based, incluyendo encabezado en fila 1)."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _con_reintentos(lambda: sheet.get_all_values())
        if fila < 2 or fila > len(todos):
            return False, "Ese gasto ya no existe."
        info_gasto = " | ".join(str(v) for v in todos[fila - 1])
        _con_reintentos(lambda: sheet.delete_rows(fila))
        return True, info_gasto
    except Exception as e:
        print(f"Error borrar fila: {e}")
        return False, str(e)

def editar_fila(fila: int, categoria, monto, tarjeta, descripcion) -> tuple:
    """Edita una fila específica conservando su Fecha y Hora; recalcula el Mes según la fecha."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _con_reintentos(lambda: sheet.get_all_values())
        if fila < 2 or fila > len(todos):
            return False, "Ese gasto ya no existe."
        fecha = todos[fila - 1][0]
        hora = todos[fila - 1][1]
        try:
            mes = mes_actual(datetime.strptime(fecha, "%d/%m/%Y"))
        except Exception:
            mes = mes_actual()
        nuevos_valores = [fecha, hora, categoria.capitalize(), monto, tarjeta.upper(), descripcion, mes]
        _con_reintentos(lambda: sheet.update(
            range_name=f"A{fila}:G{fila}", values=[nuevos_valores], value_input_option="RAW"))
        return True, "ok"
    except Exception as e:
        print(f"Error editar fila: {e}")
        return False, str(e)
