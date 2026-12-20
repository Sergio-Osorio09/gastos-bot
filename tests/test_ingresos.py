"""Pruebas de ingresos fijos (subvención) con recordatorio y botones."""
import os, sys, json, tempfile, asyncio
from datetime import date, datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ.setdefault("GOOGLE_CREDENTIALS_JSON", "{}")
os.environ["TELEGRAM_TOKEN"] = ""
import sheets, ingresos, saldos, presupuestos, bot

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
fake = FakeSheet(); sheets.get_sheet = lambda: fake
tmp = tempfile.mkdtemp()
ingresos.ARCHIVO = os.path.join(tmp, "i.json"); saldos.ARCHIVO = os.path.join(tmp, "s.json")
presupuestos.ARCHIVO = os.path.join(tmp, "p.json"); presupuestos.ESTADO_ALERTAS = os.path.join(tmp, "a.json")

# Reloj controlado
reloj = [datetime(2026, 12, 20, 13, 0)]
sheets.ahora = lambda: reloj[0]

# ── Configuración y ciclos ──
ingresos.fijar("subvencion", 1000, "BN", 1, nombre="Subvención prácticas", hasta="30/06/2027")
d = ingresos.cargar()
check(d["estado"]["subvencion"] == {"2026-12": "omitido"}, "Al crearla el 20/12, diciembre queda omitido (solo desde el próximo pago)")
check(ingresos.pendientes() == [], "Hoy 20/12 no hay pendientes")
f = d["fijos"]["subvencion"]
check(ingresos.ciclo(f, date(2027, 1, 1))[0] == "2027-01" and ingresos.ciclo({"dia": 28}, date(2027, 1, 5))[0] == "2026-12",
      "Ciclo: día 1 -> mismo mes; día 28 consultado el 05/01 -> diciembre")

reloj[0] = datetime(2027, 1, 1, 10, 0)
p = ingresos.pendientes()
check([(c, k) for c, _, k in p] == [("subvencion", "2027-01")], "El 01/01 la subvención de enero está pendiente")
cbs = [dd for fila in ingresos.botones("subvencion", "2027-01", f) for _, dd in fila]
check(cbs == ["ing:ok:subvencion:2027-01", "ing:otro:subvencion:2027-01", "ing:luego:subvencion:2027-01", "ing:no:subvencion:2027-01"]
      and all(len(x.encode()) <= 64 for x in cbs), "Botones del recordatorio")

# ── Simulación Telegram ──
class Msg:
    def __init__(self, text=""): self.text = text; self.chat_id = bot.TU_CHAT_ID; self.message_id = 1; self.enviados = []
    async def reply_text(self, t, **kw): self.enviados.append((t, kw))
class Query:
    def __init__(self, data): self.data = data; self.message = Msg(); self.from_user = type("U", (), {"id": bot.TU_CHAT_ID})(); self.texto = None
    async def answer(self, *a): pass
    async def edit_message_text(self, t, reply_markup=None, **kw): self.texto = t
class FakeBot:
    def __init__(self): self.enviados = []
    async def send_message(self, **kw): self.enviados.append(kw)
class Ctx:
    def __init__(self, args=None): self.user_data = {}; self.bot = FakeBot(); self.args = args or []
class Upd:
    def __init__(self, text=""): self.message = Msg(text); self.effective_user = type("U", (), {"id": bot.TU_CHAT_ID})()
def click(data, ctx):
    q = Query(data); asyncio.run(bot.boton(type("U", (), {"callback_query": q})(), ctx)); return q

# Recordatorio diario
ctx = Ctx(); asyncio.run(bot.recordar_ingresos(ctx))
check(len(ctx.bot.enviados) == 1 and "Subvención prácticas (S/ 1,000.00) en BN" in ctx.bot.enviados[0]["text"],
      "El job de las 10am envía el recordatorio")
q = click("ing:luego:subvencion:2027-01", ctx)
check("manana" in q.texto and ingresos.pendientes(), "'Aun no' deja el ingreso pendiente para mañana")

saldos.fijar_inicial("BN", 50.00, datetime(2026, 12, 20, 12, 45))
q = click("ing:ok:subvencion:2027-01", ctx)
r = fake.rows[-1]
check(r[2:8] == ["Ingreso", "BN", "Deposito", "1000", "Subvención prácticas", "Ingreso fijo"] and r[0] == "01/01/2027",
      f"'Llegó' registra Ingreso BN S/ 1,000 ({r[2:8]})")
check("Saldo estimado de BN: S/ 1050.00" in q.texto, "Muestra el nuevo saldo estimado del BN")
check(ingresos.pendientes() == [], "Ya no vuelve a preguntar este mes")
ctx = Ctx(); asyncio.run(bot.recordar_ingresos(ctx))
check(ctx.bot.enviados == [], "El job no escribe si no hay pendientes")

# Febrero: llega otro monto
reloj[0] = datetime(2027, 2, 2, 10, 0)
ctx = Ctx(); click("ing:otro:subvencion:2027-02", ctx)
u = Upd("abc"); asyncio.run(bot.registrar(u, ctx))
check("solo el monto" in u.message.enviados[-1][0] and "ingreso_otro" in ctx.user_data, "Monto inválido: lo vuelve a pedir")
u = Upd("676.50"); asyncio.run(bot.registrar(u, ctx))
check(fake.rows[-1][5] == "676.5" and "Ingreso S/ 676.50" in u.message.enviados[-1][0] and not ingresos.pendientes(),
      "'Otro monto' registra lo que escribes")

# Marzo: lo registró a mano antes (texto libre) -> no pregunta
reloj[0] = datetime(2027, 2, 28, 18, 0)
sheets.registrar_movimiento("28/02/2027", "18:00", "Ingreso", "BN", "Transferencia", 1000.0, "subvencion marzo")
reloj[0] = datetime(2027, 3, 1, 10, 0)
check(ingresos.pendientes() == [] and ingresos.cargar()["estado"]["subvencion"]["2027-03"] == "registrado",
      "Registro manual (adelantado 1 día) cuenta para marzo y no pregunta")

# Abril: omitir
reloj[0] = datetime(2027, 4, 3, 10, 0)
click("ing:no:subvencion:2027-04", Ctx())
check(ingresos.pendientes() == [], "'Este mes no' omite abril")

# Mayo: cuadre de saldo reconoce la subvención
reloj[0] = datetime(2027, 5, 2, 9, 0)
est = saldos.esperado("BN")[0]
ctx = Ctx(["bn", f"{est + 1000:.2f}"]); u = Upd()
asyncio.run(bot.saldo(u, ctx))
botones_txt = [b.text for fila in u.message.enviados[-1][1]["reply_markup"].inline_keyboard for b in fila]
check(botones_txt[0] == "Es mi Subvención prácticas (S/ 1000.00)", f"/saldo con +1000 ofrece 'Es mi Subvención' ({botones_txt[0]})")
q = click("ing:cuadre:subvencion:2027-05", ctx)
check(fake.rows[-1][6] == "Subvención prácticas" and abs(saldos.esperado("BN")[0] - (est + 1000)) < 0.01
      and not ingresos.pendientes(), "Cuadre registrado como subvención; saldo coincide")

# Después de 'hasta' ya no pregunta
reloj[0] = datetime(2027, 7, 1, 10, 0)
check(ingresos.pendientes() == [], "Después del fin del convenio ya no pregunta")

# Comando /ingresos
reloj[0] = datetime(2027, 6, 1, 10, 0)
ctx = Ctx([]); u = Upd(); asyncio.run(bot.ingresos_cmd(u, ctx))
check("Subvención prácticas: S/ 1,000.00 en BN, dia 1 hasta 30/06/2027 (este mes: pendiente)" in u.message.enviados[0][0]
      and len(u.message.enviados) == 2, "/ingresos lista y muestra el recordatorio pendiente")
ctx = Ctx(["subvencion", "1400", "bn", "28"]); u = Upd(); asyncio.run(bot.ingresos_cmd(u, ctx))
fj = ingresos.cargar()["fijos"]["subvencion"]
check(fj["monto"] == 1400 and fj["dia"] == 28 and fj["nombre"] == "Subvención prácticas" and fj["hasta"] == "30/06/2027",
      "/ingresos actualiza monto y día conservando nombre y fin")
ctx = Ctx(["subvencion", "off"]); u = Upd(); asyncio.run(bot.ingresos_cmd(u, ctx))
check(ingresos.cargar()["fijos"] == {} and "quitado" in u.message.enviados[0][0], "/ingresos subvencion off lo quita")
q = click("ing:ok:subvencion:2027-06", Ctx())
check("ya no existe" in q.texto, "Botón de un ingreso quitado no registra nada")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
