"""Pruebas de los botones en las notificaciones automáticas."""
import os, sys, json, tempfile, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ.setdefault("GOOGLE_CREDENTIALS_JSON", "{}")
os.environ["TELEGRAM_TOKEN"] = ""
import sheets, notif, presupuestos, email_watcher as ew, bot

fallos = 0
def check(cond, msg):
    global fallos
    print(("OK   " if cond else "FAIL ") + msg)
    fallos += 0 if cond else 1

class FakeSheet:
    def __init__(self): self.rows = [sheets.ENCABEZADOS[:]]
    def _fmt(self, x): return str(int(x)) if isinstance(x, float) and x.is_integer() else str(x)
    def append_row(self, fila, value_input_option=None):
        self.rows.append([self._fmt(x) for x in fila]); n = len(self.rows)
        return {"updates": {"updatedRange": f"Movimientos!A{n}:J{n}"}}
    def append_rows(self, filas, value_input_option=None):
        n0 = len(self.rows) + 1
        for f in filas: self.rows.append([self._fmt(x) for x in f])
        return {"updates": {"updatedRange": f"Movimientos!A{n0}:J{len(self.rows)}"}}
    def get_all_values(self): return [r[:] for r in self.rows]
    def get_all_records(self):
        return [dict(zip(self.rows[0], [float(v) if k == "Monto" else v for k, v in zip(self.rows[0], r)]))
                for r in self.rows[1:]]
    def delete_rows(self, i): del self.rows[i - 1]
    def update(self, range_name, values, value_input_option=None):
        ini = range_name.split(":")[0]
        col, fila = ord(ini[0]) - ord("A"), int(ini[1:])
        for j, v in enumerate(values[0]):
            self.rows[fila - 1][col + j] = self._fmt(v)
fake = FakeSheet(); sheets.get_sheet = lambda: fake
tmp = tempfile.mkdtemp()
presupuestos.ARCHIVO = os.path.join(tmp, "p.json"); presupuestos.ESTADO_ALERTAS = os.path.join(tmp, "a.json")
presupuestos.fijar("bcp", None)

# ── 1. El lector registra y notifica con botones ──
enviados = []
ew.notificar_telegram = lambda texto, botones=None: enviados.append((texto, botones))
res = ew._resultado("yape:1", "1", sheets.ahora(), [ew._gasto("BCP", "Yape", 400.0, "Yape a Juan Perez M.")])
refs = ew._registrar(res)
ew.notificar_telegram(f"Registrado automaticamente: {ew.describir(res)}", notif.botones(*refs[0]))
texto_notif, botones = enviados[-1]
datas = [d for fila in botones for _, d in fila]
check(refs == [(2, sheets.huella(fake.rows[1]), "Gasto")], "_registrar devuelve (fila, huella, tipo)")
check([t for fila in botones for t, _ in fila] == ["Borrar", "Es transferencia mia", "Cambiar descripcion"],
      "Notificación de gasto trae Borrar / Es transferencia mia / Cambiar descripcion")
check(all(len(d.encode()) <= 64 for d in datas) and datas[0] == f"n:del:2:{refs[0][1]}", "callback_data válido (<= 64 bytes)")
j = notif.a_json(botones)
check(j["inline_keyboard"][0][1]["callback_data"].startswith("n:trf:2:"), "reply_markup JSON para la API de Telegram")
tb = ew._resultado("bn:9", "9", sheets.ahora(), [ew._transferencia("BN", "BCP", 10.0, "Yape")])
check([t for f in notif.botones(5, "x", "Transferencia") for t, _ in f] == ["Borrar"], "Transferencia: solo botón Borrar")

# ── Simulación de Telegram ──
class Msg:
    def __init__(self, text=""): self.text = text; self.chat_id = bot.TU_CHAT_ID; self.message_id = 77; self.enviados = []
    async def reply_text(self, t, **kw): self.enviados.append((t, kw))
class Query:
    def __init__(self, data, msg):
        self.data = data; self.message = msg; self.from_user = type("U", (), {"id": bot.TU_CHAT_ID})()
        self.texto = None; self.markup = None
    async def answer(self, *a): pass
    async def edit_message_text(self, t, reply_markup=None, **kw):
        self.texto, self.markup = t, reply_markup; self.message.text = t
class FakeBot:
    def __init__(self): self.editados = []
    async def edit_message_text(self, **kw): self.editados.append(kw)
class Ctx:
    def __init__(self): self.user_data = {}; self.bot = FakeBot(); self.args = []
def click(data, msg, ctx):
    q = Query(data, msg); asyncio.run(bot.boton(type("U", (), {"callback_query": q})(), ctx)); return q
def cbs(markup): return [b.callback_data for fila in markup.inline_keyboard for b in fila]

# ── 2. Es transferencia mía (gasto BCP de S/ 400 que en realidad fue a mi BN) ──
ctx = Ctx(); msg = Msg(texto_notif)
q = click(datas[1], msg, ctx)
check("A que cuenta tuya fue?" in q.texto and cbs(q.markup)[:2] == [f"n:trfc:2:{refs[0][1]}:bn", f"n:trfc:2:{refs[0][1]}:efectivo"],
      "Pregunta la cuenta destino (sin repetir BCP)")
q2 = click(cbs(q.markup)[-1], msg, ctx)  # Volver
check(q2.texto == texto_notif and len(cbs(q2.markup)) == 3, "Volver restaura la notificación")
q3 = click(cbs(click(datas[1], msg, ctx).markup)[0], msg, ctx)  # -> BN
tipos = [(r[2], r[3], r[5]) for r in fake.rows[1:]]
check(tipos == [("Transferencia", "BCP", "-400"), ("Transferencia", "BN", "400")], f"Gasto convertido en transferencia BCP -> BN {tipos}")
check(all("Op 1" in r[7] for r in fake.rows[1:]) and ew._ya_en_sheet(res, fake.get_all_records()),
      "Conserva 'Op' (anti-duplicados sigue funcionando)")
check("Convertido en transferencia BCP -> BN" in q3.texto and [b.text for f in q3.markup.inline_keyboard for b in f] == ["Borrar"],
      "Mensaje actualizado con botón Borrar de la transferencia")
q4 = click(cbs(q3.markup)[0], msg, ctx)
check(len(fake.rows) == 1 and q4.texto.endswith("» Borrado."), "Borrar desde la notificación elimina las 2 filas")

# ── 3. Ingreso convertido: vino desde otra cuenta propia ──
r = sheets.registrar_movimiento("20/12/2026", "13:00", "Ingreso", "BCP", "Yape", 30.0, "Yapeo de Juan O.", "Auto-email")
ok, m, ref = sheets.convertir_en_transferencia(r[0], r[1], "BN")
check(ok and m == "BN -> BCP" and [x[3] for x in fake.rows[1:]] == ["BN", "BCP"], "Ingreso -> transferencia desde BN")
fake.rows = [sheets.ENCABEZADOS[:]]

# ── 4. Cambiar descripción ──
r = sheets.registrar_movimiento("20/12/2026", "14:00", "Gasto", "BCP", "Yape", 2.5, "Yape a Juan P.", "Auto-email · Op 5")
ctx = Ctx(); msg = Msg("Registrado automaticamente: Gasto S/ 2.50: Yape a Juan P. (BCP, Yape)")
datas = [d for f in notif.botones(r[0], r[1], "Gasto") for _, d in f]
click(datas[2], msg, ctx)
check(ctx.user_data.get("renombrar", {}).get("message_id") == 77 and "nueva descripcion" in msg.enviados[-1][0],
      "Cambiar descripcion pide el texto nuevo")
class Upd:
    def __init__(self, text):
        self.message = Msg(text); self.effective_user = type("U", (), {"id": bot.TU_CHAT_ID})()
u = Upd("Pasaje bus")
asyncio.run(bot.registrar(u, ctx))
check(fake.rows[1][6] == "Pasaje bus" and fake.rows[1][7] == "Auto-email · Op 5", "Descripción cambiada, Observaciones intactas")
ed = ctx.bot.editados[-1]
nuevo_del = cbs(ed["reply_markup"])[0]
check(ed["message_id"] == 77 and "» Descripcion: Pasaje bus" in ed["text"] and nuevo_del == f"n:del:2:{sheets.huella(fake.rows[1])}",
      "La notificación original se actualiza con botones de la nueva huella")
check("renombrar" not in ctx.user_data, "El siguiente mensaje vuelve a ser registro normal")
q = click(datas[0], Msg(ed["text"]), ctx)  # botón viejo (huella anterior)
check(len(fake.rows) == 2 and "ya no existe" in q.texto, "Un botón con huella vieja no borra nada")
click(nuevo_del, Msg(ed["text"]), ctx)
check(len(fake.rows) == 1, "El botón actualizado sí borra")

# Cancelar el cambio de descripción
ctx = Ctx(); r = sheets.registrar_movimiento("20/12/2026", "15:00", "Gasto", "BN", "Pago QR", 5.0, "x", "")
click(f"n:desc:{r[0]}:{r[1]}", Msg("t"), ctx); click("cancel", Msg("t"), ctx)
check("renombrar" not in ctx.user_data, "Cancelar descarta el cambio de descripción")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
