"""Servicio que lee Gmail (solo lectura), detecta consumos de BCP/Yape y los
registra automáticamente en el Sheet. Corre aparte del bot de Telegram."""
import os
import re
import json
import time
import base64
import html as htmllib
import logging
import urllib.request
import urllib.parse
from datetime import datetime

from dotenv import load_dotenv
load_dotenv()

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

import sheets

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
GMAIL_CLIENT_ID = os.environ.get("GMAIL_CLIENT_ID")
GMAIL_CLIENT_SECRET = os.environ.get("GMAIL_CLIENT_SECRET")
GMAIL_REFRESH_TOKEN = os.environ.get("GMAIL_REFRESH_TOKEN")

INTERVALO = int(os.environ.get("EMAIL_INTERVALO", "180"))  # segundos entre revisiones
REMITENTE = "notificacionesbcp.com.pe"
STATE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "estado_correos.json")

MES_NUM = {v.lower(): k for k, v in sheets.MESES_ES.items()}

def gmail_service():
    creds = Credentials(
        None,
        refresh_token=GMAIL_REFRESH_TOKEN,
        client_id=GMAIL_CLIENT_ID,
        client_secret=GMAIL_CLIENT_SECRET,
        token_uri="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/gmail.readonly"],
    )
    return build("gmail", "v1", credentials=creds, cache_discovery=False)

def _extraer_html(payload):
    """Busca recursivamente la parte text/html y devuelve su HTML decodificado."""
    if payload.get("mimeType") == "text/html":
        data = payload.get("body", {}).get("data")
        if data:
            return base64.urlsafe_b64decode(data).decode("utf-8", "replace")
    for parte in payload.get("parts", []) or []:
        html = _extraer_html(parte)
        if html:
            return html
    # fallback: cualquier body con data
    data = payload.get("body", {}).get("data")
    if data:
        return base64.urlsafe_b64decode(data).decode("utf-8", "replace")
    return ""

def _texto_plano(html_str):
    txt = re.sub(r"<[^>]+>", " ", html_str)
    txt = htmllib.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()

def parsear(html_str):
    """Devuelve dict {monto, empresa, metodo, dt, op} de un correo de consumo BCP/Yape, o None."""
    txt = _texto_plano(html_str)
    low = txt.lower()
    if "total del consumo" not in low and "realizaste un consumo" not in low:
        return None

    # Monto + medio + empresa desde el saludo
    monto = None
    empresa = ""
    metodo = "Tarjeta débito"
    m = re.search(r"consumo de\s*S/\s*([\d.,]+)\s*con tu\s*(.+?)\s*en\s*(.+?)\.", txt, re.I)
    if m:
        monto = float(m.group(1).replace(",", ""))
        medio = m.group(2)
        empresa = m.group(3).strip()
        metodo = "Yape" if "yape" in medio.lower() else "Tarjeta débito"
    if monto is None:
        m2 = re.search(r"[Tt]otal del consumo\s*S/\s*([\d.,]+)", txt)
        if not m2:
            return None
        monto = float(m2.group(1).replace(",", ""))
    if not empresa:
        m3 = re.search(r"Empresa\s+(.+?)\s+N[uú]mero de operaci", txt, re.I)
        empresa = m3.group(1).strip() if m3 else "Consumo BCP"
    if "yape" in low:
        metodo = "Yape"

    # N° de operación (para anti-duplicados)
    m_op = re.search(r"N[uú]mero de operaci[oó]n\s*(\d+)", txt, re.I)
    op = m_op.group(1) if m_op else None

    # Fecha y hora: "06 de julio de 2026 - 01:57 PM"
    dt = None
    m_fh = re.search(r"(\d{1,2}) de (\w+) de (\d{4})\s*-\s*(\d{1,2}):(\d{2})\s*([AaPp])\.?[Mm]\.?", txt)
    if m_fh:
        dia, mes_txt, anio, hh, mm, ampm = m_fh.groups()
        mes = MES_NUM.get(mes_txt.lower())
        if mes:
            hh = int(hh) % 12
            if ampm.lower() == "p":
                hh += 12
            try:
                dt = datetime(int(anio), mes, int(dia), hh, int(mm))
            except ValueError:
                dt = None
    if dt is None:
        dt = datetime.now()

    return {"monto": monto, "empresa": empresa, "metodo": metodo, "dt": dt, "op": op}

def _cargar_estado():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

def _guardar_estado(estado):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(estado, f)

def notificar_telegram(texto):
    if not (TELEGRAM_TOKEN and CHAT_ID):
        return
    try:
        datos = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": texto}).encode()
        urllib.request.urlopen(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", data=datos, timeout=15)
    except Exception as e:
        logging.warning("No se pudo notificar por Telegram: %s", e)

def _registrar(d):
    dt = d["dt"]
    fecha = dt.strftime("%d/%m/%Y")
    hora = dt.strftime("%H:%M")
    obs = f"Auto-email · Op {d['op']}" if d.get("op") else "Auto-email"
    return sheets.registrar_movimiento(
        fecha, hora, "Gasto", "BCP", d["metodo"], d["monto"], d["empresa"], obs, dt=dt)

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
    q = f"from:{REMITENTE} after:{after_s}"
    res = svc.users().messages().list(userId="me", q=q, maxResults=30).execute()
    mensajes = res.get("messages", []) or []

    pendientes = []
    for m in mensajes:
        full = svc.users().messages().get(userId="me", id=m["id"], format="full").execute()
        idate = int(full.get("internalDate", 0))
        if idate <= baseline:
            continue
        datos = parsear(_extraer_html(full["payload"]))
        if not datos:
            continue
        op = datos.get("op") or m["id"]
        if op in ops:
            continue
        pendientes.append((idate, op, datos))

    pendientes.sort()
    for idate, op, datos in pendientes:
        if _registrar(datos):
            ops.add(op)
            baseline = max(baseline, idate)
            logging.info("Registrado: S/ %.2f en %s (op %s)", datos["monto"], datos["empresa"], op)
            notificar_telegram(
                f"Registrado automaticamente: S/ {datos['monto']:.2f} en {datos['empresa']} "
                f"(BCP, {datos['metodo']}).")
        else:
            logging.error("No se pudo registrar op %s", op)

    estado["ops"] = list(ops)[-500:]
    estado["baseline_ms"] = baseline
    _guardar_estado(estado)

def main():
    logging.info("Email watcher iniciado (revisa cada %ss).", INTERVALO)
    while True:
        try:
            procesar(gmail_service())
        except Exception as e:
            logging.error("Error en el ciclo: %s", e)
        time.sleep(INTERVALO)

if __name__ == "__main__":
    main()
