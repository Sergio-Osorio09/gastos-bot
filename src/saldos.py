"""Saldos por cuenta: saldo inicial (dato real que da el usuario) + movimientos posteriores.

saldos.json: {"BCP": {"monto": 100.00, "desde": "01/01/2027 09:00"}, ...}

Saldo esperado = inicial + Ingresos - Gastos - Ahorro ± Transferencias (ya vienen con signo),
contando solo movimientos con fecha/hora POSTERIOR al momento del saldo inicial (lo anterior
ya estaba reflejado en el saldo que diste).

Cuadre: cuando le dices al bot tu saldo real, la diferencia con el esperado se registra como
"Gastos no registrados" (pagos chicos sin correo, p. ej. el bus) o "Ingreso no registrado".
"""
import os
import json
import logging
from datetime import datetime

import sheets

ARCHIVO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "saldos.json")
FMT = "%d/%m/%Y %H:%M"
METODO_AJUSTE = "Cuadre de saldo"

def cargar() -> dict:
    try:
        with open(ARCHIVO, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except Exception as e:
        logging.error("No se pudo leer %s: %s", ARCHIVO, e)
        return {}

def fijar_inicial(cuenta: str, monto: float, desde: datetime = None):
    data = cargar()
    data[cuenta] = {"monto": round(float(monto), 2), "desde": (desde or sheets.ahora()).strftime(FMT)}
    with open(ARCHIVO, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def _dt(r):
    try:
        return datetime.strptime(f"{str(r.get('Fecha', '')).strip()} {str(r.get('Hora', '')).strip()}", FMT)
    except ValueError:
        try:
            return datetime.strptime(str(r.get("Fecha", "")).strip(), "%d/%m/%Y")
        except ValueError:
            return None

def efecto(r) -> float:
    """Cuánto mueve el saldo de su cuenta una fila del Sheet."""
    tipo = str(r.get("Tipo", "")).strip().lower()
    m = sheets._monto(r)
    if tipo == "ingreso":
        return m
    if tipo in ("gasto", "ahorro"):
        return -m  # una devolución es un Gasto negativo -> suma
    if tipo == "transferencia":
        return m   # salida negativa / entrada positiva
    return 0.0

def esperado(cuenta: str, registros=None):
    """(saldo_esperado, info_inicial, n_movimientos) o None si la cuenta no tiene saldo inicial."""
    ini = cargar().get(cuenta)
    if not ini:
        return None
    desde = datetime.strptime(ini["desde"], FMT)
    registros = sheets.obtener_todos() if registros is None else registros
    saldo, n = float(ini["monto"]), 0
    for r in registros:
        if str(r.get("Cuenta", "")).strip().lower() != cuenta.lower():
            continue
        dt = _dt(r)
        if dt is None or dt <= desde:
            continue
        saldo += efecto(r)
        n += 1
    return (round(saldo, 2) or 0.0), ini, n  # 'or 0.0' evita mostrar -0.00

def resumen(cuentas) -> str:
    """Texto para /saldos."""
    registros = sheets.obtener_todos()
    L = ["*Saldos estimados*\n"]
    total, alguno = 0.0, False
    for cuenta in cuentas:
        est = esperado(cuenta, registros)
        if not est:
            L.append(f"{cuenta}: _sin saldo inicial_ (usa `/saldo {cuenta.lower()} 25.50`)")
            continue
        alguno = True
        saldo, ini, n = est
        total += saldo
        aviso = "  <- revisa: falta registrar algun ingreso?" if saldo < 0 else ""
        L.append(f"*{cuenta}*: S/ {saldo:.2f}{aviso}\n"
                 f"   desde S/ {ini['monto']:.2f} el {ini['desde']} · {n} movimientos")
    if alguno:
        L.append(f"\nTotal: S/ {total:.2f}")
    L.append("\n_Para cuadrar con tu app:_ `/saldo bcp 8.30`")
    return "\n".join(L)

def registrar_ajuste(cuenta: str, diferencia: float):
    """Registra la diferencia (real - esperado) como Gasto/Ingreso no registrado.
    Devuelve (fila, huella) o None."""
    ahora = sheets.ahora()
    if diferencia < 0:
        tipo, desc = "Gasto", "Gastos no registrados (cuadre)"
    else:
        tipo, desc = "Ingreso", "Ingreso no registrado (cuadre)"
    return sheets.registrar_movimiento(
        ahora.strftime("%d/%m/%Y"), ahora.strftime("%H:%M"), tipo, cuenta, METODO_AJUSTE,
        round(abs(diferencia), 2), desc, fuente=sheets.FUENTE_CUADRE)
