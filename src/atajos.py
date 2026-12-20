"""Atajos: gastos repetidos que no llegan por correo (pasaje, menú...) registrados con un toque.

atajos.json (no versionado):
{"atajos": {"pasaje": {"descripcion": "Pasaje", "monto": 1.5, "cuenta": "BCP", "metodo": "Yape"}},
 "mensaje": 1234}   <- id del mensaje fijado con los botones (para actualizarlo)
"""
import os
import re
import json
import logging
import unicodedata

import sheets

ARCHIVO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "atajos.json")
MAX_ATAJOS = 12

def clave(nombre) -> str:
    s = unicodedata.normalize("NFKD", str(nombre or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)[:20]

def cargar() -> dict:
    try:
        with open(ARCHIVO, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    except Exception as e:
        logging.error("No se pudo leer %s: %s", ARCHIVO, e)
        data = {}
    data.setdefault("atajos", {})
    return data

def guardar(data: dict):
    with open(ARCHIVO, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def fijar(nombre, monto, cuenta, metodo):
    """Crea o actualiza un atajo. Devuelve (ok, mensaje)."""
    k = clave(nombre)
    if not k:
        return False, "El nombre del atajo debe tener letras o numeros."
    data = cargar()
    if k not in data["atajos"] and len(data["atajos"]) >= MAX_ATAJOS:
        return False, f"Ya tienes {MAX_ATAJOS} atajos. Quita alguno con /atajo <nombre> off."
    data["atajos"][k] = {"descripcion": str(nombre).strip().capitalize(), "monto": round(float(monto), 2),
                         "cuenta": cuenta, "metodo": metodo}
    guardar(data)
    return True, k

def quitar(nombre) -> bool:
    data = cargar()
    ok = data["atajos"].pop(clave(nombre), None) is not None
    guardar(data)
    return ok

def buscar(texto):
    """El atajo cuyo nombre es exactamente 'texto' (sin tildes ni mayúsculas), o None."""
    k = clave(texto)
    a = cargar()["atajos"].get(k)
    return (k, a) if a else None

def etiqueta(a) -> str:
    return f"{a['descripcion']} S/ {a['monto']:.2f}"

def botones():
    """Filas de 2 botones [(texto, callback_data)]."""
    items = [(etiqueta(a), f"at:{k}") for k, a in cargar()["atajos"].items()]
    return [items[i:i + 2] for i in range(0, len(items), 2)]

def registrar(k):
    """Registra el gasto del atajo ahora. Devuelve ((fila, huella), atajo) o (None, atajo)."""
    a = cargar()["atajos"].get(k)
    if not a:
        return None, None
    ahora = sheets.ahora()
    ref = sheets.registrar_movimiento(ahora.strftime("%d/%m/%Y"), ahora.strftime("%H:%M"), "Gasto",
                                      a["cuenta"], a["metodo"], a["monto"], a["descripcion"],
                                      fuente=sheets.FUENTE_ATAJO)
    return ref, a

def hoy(a):
    """(veces, total) de este atajo registrados hoy."""
    fecha = sheets.ahora().strftime("%d/%m/%Y")
    regs = [r for r in sheets.obtener_todos()
            if str(r.get("Fecha", "")) == fecha and str(r.get("Tipo", "")) == "Gasto"
            and str(r.get("Descripción", "")) == a["descripcion"] and str(r.get("Origen", "")) == sheets.FUENTE_ATAJO]
    return len(regs), round(sum(sheets._monto(r) for r in regs), 2)

def listado() -> str:
    data = cargar()["atajos"]
    if not data:
        return ("No tienes atajos.\nCrea uno: /atajo pasaje 1.50 bcp yape\n"
                "(nombre, monto, cuenta y, si quieres, el metodo: yape)")
    lineas = ["Tus atajos:"]
    for k, a in data.items():
        lineas.append(f"- {a['descripcion']}: S/ {a['monto']:.2f} ({a['cuenta']}, {a['metodo']})")
    lineas.append("\nCambiar: /atajo pasaje 2 bcp yape · Quitar: /atajo pasaje off")
    return "\n".join(lineas)
