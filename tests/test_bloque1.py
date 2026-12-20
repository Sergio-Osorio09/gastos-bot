"""Pruebas del bloque 1: hora de Lima, resumen dominical, alertas de presupuesto,
escape de Markdown y borrar/editar por fila exacta."""
import os, sys, json, tempfile, asyncio
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ.setdefault("GOOGLE_CREDENTIALS_JSON", "{}")
os.environ["TELEGRAM_TOKEN"] = ""
import sheets, presupuestos, email_watcher as ew, bot

fallos = 0
def check(cond, msg):
    global fallos
    print(("OK   " if cond else "FAIL ") + msg)
    fallos += 0 if cond else 1

# ── 1. Hora de Lima ──
utc = datetime.now(timezone.utc).replace(tzinfo=None)
dif = (utc - sheets.ahora()).total_seconds() / 3600
check(abs(dif - 5) < 0.01, f"ahora() = UTC-5 (diferencia {dif:.2f} h)")

# ── 2. Resumen semanal: domingo 20:00 Lima ──
from telegram.ext import Application
app = Application.builder().token("123:abc").build()
job = app.job_queue.run_daily(bot.resumen_automatico, time=bot.dtime(20, 0, tzinfo=sheets.LIMA), days=(0,))
trig = job.job.trigger
prox = trig.get_next_fire_time(None, datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))  # lunes
prox_lima = prox.astimezone(sheets.LIMA)
check(prox_lima.weekday() == 6 and (prox_lima.hour, prox_lima.minute) == (20, 0),
      f"Resumen: próximo disparo {prox_lima:%A %d/%m %H:%M} hora Lima (domingo 20:00)")
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "bot.py"), encoding="utf-8").read()
check("time=dtime(20, 0, tzinfo=LIMA)" in src and "days=(0,)" in src, "bot.py programa domingo 20:00 Lima")

# ── Sheet falso ──
class FakeSheet:
    def __init__(self): self.rows = [sheets.ENCABEZADOS[:]]
    def _fmt(self, x):  # el Sheet devuelve 15.0 como "15"
        return str(int(x)) if isinstance(x, float) and x.is_integer() else str(x)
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
        i = int(range_name.split(":")[0][1:]); self.rows[i - 1] = [self._fmt(x) for x in values[0]]
fake = FakeSheet()
sheets.get_sheet = lambda: fake
hoy = sheets.ahora(); F, H = hoy.strftime("%d/%m/%Y"), hoy.strftime("%H:%M")

# ── 3. Presupuestos: alerta 1 vez al 80 % y 1 vez al 100 % ──
tmp = tempfile.mkdtemp()
presupuestos.ARCHIVO = os.path.join(tmp, "presupuestos.json")
presupuestos.ESTADO_ALERTAS = os.path.join(tmp, "alertas.json")
presupuestos.fijar("bcp", 100.0)
avisos = []
for monto in (50, 35, 5, 20, 10):  # acumulado 50, 85, 90, 110, 120
    sheets.registrar_movimiento(F, H, "Gasto", "BCP", "Tarjeta débito", float(monto), f"compra {monto}")
    avisos.append(presupuestos.revisar_alerta("BCP"))
check(avisos[0] is None, "Presupuesto: al 50 % no avisa")
check(avisos[1] and "Alerta de presupuesto" in avisos[1] and "85%" in avisos[1], "Presupuesto: avisa al cruzar 80 %")
check(avisos[2] is None, "Presupuesto: no repite el aviso del 80 %")
check(avisos[3] and "Limite superado" in avisos[3], "Presupuesto: avisa al cruzar 100 %")
check(avisos[4] is None, "Presupuesto: no repite el aviso del 100 %")
presupuestos.fijar("bcp", None)
check(presupuestos.cargar()["bcp"] is None and presupuestos.revisar_alerta("BCP") is None,
      "Presupuesto 'off' desactiva también el valor por defecto")

# Lector de correos -> alerta de presupuesto por Telegram
presupuestos.fijar("bn", 50.0)
enviados = []
ew.notificar_telegram = lambda t: enviados.append(t)
res = ew._resultado("gm:x", None, hoy, [ew._gasto("BN", "Tarjeta débito", 45.0, "KFC")])
ew._registrar(res); ew._avisar_presupuesto(res)
check(any("Alerta de presupuesto" in t and "BN" in t for t in enviados), "Lector de correos dispara la alerta de presupuesto")

# ── 4. Markdown ──
check(bot.md("ANTHROPIC* CLAUDE_SUB [x] `y`") == r"ANTHROPIC\* CLAUDE\_SUB \[x] \`y\`", "md() escapa * _ [ `")

# ── 5. Borrar / editar por fila exacta ──
fake.rows = [sheets.ENCABEZADOS[:]]
r1 = sheets.registrar_movimiento(F, "10:00", "Gasto", "BCP", "Tarjeta débito", 15.0, "ANTHROPIC* CLAUDE SUB", "Auto-email · Op 111")
r2 = sheets.registrar_movimiento(F, "10:05", "Gasto", "BCP", "Tarjeta débito", 9.5, "TAMBO", "Auto-email · Op 222")
check(r1 == (2, sheets.huella(fake.rows[1])), "registrar devuelve (fila, huella) y coincide con lo leído del Sheet")
# Llega otro correo y alguien borra la fila 2 -> la fila de TAMBO pasa a ser la 2
sheets.registrar_movimiento(F, "10:07", "Gasto", "BN", "Tarjeta débito", 30.0, "KFC", "Auto-email")
del fake.rows[1]
ok, info = sheets.borrar_fila(*r2)  # r2 decía fila 3, ahora está en la 2
check(ok and "TAMBO" in info and [r[6] for r in fake.rows[1:]] == ["KFC"], "Borrar encuentra la fila aunque se haya movido")
ok, info = sheets.borrar_fila(*r2)
check(not ok and "ya no existe" in info, "Borrar dos veces no borra otra fila")
fila_kfc = (2, sheets.huella(fake.rows[1]))
ok, _ = sheets.editar_fila(fila_kfc[0], fila_kfc[1], "Gasto", "BN", "Tarjeta débito", 31.0, "KFC Barranco")
check(ok and fake.rows[1][6] == "KFC Barranco" and fake.rows[1][7] == "Auto-email", "Editar conserva Observaciones")
check(sheets._localizar(fake.get_all_values(), 2, "deadbeef") is None, "Huella inexistente -> no toca nada")
r3 = sheets.registrar_transferencia(F, H, "BN", "BCP", 60, "", "Yape", "Op 9")
ok, info = sheets.borrar_fila(*r3)
check(ok and all(r[2] != "Transferencia" for r in fake.rows[1:]), "Borrar transferencia por (fila, huella) borra las 2 filas")
check(bot._ref_fila("delrow:131:ab12cd34") == (131, "ab12cd34") and bot._ref_fila("delrow:7") == (7, None),
      "Callback acepta formato nuevo y antiguo")

# /ultimos con descripción que tiene '*': el texto sale escapado
fake.rows = [sheets.ENCABEZADOS[:]]
sheets.registrar_movimiento(F, H, "Gasto", "BCP", "Tarjeta débito", 87.4, "ANTHROPIC* CLAUDE SUB", "Auto-email")
class Msg:
    def __init__(self): self.enviado = None
    async def reply_text(self, texto, **kw): self.enviado = (texto, kw)
class Upd:
    def __init__(self):
        self.message = Msg()
        self.effective_user = type("U", (), {"id": bot.TU_CHAT_ID})()
u = Upd(); asyncio.run(bot.ultimos(u, None))
texto, kw = u.message.enviado
check(r"ANTHROPIC\* CLAUDE SUB" in texto and kw["reply_markup"].inline_keyboard[0][1].callback_data.startswith("delrow:2:"),
      "/ultimos escapa '*' y usa botones delrow:fila:huella")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
