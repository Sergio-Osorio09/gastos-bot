"""Pruebas de los atajos (gastos repetidos con un toque) y su mensaje fijado."""
import os, sys, tempfile, asyncio
from datetime import datetime
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ.setdefault("GOOGLE_CREDENTIALS_JSON", "{}")
os.environ["TELEGRAM_TOKEN"] = ""
import sheets, atajos, presupuestos, saldos, bot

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
    def get_all_values(self): return [r[:] for r in self.rows]
    def get_all_records(self):
        return [dict(zip(self.rows[0], [float(v) if k == "Monto" else v for k, v in zip(self.rows[0], r)]))
                for r in self.rows[1:]]
    def delete_rows(self, i): del self.rows[i - 1]
fake = FakeSheet(); sheets.get_sheet = lambda: fake
tmp = tempfile.mkdtemp()
atajos.ARCHIVO = os.path.join(tmp, "at.json"); saldos.ARCHIVO = os.path.join(tmp, "s.json")
presupuestos.ARCHIVO = os.path.join(tmp, "p.json"); presupuestos.ESTADO_ALERTAS = os.path.join(tmp, "a.json")
presupuestos.fijar("bcp", 2.0)
sheets.ahora = lambda: datetime(2026, 12, 21, 8, 15)

# ── Telegram simulado ──
class Enviado:
    def __init__(self, mid): self.message_id = mid
class FakeBot:
    def __init__(self): self.enviados, self.fijados, self.desfijados, self.editados, self.n = [], [], [], [], 100
    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.n += 1; self.enviados.append((self.n, text, reply_markup)); return Enviado(self.n)
    async def pin_chat_message(self, chat_id, message_id, disable_notification=False): self.fijados.append((message_id, disable_notification))
    async def unpin_chat_message(self, chat_id, message_id=None): self.desfijados.append(message_id)
    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup):
        if message_id == 999: raise Exception("Message to edit not found")
        self.editados.append((message_id, reply_markup))
    async def edit_message_text(self, chat_id, message_id, text, **kw): self.editados.append((message_id, text))
class Msg:
    def __init__(self, text=""): self.text = text; self.chat_id = bot.TU_CHAT_ID; self.respuestas = []
    async def reply_text(self, t, **kw): self.respuestas.append((t, kw))
class Upd:
    def __init__(self, text=""): self.message = Msg(text); self.effective_user = type("U", (), {"id": bot.TU_CHAT_ID})()
class Ctx:
    def __init__(self, args=None, b=None): self.args = args or []; self.user_data = {}; self.bot = b or FakeBot()
def cmd(fn, args, b=None):
    u, c = Upd(), Ctx(args, b); asyncio.run(fn(u, c)); return u.message, c
def textos(markup): return [x.text for f in markup.inline_keyboard for x in f]
def datos(markup): return [x.callback_data for f in markup.inline_keyboard for x in f]

# ── Crear atajos ──
m, _ = cmd(bot.atajos_cmd, [])
check("No tienes atajos" in m.respuestas[-1][0], "/atajos sin atajos explica cómo crear uno")
b = FakeBot()
m, _ = cmd(bot.atajo_cmd, ["pasaje", "1.50", "bcp", "yape"], b)
a = atajos.cargar()["atajos"]["pasaje"]
check(a == {"descripcion": "Pasaje", "monto": 1.5, "cuenta": "BCP", "metodo": "Yape"}, f"/atajo pasaje 1.50 bcp yape ({a})")
check("Atajo listo: Pasaje S/ 1.50 (BCP, Yape)" in m.respuestas[-1][0], "Confirma el atajo creado")
check(len(b.enviados) == 1 and textos(b.enviados[0][2]) == ["Pasaje S/ 1.50"] and b.fijados == [(101, True)],
      "Al crear el primero publica el tablero y lo fija (sin sonar)")
cmd(bot.atajo_cmd, ["menu", "universitario", "12", "bn"], b)
a2 = atajos.cargar()["atajos"]["menuuniversitario"]
check(a2["descripcion"] == "Menu universitario" and a2["metodo"] == "Tarjeta débito" and a2["cuenta"] == "BN",
      "Nombre de varias palabras; método por defecto de la cuenta")
check(b.editados and textos(b.editados[-1][1]) == ["Pasaje S/ 1.50", "Menu universitario S/ 12.00"] and b.editados[-1][0] == 101,
      "Al crear otro, actualiza los botones del mensaje fijado (no publica otro)")
cmd(bot.atajo_cmd, ["pasaje", "2", "bcp", "yape"], b)
check(atajos.cargar()["atajos"]["pasaje"]["monto"] == 2.0 and "Pasaje S/ 2.00" in textos(b.editados[-1][1]), "Cambiar el monto")
for args in (["pasaje"], ["1.50", "bcp"], ["pasaje", "1.50"], ["pasaje", "1.50", "interbank"], ["pasaje", "0", "bcp"]):
    m, _ = cmd(bot.atajo_cmd, args, b)
    check(m.respuestas[-1][0].startswith("Uso:"), f"Uso inválido {args} -> ayuda")
cmd(bot.atajo_cmd, ["pasaje", "1.50", "bcp", "yape"], b)

# ── Registrar con un toque ──
class Query:
    def __init__(self, data): self.data = data; self.message = Msg(); self.from_user = type("U", (), {"id": bot.TU_CHAT_ID})(); self.toast = None
    async def answer(self, t=None, **kw): self.toast = t
    async def edit_message_text(self, t, **kw): self.editado = t
def tocar(data, ctx):
    q = Query(data); asyncio.run(bot.boton(type("U", (), {"callback_query": q})(), ctx)); return q
ctx = Ctx(b=FakeBot())
q = tocar("at:pasaje", ctx)
r = fake.rows[-1]
check(r[:8] == ["21/12/2026", "08:15", "Gasto", "BCP", "Yape", "1.5", "Pasaje", "Atajo"], f"Toque registra el gasto ({r[:8]})")
t, kw = q.message.respuestas[-1]
check(q.toast == "Registrando..." and t == "Registrado: Pasaje S/ 1.50 (BCP, Yape)", "Responde con mensaje nuevo (el tablero queda intacto)")
check(datos(kw["reply_markup"]) == [f"editrow:2:{sheets.huella(fake.rows[1])}", f"delrow:2:{sheets.huella(fake.rows[1])}"],
      "Trae botones Editar / Borrar de ese movimiento")
q = tocar("at:pasaje", ctx)
check("Hoy: 2 veces, S/ 3.00" in q.message.respuestas[-1][0], "Segundo toque: cuenta los de hoy")
check(any("Limite superado" in x[1] for x in ctx.bot.enviados), "Revisa el presupuesto de la cuenta (S/ 3.00 de S/ 2.00)")

# Escribiendo el nombre
u = Upd("Pasaje"); c = Ctx(b=FakeBot()); asyncio.run(bot.registrar(u, c))
check(fake.rows[-1][6] == "Pasaje" and len(fake.rows) == 4 and "Hoy: 3 veces, S/ 4.50" in u.message.respuestas[-1][0],
      "Escribir 'Pasaje' registra el atajo")
u = Upd("Menú universitario"); asyncio.run(bot.registrar(u, Ctx(b=FakeBot())))
check(fake.rows[-1][3:7] == ["BN", "Tarjeta débito", "12", "Menu universitario"], "Escribir el nombre con tilde también funciona")
u = Upd("20 pasaje"); c = Ctx(b=FakeBot()); asyncio.run(bot.registrar(u, c))
check(len(fake.rows) == 5 and c.user_data.get("pending", {}).get("monto") == 20.0, "'20 pasaje' sigue siendo el registro normal")

# Saldos: el atajo descuenta del saldo estimado
saldos.fijar_inicial("BCP", 10.0, datetime(2026, 12, 21, 8, 0))
check(abs(saldos.esperado("BCP")[0] - 5.5) < 0.001, "El saldo estimado descuenta los atajos")

# ── Quitar y tablero ──
q = tocar("at:noexiste", Ctx(b=FakeBot()))
check("ya no existe" in q.message.respuestas[-1][0], "Botón de un atajo quitado no registra nada")
cmd(bot.atajo_cmd, ["menu", "universitario", "off"], b)
check("menuuniversitario" not in atajos.cargar()["atajos"] and textos(b.editados[-1][1]) == ["Pasaje S/ 1.50"],
      "Quitar actualiza el tablero")
cmd(bot.atajo_cmd, ["pasaje", "off"], b)
check(b.editados[-1][1].startswith("No tienes atajos"), "Sin atajos, el tablero lo indica")
cmd(bot.atajo_cmd, ["pasaje", "1.50", "bcp", "yape"], b)
b2 = FakeBot(); b2.n = 200; cmd(bot.atajos_cmd, [], b2)
check(b2.desfijados == [101] and b2.fijados == [(201, True)] and atajos.cargar()["mensaje"] == 201,
      "/atajos publica un tablero nuevo, desfija el anterior y fija el nuevo")
d = atajos.cargar(); d["mensaje"] = 999; atajos.guardar(d)
b3 = FakeBot(); cmd(bot.atajo_cmd, ["menu", "8", "bcp"], b3)
check(len(b3.enviados) == 1 and atajos.cargar()["mensaje"] == 101, "Si el tablero fijado fue borrado, publica uno nuevo")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
