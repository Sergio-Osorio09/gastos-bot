"""Pruebas del bloque D: /top, /suscripciones, ritmo/proyección, /mes N, /tendencia, aviso de subida."""
import os, sys, asyncio, tempfile
from datetime import date, datetime
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ.setdefault("GOOGLE_CREDENTIALS_JSON", "{}")
os.environ["TELEGRAM_TOKEN"] = ""
import sheets, analisis, graficos, email_watcher as ew, presupuestos, bot

fallos = 0
def check(cond, msg):
    global fallos
    print(("OK   " if cond else "FAIL ") + msg)
    fallos += 0 if cond else 1

def R(fecha, monto, desc, tipo="Gasto", cuenta="BCP"):
    d = datetime.strptime(fecha, "%d/%m/%Y")
    return {"Fecha": fecha, "Hora": "10:00", "Tipo": tipo, "Cuenta": cuenta, "Método de pago": "Tarjeta débito",
            "Monto": monto, "Descripción": desc, "Observaciones": "", "Mes": sheets.mes_actual(d), "Año": d.year}

regs = []
for mes, (gym_d, cl_d) in {7: (20, 6), 8: (14, 6), 9: (16, 6), 10: (10, 6), 11: (15, 6), 12: (12, 6)}.items():
    regs.append(R(f"{gym_d:02d}/{mes:02d}/2026", 111.76, "Smart Fit Peru"))
    regs.append(R(f"{cl_d:02d}/{mes:02d}/2026", 87.0 + mes / 10, "ANTHROPIC* CLAUDE SUB"))
for mes in (7, 8, 9):
    regs.append(R(f"12/{mes:02d}/2026", 12.24, "APPLE"))
regs += [R("03/12/2026", 20.0, "TAMBO COLONIAL-C49"), R("05/12/2026", 6.9, "TAMBO DAVINCI"),
         R("08/12/2026", 15.0, "PLIN-LUIS VEGA"), R("09/12/2026", 10.0, "Yape a Mario M."),
         R("10/12/2026", -2.0, "Devolución: PLIN-ANA TORRES"), R("11/12/2026", 40.9, "IZI*ALMA DE POETA"),
         R("11/12/2026", 9.0, "SB078 - LA RAMBLA BRASI"), R("12/12/2026", 5.0, "Gastos no registrados (cuadre)"),
         R("13/12/2026", 1000.0, "Subvencion", tipo="Ingreso", cuenta="BN"),
         R("14/12/2026", 30.0, "x", tipo="Transferencia"),
         R("05/11/2026", 50.0, "135 PVEA COLONIAL"), R("18/11/2026", 25.0, "TAMBO PQ LEYENDAS")]
hoy = date(2026, 12, 20)

# ── Comercios ──
check([analisis.comercio(d)[0] for d in ["TAMBO COLONIAL-C49", "TAMBO DAVINCI", "135 PVEA COLONIAL", "IZI*QUIMICAFE",
                                          "WL *Steam Purchase", "SB078 - LA RAMBLA BRASI"]] ==
      ["tambo", "tambo", "pvea", "quimicafe", "steam", "la"], "Claves de comercio (prefijos, códigos y pasarelas)")
check(analisis.comercio("PLIN-JOSE")[0] == analisis.comercio("Yape a Ana")[0] == analisis.comercio("Pago QR a Luis")[0]
      == analisis.comercio("Devolución: PLIN-X")[0] == "personas", "Plin / Yape / QR / devolución de Plin -> pagos a personas")
g = analisis.agrupar([(hoy, 1, "TAMBO COLONIAL-C49"), (hoy, 1, "TAMBO DAVINCI"), (hoy, 1, "IZI*ALMA DE POETA"),
                      (hoy, 1, "135 PVEA COLONIAL"), (hoy, 1, "KFC-143 BARRANCO")])
check({k: v["nombre"] for k, v in g.items()} == {"tambo": "Tambo", "alma": "Alma de Poeta", "pvea": "Plaza Vea", "kfc": "KFC Barranco"},
      f"Nombres visibles ({ {k: v['nombre'] for k, v in g.items()} })")

# ── /top ──
t = analisis.top(regs, 2026, 12)
lineas = t.splitlines()
check(lineas[2].startswith("1. Smart Fit Peru: S/ 111.76") and "Claude (Anthropic): S/ 88.20" in t, "Top ordena por monto")
check("Pagos a personas (Plin/Yape/QR): S/ 23.00 (" in t and "· 2 veces" in t, "Devolución resta del grupo; cuenta 'veces' solo positivos")
check("Subvencion" not in t and " x:" not in t and "Total gastos: S/ 304.76" in t, "Ingresos y transferencias no entran al top")
check("No hay gastos" in analisis.top(regs, 2026, 3), "Mes sin gastos")

# ── Suscripciones ──
subs = {s["clave"]: s for s in analisis.suscripciones(regs, hoy)}
check(set(subs) == {"smart", "anthropic", "apple"}, f"Detecta Smart Fit, Claude y Apple ({set(subs)})")
check(subs["smart"]["estado"] == "activa" and subs["smart"]["cobrada_mes"], "Smart Fit activa y ya cobrada este mes")
check(subs["apple"]["estado"] == "inactiva", "Apple sin cobros desde septiembre -> inactiva")
check(not subs["anthropic"]["subio"], "Variación chica por tipo de cambio no es 'subida'")
s15 = {s["clave"]: s for s in analisis.suscripciones(regs, date(2027, 1, 16))}
check(s15["anthropic"]["estado"] == "atrasada" and s15["smart"]["estado"] == "activa",
      "16/01: Claude (día 6) no cobrado -> atrasada; Smart Fit (día ~15, margen) aún activa")
check(analisis.suscripciones(regs[:4], hoy) == [], "Con menos de 3 meses no detecta nada")
txt = analisis.texto_suscripciones(regs, hoy)
check("Sin cobros desde el 12/09: parece cancelada" in txt and "Total mensual (activas y atrasadas): S/ 199.96" in txt,
      "Texto de /suscripciones con estado y total")

# Subida de precio
regs_sube = regs + [R("06/01/2027", 110.0, "ANTHROPIC* CLAUDE SUB")]
s = {x["clave"]: x for x in analisis.suscripciones(regs_sube, date(2027, 1, 6))}["anthropic"]
check(s["subio"] and s["monto"] == 110.0 and abs(s["antes"] - 87.95) < 0.1, "Detecta subida de precio (+25 %) aunque salga del rango")
a = analisis.alerta_suscripcion("ANTHROPIC* CLAUDE SUB", 110.0, regs_sube, date(2027, 1, 6))
check(a and "subio de precio: S/ 110.00" in a, f"Aviso de subida ({a})")
check(analisis.alerta_suscripcion("ANTHROPIC* CLAUDE SUB", 88.5, regs + [R("06/01/2027", 88.5, "ANTHROPIC* CLAUDE SUB")],
                                  date(2027, 1, 6)) is None, "Sin aviso si el precio es el mismo")

# ── Ritmo y proyección ──
r = analisis.ritmo(regs, hoy)
check("Vas S/ 304.76 en gastos al dia 20." in r and "Noviembre a esta fecha: S/ 274.86" in r and "Cerro en S/ 274.86" in r,
      "Compara con noviembre a la misma fecha")
proy, pc = analisis.proyeccion(regs, hoy)
variable = 304.76 - 111.76 - 88.2
check(abs(proy - round(variable / 20 * 31 + 111.76 + 88.2, 2)) < 0.01 and pc == 0, f"Proyección: variable×31/20 + recurrentes ({proy})")
proy1, pc1 = analisis.proyeccion(regs, date(2026, 12, 3))
check(abs(pc1 - 111.76 - 88.1) < 0.01, "Al día 3, Smart Fit y Claude aún 'por cobrar' entran a la proyección")
check("aun es temprano" in analisis.ritmo(regs, date(2026, 12, 3)), "Advierte que es temprano")
check(analisis.comparar_mes(regs, 2026, 11) == "Gastos vs. Octubre 2026: S/ 274.86 vs S/ 199.76 (38% mas)",
      f"Comparación de mes cerrado ({analisis.comparar_mes(regs, 2026, 11)})")

# ── parsear_mes ──
check([analisis.parsear_mes(x, hoy) for x in ["11", "noviembre", "Nov", "setiembre", "1", "12/2025", "13", "foo"]] ==
      [(2026, 11), (2026, 11), (2026, 11), (2026, 9), (2026, 1), (2025, 12), None, None], "Meses por número o nombre")
check(analisis.parsear_mes("1", date(2027, 1, 5)) == (2027, 1) and analisis.parsear_mes("12", date(2027, 1, 5)) == (2026, 12),
      "En enero, '12' es diciembre del año pasado")

# ── Tendencia ──
tot = analisis.totales_por_mes(regs, hoy)
check([(m, g) for _, m, g, _ in tot] == [(7, 211.7), (8, 211.8), (9, 211.9), (10, 199.76), (11, 274.86), (12, 304.76)]
      and tot[-1][3] == 1000.0, "Totales de los últimos 6 meses")
ruta = graficos.generar_tendencia(tot, proy)
check(os.path.getsize(ruta) > 10000, "Genera el PNG de tendencia"); os.remove(ruta)

# ── Bot (con Sheet simulado) ──
sheets.obtener_todos = lambda: regs
bot.ahora = sheets.ahora = lambda: datetime(2026, 12, 20, 12, 0)
class Msg:
    def __init__(self): self.enviados = []; self.fotos = []
    async def reply_text(self, t, **kw): self.enviados.append((t, kw))
    async def reply_photo(self, photo, caption=None): self.fotos.append(caption)
class Upd:
    def __init__(self): self.message = Msg(); self.effective_user = type("U", (), {"id": bot.TU_CHAT_ID})()
class Ctx:
    def __init__(self, args): self.args = args; self.user_data = {}
def correr(fn, args):
    u = Upd(); asyncio.run(fn(u, Ctx(args))); return u.message
m = correr(bot.mes, [])
check("*Resumen de Diciembre 2026*" in m.enviados[-1][0] and "*Ritmo del mes*" in m.enviados[-1][0], "/mes incluye el ritmo")
m = correr(bot.mes, ["noviembre"])
check("*Resumen de Noviembre 2026*" in m.enviados[-1][0] and "Gastos vs. Octubre 2026" in m.enviados[-1][0]
      and "Ritmo" not in m.enviados[-1][0], "/mes noviembre: resumen + comparación, sin proyección")
check("No entendi el mes" in correr(bot.mes, ["foo"]).enviados[-1][0], "/mes con mes inválido")
check(correr(bot.top_cmd, ["11"]).enviados[-1][0].startswith("*Top comercios · Noviembre 2026*"), "/top 11")
check("*Suscripciones detectadas*" in correr(bot.suscripciones_cmd, []).enviados[-1][0], "/suscripciones")
m = correr(bot.tendencia, [])
check(m.fotos and m.fotos[0].startswith("Gastos: Jul S/ 212"), f"/tendencia envía la foto ({m.fotos})")

# ── Lector: avisa la subida al registrar ──
enviados = []
ew.notificar_telegram = lambda t, b=None: enviados.append(t)
sheets.obtener_todos = lambda: regs_sube
analisis.sheets.ahora = lambda: datetime(2027, 1, 6, 9, 0)
ew._avisar_suscripcion({"movs": [ew._gasto("BCP", "Tarjeta débito", 110.0, "ANTHROPIC* CLAUDE SUB")]})
check(len(enviados) == 1 and "subio de precio" in enviados[0], "El lector avisa cuando una suscripción sube")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
