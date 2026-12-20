"""Vigilancia del lector de correos: avisa por Telegram si falla o se detiene, y cuando se recupera.

Dos capas:
1. El lector escribe un "latido" tras cada ciclo (latido_lector.json). Si falla varios ciclos
   seguidos (o de inmediato si es un problema de permiso de Gmail), él mismo avisa.
2. El bot revisa el latido cada 15 min: si el lector no da señales hace rato (servicio detenido
   o colgado), avisa él (estado propio en vigia_bot.json, para no pisar el archivo del lector).
"""
import os
import re
import json
import logging
from datetime import datetime, timedelta

import sheets

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LATIDO = os.path.join(BASE, "latido_lector.json")
ESTADO_BOT = os.path.join(BASE, "vigia_bot.json")
FMT = "%d/%m/%Y %H:%M:%S"
FALLOS_PARA_AVISAR = 3
SIN_LATIDO_MIN = 20

PISTAS_PERMISO = ("invalid_grant", "refresherror", "token has been expired or revoked",
                  "unauthorized_client", "invalid_client", "insufficient authentication scopes")

def _leer(ruta) -> dict:
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except Exception as e:
        logging.warning("No se pudo leer %s: %s", ruta, e)
        return {}

def _escribir(ruta, data):
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ruta)  # atómico: el bot nunca lee un archivo a medio escribir

def _dt(s):
    try:
        return datetime.strptime(s, FMT)
    except (TypeError, ValueError):
        return None

def es_error_de_permiso(error) -> bool:
    texto = f"{type(error).__name__} {error}".lower()
    return any(p in texto for p in PISTAS_PERMISO)

def _corto(error) -> str:
    t = f"{type(error).__name__}: {error}".replace("\n", " ")
    return t[:180] + ("..." if len(t) > 180 else "")

# ── Lado del lector ───────────────────────────────────────────────────────────

def ciclo_ok():
    """Registra un ciclo correcto. Devuelve el texto de 'se recuperó' si antes se había avisado."""
    d = _leer(LATIDO)
    ahora = sheets.ahora().strftime(FMT)
    msg = None
    if d.get("avisado"):
        msg = (f"El lector de correos volvio a funcionar (fallaba desde el {d.get('falla_desde', '?')}). "
               "Los correos de ese periodo se procesan ahora.")
    _escribir(LATIDO, {"ultimo_intento": ahora, "ultimo_ok": ahora, "fallos": 0})
    return msg

def ciclo_fallo(error):
    """Registra un ciclo fallido. Devuelve el texto de aviso si corresponde avisar (aún no avisado)."""
    d = _leer(LATIDO)
    ahora = sheets.ahora().strftime(FMT)
    d["fallos"] = int(d.get("fallos", 0)) + 1
    d["ultimo_intento"] = ahora
    d["ultimo_error"] = _corto(error)
    d.setdefault("falla_desde", ahora)
    _escribir(LATIDO, d)
    if d.get("avisado"):
        return None
    if es_error_de_permiso(error):
        return ("El lector de correos perdio el permiso de Gmail: ya no se registraran tus gastos "
                "automaticamente.\nHay que generar un nuevo GMAIL_REFRESH_TOKEN (docs/GUIA_COMPLETA.md, "
                "seccion 7.4), ponerlo en el .env de la VM y reiniciar gastos-email.\n"
                f"Error: {d['ultimo_error']}")
    if d["fallos"] >= FALLOS_PARA_AVISAR:
        return (f"El lector de correos esta fallando desde el {d['falla_desde']} "
                f"({d['fallos']} intentos seguidos). Sigue reintentando solo.\n"
                f"Error: {d['ultimo_error']}")
    return None

def marcar_avisado():
    d = _leer(LATIDO)
    d["avisado"] = True
    _escribir(LATIDO, d)

# ── Lado del bot ──────────────────────────────────────────────────────────────

def revisar_latido(ahora=None):
    """Para el bot: texto a enviar si el lector dejó de dar señales (o volvió), o None."""
    ahora = ahora or sheets.ahora()
    lat = _leer(LATIDO)
    ultimo = _dt(lat.get("ultimo_intento"))
    if ultimo is None:
        return None  # el lector aún no corrió nunca con esta versión
    est = _leer(ESTADO_BOT)
    callado = ahora - ultimo > timedelta(minutes=SIN_LATIDO_MIN)
    if callado and not est.get("avisado_sin_latido"):
        _escribir(ESTADO_BOT, {"avisado_sin_latido": True})
        return (f"El lector de correos no da senales desde el {lat['ultimo_intento']}: "
                "parece detenido o colgado, asi que no se registran tus gastos.\n"
                "Revisa en la VM: sudo systemctl status gastos-email")
    if not callado and est.get("avisado_sin_latido"):
        _escribir(ESTADO_BOT, {"avisado_sin_latido": False})
        return "El lector de correos volvio a dar senales de vida."
    return None

def _hace(dt, ahora) -> str:
    seg = int((ahora - dt).total_seconds())
    if seg < 90:
        return "hace un momento"
    if seg < 3600:
        return f"hace {seg // 60} min"
    if seg < 86400:
        return f"hace {seg // 3600} h"
    return f"hace {seg // 86400} dias"

def texto_estado(ahora=None) -> str:
    """Resumen para /estado."""
    ahora = ahora or sheets.ahora()
    lat = _leer(LATIDO)
    L = ["*Estado del sistema*", "", "Bot: funcionando (te esta respondiendo)."]
    ok, intento = _dt(lat.get("ultimo_ok")), _dt(lat.get("ultimo_intento"))
    if not intento:
        L.append("Lector de correos: sin datos todavia.")
    elif ahora - intento > timedelta(minutes=SIN_LATIDO_MIN):
        L.append(f"Lector de correos: NO RESPONDE (ultima senal {_hace(intento, ahora)}).")
    elif lat.get("fallos"):
        L.append(f"Lector de correos: FALLANDO ({lat['fallos']} intentos seguidos, desde el {lat.get('falla_desde')}).")
        L.append("Error: " + re.sub(r"[_*`\[\]]", " ", lat.get("ultimo_error", "")))
    else:
        L.append(f"Lector de correos: OK (reviso Gmail {_hace(ok, ahora)}).")
    if ok and lat.get("fallos"):
        L.append(f"Ultima revision correcta: {lat['ultimo_ok']}")
    return "\n".join(L)
