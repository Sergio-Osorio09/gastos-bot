"""Pruebas: 6 tipos de correo nuevos (con los textos reales) + saldos y cuadre."""
import os, sys, tempfile, asyncio
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ.setdefault("GOOGLE_CREDENTIALS_JSON", "{}")
os.environ["TELEGRAM_TOKEN"] = ""
os.environ["MI_CELULAR"] = "900000001"
os.environ["TITULAR_NOMBRE"] = "Juan Carlos Perez Gomez"
import sheets, saldos, presupuestos, email_watcher as ew, bot
ew.TITULAR = os.environ["TITULAR_NOMBRE"]

fallos = 0
def check(cond, msg):
    global fallos
    print(("OK   " if cond else "FAIL ") + msg)
    fallos += 0 if cond else 1

def p(t): return f"<html><body><p>{t}</p></body></html>"
def mov(res, i=0): return res["movs"][i] if res and res["movs"] else None

# ── Correos nuevos (textos reales, abreviados) ──
r = ew.parsear_correo("Yape <notificaciones@yape.pe>", p(
    "Hola, JUAN ¡Tu pago fue realizado! Te recordamos los principales datos: Monto pagado S/ 10.00 "
    "Yapero(a) JUAN CARLOS PEREZ GOMEZ Número de celular *** *** 001 Fecha y hora 19 Dic, 2026 - 10:35 am "
    "Nº de operación Yape 01215094 Detalle del servicio Empresa Metropolitano y Corredores Servicio Recarga de Tarjetas "
    "Código de usuario 1111111111 Titular del servicio Tarj. Preferencial Universitario"))
check(r and mov(r) == {"tipo": "Gasto", "cuenta": "BCP", "metodo": "Yape", "monto": 10.0, "descripcion": "Recarga Corredor"}
      and r["clave"] == "yapesrv:Y01215094" and str(r["dt"]) == "2026-12-19 10:35:00",
      f"Recarga Corredor -> Gasto BCP Yape S/10, 19/12 10:35 ({r and ew.describir(r)})")

r = ew.parsear_correo("notificaciones@notificacionesbcp.com.pe", p(
    "Hola Juan Carlos, Recibiste un yapeo de S/ 60.00 de Juan Perez. Por tu seguridad te enviamos los datos "
    "de tu yapeo. Monto Monto recibido S/ 60.00 Datos de la operación Operación realizada Yapeo a celular "
    "Fecha y hora 17 de diciembre de 2026 - 04:36 PM Enviado por Juan Perez"))
check(r and not r["movs"] and r["ignorar"], f"Yapeo recibido de ti mismo -> ignorado ({r and ew.describir(r)})")

r = ew.parsear_correo("notificaciones@notificacionesbcp.com.pe", p(
    "Hola Juan Carlos, Recibiste un yapeo de S/ 25.00 de Maria Lopez. Por tu seguridad te enviamos los datos "
    "de tu yapeo. Fecha y hora 18 de diciembre de 2026 - 08:10 PM Enviado por Maria Lopez"))
check(r and mov(r) == {"tipo": "Ingreso", "cuenta": "BCP", "metodo": "Yape", "monto": 25.0, "descripcion": "Yapeo de Maria Lopez"}
      and str(r["dt"]) == "2026-12-18 20:10:00", f"Yapeo recibido de otra persona -> Ingreso BCP ({r and ew.describir(r)})")

r = ew.parsear_correo("notificaciones@notificacionesbcp.com.pe", p(
    "Hola Juan Carlos, Se ha devuelto el monto de S/ 2.00 a tu cuenta BCP. A continuación, te brindamos los detalles "
    "de la devolución. Monto Total devuelto S/ 2.00 Datos de la operación Fecha y hora 27 de octubre de 2026 - 11:21 AM "
    "Número de Tarjeta ************1234 Nombre del Comercio PLIN-ANA TORRES Número de operación 137175 Recuerda"))
check(r and mov(r)["monto"] == -2.0 and mov(r)["descripcion"] == "Devolución: PLIN-ANA TORRES"
      and r["op"] == "D137175", f"Devolución -> Gasto negativo con Op D137175 ({r and ew.describir(r)})")

r = ew.parsear_correo("notificaciones@notificacionesbcp.com.pe", p(
    "Hola JUAN CARLOS,* ¡Tu operación se realizó con éxito! Operación realizada: *Pago de servicios* "
    "Número de operación: *02530783* Fecha y hora: *Viernes, 23 Octubre 2026 - 12:45 P. M.* "
    "Empresa: *UNIVERSIDAD NACIONAL DE EJEMPLO* Servicio: *PAGOS VARIOS* Titular del servicio: *JUAN* "
    "Comisión: ** Monto total: *S/ 15.00* Tipo de cambio: **"))
check(r and mov(r)["monto"] == 15.0 and mov(r)["descripcion"] == "Pago servicio: Universidad Nacional De Ejemplo"
      and str(r["dt"]) == "2026-10-23 12:45:00", f"Pago de servicio BCP -> Gasto ({r and ew.describir(r)})")

r = ew.parsear_correo("notificaciones@yape.pe", p(
    "Hola JUAN, ¡Tu pago en Yape Promos fue exitoso! Monto total S/ 27.90 Fecha y hora: 26 oct. 2026 - 01:23 p. m. "
    "Titular: JUAN CARLOS PEREZ GOMEZ Celular: *** *** 001 Número de operación Yape: 1710726 Si tú no"))
check(r and mov(r)["monto"] == 27.9 and mov(r)["descripcion"] == "Yape Promos" and str(r["dt"]) == "2026-10-26 13:23:00",
      f"Yape Promos -> Gasto BCP ({r and ew.describir(r)})")
check(ew.parsear_correo("notificaciones@yape.pe", p("¡Yapeaste tu promo! 1/2 Pollo Código 1 de 1 Comercio: Roky's")) is None,
      "Correo de código de promo (sin monto) se ignora")

filas = [("Canal empleado:", "App Banco de la Nación"), ("Tipo de Operación", "Pago QR"),
         ("Cuenta origen:", "Cuenta Ahorro 04-00*-**0000"), ("Banco Destino:", "YAPE"),
         ("Nombre del Beneficiario:", "PEDRO LUIS RAMOS DIAZ"), ("Importe transferido:", "S/ 120.00"),
         ("ITF:", "S/ 0.00"), ("Importe total cargado en cuenta origen:", "S/ 120.00"),
         ("Fecha y hora de operación:", "06/12/2026 15:22:48"), ("Número de operación:", "0845015")]
html = "<table>" + "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in filas) + "</table>"
r = ew.parsear_correo("BancaMovil_BN <comunicaciones_BN@bn.com.pe>", html)
check(r and not r["aviso"] and mov(r) == {"tipo": "Gasto", "cuenta": "BN", "metodo": "Pago QR", "monto": 120.0,
                                          "descripcion": "Pago QR a Pedro Luis Ramos Diaz"},
      f"Pago QR BN -> Gasto BN ({r and ew.describir(r)})")
check(ew.parsear_correo("notificaciones@notificacionesbcp.com.pe",
                        p("Hola Juan Carlos, Lo sentimos, tu compra fue rechazada debido a que tu cuenta no tiene saldo suficiente.")) is None,
      "Compra rechazada por fondos insuficientes -> se ignora")
check(ew._mismo_titular("Juan Perez") and not ew._mismo_titular("Juan Ramirez") and not ew._mismo_titular("Juan"),
      "Reconoce al titular por nombre corto")

# ── Sheet falso ──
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
fake = FakeSheet(); sheets.get_sheet = lambda: fake
tmp = tempfile.mkdtemp()
saldos.ARCHIVO = os.path.join(tmp, "saldos.json")
presupuestos.ARCHIVO = os.path.join(tmp, "p.json"); presupuestos.ESTADO_ALERTAS = os.path.join(tmp, "a.json")

ini = sheets.ahora() - timedelta(hours=3)
def t(h): return (ini + timedelta(hours=h))
def reg(h, tipo, cuenta, monto, desc="x"):
    d = t(h); sheets.registrar_movimiento(d.strftime("%d/%m/%Y"), d.strftime("%H:%M"), tipo, cuenta, "m", monto, desc)
reg(-1, "Gasto", "BCP", 5.0)            # anterior al saldo inicial: no cuenta
saldos.fijar_inicial("BCP", 15.00, ini)
saldos.fijar_inicial("BN", 30.00, ini)
reg(0, "Gasto", "BCP", 1.0)             # mismo minuto del saldo inicial: no cuenta
reg(1, "Gasto", "BCP", 10.0, "Recarga Corredor")
reg(1, "Ingreso", "BCP", 25.0, "Yapeo de Maria")
reg(1, "Gasto", "BCP", -2.0, "Devolución")
d = t(2); sheets.registrar_transferencia(d.strftime("%d/%m/%Y"), d.strftime("%H:%M"), "BN", "BCP", 20.0, "", "Yape")
reg(2, "Gasto", "BN", 10.00, "KFC")
e_bcp, _, n = saldos.esperado("BCP"); e_bn, _, _ = saldos.esperado("BN")
check(abs(e_bcp - (15.00 - 10 + 25 + 2 + 20)) < 0.001 and n == 4, f"Saldo esperado BCP = 52.00 (dio {e_bcp}, {n} movs)")
check(abs(e_bn - (30.00 - 20 - 10.00)) < 0.001, f"Saldo esperado BN = 0.00 (dio {e_bn})")
txt = saldos.resumen(["BCP", "BN", "Efectivo"])
check("S/ 52.00" in txt and "Efectivo: _sin saldo inicial_" in txt, "/saldos muestra estimados y cuentas sin inicial")

# ── Cuadre desde el bot ──
class Msg:
    def __init__(self): self.enviado = []; self.chat_id = bot.TU_CHAT_ID
    async def reply_text(self, texto, **kw): self.enviado.append((texto, kw))
class Ctx:
    def __init__(self, args): self.args = args; self.user_data = {}; self.bot = None
class Upd:
    def __init__(self):
        self.message = Msg(); self.effective_user = type("U", (), {"id": bot.TU_CHAT_ID})()
class Query:
    def __init__(self, data, msg): self.data = data; self.message = msg; self.from_user = type("U", (), {"id": bot.TU_CHAT_ID})(); self.editado = None
    async def answer(self, *a): pass
    async def edit_message_text(self, texto, **kw): self.editado = texto
class UpdQ:
    def __init__(self, q): self.callback_query = q

u, ctx = Upd(), Ctx(["bcp", "45.50"])
asyncio.run(bot.saldo(u, ctx))
texto, kw = u.message.enviado[-1]
check("Diferencia: S/ 6.50 (gastos no registrados)" in texto and ctx.user_data["cuadre"]["dif"] == -6.5,
      "/saldo bcp 45.50 detecta S/ 6.50 de gastos no registrados")
q = Query("cuadre:ajuste", u.message); asyncio.run(bot.boton(UpdQ(q), ctx))
check("Gastos no registrados S/ 6.50" in q.editado and fake.rows[-1][2] == "Gasto" and fake.rows[-1][6] == "Gastos no registrados (cuadre)",
      "Confirmar cuadre registra Gasto 'Gastos no registrados (cuadre)'")
check(abs(saldos.esperado("BCP")[0] - 45.50) < 0.001, "Tras el cuadre, el saldo esperado = saldo real (45.50)")

u, ctx = Upd(), Ctx(["bn", "10"])
asyncio.run(bot.saldo(u, ctx))
q = Query("cuadre:reinicio", u.message); asyncio.run(bot.boton(UpdQ(q), ctx))
check(saldos.esperado("BN")[0] == 10.0 and "sin registrar" in q.editado, "Opción 'solo actualizar saldo' reinicia el inicial sin registrar")

u, ctx = Upd(), Ctx(["efectivo", "50"])
asyncio.run(bot.saldo(u, ctx))
check("Saldo inicial de Efectivo: S/ 50.00" in u.message.enviado[-1][0], "Primera vez: fija saldo inicial")
u, ctx = Upd(), Ctx(["bcp", "45.50"])
asyncio.run(bot.saldo(u, ctx))
check("cuadra perfecto" in u.message.enviado[-1][0], "Si coincide, dice que cuadra")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
