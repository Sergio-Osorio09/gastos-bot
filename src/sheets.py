import os
import re
import hashlib
import json
import time
from datetime import date, datetime, timedelta, timezone
import gspread
from google.oauth2.service_account import Credentials

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

SPREADSHEET_ID = os.environ.get("SPREADSHEET_ID")
HOJA_NOMBRE = "Movimientos"

# Encabezados, en el orden de columnas A..J (sin categoría)
ENCABEZADOS = [
    "Fecha", "Hora", "Tipo", "Cuenta", "Método de pago",
    "Monto", "Descripción", "Observaciones", "Mes", "Año",
    "Origen", "Op banco", "Ref",
]
# Origen: de dónde salió el movimiento. Op banco: número de operación del banco (anti-duplicados).
# Ref: une las 2 filas de una transferencia. Observaciones queda libre para notas del usuario.
FUENTE_MANUAL, FUENTE_CORREO, FUENTE_ATAJO, FUENTE_CUADRE, FUENTE_INGRESO = (
    "Manual", "Correo", "Atajo", "Cuadre", "Ingreso fijo")
# Antes de tener columnas propias, todo esto iba dentro de Observaciones:
# "Auto-email · Op 123 · <notas> · Ref T2026...". Se usa para leer filas viejas y migrarlas.
_MARCA_LEGADA = {FUENTE_CORREO: "Auto-email", FUENTE_ATAJO: "Atajo",
                 FUENTE_CUADRE: "Ajuste de saldo", FUENTE_INGRESO: "Ingreso fijo"}

def obs_legada(fuente, op, notas, ref) -> str:
    """Cómo se veía Observaciones antes de las columnas Origen / Op banco / Ref."""
    partes = [_MARCA_LEGADA.get(fuente, ""), f"Op {op}" if op else "", notas, f"Ref {ref}" if ref else ""]
    return " · ".join(p for p in partes if p)

def separar_obs(obs: str):
    """Inverso de obs_legada: 'Auto-email · Op 123 · Tarj. ****1 · Ref T1' ->
    (fuente, op, notas, ref). Lo que no es dato interno queda en notas."""
    fuente, op, ref, notas = FUENTE_MANUAL, "", "", []
    marcas = {v: k for k, v in _MARCA_LEGADA.items()}
    for i, parte in enumerate(p for p in str(obs or "").split(" · ") if p):
        if i == 0 and parte in marcas:
            fuente = marcas[parte]
        elif not op and not notas and re.fullmatch(r"Op \S+", parte):
            op = parte[3:]
        elif re.fullmatch(r"Ref T\d{14,20}", parte):
            ref = parte[4:]
        else:
            notas.append(parte)
    return fuente, op, " · ".join(notas), ref

# ── Fechas ────────────────────────────────────────────────────────────────────
# En el Sheet la Fecha es una fecha real (número de serie con formato dd/mm/aaaa), para que
# ordenar, filtrar y las tablas dinámicas funcionen. El código siempre trabaja con 'dd/mm/aaaa'.
_EPOCA = date(1899, 12, 30)
FORMATO_FECHA = {"type": "DATE", "pattern": "dd/mm/yyyy"}

def fecha_celda(fecha):
    """'20/12/2026' -> número de serie de Sheets. Si no es una fecha válida, se deja igual."""
    try:
        return (datetime.strptime(str(fecha).strip(), "%d/%m/%Y").date() - _EPOCA).days
    except ValueError:
        return fecha

def fecha_txt(valor) -> str:
    """Lo que devuelva el Sheet en la columna Fecha (texto, número de serie, ISO) -> 'dd/mm/aaaa'."""
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        n = float(valor)
    else:
        s = str(valor if valor is not None else "").strip()
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
        if m:
            return f"{int(m[1]):02d}/{int(m[2]):02d}/{m[3]}"
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            return f"{m[3]}/{m[2]}/{m[1]}"
        if not re.fullmatch(r"\d+(?:\.\d+)?", s):
            return s
        n = float(s)
    if 20000 < n < 80000:  # 1954..2119: es un número de serie de fecha
        return (_EPOCA + timedelta(days=int(n))).strftime("%d/%m/%Y")
    return str(valor)

# Hora de Perú (UTC-5, sin horario de verano). La VM corre en UTC, así que nunca usar ahora() a secas.
LIMA = timezone(timedelta(hours=-5), "America/Lima")

def ahora() -> datetime:
    """Fecha y hora actual de Lima (naive, para comparar con fechas leídas del Sheet)."""
    return datetime.now(LIMA).replace(tzinfo=None)

MESES_ES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
    7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
}

def mes_actual(dt=None) -> str:
    """Devuelve el mes en formato fijo 'Mayo 2026', igual en cualquier sistema."""
    dt = dt or ahora()
    return f"{MESES_ES[dt.month]} {dt.year}"

def _con_reintentos(operacion, intentos=3, espera=1.0):
    """Ejecuta una operación de red; si falla por error transitorio, reintenta."""
    ultima_exc = None
    for i in range(intentos):
        try:
            return operacion()
        except Exception as e:
            ultima_exc = e
            _olvidar_conexion()  # la próxima vez se abre una conexión nueva
            if i < intentos - 1:
                time.sleep(espera * (i + 1))
    raise ultima_exc

# Abrir la hoja tarda ~1 s (leerla, ~0.25 s), así que la conexión se reusa entre consultas.
# Cada lectura sigue pidiendo los datos al Sheet en ese momento (nada de datos guardados en
# memoria): el lector de correos es otro proceso y escribe por su cuenta.
CONEXION_MAX_SEG = 3600  # se reabre cada hora por precaución
_conexion = {"hoja": None, "desde": 0.0}

def _olvidar_conexion():
    _conexion["hoja"] = None

def get_sheet():
    """La hoja 'Movimientos', reusando la conexión abierta (se reabre cada hora o tras un error)."""
    hoja = _conexion["hoja"]
    if hoja is not None and time.time() - _conexion["desde"] < CONEXION_MAX_SEG:
        return hoja
    creds_json = os.environ.get("GOOGLE_CREDENTIALS_JSON")
    creds_dict = json.loads(creds_json)
    creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
    client = gspread.authorize(creds)
    hoja = client.open_by_key(SPREADSHEET_ID).worksheet(HOJA_NOMBRE)
    _conexion["hoja"], _conexion["desde"] = hoja, time.time()
    return hoja

# ── Identificación de filas ───────────────────────────────────────────────────
# Las filas se identifican por su número + una "huella" de sus columnas de texto
# (Fecha, Hora, Tipo, Cuenta, Método, Descripción, Observaciones). Así, si entre
# medio se agregó o borró otra fila, nunca se borra/edita la equivocada.
# (Monto no entra: el Sheet lo devuelve con otro formato, p. ej. 15.0 -> "15".)

_COLS_HUELLA = (0, 1, 2, 3, 4, 6, 7, 10, 11, 12)
_COLS_HUELLA_LEGADA = (0, 1, 2, 3, 4, 6, 7)

def _md5(valores, cols) -> str:
    v = [str(valores[i]) if i < len(valores) else "" for i in cols]
    return hashlib.md5("|".join(v).encode("utf-8")).hexdigest()[:8]

def huella(valores) -> str:
    return _md5(valores, _COLS_HUELLA)

def _huella_legada(valores) -> str:
    """La huella que tenía la fila antes de separar Origen / Op banco / Ref de Observaciones
    (para que los botones de notificaciones anteriores a ese cambio sigan funcionando)."""
    v = [str(x) for x in valores] + [""] * len(ENCABEZADOS)
    return _md5(v[:7] + [obs_legada(v[10], v[11], v[7], v[12])], _COLS_HUELLA_LEGADA)

def _es(valores, h) -> bool:
    return huella(valores) == h or _huella_legada(valores) == h

def _localizar(todos, fila, h):
    """Número de fila real del movimiento (fila, huella), o None si ya no existe."""
    if h is None:
        return fila if 2 <= fila <= len(todos) else None
    if 2 <= fila <= len(todos) and _es(todos[fila - 1], h):
        return fila
    for i in range(len(todos), 1, -1):
        if _es(todos[i - 1], h):
            return i
    return None

def _fila_de_respuesta(resp):
    """'Movimientos!A131:J132' -> 131"""
    try:
        m = re.search(r"![A-Z]+(\d+)", resp["updates"]["updatedRange"])
        return int(m.group(1)) if m else None
    except Exception:
        return None

# ── Escritura ───────────────────────────────────────────────────────────────

def _fila(fecha, hora, tipo, cuenta, metodo, monto, descripcion, observaciones, base, fuente, op, ref):
    """(fila a escribir, fila tal como se leerá): solo difieren en la Fecha (número de serie / texto)."""
    leida = [fecha_txt(fecha), hora, tipo, cuenta, metodo, monto, descripcion, observaciones or "",
             mes_actual(base), base.year, fuente or "", str(op or ""), ref or ""]
    return [fecha_celda(leida[0])] + leida[1:], leida

def registrar_movimiento(fecha, hora, tipo, cuenta, metodo, monto, descripcion, observaciones="", dt=None,
                         fuente=FUENTE_MANUAL, op=""):
    """Columnas: Fecha|Hora|Tipo|Cuenta|Método de pago|Monto|Descripción|Observaciones|Mes|Año|Origen|Op banco|Ref
    dt: fecha del movimiento para calcular Mes/Año (por defecto, ahora). fuente va en Origen.
    Devuelve (fila, huella) si se guardó, o None si falló."""
    try:
        sheet = _con_reintentos(get_sheet)
        base = dt or ahora()
        escrita, leida = _fila(fecha, hora, tipo, cuenta, metodo, monto, descripcion, observaciones,
                               base, fuente, op, "")
        resp = sheet.append_row(escrita, value_input_option="RAW")
        return (_fila_de_respuesta(resp), huella(leida))
    except Exception as e:
        print(f"Error al registrar: {e}")
        return None

TIPO_TRANSFERENCIA = "Transferencia"

def ref_transferencia() -> str:
    """Identificador único que une las 2 filas de una transferencia (columna Ref)."""
    return "T" + ahora().strftime("%Y%m%d%H%M%S%f")

def registrar_transferencia(fecha, hora, origen, destino, monto, descripcion="",
                            metodo="Transferencia", observaciones="", dt=None, ref=None,
                            fuente=FUENTE_MANUAL, op="") -> bool:
    """Registra una transferencia entre cuentas propias como 2 filas:
    salida (monto negativo) en la cuenta origen y entrada (monto positivo) en la destino.
    No cuenta como ingreso ni gasto; ambas filas comparten la misma 'Ref' para borrarlas juntas.
    Devuelve (fila, huella) de la fila de salida si se guardó, o None si falló."""
    try:
        sheet = _con_reintentos(get_sheet)
        base = dt or ahora()
        ref = ref or ref_transferencia()
        monto = abs(float(monto))
        salida = _fila(fecha, hora, TIPO_TRANSFERENCIA, origen, metodo, -monto,
                       descripcion or f"Transferencia a {destino}", observaciones, base, fuente, op, ref)
        entrada = _fila(fecha, hora, TIPO_TRANSFERENCIA, destino, metodo, monto,
                        descripcion or f"Transferencia desde {origen}", observaciones, base, fuente, op, ref)
        resp = sheet.append_rows([salida[0], entrada[0]], value_input_option="RAW")
        return (_fila_de_respuesta(resp), huella(salida[1]))
    except Exception as e:
        print(f"Error al registrar transferencia: {e}")
        return None

def _ref_de(r: dict):
    """Ref de la transferencia (columna Ref, o dentro de Observaciones en filas sin migrar)."""
    ref = str(r.get("Ref", "") or "").strip()
    if ref:
        return ref
    m = re.search(r"Ref (T\d{14,20})", str(r.get("Observaciones", "") or ""))
    return m.group(1) if m else None

# ── Lectura / helpers ─────────────────────────────────────────────────────────

def _leer(sheet):
    """Todas las filas como texto (con encabezado), la Fecha siempre como 'dd/mm/aaaa'."""
    todos = _con_reintentos(lambda: sheet.get_all_values())
    for fila in todos[1:]:
        if fila:
            fila[0] = fecha_txt(fila[0])
    return todos

def _numero(v):
    s = str(v).strip()
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return v

def obtener_todos():
    """Todos los movimientos como dicts por encabezado. Monto y Año como números; el resto como
    texto (así 'Op banco' conserva sus ceros a la izquierda)."""
    sheet = _con_reintentos(get_sheet)
    todos = _leer(sheet)
    if not todos:
        return []
    enc = todos[0]
    regs = []
    for fila in todos[1:]:
        r = dict(zip(enc, list(fila) + [""] * (len(enc) - len(fila))))
        for k in ("Monto", "Año"):
            if k in r:
                r[k] = _numero(r[k])
        regs.append(r)
    return regs

def _monto(r) -> float:
    try:
        return float(r.get("Monto", 0) or 0)
    except (ValueError, TypeError):
        return 0.0

def _filtrar_mes(regs, dt=None):
    objetivo = mes_actual(dt).strip().lower()
    return [r for r in regs if str(r.get("Mes", "")).strip().lower() == objetivo]

def _por_tipo(regs, tipo):
    return [r for r in regs if str(r.get("Tipo", "")).strip().lower() == tipo.lower()]

def obtener_movimientos_mes():
    return _filtrar_mes(obtener_todos())

def obtener_gastos_mes():
    """Gastos del mes actual (para gráficos)."""
    return _por_tipo(_filtrar_mes(obtener_todos()), "Gasto")

def _gastos_por_cuenta(gastos):
    por = {}
    for r in gastos:
        cu = str(r.get("Cuenta", "")) or "—"
        por[cu] = por.get(cu, 0) + _monto(r)
    return por

def _linea_transferencias(movs):
    """'Transferencias: entraron S/ X · salieron S/ Y' o None si no hay."""
    trf = _por_tipo(movs, TIPO_TRANSFERENCIA)
    if not trf:
        return None
    entra = sum(_monto(r) for r in trf if _monto(r) > 0)
    sale = -sum(_monto(r) for r in trf if _monto(r) < 0)
    return f"Transferencias: entraron S/ {entra:.2f} · salieron S/ {sale:.2f}"

# ── Resúmenes ───────────────────────────────────────────────────────────────

def obtener_resumen_mes(dt=None, todos=None) -> str:
    """Mini-dashboard de un mes (por defecto el actual): ingresos, gastos, ahorro, saldo,
    % ahorro, gastos por cuenta. 'todos' evita volver a leer el Sheet."""
    try:
        regs = _filtrar_mes(todos if todos is not None else obtener_todos(), dt)
        if not regs:
            return f"No hay movimientos en *{mes_actual(dt)}*."

        gastos_l = _por_tipo(regs, "Gasto")
        ingresos = sum(_monto(r) for r in _por_tipo(regs, "Ingreso"))
        gastos = sum(_monto(r) for r in gastos_l)
        ahorro = sum(_monto(r) for r in _por_tipo(regs, "Ahorro"))
        saldo = ingresos - gastos
        pct = (ahorro / ingresos * 100) if ingresos > 0 else 0

        L = [f"*Resumen de {mes_actual(dt)}*\n"]
        L.append(f"Ingresos: S/ {ingresos:.2f}")
        L.append(f"Gastos: S/ {gastos:.2f}")
        L.append(f"Ahorro: S/ {ahorro:.2f}")
        L.append(f"Saldo (ing-gas): S/ {saldo:.2f}")
        L.append(f"% de ahorro: {pct:.0f}%")

        if gastos_l:
            L.append("\n*Gastos por cuenta:*")
            for cu, v in sorted(_gastos_por_cuenta(gastos_l).items(), key=lambda x: -x[1]):
                p = (v / gastos * 100) if gastos > 0 else 0
                L.append(f"{cu}: S/ {v:.2f} ({p:.0f}%)")

        n_trf = len(_por_tipo(regs, TIPO_TRANSFERENCIA)) // 2
        extra = f" (+{n_trf} transferencias entre cuentas)" if n_trf else ""
        L.append(f"\n{len(regs) - n_trf * 2} movimientos{extra}")
        return "\n".join(L)
    except Exception as e:
        print(f"Error resumen mes: {e}")
        return "No se pudo obtener el resumen."

def _formatear_periodo(movs, titulo, por_cuenta=False) -> str:
    if not movs:
        return f"No hay movimientos en *{titulo}*."
    gastos_l = _por_tipo(movs, "Gasto")
    ingresos = sum(_monto(r) for r in _por_tipo(movs, "Ingreso"))
    gastos = sum(_monto(r) for r in gastos_l)
    ahorro = sum(_monto(r) for r in _por_tipo(movs, "Ahorro"))

    L = [f"*{titulo}*\n"]
    L.append(f"Ingresos: S/ {ingresos:.2f}  ·  Gastos: S/ {gastos:.2f}  ·  Ahorro: S/ {ahorro:.2f}")
    if gastos_l:
        L.append("\n*Gastos por cuenta:*")
        for cu, v in sorted(_gastos_por_cuenta(gastos_l).items(), key=lambda x: -x[1]):
            L.append(f"{cu}: S/ {v:.2f}")
    if por_cuenta:
        linea = _linea_transferencias(movs)
        if linea:
            L.append("\n" + linea)
    L.append(f"\n{len(movs)} movimientos")
    return "\n".join(L)

def obtener_resumen_dia() -> str:
    try:
        hoy = ahora().strftime("%d/%m/%Y")
        movs = [r for r in obtener_todos() if str(r.get("Fecha", "")).strip() == hoy]
        return _formatear_periodo(movs, f"Hoy {hoy}")
    except Exception as e:
        print(f"Error dia: {e}")
        return "No se pudo obtener el resumen de hoy."

def obtener_resumen_semana() -> str:
    try:
        hoy = ahora()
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
        return "No se pudo obtener el resumen."

def obtener_resumen_cuenta(cuenta: str) -> str:
    try:
        movs = [r for r in _filtrar_mes(obtener_todos())
                if str(r.get("Cuenta", "")).strip().lower() == cuenta.lower()]
        return _formatear_periodo(movs, f"{cuenta} - {mes_actual()}", por_cuenta=True)
    except Exception as e:
        print(f"Error cuenta: {e}")
        return "No se pudo obtener el resumen."

def obtener_resumen_cuenta_desde(cuenta: str, fecha_desde_str: str) -> str:
    try:
        anio = ahora().year
        desde = datetime.strptime(f"{fecha_desde_str}/{anio}", "%d/%m/%Y")
        hoy = ahora()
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
        return _formatear_periodo(movs, f"{cuenta} desde {fecha_desde_str}", por_cuenta=True)
    except Exception as e:
        print(f"Error cuenta desde: {e}")
        return "Formato de fecha incorrecto. Usa DD/MM. Ejemplo: /bcp 01/05"

def obtener_total_gastado_cuenta_mes(cuenta: str) -> float:
    try:
        movs = [r for r in _por_tipo(_filtrar_mes(obtener_todos()), "Gasto")
                if str(r.get("Cuenta", "")).strip().lower() == cuenta.lower()]
        return sum(_monto(r) for r in movs)
    except Exception:
        return 0.0

# ── Edición / borrado por fila ─────────────────────────────────────────────────

def obtener_ultimos(n=5):
    """Últimos n movimientos como lista de (fila_en_sheet, registro_dict, huella), del más reciente al más antiguo."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _leer(sheet)
        if len(todos) < 2:
            return []
        enc = todos[0]
        res = []
        for fila in range(len(todos), 1, -1):
            res.append((fila, dict(zip(enc, todos[fila - 1])), huella(todos[fila - 1])))
            if len(res) >= n:
                break
        return res
    except Exception as e:
        print(f"Error ultimos: {e}")
        return []

def fila_ultimo():
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _leer(sheet)
        return len(todos) if len(todos) >= 2 else None
    except Exception:
        return None

def borrar_fila(fila: int, h=None) -> tuple:
    """Borra el movimiento (fila, huella). Si es transferencia, borra también su fila pareja."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _leer(sheet)
        fila = _localizar(todos, fila, h)
        if not fila:
            return False, "Ese movimiento ya no existe."
        info = " | ".join(str(v) for v in todos[fila - 1][:7])
        filas = [fila]
        enc = todos[0]
        reg = dict(zip(enc, todos[fila - 1]))
        if str(reg.get("Tipo", "")).strip().lower() == TIPO_TRANSFERENCIA.lower():
            ref = _ref_de(reg)
            if ref:
                filas = [i for i in range(2, len(todos) + 1)
                         if _ref_de(dict(zip(enc, todos[i - 1]))) == ref]
                info += " (y su fila pareja)" if len(filas) > 1 else ""
        for f in sorted(filas, reverse=True):  # de abajo hacia arriba para no correr índices
            _con_reintentos(lambda f=f: sheet.delete_rows(f))
        return True, info
    except Exception as e:
        print(f"Error borrar fila: {e}")
        return False, str(e)

def borrar_ultimo() -> tuple:
    fila = fila_ultimo()
    if not fila:
        return False, "No hay movimientos registrados."
    return borrar_fila(fila)

def editar_fila(fila: int, h, tipo, cuenta, metodo, monto, descripcion, observaciones=None) -> tuple:
    """Edita el movimiento (fila, huella) conservando Fecha, Hora y (si no se pasan) Observaciones;
    recalcula Mes y Año según la fecha."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _leer(sheet)
        fila = _localizar(todos, fila, h)
        if not fila:
            return False, "Ese movimiento ya no existe."
        actual = dict(zip(todos[0], todos[fila - 1]))
        if TIPO_TRANSFERENCIA.lower() in (str(actual.get("Tipo", "")).strip().lower(), str(tipo).lower()):
            return False, "Las transferencias no se editan: bórrala y regístrala de nuevo."
        fecha = todos[fila - 1][0]
        hora = todos[fila - 1][1] if len(todos[fila - 1]) > 1 else ""
        try:
            dt = datetime.strptime(fecha, "%d/%m/%Y")
            mes, anio = mes_actual(dt), dt.year
        except Exception:
            mes, anio = mes_actual(), ahora().year
        if observaciones is None:
            observaciones = actual.get("Observaciones", "")
        nuevos = [fecha_celda(fecha), hora, tipo, cuenta, metodo, monto, descripcion, observaciones, mes, anio]
        _con_reintentos(lambda: sheet.update(
            range_name=f"A{fila}:J{fila}", values=[nuevos], value_input_option="RAW"))
        return True, "ok"
    except Exception as e:
        print(f"Error editar fila: {e}")
        return False, str(e)

# ── Acciones desde las notificaciones automáticas ─────────────────────────────

def obtener_fila(fila: int, h):
    """(fila_real, registro_dict) del movimiento (fila, huella), o (None, None) si ya no existe."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _leer(sheet)
        real = _localizar(todos, fila, h)
        if not real:
            return None, None
        return real, dict(zip(todos[0], todos[real - 1]))
    except Exception as e:
        print(f"Error obtener fila: {e}")
        return None, None

def cambiar_descripcion(fila: int, h, texto: str) -> tuple:
    """Cambia solo la Descripción. Devuelve (ok, mensaje, (fila, nueva_huella))."""
    try:
        sheet = _con_reintentos(get_sheet)
        todos = _leer(sheet)
        real = _localizar(todos, fila, h)
        if not real:
            return False, "Ese movimiento ya no existe.", None
        col = ENCABEZADOS.index("Descripción") + 1
        letra = chr(ord("A") + col - 1)
        _con_reintentos(lambda: sheet.update(
            range_name=f"{letra}{real}", values=[[texto]], value_input_option="RAW"))
        nueva = todos[real - 1][:]
        while len(nueva) < col:
            nueva.append("")
        nueva[col - 1] = texto
        return True, "ok", (real, huella(nueva))
    except Exception as e:
        print(f"Error cambiar descripcion: {e}")
        return False, str(e), None

def convertir_en_transferencia(fila: int, h, otra_cuenta: str) -> tuple:
    """Convierte un Gasto (sale de su cuenta hacia otra_cuenta) o un Ingreso (llega desde
    otra_cuenta) en una Transferencia entre cuentas propias, conservando fecha, hora,
    Observaciones, Origen y Op banco (anti-duplicados). Primero registra la transferencia y luego
    borra la fila original. Devuelve (ok, mensaje, (fila, huella) de la transferencia)."""
    real, r = obtener_fila(fila, h)
    if not real:
        return False, "Ese movimiento ya no existe.", None
    tipo = str(r.get("Tipo", "")).strip().lower()
    cuenta = str(r.get("Cuenta", "")).strip()
    if tipo == "gasto":
        origen, destino = cuenta, otra_cuenta
    elif tipo == "ingreso":
        origen, destino = otra_cuenta, cuenta
    else:
        return False, "Solo un gasto o un ingreso se puede convertir en transferencia.", None
    if origen == destino:
        return False, "El origen y el destino son la misma cuenta.", None
    fecha, hora = str(r.get("Fecha", "")), str(r.get("Hora", ""))
    try:
        dt = datetime.strptime(f"{fecha} {hora}", "%d/%m/%Y %H:%M")
    except ValueError:
        dt = None
    ref = registrar_transferencia(fecha, hora, origen, destino, abs(_monto(r)),
                                  str(r.get("Descripción", "")), str(r.get("Método de pago", "")) or "Transferencia",
                                  str(r.get("Observaciones", "")), dt=dt,
                                  fuente=str(r.get("Origen", "")) or FUENTE_MANUAL, op=str(r.get("Op banco", "")))
    if not ref:
        return False, "No se pudo registrar la transferencia; no se cambió nada.", None
    ok, info = borrar_fila(real, h)
    if not ok:
        return False, f"Se registró la transferencia pero no se pudo borrar el original: {info}", ref
    return True, f"{origen} -> {destino}", ref
