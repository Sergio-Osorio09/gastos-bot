"""Prueba los parsers con correos sintéticos (misma estructura que los reales del BN y Yape,
con datos inventados) simulando el payload de la API de Gmail, y la lógica de
transferencias de sheets.py contra un Sheet falso."""
import os, sys, base64, email, asyncio
from email import policy

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ["MI_CELULAR"] = "900000001"
os.environ["TITULAR_NOMBRE"] = "Juan Carlos Perez Gomez"
os.environ.setdefault("GOOGLE_CREDENTIALS_JSON", "{}")

import email_watcher as ew
import sheets
from email.message import EmailMessage

# ── Correos sintéticos (estructura de los reales; datos inventados) ──
def _filas(pares):
    return "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in pares)

BN_APP_HTML = ("<html><body><table>" + _filas([
    ("Canal empleado:", "App Banco de la Naci&oacute;n"), ("Tipo de Operaci&oacute;n", "Transferencia a Contacto"),
    ("Cuenta origen:", "Cuenta Ahorro 04-00*-**0000"), ("Banco Destino:", "YAPE"),
    ("Celular Destino:", "900000001"), ("Nombre del Beneficiario:", "JUAN CARLOS PEREZ GOMEZ"),
    ("Importe transferido:", "S/ 60.00"), ("Comisi&oacute;n Origen:", "Gratis"), ("Comisi&oacute;n Destino:", "Gratis"),
    ("ITF:", "S/ 0.00"), ("Importe total cargado en cuenta origen:", "S/ 60.00"),
    ("Fecha y hora de operaci&oacute;n:", "17/12/2026 16:36:55"), ("N&uacute;mero de Transferencia:", "000000000000001"),
    ("N&uacute;mero de operaci&oacute;n:", "2436411"), ("Medio de Seguridad:", "Clave Din&aacute;mica Digital"),
]) + "</table><p>Nota: Mensaje autom&aacute;tico, por favor no responder.</p></body></html>")

YAPE_HTML = ("<html><body><table><tr><td>¡Hola, JUAN CARLOS PEREZ G.!</td></tr>"
             "<tr><td>¡Acabas de yapear exitosamente!</td></tr></table>"
             "<table><tr><td>Monto de yapeo*</td></tr><tr><td>S/</td><td>15.00</td></tr></table><table>" + _filas([
    ("Yapero", "JUAN CARLOS PEREZ G."), ("Tu número de celular", "XXXXXXXXX001"),
    ("Fecha y Hora de la operación", "19 diciembre 2026 - 09:30 p. m."), ("Celular del Beneficiario", "XXXXXXXXX999"),
    ("Nombre del Beneficiario", "MARIO ROJAS F."), ("Nº de operación", "8903653"),
]) + "</table><p>*Por tu seguridad, te notificaremos por cada yapeo que realices.</p></body></html>")

BN_POS_HTML = ("<html><body><p>Sr(a). PEREZ GOMEZ  JUAN CARLOS, usted ha realizado la siguiente operaci&oacute;n:</p>"
               "<table>" + _filas([
    ("N&deg; Tarjeta", "4000123412340001"), ("Canal de Atenci&oacute;n", "POS"),
    ("Establecimiento/Direcci&oacute;n", "KFC-143 BARRANCO"), ("Tipo de Operaci&oacute;n", "COMPRA POR POS NACIONAL"),
    ("Moneda", "SOLES"), ("Importe", "34.70"), ("Fecha de Operaci&oacute;n", "19/12/2026"), ("Hora de Operaci&oacute;n", "17:55"),
]) + "</table><p>Atentamente, Banco de la Naci&oacute;n</p></body></html>")

def crear_correo(remitente, asunto, html, charset, texto_plano=False):
    m = EmailMessage()
    m["From"], m["Subject"] = remitente, asunto
    if texto_plano:  # Yape manda multipart/alternative (texto + HTML) en iso-8859-1
        m.set_content("Acabas de yapear exitosamente", charset=charset, cte="quoted-printable")
        m.add_alternative(html, subtype="html", charset=charset, cte="quoted-printable")
    else:
        m.set_content(html, subtype="html", charset=charset, cte="quoted-printable")
    return m

CORREOS = {
    "bnapp": lambda: crear_correo("BancaMovil_BN <BancaMovil_BN@bn.com.pe>", "CONSTANCIA DE OPERACIÓN - APP MÓVIL", BN_APP_HTML, "utf-8"),
    "yape": lambda: crear_correo("YAPE Notificaciones <notificaciones@yape.pe>",
                                 "Por tu seguridad, te notificaremos por cada yapeo que realices", YAPE_HTML, "iso-8859-1", True),
    "bnpos": lambda: crear_correo("comunicaciones_BN@bn.com.pe", "NOTIFICACION DE OPERACIONES", BN_POS_HTML, "utf-8"),
}

def a_payload(part):
    """email.message -> dict con la forma de users.messages.get(format=full)."""
    hdrs = [{"name": k, "value": str(v)} for k, v in part.items()]
    d = {"mimeType": part.get_content_type(), "headers": hdrs, "body": {}}
    if part.is_multipart():
        d["parts"] = [a_payload(p) for p in part.get_payload()]
    else:
        raw = part.get_payload(decode=True) or b""
        if GMAIL_UTF8:  # la API de Gmail re-codifica el cuerpo a UTF-8
            raw = raw.decode(part.get_content_charset() or "utf-8").encode("utf-8")
        d["body"]["data"] = base64.urlsafe_b64encode(raw).decode()
    return d

GMAIL_UTF8 = False
fallos = 0
def check(cond, msg):
    global fallos
    print(("OK   " if cond else "FAIL ") + msg)
    fallos += 0 if cond else 1

res = {}
for k, crear in CORREOS.items():
    msg = email.message_from_bytes(crear().as_bytes(), policy=policy.default)
    payload = a_payload(msg)
    html = ew._extraer_html(payload)
    r = ew.parsear_correo(ew._header(payload, "From"), html)
    res[k] = r
    print(f"\n[{k}] {r and ew.describir(r)}")
    print("     clave=%s op=%s dt=%s obs=%s" % (r and r["clave"], r and r["op"], r and r["dt"], r and ew._observaciones(r)))

GMAIL_UTF8 = True
plg = a_payload(email.message_from_bytes(CORREOS["yape"]().as_bytes(), policy=policy.default))
rg = ew.parsear_correo(ew._header(plg, "From"), ew._extraer_html(plg))
check(rg and rg["clave"] == "yape:8903653", "Yape como lo entrega Gmail (UTF-8): clave yape:8903653")
GMAIL_UTF8 = False
y = res["yape"]
check(y and y["clave"] == "yape:8903653", "Yape: clave yape:8903653")
check(y and y["movs"][0]["monto"] == 15.0 and y["movs"][0]["cuenta"] == "BCP" and y["movs"][0]["metodo"] == "Yape", "Yape: Gasto BCP S/15 Yape")
check(y and y["movs"][0]["descripcion"] == "Yape a Mario Rojas F.", "Yape: beneficiario")
check(y and str(y["dt"]) == "2026-12-19 21:30:00", "Yape: fecha 19/12 21:30")

b = res["bnapp"]
check(b and b["clave"] == "bn:2436411", "BN App: clave bn:2436411")
check(b and len(b["movs"]) == 1 and b["movs"][0]["tipo"] == "Transferencia"
      and b["movs"][0]["origen"] == "BN" and b["movs"][0]["destino"] == "BCP" and b["movs"][0]["monto"] == 60.0,
      "BN App: Transferencia BN->BCP S/60 (sin comisión)")
check(b and str(b["dt"]) == "2026-12-17 16:36:00", "BN App: fecha")

p = res["bnpos"]
check(p and p["clave"] is None and p["op"] is None, "BN POS: sin op (usa ID de Gmail)")
check(p and p["movs"][0] == {"tipo": "Gasto", "cuenta": "BN", "metodo": "Tarjeta débito", "monto": 34.7,
                              "descripcion": "KFC-143 BARRANCO"}, "BN POS: Gasto BN S/34.70 KFC")
check(p and str(p["dt"]) == "2026-12-19 17:55:00", "BN POS: fecha")
check(p and "4000123412340001" not in ew._observaciones(p) and p["extra_obs"] == "Tarj. ****0001", "BN POS: no guarda la tarjeta completa")

# Sin MI_CELULAR/TITULAR -> la transferencia a uno mismo se vuelve gasto (comprobamos la rama "tercero")
ew.MIS_CELULARES, ew.TITULAR = set(), ""
pl = a_payload(email.message_from_bytes(CORREOS["bnapp"]().as_bytes(), policy=policy.default))
r2 = ew.parsear_bn(ew._extraer_html(pl))
check(r2["movs"][0]["tipo"] == "Gasto" and r2["movs"][0]["descripcion"].startswith("Transferencia a Juan"),
      "BN App a tercero -> Gasto BN")

# BCP formato existente (regresión)
bcp_html = ("<p>Hola, realizaste un consumo de S/ 25.50 con tu Tarjeta de Débito BCP en TAMBO.</p>"
            "<p>Total del consumo S/ 25.50</p><p>Fecha y hora 06 de julio de 2026 - 01:57 PM</p>"
            "<p>Empresa TAMBO Número de operación 123456</p>")
r3 = ew.parsear_correo("Notificaciones BCP <notificaciones@notificacionesbcp.com.pe>", bcp_html)
check(r3 and r3["clave"] == "123456" and r3["movs"][0]["monto"] == 25.5 and str(r3["dt"]) == "2026-07-06 13:57:00",
      "BCP: regresión formato anterior (clave sin prefijo)")

# ── sheets: transferencias contra un Sheet falso ──
class FakeSheet:
    def __init__(self):
        self.rows = [sheets.ENCABEZADOS[:]]
    def append_row(self, fila, value_input_option=None):
        self.rows.append([str(x) for x in fila]); n = len(self.rows)
        return {"updates": {"updatedRange": f"Movimientos!A{n}:J{n}"}}
    def append_rows(self, filas, value_input_option=None):
        n0 = len(self.rows) + 1
        for f in filas: self.rows.append([str(x) for x in f])
        return {"updates": {"updatedRange": f"Movimientos!A{n0}:J{len(self.rows)}"}}
    def get_all_values(self): return [r[:] for r in self.rows]
    def get_all_records(self):
        return [dict(zip(self.rows[0], [float(v) if k == "Monto" else v for k, v in zip(self.rows[0], r)]))
                for r in self.rows[1:]]
    def delete_rows(self, i): del self.rows[i - 1]
    def update(self, range_name, values, value_input_option=None):
        i = int(range_name.split(":")[0][1:]); self.rows[i - 1] = [str(x) for x in values[0]]
fake = FakeSheet()
sheets.get_sheet = lambda: fake
from datetime import datetime
hoy = datetime.now()
F, H = hoy.strftime("%d/%m/%Y"), hoy.strftime("%H:%M")
sheets.registrar_movimiento(F, H, "Ingreso", "BN", "Tarjeta débito", 1000, "Sueldo")
sheets.registrar_transferencia(F, H, "BN", "BCP", 60, "", "Yape", "Auto-email · Op 2436411")
sheets.registrar_movimiento(F, H, "Gasto", "BCP", "Yape", 15, "Yape a Mario")
check(len(fake.rows) == 5 and fake.rows[2][5] == "-60.0" and fake.rows[3][5] == "60.0", "Transferencia = 2 filas (-60 / +60)")
check(sheets._ref_de(fake.rows[2][7]) == sheets._ref_de(fake.rows[3][7]) is not None, "Ambas filas comparten Ref")
resumen = sheets.obtener_resumen_mes()
check("Gastos: S/ 15.00" in resumen and "Ingresos: S/ 1000.00" in resumen, "/mes no cuenta la transferencia como gasto")
print(resumen)
rb = sheets.obtener_resumen_cuenta("BN")
check("salieron S/ 60.00" in rb, "/bn muestra la salida de la transferencia")
ok, msg = sheets.editar_fila(3, None, "Gasto", "BN", "x", 60, "x")
check(not ok and "no se editan" in msg, "No se edita una fila de transferencia")
ok, info = sheets.borrar_fila(4)  # fila de entrada BCP
check(ok and len(fake.rows) == 3 and all(r[2] != "Transferencia" for r in fake.rows), "Borrar una fila borra su pareja")

# Anti-duplicado contra el Sheet
regs = fake.get_all_records()
sheets.registrar_transferencia(F, H, "BN", "BCP", 60, "", "Yape", "Auto-email · Op 2436411")
check(ew._ya_en_sheet(b, fake.get_all_records()), "Dedup por 'Op' en Observaciones")
check(not ew._ya_en_sheet({"op": "243641", "movs": [], "dt": hoy}, fake.get_all_records()), "Dedup no confunde ops parecidos")

# ── bot: parseo de texto ──
import bot
i = bot.analizar_mensaje("60 bn a bcp")
check(i["tipo"] == "Transferencia" and i["origen"] == "BN" and i["destino"] == "BCP" and i["descripcion"] == "", "Bot: '60 bn a bcp'")
i = bot.analizar_mensaje("100 bn a efectivo retiro cajero")
check(i["origen"] == "BN" and i["destino"] == "Efectivo" and i["descripcion"] == "retiro cajero", "Bot: con descripción")
i = bot.analizar_mensaje("20 bcp taxi")
check(i["cuenta"] == "BCP" and i["tipo"] is None and i["descripcion"] == "taxi", "Bot: '20 bcp taxi' (regresión)")
i = bot.analizar_mensaje("35 nacion kfc")
check(i["cuenta"] == "BN" and i["descripcion"] == "kfc", "Bot: alias 'nacion'")
kb = bot.teclado_cuentas("destino", excluir="BN").inline_keyboard[0]
check([b.text for b in kb] == ["BCP", "Efectivo"], "Bot: teclado destino excluye origen")

print(f"\n{fallos} fallos")
sys.exit(1 if fallos else 0)
