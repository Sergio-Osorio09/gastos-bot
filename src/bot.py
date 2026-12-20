import os
import re
import logging
import warnings
from datetime import datetime, time as dtime
from dotenv import load_dotenv

# Carga las variables del .env antes de importar sheets (que lee SPREADSHEET_ID al importarse)
load_dotenv()

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes
)
from sheets import (
    registrar_movimiento, registrar_transferencia, obtener_resumen_mes, obtener_resumen_semana, obtener_resumen_dia,
    obtener_resumen_cuenta, obtener_resumen_cuenta_desde,
    obtener_ultimos, borrar_fila, editar_fila, mes_actual, ahora, LIMA,
)
import graficos
import presupuestos
import saldos
import notif
import ingresos
import analisis
import vigia
import atajos
import sheets

TOKEN = os.environ.get("TELEGRAM_TOKEN")
TU_CHAT_ID = int(os.environ.get("TELEGRAM_CHAT_ID", "0"))

# ── Catálogos ─────────────────────────────────────────────────────────────────

TRANSFERENCIA = "Transferencia"
TIPOS = ["Gasto", "Ingreso", "Ahorro", TRANSFERENCIA]

# Cuenta: clave (la del comando/texto) -> nombre mostrado/guardado
CUENTAS = {"bcp": "BCP", "bn": "BN", "efectivo": "Efectivo"}
CUENTA_KEY = {v.lower(): k for k, v in CUENTAS.items()}
# Palabras que también se reconocen como cuenta al escribir un movimiento
ALIAS_CUENTA = {"nacion": "BN", "nación": "BN"}
METODO_POR_CUENTA = {"BCP": "Tarjeta débito", "BN": "Tarjeta débito", "Efectivo": "Efectivo"}
# Palabras de enlace que se ignoran en una transferencia ("60 bn a bcp")
CONECTORES = {"a", "al", "hacia", "->", "de", "desde", "para"}

AYUDA = """
*Comandos disponibles:*

*Registrar un movimiento:*
Envía el *monto* y una descripción; el bot te preguntará Tipo y Cuenta con botones:
• `30 pollo a la brasa` → eliges tipo y cuenta tocando
• `20 bcp taxi` → si pones la cuenta, se salta ese paso
• `60 bn a bcp` → transferencia entre tus cuentas (no cuenta como gasto)

*Tipos:* Gasto · Ingreso · Ahorro · Transferencia
*Cuentas:* bcp · bn (Banco de la Nación) · efectivo

*Consultas:*
/hoy — Movimientos de hoy
/mes — Dashboard del mes + ritmo vs. el mes pasado y proyeccion al cierre
/mes 11 — Dashboard de otro mes (numero o nombre: /mes noviembre)
/semana — Últimos 7 días
/grafico — Gráfico visual del mes
/tendencia — Grafico de gastos de los ultimos 6 meses
/top — Comercios donde mas gastaste este mes (/top 11 para otro mes)
/suscripciones — Cobros que se repiten cada mes y su estado
/estado — Si el lector de correos esta funcionando (te aviso solo si falla)

*Por cuenta:*
/bcp · /bn · /efectivo — Resumen de la cuenta este mes
/bcp DD/MM — Desde esa fecha

*Atajos (gastos repetidos sin correo, con un toque):*
/atajo pasaje 1.50 bcp yape — Crear/cambiar un atajo (nombre, monto, cuenta, metodo opcional)
/atajos — Botones fijados arriba del chat; tocas uno y se registra
Tambien puedes escribir solo el nombre: `pasaje`
/atajo pasaje off — Quitar un atajo

*Saldos:*
/saldos — Saldo estimado de cada cuenta
/saldo bcp 8.30 — Le dices tu saldo real; la diferencia se registra como gastos no registrados (pagos sin correo)

*Ingresos fijos (subvencion):*
/ingresos — Ver ingresos fijos y si ya llegaron este mes
/ingresos subvencion 1000 bn 1 — Crear/cambiar (nombre, monto, cuenta, dia de pago)
Desde el dia de pago te pregunto cada manana si ya llego, con botones para registrarlo.

*Presupuesto (sobre gastos):*
/presupuesto — Ver estado
/presupuesto bcp 200 — Fijar límite · /presupuesto bcp off — Quitar

*Editar / borrar:*
/ultimos — Últimos 5 con botones
/editar — Editar el último · /borrar — Borrar el último

/ayuda — Ver este mensaje
"""

# ── Parseo de texto ───────────────────────────────────────────────────────────

def analizar_mensaje(texto: str):
    """Extrae monto (obligatorio), cuenta (si aparece) y descripción. Tipo se resuelve con botones."""
    texto = texto.strip().lower()
    match = re.search(r'(\d+(?:[.,]\d{1,2})?)', texto)
    if not match:
        return None
    monto = float(match.group(1).replace(",", "."))
    resto = (texto[:match.start()] + texto[match.end():]).strip()
    palabras = resto.split()

    cuentas = []
    sin_cuenta = []
    for p in palabras:
        nombre = CUENTAS.get(p) or ALIAS_CUENTA.get(p)
        if nombre and len(cuentas) < 2 and nombre not in cuentas:
            cuentas.append(nombre)
        else:
            sin_cuenta.append(p)

    info = {"monto": monto, "cuenta": None, "tipo": None, "edit_row": None,
            "origen": None, "destino": None}
    if len(cuentas) == 2:
        # Dos cuentas distintas = transferencia: la primera es el origen
        info.update(tipo=TRANSFERENCIA, origen=cuentas[0], destino=cuentas[1])
        sin_cuenta = [p for p in sin_cuenta if p not in CONECTORES]
    elif cuentas:
        info["cuenta"] = cuentas[0]
    info["descripcion"] = " ".join(sin_cuenta).strip()
    return info

# ── Teclados ──────────────────────────────────────────────────────────────────

BOTON_CANCELAR = InlineKeyboardButton("Cancelar", callback_data="cancel")

def teclado_tipos(con_transferencia=True) -> InlineKeyboardMarkup:
    filas = [
        [InlineKeyboardButton("Gasto", callback_data="tipo:Gasto"),
         InlineKeyboardButton("Ingreso", callback_data="tipo:Ingreso"),
         InlineKeyboardButton("Ahorro", callback_data="tipo:Ahorro")],
    ]
    if con_transferencia:
        filas.append([InlineKeyboardButton("Transferencia entre mis cuentas",
                                           callback_data=f"tipo:{TRANSFERENCIA}")])
    filas.append([BOTON_CANCELAR])
    return InlineKeyboardMarkup(filas)

def teclado_cuentas(prefijo="cuenta", excluir=None) -> InlineKeyboardMarkup:
    botones = [InlineKeyboardButton(nombre, callback_data=f"{prefijo}:{key}")
               for key, nombre in CUENTAS.items() if nombre != excluir]
    return InlineKeyboardMarkup([botones, [BOTON_CANCELAR]])

def teclado_confirmar() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Confirmar", callback_data="confirm"),
        InlineKeyboardButton("Cancelar", callback_data="cancel"),
    ]])

def teclado_acciones(fila, h) -> InlineKeyboardMarkup:
    """Botones que actúan sobre ESE movimiento (fila + huella), no sobre 'el último'."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Editar", callback_data=f"editrow:{fila}:{h}"),
        InlineKeyboardButton("Borrar", callback_data=f"delrow:{fila}:{h}"),
    ]])

def teclado_notif(fila, h, tipo) -> InlineKeyboardMarkup:
    """Botones de una notificación automática (mismos que envía el lector de correos)."""
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in fila_b]
                                 for fila_b in notif.botones(fila, h, tipo)])

# Lo que el bot agrega debajo de una notificación empieza con SEP; el texto original es lo de antes.
SEP = "\n\n» "

def _texto_base(texto: str) -> str:
    return (texto or "").split(SEP)[0]

def md(texto) -> str:
    """Escapa los caracteres especiales de Markdown en texto del Sheet o del usuario
    (p. ej. 'ANTHROPIC* CLAUDE SUB'), para que Telegram no rechace el mensaje."""
    return re.sub(r"([_*`\[])", r"\\\1", str(texto))

def _ref_fila(data: str):
    """'delrow:131:ab12cd34' -> (131, 'ab12cd34'); formato antiguo 'delrow:131' -> (131, None)."""
    partes = data.split(":")
    return int(partes[1]), (partes[2] if len(partes) > 2 else None)

# ── Utilidades ─────────────────────────────────────────────────────────────────

def es_autorizado(update: Update) -> bool:
    return update.effective_user.id == TU_CHAT_ID

async def alerta_presupuesto(context, chat_id: int, cuenta_nombre: str):
    texto = presupuestos.revisar_alerta(cuenta_nombre)
    if texto:
        await context.bot.send_message(chat_id=chat_id, text=texto)

# ── Handlers de consulta ────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text("Hola! Soy tu bot de finanzas.\n\n" + AYUDA, parse_mode="Markdown")

async def ayuda(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text(AYUDA, parse_mode="Markdown")

async def hoy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text(obtener_resumen_dia(), parse_mode="Markdown")

def _mes_de_args(context):
    """(año, mes) pedido en los argumentos, el actual si no hay, o None si no se entiende."""
    hoy = ahora().date()
    if not context.args:
        return hoy.year, hoy.month
    return analisis.parsear_mes(" ".join(context.args), hoy)

async def mes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    ym = _mes_de_args(context)
    if not ym:
        await update.message.reply_text("No entendi el mes. Ejemplos: /mes 11 · /mes noviembre")
        return
    await update.message.reply_text("Consultando...")
    try:
        todos = sheets.obtener_todos()
    except Exception as e:
        logging.error("Error leyendo el Sheet", exc_info=e)
        await update.message.reply_text("No se pudo obtener el resumen.")
        return
    y, m = ym
    hoy = ahora().date()
    texto = obtener_resumen_mes(datetime(y, m, 1), todos)
    try:
        extra = analisis.ritmo(todos, hoy) if (y, m) == (hoy.year, hoy.month) else analisis.comparar_mes(todos, y, m)
    except Exception as e:
        logging.warning("No se pudo calcular el ritmo del mes: %s", e)
        extra = ""
    if extra:
        texto += "\n\n" + extra
    await update.message.reply_text(texto, parse_mode="Markdown")

async def top_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    ym = _mes_de_args(context)
    if not ym:
        await update.message.reply_text("No entendi el mes. Ejemplos: /top · /top 11 · /top octubre")
        return
    try:
        texto = analisis.top(sheets.obtener_todos(), *ym)
    except Exception as e:
        logging.error("Error en /top", exc_info=e)
        texto = "No se pudo calcular el top."
    await update.message.reply_text(texto, parse_mode="Markdown")

async def suscripciones_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    try:
        texto = analisis.texto_suscripciones(sheets.obtener_todos())
    except Exception as e:
        logging.error("Error en /suscripciones", exc_info=e)
        texto = "No se pudieron revisar las suscripciones."
    await update.message.reply_text(texto, parse_mode="Markdown")

async def estado(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text(vigia.texto_estado(), parse_mode="Markdown")

async def vigilar_lector(context: ContextTypes.DEFAULT_TYPE):
    """Cada 15 min: avisa si el lector de correos dejó de dar señales (o si volvió)."""
    try:
        aviso = vigia.revisar_latido()
    except Exception as e:
        logging.error("Error vigilando el lector: %s", e)
        return
    if aviso:
        await context.bot.send_message(chat_id=TU_CHAT_ID, text=aviso)

async def tendencia(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text("Generando grafico...")
    try:
        todos = sheets.obtener_todos()
        totales = analisis.totales_por_mes(todos)
        ruta = graficos.generar_tendencia(totales, analisis.proyeccion(todos)[0])
    except Exception as e:
        logging.error("Error generando tendencia", exc_info=e)
        await update.message.reply_text("No se pudo generar el grafico.")
        return
    try:
        resumen = " · ".join(f"{sheets.MESES_ES[m][:3]} S/ {g:.0f}" for _, m, g, _ in totales)
        with open(ruta, "rb") as img:
            await update.message.reply_photo(photo=img, caption=f"Gastos: {resumen}")
    finally:
        try:
            os.remove(ruta)
        except OSError:
            pass

async def semana(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text("Consultando...")
    await update.message.reply_text(obtener_resumen_semana(), parse_mode="Markdown")

async def grafico(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text("Generando grafico...")
    try:
        ruta = graficos.generar_grafico_mes()
    except Exception as e:
        logging.error("Error generando grafico", exc_info=e)
        ruta = None
    if not ruta:
        await update.message.reply_text(f"No hay movimientos en *{mes_actual()}* para graficar.", parse_mode="Markdown")
        return
    try:
        with open(ruta, "rb") as img:
            await update.message.reply_photo(photo=img, caption=f"Movimientos de {mes_actual()}")
    finally:
        try:
            os.remove(ruta)
        except OSError:
            pass

async def cuenta_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    key = update.message.text.lstrip("/").split()[0].lower()
    nombre = CUENTAS.get(key, key.upper())
    if context.args:
        await update.message.reply_text(obtener_resumen_cuenta_desde(nombre, context.args[0]), parse_mode="Markdown")
    else:
        await update.message.reply_text(obtener_resumen_cuenta(nombre), parse_mode="Markdown")

async def presupuesto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    if context.args:
        key = context.args[0].lower()
        if key not in CUENTAS:
            await update.message.reply_text(
                "Uso: `/presupuesto [cuenta] [monto]`\n`/presupuesto bcp 200` · `/presupuesto bcp off`\n"
                f"Cuentas: {', '.join(CUENTAS.keys())}", parse_mode="Markdown")
            return
        if len(context.args) < 2:
            await update.message.reply_text("Falta el monto. Ej: `/presupuesto bcp 200`", parse_mode="Markdown")
            return
        valor_str = context.args[1].lower().replace(",", ".")
        if valor_str in ("off", "0", "quitar", "ninguno", "sin"):
            presupuestos.fijar(key, None)
            await update.message.reply_text(f"{CUENTAS[key]}: presupuesto eliminado (sin limite).")
            return
        try:
            valor = float(valor_str)
            if valor <= 0:
                raise ValueError
        except ValueError:
            await update.message.reply_text("Monto invalido. Ej: `/presupuesto bcp 200`", parse_mode="Markdown")
            return
        presupuestos.fijar(key, valor)
        await update.message.reply_text(
            f"Presupuesto de *{CUENTAS[key]}* fijado en *S/ {valor:.2f}* al mes.", parse_mode="Markdown")
        return

    lineas = [f"*Presupuesto - {mes_actual()}* _(sobre gastos)_\n"]
    hay = False
    for key in CUENTAS:
        est = presupuestos.estado(key)
        if not est:
            continue
        hay = True
        nombre = CUENTAS[key]
        gastado, limite, porcentaje = est
        restante = limite - gastado
        icono = "[!!]" if porcentaje >= 100 else "[!]" if porcentaje >= 80 else "[ok]"
        barra = max(0, min(10, int(porcentaje / 10)))
        barra_str = "#" * barra + "-" * (10 - barra)
        lineas.append(
            f"{icono} *{nombre}*\n`{barra_str}` {porcentaje:.0f}%\n"
            f"Gastado: S/ {gastado:.2f} / S/ {limite:.2f}\nRestante: S/ {max(restante, 0):.2f}\n")
    if not hay:
        lineas.append("_No hay presupuestos definidos._\nFijalos con `/presupuesto bcp 200`.")
    lineas.append("_Cambiar:_ `/presupuesto bcp 200` · `/presupuesto bcp off`")
    await update.message.reply_text("\n".join(lineas), parse_mode="Markdown")

def resumen_fila(reg) -> str:
    desc = (reg.get("Descripción", "") or "")[:24]
    return (f"{reg.get('Fecha','')} {reg.get('Hora','')} · {reg.get('Tipo','')} · "
            f"S/ {reg.get('Monto','?')} · {reg.get('Cuenta','')} · {desc}")

async def ver_saldos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text(saldos.resumen(list(CUENTAS.values())), parse_mode="Markdown")

async def saldo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/saldo <cuenta> <monto real>: fija el saldo inicial o cuadra contra lo registrado."""
    if not es_autorizado(update): return
    args = context.args or []
    nombre = (CUENTAS.get(args[0].lower()) or ALIAS_CUENTA.get(args[0].lower())) if args else None
    try:
        real = float(args[1].replace(",", ".")) if len(args) > 1 else None
    except ValueError:
        real = None
    if not nombre or real is None:
        await update.message.reply_text(
            "Uso: `/saldo bcp 8.30` (tu saldo real segun la app)\n"
            f"Cuentas: {', '.join(CUENTAS.keys())}\nVer todos: /saldos", parse_mode="Markdown")
        return
    est = saldos.esperado(nombre)
    if not est:
        saldos.fijar_inicial(nombre, real)
        await update.message.reply_text(
            f"Saldo inicial de {nombre}: S/ {real:.2f} (desde ahora).\n"
            "Desde aqui sumo y resto lo que se registre. Mira el estado con /saldos.")
        return
    esperado_, _, _ = est
    dif = round(real - esperado_, 2)
    if abs(dif) < 0.01:
        await update.message.reply_text(f"{nombre} cuadra perfecto: S/ {real:.2f}.")
        return
    context.user_data["cuadre"] = {"cuenta": nombre, "real": real, "dif": dif}
    que = "gastos no registrados" if dif < 0 else "ingreso no registrado"
    extra = []
    if dif > 0:
        try:
            for clave, fijo, key in ingresos.pendientes():
                if fijo["cuenta"] == nombre and abs(dif - fijo["monto"]) <= max(5.0, fijo["monto"] * 0.1):
                    extra.append([InlineKeyboardButton(f"Es mi {fijo['nombre']} (S/ {dif:.2f})",
                                                       callback_data=f"ing:cuadre:{clave}:{key}")])
                    break
        except Exception as e:
            logging.warning("No se pudo revisar ingresos fijos: %s", e)
    await update.message.reply_text(
        f"{nombre}\nSegun lo registrado: S/ {esperado_:.2f}\nTu saldo real: S/ {real:.2f}\n"
        f"Diferencia: S/ {abs(dif):.2f} ({que})\n\n"
        "Si hiciste una compra hace pocos minutos, espera a que llegue su correo antes de cuadrar.",
        reply_markup=InlineKeyboardMarkup(extra + [
            [InlineKeyboardButton(f"Registrar S/ {abs(dif):.2f} como {que}", callback_data="cuadre:ajuste")],
            [InlineKeyboardButton("Solo actualizar el saldo (sin registrar)", callback_data="cuadre:reinicio")],
            [BOTON_CANCELAR]]))

async def ultimos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    filas = obtener_ultimos(5)
    if not filas:
        await update.message.reply_text("No hay movimientos registrados todavia.")
        return
    lineas = ["*Ultimos movimientos:*\n"]
    botones = []
    for n, (fila, reg, h) in enumerate(filas, start=1):
        lineas.append(f"*{n}.* {md(resumen_fila(reg))}")
        botones.append([
            InlineKeyboardButton(f"Editar {n}", callback_data=f"editrow:{fila}:{h}"),
            InlineKeyboardButton(f"Borrar {n}", callback_data=f"delrow:{fila}:{h}"),
        ])
    await update.message.reply_text("\n".join(lineas), parse_mode="Markdown",
                                    reply_markup=InlineKeyboardMarkup(botones))

async def editar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    ult = obtener_ultimos(1)
    if not ult:
        await update.message.reply_text("No hay movimientos para editar.")
        return
    fila, reg, h = ult[0]
    context.user_data["editando_fila"] = (fila, h)
    await update.message.reply_text(
        f"Ultimo movimiento: {md(resumen_fila(reg))}\n\n"
        "Enviame el movimiento corregido (ej: `25 bcp almuerzo`) y lo reemplazare.\n"
        "_O usa /ultimos para editar otro._", parse_mode="Markdown")

async def borrar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    ult = obtener_ultimos(1)
    if not ult:
        await update.message.reply_text("No hay movimientos registrados.")
        return
    fila, reg, h = ult[0]
    await update.message.reply_text(
        f"Borrar este movimiento?\n{resumen_fila(reg)}",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("Si, borrar", callback_data=f"delrow:{fila}:{h}"),
            BOTON_CANCELAR]]))

# ── Flujo de registro ───────────────────────────────────────────────────────────

async def renombrar(update: Update, context: ContextTypes.DEFAULT_TYPE, r: dict):
    """Aplica la nueva descripción pedida desde el botón 'Cambiar descripcion'."""
    texto = update.message.text.strip()[:80]
    ok, msg, ref = sheets.cambiar_descripcion(r["fila"], r["h"], texto)
    if not ok:
        await update.message.reply_text(f"No se pudo cambiar: {msg}")
        return
    await update.message.reply_text(f"Descripcion actualizada: {texto}")
    try:  # refresca la notificación original (los botones viejos apuntan a la huella anterior)
        await context.bot.edit_message_text(
            chat_id=r["chat_id"], message_id=r["message_id"],
            text=r["texto"] + f"{SEP}Descripcion: {texto}",
            reply_markup=teclado_notif(ref[0], ref[1], "Gasto"))
    except Exception as e:
        logging.warning("No se pudo actualizar la notificacion: %s", e)

async def registrar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    r = context.user_data.pop("renombrar", None)
    if r:
        await renombrar(update, context, r)
        return
    encontrado = atajos.buscar(update.message.text)
    if encontrado and not context.user_data.get("ingreso_otro"):
        await registrar_atajo(context, update.message.reply_text, encontrado[0], update.message.chat_id)
        return
    io = context.user_data.pop("ingreso_otro", None)
    if io:
        try:
            monto = float(update.message.text.strip().replace("S/", "").replace(",", ".").split()[0])
        except (ValueError, IndexError):
            context.user_data["ingreso_otro"] = io
            await update.message.reply_text("Enviame solo el monto, por ejemplo: 1000.00",
                                            reply_markup=InlineKeyboardMarkup([[BOTON_CANCELAR]]))
            return
        await registrar_ingreso_fijo(context, update.message.reply_text, io["clave"], io["ciclo"], monto)
        return
    info = analizar_mensaje(update.message.text)
    if not info:
        await update.message.reply_text(
            "No entendi. Enviame al menos un monto, por ejemplo:\n`30 pollo a la brasa`", parse_mode="Markdown")
        return
    edit_row = context.user_data.get("editando_fila")
    context.user_data.pop("editando_fila", None)
    if edit_row and info["tipo"] == TRANSFERENCIA:
        await update.message.reply_text(
            "Las transferencias no se editan: borra el registro y vuelve a enviarla.")
        return
    info["edit_row"] = edit_row
    context.user_data["pending"] = info
    await pedir_o_finalizar(context, update.message, None)

async def pedir_o_finalizar(context, message, query):
    """Pide lo que falte: Tipo -> Cuenta -> Confirmacion."""
    p = context.user_data.get("pending")
    if not p:
        return
    enviar = query.edit_message_text if query else message.reply_text

    if p["tipo"] is None:
        desc = p["descripcion"] or "-"
        await enviar(f"S/ {p['monto']:.2f}  ·  {md(desc)}\n\nQue *tipo* de movimiento?",
                     reply_markup=teclado_tipos(con_transferencia=not p.get("edit_row")),
                     parse_mode="Markdown")
        return

    if p["tipo"] == TRANSFERENCIA:
        if p.get("origen") is None and p.get("cuenta"):
            p["origen"] = p["cuenta"]  # "60 bn" + Transferencia -> BN es el origen
        if p.get("origen") is None:
            await enviar(f"Transferencia · S/ {p['monto']:.2f}\n\n*Desde* que cuenta sale?",
                         reply_markup=teclado_cuentas("origen"), parse_mode="Markdown")
            return
        if p.get("destino") is None:
            await enviar(f"Transferencia · S/ {p['monto']:.2f} desde {p['origen']}\n\n*Hacia* que cuenta?",
                         reply_markup=teclado_cuentas("destino", excluir=p["origen"]), parse_mode="Markdown")
            return
        texto = (
            f"*Confirmas registrar esta transferencia?*\n\n"
            f"{p['origen']} -> {p['destino']}\nMonto: S/ {p['monto']:.2f}\n"
            f"Descripcion: {md(p['descripcion'] or '-')}\n\n"
            f"_Se guarda en 2 filas y no cuenta como gasto ni ingreso._")
        await enviar(texto, reply_markup=teclado_confirmar(), parse_mode="Markdown")
        return

    if p["cuenta"] is None:
        await enviar(f"{p['tipo']} · S/ {p['monto']:.2f}\n\nQue *cuenta*?",
                     reply_markup=teclado_cuentas(), parse_mode="Markdown")
        return

    descripcion = p["descripcion"] or p["tipo"]
    metodo = METODO_POR_CUENTA.get(p["cuenta"], "")
    accion = "editar" if p.get("edit_row") else "registrar"
    texto = (
        f"*Confirmas {accion} este movimiento?*\n\n"
        f"Tipo: {p['tipo']}\nCuenta: {p['cuenta']} ({metodo})\n"
        f"Monto: S/ {p['monto']:.2f}\nDescripcion: {md(descripcion)}")
    await enviar(texto, reply_markup=teclado_confirmar(), parse_mode="Markdown")

async def finalizar_registro(context, message, query):
    p = context.user_data.pop("pending", None)
    if not p:
        return
    tipo, cuenta, monto = p["tipo"], p["cuenta"], p["monto"]
    descripcion = p["descripcion"] or tipo
    metodo = METODO_POR_CUENTA.get(cuenta, "")
    edit_row = p.get("edit_row")

    if tipo == TRANSFERENCIA and not edit_row:
        fecha = ahora().strftime("%d/%m/%Y")
        hora = ahora().strftime("%H:%M")
        ok = registrar_transferencia(fecha, hora, p["origen"], p["destino"], monto, p["descripcion"])
        texto = (f"Transferencia registrada\n{p['origen']} -> {p['destino']}\n"
                 f"Monto: S/ {monto:.2f}" if ok
                 else "Error al guardar. Revisa la conexion con Google Sheets.")
        markup = teclado_acciones(ok[0] or 0, ok[1]) if ok else None
        if query:
            await query.edit_message_text(texto, reply_markup=markup)
        else:
            await message.reply_text(texto, reply_markup=markup)
        return

    error = "Error al guardar. Revisa la conexion con Google Sheets."
    if edit_row:
        ok, info_edit = editar_fila(edit_row[0], edit_row[1], tipo, cuenta, metodo, monto, descripcion)
        if not ok and info_edit:
            error = f"No se pudo editar: {info_edit}"
        verbo = "editado"
    else:
        fecha = ahora().strftime("%d/%m/%Y")
        hora = ahora().strftime("%H:%M")
        ok = registrar_movimiento(fecha, hora, tipo, cuenta, metodo, monto, descripcion)
        verbo = "registrado"

    if ok:
        texto = (f"Movimiento {verbo}\n"
                 f"Tipo: {tipo}\nCuenta: {cuenta} ({metodo})\n"
                 f"Monto: S/ {monto:.2f}\nDescripcion: {descripcion}")
        markup = None if edit_row else teclado_acciones(ok[0] or 0, ok[1])
    else:
        texto = error
        markup = None

    if query:
        await query.edit_message_text(texto, reply_markup=markup)
        chat_id = query.message.chat_id
    else:
        await message.reply_text(texto, reply_markup=markup)
        chat_id = message.chat_id

    if ok and tipo == "Gasto":
        await alerta_presupuesto(context, chat_id, cuenta)

async def boton_notificacion(query, context, data):
    """Botones de las notificaciones automáticas: Borrar / Es transferencia mia / Cambiar descripcion."""
    accion, fila, h, extra = notif.parsear(data)
    base = _texto_base(query.message.text)

    if accion == "del":
        ok, info = borrar_fila(fila, h)
        await query.edit_message_text(base + (f"{SEP}Borrado." if ok else f"{SEP}{info}"))
        return

    if accion == "trf":
        real, r = sheets.obtener_fila(fila, h)
        if not real:
            await query.edit_message_text(base + f"{SEP}Ese movimiento ya no existe.")
            return
        cuenta = r.get("Cuenta", "")
        es_ingreso = str(r.get("Tipo", "")).lower() == "ingreso"
        pregunta = "Desde que cuenta tuya vino?" if es_ingreso else "A que cuenta tuya fue?"
        opciones = [InlineKeyboardButton(nombre, callback_data=f"n:trfc:{fila}:{h}:{key}")
                    for key, nombre in CUENTAS.items() if nombre != cuenta]
        await query.edit_message_text(
            base + f"{SEP}{pregunta}",
            reply_markup=InlineKeyboardMarkup([opciones, [
                InlineKeyboardButton("Volver", callback_data=f"n:back:{fila}:{h}")]]))
        return

    if accion == "trfc":
        ok, msg, ref = sheets.convertir_en_transferencia(fila, h, CUENTAS.get(extra, extra))
        if ok:
            await query.edit_message_text(base + f"{SEP}Convertido en transferencia {msg} (ya no cuenta como gasto ni ingreso).",
                                          reply_markup=teclado_notif(ref[0], ref[1], TRANSFERENCIA))
        else:
            await query.edit_message_text(base + f"{SEP}{msg}")
        return

    if accion == "back":
        await query.edit_message_text(base, reply_markup=teclado_notif(fila, h, "Gasto"))
        return

    if accion == "desc":
        context.user_data["renombrar"] = {"fila": fila, "h": h, "chat_id": query.message.chat_id,
                                          "message_id": query.message.message_id, "texto": base}
        await query.message.reply_text("Enviame la nueva descripcion (ej: Pasaje bus).",
                                       reply_markup=InlineKeyboardMarkup([[BOTON_CANCELAR]]))
        return

async def registrar_ingreso_fijo(context, enviar, clave, key, monto=None):
    ref, fijo, monto = ingresos.registrar(clave, key, monto)
    if not fijo:
        await enviar("Ese ingreso fijo ya no existe (mira /ingresos).")
        return
    if not ref:
        await enviar("Error al guardar. Revisa la conexion con Google Sheets.")
        return
    est = saldos.esperado(fijo["cuenta"])
    linea = f"\nSaldo estimado de {fijo['cuenta']}: S/ {est[0]:.2f}" if est else ""
    await enviar(f"Registrado: Ingreso S/ {monto:.2f} · {fijo['nombre']} ({fijo['cuenta']}).{linea}",
                 reply_markup=teclado_acciones(ref[0] or 0, ref[1]))

async def boton_ingreso(query, context, data):
    """Botones del recordatorio de ingresos fijos: ing:<accion>:<clave>:<AAAA-MM>."""
    _, accion, clave, key = data.split(":", 3)
    fijo = ingresos.cargar()["fijos"].get(clave)
    if not fijo:
        await query.edit_message_text("Ese ingreso fijo ya no existe (mira /ingresos).")
        return
    if accion == "ok":
        await registrar_ingreso_fijo(context, query.edit_message_text, clave, key)
    elif accion == "cuadre":
        c = context.user_data.pop("cuadre", None)
        if not c:
            await query.edit_message_text("Esta operacion expiro. Vuelve a enviar /saldo.")
            return
        await registrar_ingreso_fijo(context, query.edit_message_text, clave, key, c["dif"])
    elif accion == "otro":
        context.user_data["ingreso_otro"] = {"clave": clave, "ciclo": key}
        await query.edit_message_text(f"Cuanto te llego de {fijo['nombre']}? Enviame solo el monto (ej: 1000.00).",
                                      reply_markup=InlineKeyboardMarkup([[BOTON_CANCELAR]]))
    elif accion == "luego":
        await query.edit_message_text(f"Ok, manana te vuelvo a preguntar por tu {fijo['nombre']}.")
    elif accion == "no":
        ingresos.marcar(clave, key, "omitido")
        await query.edit_message_text(f"Listo, no te pregunto mas por la {fijo['nombre']} de este mes.")

# ── Atajos ────────────────────────────────────────────────────────────────────

METODOS_ATAJO = {"yape": "Yape", "plin": "Plin", "efectivo": "Efectivo", "tarjeta": "Tarjeta débito",
                 "debito": "Tarjeta débito", "débito": "Tarjeta débito", "transferencia": "Transferencia"}

def teclado_atajos():
    filas = atajos.botones()
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in f] for f in filas]) if filas else None

async def registrar_atajo(context, enviar, k, chat_id):
    ref, a = atajos.registrar(k)
    if not a:
        await enviar("Ese atajo ya no existe (mira /atajos).")
        return
    if not ref:
        await enviar("Error al guardar. Revisa la conexion con Google Sheets.")
        return
    texto = f"Registrado: {a['descripcion']} S/ {a['monto']:.2f} ({a['cuenta']}, {a['metodo']})"
    try:
        veces, total = atajos.hoy(a)
        if veces > 1:
            texto += f"\nHoy: {veces} veces, S/ {total:.2f}"
    except Exception as e:
        logging.warning("No se pudo contar el atajo de hoy: %s", e)
    await enviar(texto, reply_markup=teclado_acciones(ref[0] or 0, ref[1]))
    await alerta_presupuesto(context, chat_id, a["cuenta"])

async def publicar_tablero(context, chat_id):
    """Envía el mensaje con los botones de atajos y lo fija arriba del chat (reemplaza al anterior)."""
    data = atajos.cargar()
    teclado = teclado_atajos()
    if not teclado:
        return
    msg = await context.bot.send_message(chat_id=chat_id, text="Atajos: toca uno para registrarlo",
                                         reply_markup=teclado)
    viejo = data.get("mensaje")
    try:
        if viejo:
            await context.bot.unpin_chat_message(chat_id=chat_id, message_id=viejo)
    except Exception as e:
        logging.info("No se pudo desfijar el tablero anterior: %s", e)
    try:
        await context.bot.pin_chat_message(chat_id=chat_id, message_id=msg.message_id, disable_notification=True)
    except Exception as e:
        logging.warning("No se pudo fijar el tablero de atajos: %s", e)
    data["mensaje"] = msg.message_id
    atajos.guardar(data)

async def refrescar_tablero(context, chat_id):
    """Actualiza los botones del mensaje fijado (si existe) tras crear/cambiar/quitar un atajo."""
    data = atajos.cargar()
    if not data.get("mensaje"):
        await publicar_tablero(context, chat_id)
        return
    teclado = teclado_atajos()
    try:
        if teclado:
            await context.bot.edit_message_reply_markup(chat_id=chat_id, message_id=data["mensaje"], reply_markup=teclado)
        else:
            await context.bot.edit_message_text(chat_id=chat_id, message_id=data["mensaje"],
                                                text="No tienes atajos. Crea uno: /atajo pasaje 1.50 bcp yape")
    except Exception as e:
        if "not modified" in str(e).lower():
            return
        logging.info("Tablero de atajos no editable (%s); publico uno nuevo", e)
        data.pop("mensaje", None)
        atajos.guardar(data)
        await publicar_tablero(context, chat_id)

async def atajos_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    if not atajos.cargar()["atajos"]:
        await update.message.reply_text(atajos.listado())
        return
    await publicar_tablero(context, update.message.chat_id)

async def atajo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/atajo <nombre> <monto> <cuenta> [metodo] | /atajo <nombre> off | /atajo"""
    if not es_autorizado(update): return
    args = context.args or []
    chat_id = update.message.chat_id
    if not args:
        await update.message.reply_text(atajos.listado())
        return
    if len(args) >= 2 and args[-1].lower() in ("off", "quitar", "borrar"):
        ok = atajos.quitar(" ".join(args[:-1]))
        await update.message.reply_text("Atajo quitado." if ok else "No existe ese atajo (mira /atajo).")
        if ok:
            await refrescar_tablero(context, chat_id)
        return
    i = next((j for j, a in enumerate(args) if re.fullmatch(r"\d+(?:[.,]\d{1,2})?", a)), None)
    uso = "Uso: /atajo pasaje 1.50 bcp yape  (nombre, monto, cuenta y metodo opcional)"
    if not i or i + 1 >= len(args):
        await update.message.reply_text(uso)
        return
    nombre, monto = " ".join(args[:i]), float(args[i].replace(",", "."))
    cuenta = CUENTAS.get(args[i + 1].lower()) or ALIAS_CUENTA.get(args[i + 1].lower())
    if not cuenta or monto <= 0:
        await update.message.reply_text(uso + f"\nCuentas: {', '.join(CUENTAS.keys())}")
        return
    resto = " ".join(args[i + 2:]).strip().lower()
    metodo = METODOS_ATAJO.get(resto, resto.capitalize()) if resto else METODO_POR_CUENTA[cuenta]
    ok, info = atajos.fijar(nombre, monto, cuenta, metodo)
    if not ok:
        await update.message.reply_text(info)
        return
    a = atajos.cargar()["atajos"][info]
    await update.message.reply_text(
        f"Atajo listo: {a['descripcion']} S/ {a['monto']:.2f} ({a['cuenta']}, {a['metodo']}).\n"
        f"Tocalo en el mensaje fijado o escribe: {info}")
    await refrescar_tablero(context, chat_id)

async def boton(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.from_user.id != TU_CHAT_ID:
        await query.answer("No autorizado")
        return
    data = query.data
    if data.startswith("at:"):
        await query.answer("Registrando...")
        await registrar_atajo(context, query.message.reply_text, data[3:], query.message.chat_id)
        return
    await query.answer()

    if data == "cancel":
        context.user_data.pop("pending", None)
        context.user_data.pop("editando_fila", None)
        context.user_data.pop("cuadre", None)
        context.user_data.pop("renombrar", None)
        context.user_data.pop("ingreso_otro", None)
        await query.edit_message_text("Operacion cancelada.")
        return

    if data == "confirm":
        if not context.user_data.get("pending"):
            await query.edit_message_text("Esta operacion expiro. Enviame el movimiento de nuevo.")
            return
        await finalizar_registro(context, query.message, query)
        return

    if data.startswith("n:"):
        await boton_notificacion(query, context, data)
        return

    if data.startswith("ing:"):
        await boton_ingreso(query, context, data)
        return

    if data.startswith("cuadre:"):
        c = context.user_data.pop("cuadre", None)
        if not c:
            await query.edit_message_text("Esta operacion expiro. Vuelve a enviar /saldo.")
            return
        if data == "cuadre:reinicio":
            saldos.fijar_inicial(c["cuenta"], c["real"])
            await query.edit_message_text(f"Saldo de {c['cuenta']} actualizado a S/ {c['real']:.2f} (sin registrar diferencia).")
            return
        ref = saldos.registrar_ajuste(c["cuenta"], c["dif"])
        if not ref:
            await query.edit_message_text("Error al guardar. Revisa la conexion con Google Sheets.")
            return
        que = "Gastos no registrados" if c["dif"] < 0 else "Ingreso no registrado"
        await query.edit_message_text(
            f"Registrado: {que} S/ {abs(c['dif']):.2f} en {c['cuenta']}.\n"
            f"Saldo de {c['cuenta']}: S/ {c['real']:.2f}",
            reply_markup=teclado_acciones(ref[0] or 0, ref[1]))
        if c["dif"] < 0:
            await alerta_presupuesto(context, query.message.chat_id, c["cuenta"])
        return

    if data in ("del", "edit"):
        # Botones de mensajes antiguos: actuaban sobre "el último" y podían tocar otra fila
        await query.edit_message_text("Este boton es de una version anterior. Usa /ultimos para editar o borrar.")
        return

    if data.startswith("delrow:"):
        ok, info = borrar_fila(*_ref_fila(data))
        await query.edit_message_text(f"Movimiento eliminado:\n{info}" if ok else info)
        return

    if data.startswith("editrow:"):
        context.user_data["editando_fila"] = _ref_fila(data)
        await query.edit_message_text(
            "Enviame el movimiento corregido (ej: `25 bcp almuerzo con papas`) y reemplazare ese registro.",
            parse_mode="Markdown")
        return

    p = context.user_data.get("pending")
    if not p:
        await query.edit_message_text("Esta operacion expiro. Enviame el movimiento de nuevo.")
        return

    if data.startswith("tipo:"):
        p["tipo"] = data.split(":", 1)[1]
    elif data.startswith("cuenta:"):
        p["cuenta"] = CUENTAS.get(data.split(":", 1)[1])
    elif data.startswith("origen:"):
        p["origen"] = CUENTAS.get(data.split(":", 1)[1])
    elif data.startswith("destino:"):
        p["destino"] = CUENTAS.get(data.split(":", 1)[1])

    await pedir_o_finalizar(context, query.message, query)

# ── Ingresos fijos ────────────────────────────────────────────────────────────

def teclado_ingreso(clave, key, fijo) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in fila]
                                 for fila in ingresos.botones(clave, key, fijo)])

async def ingresos_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/ingresos | /ingresos <nombre> <monto> <cuenta> <dia> | /ingresos <nombre> off"""
    if not es_autorizado(update): return
    args = context.args or []
    if len(args) == 2 and args[1].lower() in ("off", "quitar", "borrar"):
        ok = ingresos.quitar(args[0])
        await update.message.reply_text("Ingreso fijo quitado." if ok else "No existe ese ingreso fijo.")
        return
    if len(args) >= 4:
        cuenta = CUENTAS.get(args[2].lower()) or ALIAS_CUENTA.get(args[2].lower())
        try:
            monto, dia = float(args[1].replace(",", ".")), int(args[3])
        except ValueError:
            monto = dia = None
        if not cuenta or not monto or not dia or not 1 <= dia <= 28:
            await update.message.reply_text("Uso: /ingresos subvencion 1000 bn 1  (dia de pago entre 1 y 28)")
            return
        ingresos.fijar(args[0], monto, cuenta, dia)
    elif args:
        await update.message.reply_text("Uso: /ingresos subvencion 1000 bn 1  ·  /ingresos subvencion off")
        return
    await update.message.reply_text(ingresos.resumen())
    for clave, fijo, key in ingresos.pendientes():
        await update.message.reply_text(ingresos.texto_recordatorio(fijo), reply_markup=teclado_ingreso(clave, key, fijo))

async def recordar_ingresos(context: ContextTypes.DEFAULT_TYPE):
    """Cada mañana: pregunta por los ingresos fijos del mes que aún no llegaron."""
    try:
        pend = ingresos.pendientes()
    except Exception as e:
        logging.error("No se pudo revisar ingresos fijos: %s", e)
        return
    for clave, fijo, key in pend:
        await context.bot.send_message(chat_id=TU_CHAT_ID, text=ingresos.texto_recordatorio(fijo),
                                       reply_markup=teclado_ingreso(clave, key, fijo))

# ── Resumen semanal automático (domingos 8pm) ─────────────────────────────────

def _ritmo_seguro() -> str:
    try:
        return "\n\n" + analisis.ritmo(sheets.obtener_todos())
    except Exception as e:
        logging.warning("No se pudo calcular el ritmo: %s", e)
        return ""

async def resumen_automatico(context: ContextTypes.DEFAULT_TYPE):
    await context.bot.send_message(
        chat_id=TU_CHAT_ID,
        text=f"*Resumen automatico semanal*\n\n{obtener_resumen_semana()}{_ritmo_seguro()}",
        parse_mode="Markdown")

# ── Main ──────────────────────────────────────────────────────────────────────

async def on_error(update, context):
    from telegram.error import BadRequest
    err = context.error
    if isinstance(err, BadRequest) and "not modified" in str(err).lower():
        return
    logging.error("Error no manejado en el bot", exc_info=err)

async def post_init(app: Application):
    await app.bot.set_my_commands([
        BotCommand("hoy", "Movimientos de hoy"),
        BotCommand("mes", "Dashboard del mes"),
        BotCommand("semana", "Últimos 7 días"),
        BotCommand("grafico", "Gráfico visual del mes"),
        BotCommand("tendencia", "Gastos de los ultimos 6 meses"),
        BotCommand("top", "Comercios donde mas gastaste"),
        BotCommand("suscripciones", "Cobros mensuales repetidos"),
        BotCommand("bcp", "Resumen BCP este mes"),
        BotCommand("bn", "Resumen Banco de la Nación este mes"),
        BotCommand("efectivo", "Resumen efectivo este mes"),
        BotCommand("atajos", "Botones de gastos rapidos (pasaje...)"),
        BotCommand("atajo", "Crear atajo: /atajo pasaje 1.50 bcp yape"),
        BotCommand("saldos", "Saldo estimado de cada cuenta"),
        BotCommand("saldo", "Cuadrar saldo real: /saldo bcp 8.30"),
        BotCommand("ingresos", "Ingresos fijos (subvencion)"),
        BotCommand("presupuesto", "Ver / fijar presupuesto"),
        BotCommand("ultimos", "Últimos movimientos (editar/borrar)"),
        BotCommand("editar", "Editar el último movimiento"),
        BotCommand("borrar", "Borrar el último movimiento"),
        BotCommand("estado", "Estado del lector de correos"),
        BotCommand("ayuda", "Ver la ayuda"),
    ])

def main():
    app = Application.builder().token(TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ayuda", ayuda))
    app.add_handler(CommandHandler("hoy", hoy))
    app.add_handler(CommandHandler("mes", mes))
    app.add_handler(CommandHandler("semana", semana))
    app.add_handler(CommandHandler("grafico", grafico))
    app.add_handler(CommandHandler("tendencia", tendencia))
    app.add_handler(CommandHandler("top", top_cmd))
    app.add_handler(CommandHandler("suscripciones", suscripciones_cmd))
    app.add_handler(CommandHandler("estado", estado))
    app.add_handler(CommandHandler("bcp", cuenta_handler))
    app.add_handler(CommandHandler("bn", cuenta_handler))
    app.add_handler(CommandHandler("efectivo", cuenta_handler))
    app.add_handler(CommandHandler("atajos", atajos_cmd))
    app.add_handler(CommandHandler("atajo", atajo_cmd))
    app.add_handler(CommandHandler("saldos", ver_saldos))
    app.add_handler(CommandHandler("saldo", saldo))
    app.add_handler(CommandHandler("ingresos", ingresos_cmd))
    app.add_handler(CommandHandler("presupuesto", presupuesto))
    app.add_handler(CommandHandler("ultimos", ultimos))
    app.add_handler(CommandHandler("editar", editar))
    app.add_handler(CommandHandler("borrar", borrar))
    app.add_handler(CallbackQueryHandler(boton))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, registrar))
    app.add_error_handler(on_error)

    warnings.filterwarnings("ignore", message=r"Prior to v20\.0 the `days` parameter")
    # Domingo 8pm hora de Lima. En PTB v20 los días van 0=domingo ... 6=sábado.
    app.job_queue.run_daily(
        resumen_automatico,
        time=dtime(20, 0, tzinfo=LIMA),
        days=(0,),
    )

    # Ingresos fijos: todos los días 10am hora de Lima (solo escribe si hay alguno pendiente).
    app.job_queue.run_daily(recordar_ingresos, time=dtime(10, 0, tzinfo=LIMA))

    # Vigilancia del lector de correos: cada 15 min (la primera a los 2 min de arrancar).
    app.job_queue.run_repeating(vigilar_lector, interval=15 * 60, first=120)

    print("Bot corriendo...")
    app.run_polling()

if __name__ == "__main__":
    main()
