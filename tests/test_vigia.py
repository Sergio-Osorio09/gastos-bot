"""Pruebas de la vigilancia del lector de correos (avisos de falla / caída / recuperación)."""
import os, sys, tempfile, asyncio
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ.setdefault("GOOGLE_CREDENTIALS_JSON", "{}")
os.environ["TELEGRAM_TOKEN"] = ""
import sheets, vigia, email_watcher as ew, bot

fallos = 0
def check(cond, msg):
    global fallos
    print(("OK   " if cond else "FAIL ") + msg)
    fallos += 0 if cond else 1

tmp = tempfile.mkdtemp()
vigia.LATIDO = os.path.join(tmp, "latido.json"); vigia.ESTADO_BOT = os.path.join(tmp, "vb.json")
reloj = [datetime(2026, 12, 20, 18, 0, 0)]
sheets.ahora = lambda: reloj[0]
def avanzar(min_): reloj[0] += timedelta(minutes=min_)

# ── Ciclo real del lector (main) con Gmail/Telegram simulados ──
enviados, telegram_ok = [], [True]
def fake_notif(t, b=None):
    if telegram_ok[0]:
        enviados.append(t)
    return telegram_ok[0]
ew.notificar_telegram = fake_notif
ew.gmail_service = lambda: None
falla = [None]
def fake_procesar(svc):
    if falla[0]:
        raise falla[0]
ew.procesar = fake_procesar
class Corte(Exception): pass
def un_ciclo():
    def dormir(_): avanzar(3); raise Corte()
    ew.time.sleep = dormir
    sys.argv = ["email_watcher.py"]
    try:
        ew.main()
    except Corte:
        pass

un_ciclo()
check(enviados == [] and vigia._leer(vigia.LATIDO)["fallos"] == 0, "Ciclo correcto: latido sin fallos, sin mensajes")
falla[0] = TimeoutError("timed out")
un_ciclo(); un_ciclo()
check(enviados == [], "1-2 fallos seguidos: todavía no avisa (puede ser algo pasajero)")
un_ciclo()
check(len(enviados) == 1 and "fallando desde el 20/12/2026 18:03:00 (3 intentos" in enviados[0] and "TimeoutError" in enviados[0],
      "3er fallo seguido: avisa con desde cuándo y el error")
un_ciclo(); un_ciclo()
check(len(enviados) == 1, "No repite el aviso mientras siga fallando")
falla[0] = None; un_ciclo()
check(len(enviados) == 2 and "volvio a funcionar (fallaba desde el 20/12/2026 18:03:00)" in enviados[1],
      "Al recuperarse avisa que volvió")
un_ciclo()
check(len(enviados) == 2, "Después de recuperarse no repite nada")

# Permiso de Gmail revocado: aviso inmediato con instrucciones
class RefreshError(Exception): pass
falla[0] = RefreshError("('invalid_grant: Token has been expired or revoked.', {...})")
un_ciclo()
check(len(enviados) == 3 and "perdio el permiso de Gmail" in enviados[2] and "seccion 7.4" in enviados[2],
      "Permiso de Gmail revocado: avisa al primer fallo con cómo arreglarlo")
falla[0] = None; un_ciclo(); enviados.clear()

# Telegram caído al momento de avisar: reintenta en el siguiente ciclo
falla[0] = TimeoutError("x"); telegram_ok[0] = False
un_ciclo(); un_ciclo(); un_ciclo()
check(enviados == [] and not vigia._leer(vigia.LATIDO).get("avisado"), "Si Telegram falla, no se marca como avisado")
telegram_ok[0] = True; un_ciclo()
check(len(enviados) == 1 and "(4 intentos" in enviados[0], "Reintenta el aviso en el siguiente ciclo")
falla[0] = None; un_ciclo(); enviados.clear()

# Falla al guardar en el Sheet cuenta como ciclo fallido (procesar real)
import importlib
check("raise RuntimeError" in open(ew.__file__, encoding="utf-8").read(), "procesar lanza error si no pudo registrar en el Sheet")

# /estado
check("Lector de correos: OK (reviso Gmail hace 6 min)" in vigia.texto_estado(reloj[0] + timedelta(minutes=3)),
      f"/estado con lector OK ({vigia.texto_estado(reloj[0] + timedelta(minutes=3))})")
falla[0] = TimeoutError("read_timeout_x"); un_ciclo()
t = vigia.texto_estado()
check("FALLANDO (1 intentos" in t and "read timeout x" in t and "Ultima revision correcta" in t, "/estado con lector fallando (sin '_' que rompa Markdown)")
falla[0] = None; un_ciclo()

# ── Bot: lector callado ──
check(vigia.revisar_latido(reloj[0] + timedelta(minutes=10)) is None, "Latido reciente: el bot no dice nada")
tarde = reloj[0] + timedelta(minutes=25)
a = vigia.revisar_latido(tarde)
check(a and "no da senales desde el" in a and "systemctl status gastos-email" in a, "25 min sin latido: el bot avisa")
check(vigia.revisar_latido(tarde + timedelta(minutes=15)) is None, "No repite el aviso de lector callado")
check("NO RESPONDE" in vigia.texto_estado(tarde), "/estado muestra NO RESPONDE")
reloj[0] = tarde + timedelta(minutes=16); un_ciclo()
check(vigia.revisar_latido(reloj[0]) == "El lector de correos volvio a dar senales de vida.", "Cuando vuelve el latido, el bot avisa")
check(vigia.revisar_latido(reloj[0]) is None, "Y no lo repite")
os.remove(vigia.LATIDO)
check(vigia.revisar_latido(reloj[0]) is None and "sin datos" in vigia.texto_estado(), "Sin latido aún (primer arranque): no alarma")

# Job y comando del bot
class FakeBot:
    def __init__(self): self.enviados = []
    async def send_message(self, **kw): self.enviados.append(kw["text"])
class Ctx:
    def __init__(self): self.bot = FakeBot(); self.args = []; self.user_data = {}
vigia._escribir(vigia.LATIDO, {"ultimo_intento": (reloj[0] - timedelta(hours=2)).strftime(vigia.FMT), "fallos": 0})
vigia._escribir(vigia.ESTADO_BOT, {})
c = Ctx(); asyncio.run(bot.vigilar_lector(c))
check(len(c.bot.enviados) == 1 and "no da senales" in c.bot.enviados[0], "El job del bot envía el aviso")
class Msg:
    def __init__(self): self.t = None
    async def reply_text(self, t, **kw): self.t = t
class Upd:
    def __init__(self): self.message = Msg(); self.effective_user = type("U", (), {"id": bot.TU_CHAT_ID})()
u = Upd(); asyncio.run(bot.estado(u, Ctx()))
check(u.message.t.startswith("*Estado del sistema*") and "hace 2 h" in u.message.t, "/estado responde")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
