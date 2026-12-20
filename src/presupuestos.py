"""Presupuestos mensuales por cuenta, compartidos entre el bot y el lector de correos.

- presupuestos.json: límites fijados con /presupuesto ({"bcp": 200, ...}).
- alertas_presupuesto.json: último nivel avisado por cuenta y mes, para avisar
  una sola vez al llegar al 80 % y otra al 100 % (no en cada gasto).
"""
import os
import json
import logging

import sheets

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVO = os.path.join(BASE, "presupuestos.json")
ESTADO_ALERTAS = os.path.join(BASE, "alertas_presupuesto.json")

# clave de cuenta -> nombre guardado en el Sheet
NOMBRES = {"bcp": "BCP", "bn": "BN", "efectivo": "Efectivo"}
DEFECTO = {"bcp": 150.0, "bn": None, "efectivo": None}
NIVELES = (100, 80)  # de mayor a menor

def _leer(ruta, defecto):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return defecto
    except Exception as e:
        logging.error("No se pudo leer %s: %s", ruta, e)
        return defecto

def _escribir(ruta, data):
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def cargar() -> dict:
    """Límites vigentes: los del archivo sobre los valores por defecto."""
    lim = dict(DEFECTO)
    for k, v in _leer(ARCHIVO, {}).items():
        if k in lim:
            lim[k] = v
    return lim

def fijar(key: str, valor):
    """Fija (o quita, con valor None) el límite de una cuenta y reinicia sus alertas del mes."""
    lim = cargar()
    lim[key] = valor
    # Se guardan también los None para que "off" desactive un valor por defecto
    _escribir(ARCHIVO, lim)
    alertas = _leer(ESTADO_ALERTAS, {})
    alertas.pop(key, None)
    _escribir(ESTADO_ALERTAS, alertas)

def estado(key: str):
    """(gastado, limite, porcentaje) del mes actual, o None si la cuenta no tiene límite."""
    limite = cargar().get(key)
    if not limite:
        return None
    gastado = sheets.obtener_total_gastado_cuenta_mes(NOMBRES[key])
    return gastado, limite, gastado / limite * 100

def revisar_alerta(cuenta_nombre: str):
    """Texto de alerta si la cuenta acaba de cruzar el 80 % o el 100 % este mes; si no, None.
    Cada nivel se avisa una sola vez por mes."""
    key = next((k for k, v in NOMBRES.items() if v.lower() == str(cuenta_nombre).lower()), None)
    if not key:
        return None
    est = estado(key)
    if not est:
        return None
    gastado, limite, pct = est
    nivel = next((n for n in NIVELES if pct >= n), 0)
    if not nivel:
        return None
    mes = sheets.mes_actual()
    alertas = _leer(ESTADO_ALERTAS, {})
    previo = alertas.get(key, {})
    if previo.get("mes") == mes and previo.get("nivel", 0) >= nivel:
        return None
    alertas[key] = {"mes": mes, "nivel": nivel}
    _escribir(ESTADO_ALERTAS, alertas)
    titulo = "Limite superado!" if nivel >= 100 else "Alerta de presupuesto"
    return (f"{titulo}\n{NOMBRES[key]}: S/ {gastado:.2f} / S/ {limite:.2f}\n"
            f"Llevas un {pct:.0f}% del presupuesto mensual.")
