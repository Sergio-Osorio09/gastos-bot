"""Ingresos fijos (p. ej. la subvención mensual) que no llegan con correo.

Desde el día configurado de cada mes, el bot pregunta una vez al día si ya llegó, con botones
para registrarlo, hasta que se registre o se omita ese mes. Si el ingreso ya está en el Sheet
(registrado a mano, por ejemplo "1000 bn subvencion"), se da por registrado y no pregunta.

ingresos_fijos.json (no versionado):
{"fijos":  {"subvencion": {"nombre": "Subvencion practicas", "monto": 1000.0, "cuenta": "BN",
                           "dia": 1, "palabra": "subvenc", "hasta": "30/06/2027"}},
 "estado": {"subvencion": {"2027-01": "registrado", "2027-02": "omitido"}}}
"""
import os
import json
import logging
import unicodedata
from datetime import date, datetime, timedelta

import sheets

ARCHIVO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ingresos_fijos.json")
METODO = "Deposito"
ANTES = 5  # días antes del día de pago en que un ingreso ya cuenta para ese mes (pagos adelantados)

def _norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return s.lower().strip()

def cargar() -> dict:
    try:
        with open(ARCHIVO, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    except Exception as e:
        logging.error("No se pudo leer %s: %s", ARCHIVO, e)
        data = {}
    data.setdefault("fijos", {})
    data.setdefault("estado", {})
    return data

def guardar(data: dict):
    with open(ARCHIVO, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def fijar(clave, monto, cuenta, dia, nombre=None, hasta=None):
    """Crea o actualiza un ingreso fijo. Al crearlo, el mes en curso queda omitido si su día ya
    pasó (solo se pregunta desde el próximo pago)."""
    data = cargar()
    clave = _norm(clave)
    previo = data["fijos"].get(clave, {})
    data["fijos"][clave] = {
        "nombre": nombre or previo.get("nombre") or clave.capitalize(),
        "monto": round(float(monto), 2), "cuenta": cuenta, "dia": int(dia),
        "palabra": previo.get("palabra") or clave[:7],
        "hasta": hasta if hasta is not None else previo.get("hasta"),
    }
    if not previo:
        hoy = sheets.ahora().date()
        if hoy.day > int(dia):
            data["estado"].setdefault(clave, {})[ciclo(data["fijos"][clave], hoy)[0]] = "omitido"
    guardar(data)

def quitar(clave) -> bool:
    data = cargar()
    ok = data["fijos"].pop(_norm(clave), None) is not None
    guardar(data)
    return ok

def ciclo(fijo, hoy: date):
    """('AAAA-MM', fecha de inicio) del mes de pago al que pertenece 'hoy'."""
    dia = max(1, min(int(fijo["dia"]), 28))
    y, m = hoy.year, hoy.month
    if hoy.day < dia:
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return f"{y:04d}-{m:02d}", date(y, m, dia)

def _siguiente(inicio: date, dia: int) -> date:
    y, m = (inicio.year + 1, 1) if inicio.month == 12 else (inicio.year, inicio.month + 1)
    return date(y, m, max(1, min(dia, 28)))

def _fecha(r):
    try:
        return datetime.strptime(str(r.get("Fecha", "")), "%d/%m/%Y").date()
    except ValueError:
        return None

def _en_sheet(fijo, inicio: date, registros) -> bool:
    """¿Hay un Ingreso en la cuenta, con la palabra clave, dentro de la ventana de ese mes?"""
    desde = inicio - timedelta(days=ANTES)
    hasta = _siguiente(inicio, int(fijo["dia"])) - timedelta(days=ANTES + 1)
    palabra = _norm(fijo.get("palabra"))
    for r in registros:
        if (str(r.get("Tipo", "")).strip().lower() == "ingreso"
                and str(r.get("Cuenta", "")).strip() == fijo["cuenta"]
                and palabra and palabra in _norm(r.get("Descripción", ""))):
            f = _fecha(r)
            if f and desde <= f <= hasta:
                return True
    return False

def _vencido(fijo, hoy: date) -> bool:
    try:
        return bool(fijo.get("hasta")) and hoy > datetime.strptime(fijo["hasta"], "%d/%m/%Y").date()
    except ValueError:
        return False

def pendientes(hoy: date = None, registros=None):
    """[(clave, fijo, ciclo)] de los ingresos fijos de este mes que aún no se registraron ni omitieron."""
    hoy = hoy or sheets.ahora().date()
    data = cargar()
    candidatos = []
    for clave, fijo in data["fijos"].items():
        if _vencido(fijo, hoy):
            continue
        key, inicio = ciclo(fijo, hoy)
        if key not in data["estado"].get(clave, {}):
            candidatos.append((clave, fijo, key, inicio))
    if not candidatos:
        return []
    if registros is None:
        registros = sheets.obtener_todos()
    salida, cambio = [], False
    for clave, fijo, key, inicio in candidatos:
        if _en_sheet(fijo, inicio, registros):
            data["estado"].setdefault(clave, {})[key] = "registrado"
            cambio = True
        else:
            salida.append((clave, fijo, key))
    if cambio:
        guardar(data)
    return salida

def marcar(clave, key, valor):
    data = cargar()
    data["estado"].setdefault(clave, {})[key] = valor
    guardar(data)

def registrar(clave, key, monto=None):
    """Registra el ingreso del mes 'key'. Devuelve ((fila, huella), fijo, monto) o (None, fijo, monto)."""
    fijo = cargar()["fijos"].get(clave)
    if not fijo:
        return None, None, None
    monto = round(float(monto if monto is not None else fijo["monto"]), 2)
    ahora = sheets.ahora()
    ref = sheets.registrar_movimiento(ahora.strftime("%d/%m/%Y"), ahora.strftime("%H:%M"), "Ingreso",
                                      fijo["cuenta"], METODO, monto, fijo["nombre"],
                                      fuente=sheets.FUENTE_INGRESO)
    if ref:
        marcar(clave, key, "registrado")
    return ref, fijo, monto

def botones(clave, key, fijo):
    """Filas [(texto, callback_data)] del recordatorio."""
    b = f"{clave}:{key}"
    return [
        [(f"Llego S/ {fijo['monto']:,.2f}", f"ing:ok:{b}"), ("Llego otro monto", f"ing:otro:{b}")],
        [("Aun no (recordar manana)", f"ing:luego:{b}"), ("Este mes no", f"ing:no:{b}")],
    ]

def texto_recordatorio(fijo) -> str:
    return (f"Ya te llego tu {fijo['nombre']} (S/ {fijo['monto']:,.2f}) en {fijo['cuenta']}?\n"
            "Si ya llego, registralo para que tu saldo cuadre.")

def resumen() -> str:
    data = cargar()
    if not data["fijos"]:
        return ("No tienes ingresos fijos.\n"
                "Agrega uno: /ingresos subvencion 1000 bn 1  (nombre, monto, cuenta, dia de pago)")
    hoy = sheets.ahora().date()
    lineas = ["Ingresos fijos:"]
    for clave, f in data["fijos"].items():
        key, _ = ciclo(f, hoy)
        est = data["estado"].get(clave, {}).get(key, "pendiente")
        if _vencido(f, hoy):
            est = "terminado"
        hasta = f" hasta {f['hasta']}" if f.get("hasta") else ""
        lineas.append(f"- {f['nombre']}: S/ {f['monto']:,.2f} en {f['cuenta']}, dia {f['dia']}{hasta} "
                      f"(este mes: {est})")
    lineas.append("\nCambiar: /ingresos <nombre> <monto> <cuenta> <dia>\nQuitar: /ingresos <nombre> off")
    return "\n".join(lineas)
