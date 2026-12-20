"""Servicio que lee Gmail (solo lectura), detecta movimientos de BCP, Yape y
Banco de la Nación y los registra automáticamente en el Sheet. Corre aparte del
bot de Telegram.

Fuentes soportadas:
  - notificacionesbcp.com.pe  -> consumos con tarjeta débito BCP / Yape (Gasto BCP)
  - notificaciones@yape.pe    -> "Acabas de yapear" (Gasto BCP, método Yape)
  - bn.com.pe (notificaciones) -> compra con tarjeta BN (Gasto BN) / retiro (BN -> Efectivo)
  - bn.com.pe (App móvil)      -> transferencia: a tu propio Yape/BCP = Transferencia BN -> BCP;
                                  a otra persona = Gasto BN

Uso:
  python src/email_watcher.py                     # servicio (revisa cada EMAIL_INTERVALO s)
  python src/email_watcher.py --desde 2026-12-01  # simula la importación de correos pasados
  python src/email_watcher.py --desde 2026-12-01 --aplicar   # y los registra
"""
import os
import re
import sys
import json
import time
import socket
import base64
import argparse
import unicodedata
import html as htmllib
import logging
import urllib.request
import urllib.parse
from datetime import datetime

from dotenv import load_dotenv
load_dotenv()

import sheets
import presupuestos
import notif
import analisis
import vigia

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
GMAIL_CLIENT_ID = os.environ.get("GMAIL_CLIENT_ID")
GMAIL_CLIENT_SECRET = os.environ.get("GMAIL_CLIENT_SECRET")
GMAIL_REFRESH_TOKEN = os.environ.get("GMAIL_REFRESH_TOKEN")

# Para reconocer transferencias a ti mismo (BN -> tu Yape). Solo en .env, nunca en el repo.
MIS_CELULARES = {c.strip()[-9:] for c in os.environ.get("MI_CELULAR", "").split(",") if c.strip()}
TITULAR = os.environ.get("TITULAR_NOMBRE", "")

INTERVALO = int(os.environ.get("EMAIL_INTERVALO", "180"))  # segundos entre revisiones
REMITENTES = ["notificacionesbcp.com.pe", "notificaciones@yape.pe", "bn.com.pe"]
QUERY_FROM = "(" + " OR ".join(f"from:{r}" for r in REMITENTES) + ")"
STATE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "estado_correos.json")

MES_NUM = {v.lower(): k for k, v in sheets.MESES_ES.items()}
MES_NUM["setiembre"] = 9  # forma usada en Perú
# Abreviaturas que usa Yape: "19 Dic, 2026", "26 oct. 2026"
MES_NUM.update({"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7,
                "ago": 8, "set": 9, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dic": 12})

# ── Gmail ─────────────────────────────────────────────────────────────────────

def gmail_service():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials(
        None,
        refresh_token=GMAIL_REFRESH_TOKEN,
        client_id=GMAIL_CLIENT_ID,
        client_secret=GMAIL_CLIENT_SECRET,
        token_uri="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/gmail.readonly"],
    )
    return build("gmail", "v1", credentials=creds, cache_discovery=False)

def _charset(parte):
    for h in parte.get("headers", []) or []:
        if h.get("name", "").lower() == "content-type":
            m = re.search(r'charset="?([\w.-]+)', h.get("value", ""), re.I)
            if m:
                return m.group(1)
    return "utf-8"

def _decodificar(parte):
    """Decodifica el body de una parte. La API de Gmail suele entregarlo ya en UTF-8
    aunque el correo declare otro charset (Yape declara iso-8859-1), así que se prueba
    UTF-8 estricto primero y solo si falla se usa el charset declarado."""
    data = parte.get("body", {}).get("data")
    if not data:
        return ""
    raw = base64.urlsafe_b64decode(data)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode(_charset(parte))
    except (LookupError, UnicodeDecodeError):
        return raw.decode("utf-8", "replace")

def _buscar_parte(payload, tipo=None):
    """Primera parte (recursivo) del tipo indicado con contenido; tipo=None: cualquiera."""
    if tipo is None or payload.get("mimeType") == tipo:
        contenido = _decodificar(payload)
        if contenido:
            return contenido
    for parte in payload.get("parts", []) or []:
        contenido = _buscar_parte(parte, tipo)
        if contenido:
            return contenido
    return None

def _extraer_html(payload):
    """El HTML del correo (aunque la parte de texto plano venga primero); si no hay HTML,
    cualquier cuerpo con contenido."""
    return _buscar_parte(payload, "text/html") or _buscar_parte(payload) or ""

def _header(payload, nombre):
    for h in payload.get("headers", []) or []:
        if h.get("name", "").lower() == nombre.lower():
            return h.get("value", "")
    return ""

# ── Utilidades de parseo ──────────────────────────────────────────────────────

def _texto_plano(html_str):
    txt = re.sub(r"<[^>]+>", " ", html_str)
    txt = htmllib.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()

def _norm(s):
    """'Tipo de Operación:' -> 'tipo de operacion'"""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9/ ]", "", s.lower())).strip()

def _tabla(html_str):
    """Tablas de 2 columnas (etiqueta | valor) -> dict con etiquetas normalizadas."""
    campos = {}
    for fila in re.findall(r"<tr[^>]*>(.*?)</tr>", html_str, re.S | re.I):
        celdas = [_texto_plano(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", fila, re.S | re.I)]
        if len(celdas) == 2 and celdas[0]:
            campos.setdefault(_norm(celdas[0]), celdas[1])
    return campos

def _num(s):
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(s or ""))
    return float(m.group(0).replace(",", "")) if m else None

def _fecha_texto(txt):
    """'06 de julio de 2026 - 01:57 PM', '19 diciembre 2026 - 09:30 p. m.',
    '19 Dic, 2026 - 10:35 am' o '26 oct. 2026 - 01:23 p. m.' -> datetime."""
    m = re.search(r"(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)\.?,?\s+(?:de\s+)?(\d{4})\s*-\s*"
                  r"(\d{1,2}):(\d{2})\s*([ap])\.?\s*m\.?", txt, re.I)
    if not m:
        return None
    dia, mes_txt, anio, hh, mm, ampm = m.groups()
    mes = MES_NUM.get(mes_txt.lower())
    if not mes:
        return None
    hh = int(hh) % 12 + (12 if ampm.lower() == "p" else 0)
    try:
        return datetime(int(anio), mes, int(dia), hh, int(mm))
    except ValueError:
        return None

def _fecha_dmy(fecha, hora=""):
    """'17/12/2026' + '16:36' (o '17/12/2026 16:36:55') -> datetime."""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?", f"{fecha} {hora}".strip())
    if not m:
        return None
    d, mo, y, hh, mm = m.groups()
    if hh is None:
        mh = re.search(r"(\d{1,2}):(\d{2})", hora or "")
        hh, mm = (mh.groups() if mh else (0, 0))
    try:
        return datetime(int(y), int(mo), int(d), int(hh), int(mm))
    except ValueError:
        return None

def _es_propio(celular="", nombre=""):
    """True si el destino de una transferencia es tu propio Yape/cuenta."""
    cel = re.sub(r"\D", "", celular or "")
    if cel and cel[-9:] in MIS_CELULARES:
        return True
    a, b = _norm(nombre or ""), _norm(TITULAR)
    # El BN trunca el nombre ("... PEREZ GOM"), así que basta con que uno sea prefijo del otro
    return bool(a and b and len(a) >= 10 and (b.startswith(a) or a.startswith(b)))

def _mismo_titular(nombre):
    """True si un nombre corto como 'Juan Perez' corresponde al titular (TITULAR_NOMBRE):
    cada palabra debe estar en el nombre completo (o ser el inicio de una, por truncado)."""
    a, b = _norm(nombre or "").split(), _norm(TITULAR).split()
    if len(a) < 2 or not b:
        return False
    return all(any(w == x or (len(w) >= 3 and x.startswith(w)) for x in b) for w in a)

def _gasto(cuenta, metodo, monto, descripcion):
    return {"tipo": "Gasto", "cuenta": cuenta, "metodo": metodo, "monto": monto, "descripcion": descripcion}

def _transferencia(origen, destino, monto, metodo, descripcion=""):
    return {"tipo": "Transferencia", "origen": origen, "destino": destino,
            "metodo": metodo, "monto": monto, "descripcion": descripcion}

def _ingreso(cuenta, metodo, monto, descripcion):
    return {"tipo": "Ingreso", "cuenta": cuenta, "metodo": metodo, "monto": monto, "descripcion": descripcion}

def _resultado(clave, op, dt, movs=None, aviso=None, extra_obs="", ignorar=None):
    """Formato común que devuelven los parsers.
    ignorar: motivo para marcar el correo como visto sin registrar nada (p. ej. tu propia transferencia)."""
    return {"clave": clave, "op": op, "dt": dt or sheets.ahora(), "movs": movs or [],
            "aviso": aviso, "extra_obs": extra_obs, "ignorar": ignorar}

# ── Parsers por fuente ────────────────────────────────────────────────────────

def parsear_bcp(html_str):
    """Correos de notificacionesbcp.com.pe: consumos (débito / Yape), yapeos recibidos,
    devoluciones y pagos de servicio."""
    txt = _texto_plano(html_str)
    low = txt.lower()
    if "recibiste un yapeo" in low:
        return _bcp_yapeo_recibido(txt)
    if "se ha devuelto el monto" in low or "total devuelto" in low:
        return _bcp_devolucion(txt)
    if "pago de servicios" in low and "monto total" in low:
        return _bcp_pago_servicio(re.sub(r"\s+", " ", txt.replace("*", " ")))
    if "total del consumo" not in low and "realizaste un consumo" not in low:
        return None

    monto = None
    empresa = ""
    metodo = "Tarjeta débito"
    m = re.search(r"consumo de\s*S/\s*([\d.,]+)\s*con tu\s*(.+?)\s*en\s*(.+?)\.", txt, re.I)
    if m:
        monto = _num(m.group(1))
        empresa = m.group(3).strip()
        metodo = "Yape" if "yape" in m.group(2).lower() else "Tarjeta débito"
    if monto is None:
        m2 = re.search(r"[Tt]otal del consumo\s*S/\s*([\d.,]+)", txt)
        if not m2:
            return None
        monto = _num(m2.group(1))
    if not empresa:
        m3 = re.search(r"Empresa\s+(.+?)\s+N[uú]mero de operaci", txt, re.I)
        empresa = m3.group(1).strip() if m3 else "Consumo BCP"
    if "yape" in low:
        metodo = "Yape"

    m_op = re.search(r"N[uú]mero de operaci[oó]n\s*(\d+)", txt, re.I)
    op = m_op.group(1) if m_op else None
    # Clave sin prefijo: compatible con el estado_correos.json existente
    return _resultado(op, op, _fecha_texto(txt), [_gasto("BCP", metodo, monto, empresa)])

def _bcp_yapeo_recibido(txt):
    """'Recibiste un yapeo de S/ 10.00 de Juan Perez' -> Ingreso BCP, salvo que lo envíes tú
    (es tu transferencia BN -> Yape, que ya se registra desde el correo del BN)."""
    m = re.search(r"Recibiste un yapeo de\s*S/\s*([\d.,]+)\s+de\s+(.+?)\.\s", txt, re.I)
    if not m:
        return None
    monto, quien = _num(m.group(1)), m.group(2).strip()
    dt = _fecha_texto(txt)
    if _mismo_titular(quien):
        return _resultado(None, None, dt, ignorar=f"yapeo recibido de ti mismo (S/ {monto:.2f}), ya registrado como transferencia")
    return _resultado(None, None, dt, [_ingreso("BCP", "Yape", monto, f"Yapeo de {quien.title()}")])

def _bcp_devolucion(txt):
    """Devolución a la cuenta BCP -> Gasto con monto negativo (resta de los gastos, no infla ingresos)."""
    m = re.search(r"Total devuelto\s*S/\s*([\d.,]+)", txt, re.I) or \
        re.search(r"devuelto el monto de\s*S/\s*([\d.,]+)", txt, re.I)
    if not m:
        return None
    monto = _num(m.group(1))
    m_c = re.search(r"Nombre del Comercio\s+(.+?)\s+N[uú]mero de operaci", txt, re.I)
    comercio = m_c.group(1).strip() if m_c else "compra BCP"
    m_op = re.search(r"N[uú]mero de operaci[oó]n\s*(\d+)", txt, re.I)
    # Prefijo D: el N° puede ser el mismo del consumo original, y no debe confundirse con él
    op = f"D{m_op.group(1)}" if m_op else None
    return _resultado(f"bcpdev:{op}" if op else None, op, _fecha_texto(txt),
                      [_gasto("BCP", "Devolución", -monto, f"Devolución: {comercio}")])

def _bcp_pago_servicio(txt):
    """Pago de servicios desde la Banca Móvil BCP -> Gasto BCP."""
    m = re.search(r"Monto total:\s*S/\s*([\d.,]+)", txt, re.I)
    if not m:
        return None
    m_e = re.search(r"Empresa:\s*(.+?)\s+Servicio:", txt, re.I)
    empresa = m_e.group(1).strip().title() if m_e else "servicio"
    m_op = re.search(r"N[uú]mero de operaci[oó]n:\s*(\d+)", txt, re.I)
    op = f"S{m_op.group(1)}" if m_op else None
    return _resultado(f"bcpsrv:{op}" if op else None, op, _fecha_texto(txt),
                      [_gasto("BCP", "Pago de servicio", _num(m.group(1)), f"Pago servicio: {empresa}")])

def _yape_servicio(txt):
    """'Tu pago fue realizado' (yapeo de servicio), p. ej. recarga de la tarjeta del Corredor."""
    m = re.search(r"Monto pagado\s*S/\s*([\d.,]+)", txt, re.I)
    if not m:
        return None
    m_e = re.search(r"Empresa\s+(.+?)\s+Servicio\s+(.+?)\s+(?:C[oó]digo|Titular)", txt, re.I)
    if m_e and "corredor" in m_e.group(1).lower():
        desc = "Recarga Corredor" if "recarga" in m_e.group(2).lower() else f"Corredor: {m_e.group(2).strip()}"
    elif m_e:
        desc = f"{m_e.group(1).strip()} - {m_e.group(2).strip()}"
    else:
        desc = "Pago de servicio Yape"
    m_op = re.search(r"operaci[oó]n Yape:?\s*(\d+)", txt, re.I)
    op = f"Y{m_op.group(1)}" if m_op else None
    return _resultado(f"yapesrv:{op}" if op else None, op, _fecha_texto(txt),
                      [_gasto("BCP", "Yape", _num(m.group(1)), desc)])

def _yape_promos(txt):
    """'¡Tu pago en Yape Promos fue exitoso!' -> Gasto BCP (Yape)."""
    m = re.search(r"Monto total\s*S/\s*([\d.,]+)", txt, re.I)
    if not m:
        return None
    m_op = re.search(r"operaci[oó]n Yape:?\s*(\d+)", txt, re.I)
    op = f"P{m_op.group(1)}" if m_op else None
    return _resultado(f"yapepromo:{op}" if op else None, op, _fecha_texto(txt),
                      [_gasto("BCP", "Yape", _num(m.group(1)), "Yape Promos")])

def parsear_yape(html_str):
    """Correos de notificaciones@yape.pe: yapeos, pagos de servicio (recargas) y Yape Promos.
    Todos salen de la cuenta BCP (método Yape)."""
    txt = _texto_plano(html_str)
    low = txt.lower()
    if "pago en yape promos" in low:
        return _yape_promos(txt)
    if "monto pagado" in low and "detalle del servicio" in low:
        return _yape_servicio(txt)
    if "acabas de yapear" not in low:
        return None
    m = re.search(r"Monto de yapeo\**\s*S/\s*([\d.,]+)", txt, re.I)
    if not m:
        return None
    monto = _num(m.group(1))
    m_b = re.search(r"Nombre del Beneficiario\s+(.+?)\s+N\S{0,2}\s*de operaci", txt, re.I)
    benef = m_b.group(1).strip().title() if m_b else ""
    m_op = re.search(r"de operaci[oó]n\s*(\d+)", txt, re.I)
    op = m_op.group(1) if m_op else None
    desc = f"Yape a {benef}" if benef else "Yapeo"
    return _resultado(f"yape:{op}" if op else None, op, _fecha_texto(txt),
                      [_gasto("BCP", "Yape", monto, desc)])

def _destino_propio(banco):
    b = _norm(banco)
    if "yape" in b or "bcp" in b or "credito" in b:
        return "BCP"
    return None

def parsear_bn(html_str):
    """Correos del Banco de la Nación: compra con tarjeta (POS) o constancia de la App."""
    c = _tabla(html_str)
    tipo_op = c.get("tipo de operacion", "")
    if not tipo_op:
        return None
    t = _norm(tipo_op)

    # ── Constancia de operación de la App móvil ──
    if "importe transferido" in c or "importe total cargado en cuenta origen" in c:
        op = re.sub(r"\D", "", c.get("numero de operacion", "")) or None
        dt = _fecha_dmy(c.get("fecha y hora de operacion", ""))
        clave = f"bn:{op}" if op else None
        transferido = _num(c.get("importe transferido"))
        total = _num(c.get("importe total cargado en cuenta origen")) or transferido
        if transferido is None:
            return _resultado(clave, op, dt, aviso=f"Correo BN App sin importe ({tipo_op}).")
        if "pago qr" in t:
            quien = c.get("nombre del beneficiario", "").title() or "comercio"
            movs = [_gasto("BN", "Pago QR", transferido, f"Pago QR a {quien}")]
            if total and total - transferido > 0.009:
                movs.append(_gasto("BN", "Comisión", round(total - transferido, 2), "Comisión/ITF pago QR"))
            return _resultado(clave, op, dt, movs)
        if "transferencia" not in t:
            return _resultado(clave, op, dt, aviso=f"Operación BN App no reconocida: {tipo_op}, S/ {total:.2f}.")

        banco = c.get("banco destino", "")
        nombre = c.get("nombre del beneficiario", "")
        metodo = "Yape" if "yape" in _norm(banco) else "Transferencia"
        movs = []
        if _es_propio(c.get("celular destino", ""), nombre):
            destino = _destino_propio(banco)
            if not destino:
                return _resultado(clave, op, dt, aviso=(
                    f"Transferencia BN a una cuenta tuya en {banco or 'banco desconocido'} "
                    f"(S/ {transferido:.2f}): no sé a qué cuenta asignarla, regístrala a mano."))
            movs.append(_transferencia("BN", destino, transferido, metodo))
        else:
            quien = nombre.title() or c.get("celular destino", "") or "tercero"
            movs.append(_gasto("BN", metodo, transferido, f"Transferencia a {quien}"))
        if total and total - transferido > 0.009:
            movs.append(_gasto("BN", "Comisión", round(total - transferido, 2), "Comisión/ITF transferencia"))
        return _resultado(clave, op, dt, movs)

    # ── Notificación de operación con tarjeta (POS, retiro, etc.) ──
    if "importe" not in c:
        return None
    monto = _num(c.get("importe"))
    dt = _fecha_dmy(c.get("fecha de operacion", ""), c.get("hora de operacion", ""))
    lugar = c.get("establecimiento/direccion", "").strip()
    tarjeta = re.sub(r"\D", "", c.get("n tarjeta", ""))
    extra = f"Tarj. ****{tarjeta[-4:]}" if tarjeta else ""  # nunca guardar el número completo
    # Este correo no trae N° de operación: la clave será el ID del mensaje de Gmail
    if monto is None:
        return _resultado(None, None, dt, aviso=f"Correo BN sin importe ({tipo_op}).")
    moneda = _norm(c.get("moneda", "soles"))
    if "sol" not in moneda:
        return _resultado(None, None, dt, aviso=(
            f"Operación BN en {c.get('moneda')}: {monto:.2f} en {lugar or tipo_op}. Regístrala a mano en soles."))
    if "compra" in t:
        return _resultado(None, None, dt, [_gasto("BN", "Tarjeta débito", monto, lugar or "Compra BN")], extra_obs=extra)
    if "retiro" in t:
        return _resultado(None, None, dt, [_transferencia("BN", "Efectivo", monto, "Retiro", lugar and f"Retiro {lugar}")],
                          extra_obs=extra)
    return _resultado(None, None, dt, aviso=f"Operación BN no reconocida: {tipo_op}, S/ {monto:.2f} ({lugar}).")

def parsear_correo(remitente, html_str):
    r = (remitente or "").lower()
    if "yape.pe" in r:
        return parsear_yape(html_str)
    if "bn.com.pe" in r:
        return parsear_bn(html_str)
    if "notificacionesbcp" in r:
        return parsear_bcp(html_str)
    return None

# ── Estado / Telegram ─────────────────────────────────────────────────────────

def _cargar_estado():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

def _guardar_estado(estado):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(estado, f)

def notificar_telegram(texto, botones=None):
    """Envía un mensaje al chat; botones: filas [(texto, callback_data)] (ver notif.py)."""
    if not (TELEGRAM_TOKEN and CHAT_ID):
        return
    try:
        campos = {"chat_id": CHAT_ID, "text": texto}
        if botones:
            campos["reply_markup"] = json.dumps(notif.a_json(botones))
        datos = urllib.parse.urlencode(campos).encode()
        urllib.request.urlopen(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", data=datos, timeout=15)
        return True
    except Exception as e:
        logging.warning("No se pudo notificar por Telegram: %s", e)
        return False

# ── Registro ──────────────────────────────────────────────────────────────────

def _observaciones(res):
    """Notas para Observaciones (el origen y el Op van en sus propias columnas)."""
    return res.get("extra_obs") or ""

def describir(res):
    """Texto corto de lo que se registró (para logs y Telegram)."""
    if res.get("aviso"):
        return res["aviso"]
    if res.get("ignorar"):
        return f"Ignorado: {res['ignorar']}"
    lineas = []
    for m in res["movs"]:
        if m["tipo"] == "Transferencia":
            lineas.append(f"Transferencia S/ {m['monto']:.2f}: {m['origen']} -> {m['destino']} ({m['metodo']})")
        elif m["tipo"] == "Gasto" and m["monto"] < 0:
            lineas.append(f"Devolucion S/ {-m['monto']:.2f}: {m['descripcion']} ({m['cuenta']})")
        else:
            lineas.append(f"{m['tipo']} S/ {m['monto']:.2f}: {m['descripcion']} ({m['cuenta']}, {m['metodo']})")
    return "; ".join(lineas)

def _ya_en_sheet(res, registros):
    """Anti-duplicados contra el propio Sheet (por si se pierde estado_correos.json)."""
    if res.get("op"):
        op = str(res["op"])
        patron = re.compile(rf"\bOp {re.escape(op)}\b")  # filas anteriores a la columna 'Op banco'
        return any(str(r.get("Op banco", "")).strip() == op or patron.search(str(r.get("Observaciones", "")))
                   for r in registros)
    fecha = res["dt"].strftime("%d/%m/%Y")
    for m in res["movs"]:
        cuenta = m.get("cuenta") or m.get("origen")
        desc = m.get("descripcion") if m["tipo"] == "Gasto" else None
        for r in registros:
            if (str(r.get("Fecha", "")) == fecha and str(r.get("Cuenta", "")) == cuenta
                    and str(r.get("Tipo", "")) == m["tipo"]
                    and abs(abs(sheets._monto(r)) - abs(m["monto"])) < 0.005
                    and (desc is None or str(r.get("Descripción", "")) == desc)):
                return True
    return False

def _registrar(res) -> list:
    """Registra todos los movimientos del resultado. Devuelve [(fila, huella, tipo), ...] de lo
    que se guardó (lista vacía = nada se registró)."""
    dt = res["dt"]
    fecha, hora = dt.strftime("%d/%m/%Y"), dt.strftime("%H:%M")
    obs = _observaciones(res)
    refs, fallo = [], False
    for m in res["movs"]:
        if m["tipo"] == "Transferencia":
            ok = sheets.registrar_transferencia(fecha, hora, m["origen"], m["destino"], m["monto"],
                                                m.get("descripcion") or "", m["metodo"], obs, dt=dt,
                                                fuente=sheets.FUENTE_CORREO, op=res.get("op") or "")
        else:
            ok = sheets.registrar_movimiento(fecha, hora, m["tipo"], m["cuenta"], m["metodo"],
                                             m["monto"], m["descripcion"], obs, dt=dt,
                                             fuente=sheets.FUENTE_CORREO, op=res.get("op") or "")
        if ok:
            refs.append((ok[0], ok[1], m["tipo"]))
        fallo |= not ok
    if refs and fallo:
        notificar_telegram(f"Registro parcial, revisa el Sheet: {describir(res)}")
    return refs

def _avisar_presupuesto(res):
    """Tras registrar gastos, avisa si alguna cuenta cruzó el 80 % / 100 % de su presupuesto."""
    for cuenta in {m["cuenta"] for m in res["movs"] if m["tipo"] == "Gasto"}:
        try:
            texto = presupuestos.revisar_alerta(cuenta)
            if texto:
                notificar_telegram(texto)
        except Exception as e:
            logging.warning("No se pudo revisar el presupuesto de %s: %s", cuenta, e)

def _avisar_suscripcion(res):
    """Si el gasto registrado es de una suscripción y subió de precio, avisa."""
    gastos = [m for m in res["movs"] if m["tipo"] == "Gasto" and m["monto"] > 0]
    if not gastos:
        return
    try:
        regs = sheets.obtener_todos()
        for m in gastos:
            texto = analisis.alerta_suscripcion(m["descripcion"], m["monto"], regs)
            if texto:
                notificar_telegram(texto)
    except Exception as e:
        logging.warning("No se pudo revisar suscripciones: %s", e)

def _leer_mensaje(svc, msg_id):
    full = svc.users().messages().get(userId="me", id=msg_id, format="full").execute()
    payload = full["payload"]
    res = parsear_correo(_header(payload, "From"), _extraer_html(payload))
    if res and not res.get("clave"):
        res["clave"] = f"gm:{msg_id}"
    return int(full.get("internalDate", 0)), res

def _listar(svc, q, limite=None):
    ids, token = [], None
    while True:
        r = svc.users().messages().list(userId="me", q=q, maxResults=100, pageToken=token).execute()
        ids += [m["id"] for m in r.get("messages", []) or []]
        token = r.get("nextPageToken")
        if not token or (limite and len(ids) >= limite):
            return ids

def procesar(svc):
    estado = _cargar_estado()
    if estado is None:
        # Primera ejecución: marcamos "desde ahora"; NO importamos el historial.
        estado = {"baseline_ms": int(time.time() * 1000), "ops": []}
        _guardar_estado(estado)
        logging.info("Primera ejecución: baseline fijado, historial omitido.")
        return

    ops = set(estado.get("ops", []))
    baseline = int(estado.get("baseline_ms", 0))
    after_s = max(0, baseline // 1000 - 60)

    pendientes, vistos = [], []
    for msg_id in _listar(svc, f"{QUERY_FROM} after:{after_s}", limite=300):
        idate, res = _leer_mensaje(svc, msg_id)
        if idate <= baseline:
            continue
        vistos.append(idate)
        if res and res["clave"] not in ops:
            pendientes.append((idate, res))

    registros = sheets.obtener_todos() if any(r["movs"] for _, r in pendientes) else []
    fallidos = []
    for idate, res in sorted(pendientes, key=lambda x: x[0]):
        if res["aviso"]:
            notificar_telegram(f"Correo no registrado: {res['aviso']}")
            ops.add(res["clave"])
            logging.info("Aviso (%s): %s", res["clave"], res["aviso"])
            continue
        if res["ignorar"]:
            ops.add(res["clave"])
            logging.info("Ignorado (%s): %s", res["clave"], res["ignorar"])
            continue
        if _ya_en_sheet(res, registros):
            ops.add(res["clave"])
            logging.info("Ya estaba en el Sheet, omitido (%s)", res["clave"])
            continue
        refs = _registrar(res)
        if refs:
            ops.add(res["clave"])
            logging.info("Registrado (%s): %s", res["clave"], describir(res))
            notificar_telegram(f"Registrado automaticamente: {describir(res)}", notif.botones(*refs[0]))
            _avisar_presupuesto(res)
            _avisar_suscripcion(res)
        else:
            fallidos.append(idate)
            logging.error("No se pudo registrar %s", res["clave"])

    # Avanzamos el baseline sobre todo lo revisado (también correos no reconocidos, p. ej. publicidad),
    # salvo que algo haya fallado: entonces nos quedamos justo antes para reintentarlo.
    if fallidos:
        baseline = max(baseline, min(fallidos) - 1)
    elif vistos:
        baseline = max(baseline, max(vistos))
    estado["ops"] = list(ops)[-1000:]
    estado["baseline_ms"] = baseline
    if fallidos:
        # Se reintenta en el próximo ciclo; para la vigilancia cuenta como ciclo fallido.
        _guardar_estado(estado)
        raise RuntimeError(f"No se pudieron registrar {len(fallidos)} movimiento(s) en el Sheet")
    _guardar_estado(estado)

def importar_desde(svc, desde, aplicar=False):
    """Revisa correos desde una fecha (YYYY-MM-DD). Sin aplicar=True solo muestra lo que haría."""
    after_s = int(datetime.strptime(desde, "%Y-%m-%d").timestamp())
    estado = _cargar_estado() or {"baseline_ms": int(time.time() * 1000), "ops": []}
    ops = set(estado.get("ops", []))
    registros = sheets.obtener_todos()
    resultados = []
    for msg_id in _listar(svc, f"{QUERY_FROM} after:{after_s}"):
        idate, res = _leer_mensaje(svc, msg_id)
        if res:
            resultados.append((idate, res))
    print(f"{len(resultados)} correos de movimientos desde {desde}:\n")
    nuevos = 0
    for idate, res in sorted(resultados, key=lambda x: x[0]):
        if res["clave"] in ops or (res["movs"] and _ya_en_sheet(res, registros)):
            marca = "YA REGISTRADO "
        elif res["aviso"]:
            marca = "AVISO         "
        elif res["ignorar"]:
            marca = "IGNORADO      "
        else:
            marca = "NUEVO         "
            nuevos += 1
            if aplicar and _registrar(res):
                ops.add(res["clave"])
                marca = "REGISTRADO    "
        print(f"{marca}{res['dt']:%d/%m/%Y %H:%M}  {describir(res)}")
    if aplicar:
        estado["ops"] = list(ops)[-1000:]
        _guardar_estado(estado)
    else:
        print(f"\n{nuevos} nuevos. Nada se escribió; agrega --aplicar para registrarlos.")

def main():
    ap = argparse.ArgumentParser(description="Lector de correos BCP / Yape / Banco de la Nación")
    ap.add_argument("--desde", help="Importar correos desde esta fecha (YYYY-MM-DD)")
    ap.add_argument("--aplicar", action="store_true", help="Con --desde: registrar de verdad")
    args = ap.parse_args()
    if args.desde:
        importar_desde(gmail_service(), args.desde, aplicar=args.aplicar)
        return

    logging.info("Email watcher iniciado (revisa cada %ss).", INTERVALO)
    if not TITULAR:
        logging.warning("TITULAR_NOMBRE no definido: los yapeos que te envias desde el BN se "
                        "registraran como ingreso (doble conteo con la transferencia).")
    if not (MIS_CELULARES or TITULAR):
        logging.warning("MI_CELULAR/TITULAR_NOMBRE no definidos: las transferencias BN a tu Yape "
                        "se registrarán como gasto.")
    socket.setdefaulttimeout(90)  # que una llamada colgada a Gmail/Sheets no congele el lector
    while True:
        try:
            procesar(gmail_service())
            aviso = vigia.ciclo_ok()
            if aviso:
                notificar_telegram(aviso)
        except Exception as e:
            logging.error("Error en el ciclo: %s", e)
            try:
                aviso = vigia.ciclo_fallo(e)
                if aviso and notificar_telegram(aviso):
                    vigia.marcar_avisado()
            except Exception as e2:
                logging.error("Error en la vigilancia: %s", e2)
        time.sleep(INTERVALO)

if __name__ == "__main__":
    main()
