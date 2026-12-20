import os
import re
import json
import logging
from datetime import datetime
from dotenv import load_dotenv

# Carga las variables del .env antes de importar sheets (que lee SPREADSHEET_ID al importarse)
load_dotenv()

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes
)
from sheets import (
    registrar_movimiento, registrar_transferencia, obtener_resumen_mes, obtener_resumen_semana, obtener_resumen_dia,
    obtener_resumen_cuenta, obtener_resumen_cuenta_desde, obtener_total_gastado_cuenta_mes,
    obtener_ultimos, fila_ultimo, borrar_fila, borrar_ultimo, editar_fila, mes_actual,
)
import graficos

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

PRESUPUESTOS = {"bcp": 150.0, "bn": None, "efectivo": None}

PRESUPUESTOS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "presupuestos.json"
)

def cargar_presupuestos():
    try:
        with open(PRESUPUESTOS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            if k in PRESUPUESTOS:
                PRESUPUESTOS[k] = v
    except FileNotFoundError:
        pass
    except Exception as e:
        logging.error("No se pudo cargar %s: %s", PRESUPUESTOS_FILE, e)

def guardar_presupuestos():
    data = {k: v for k, v in PRESUPUESTOS.items() if v}
    with open(PRESUPUESTOS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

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
/mes — Dashboard del mes (ingresos, gastos, ahorro, saldo, % ahorro)
/semana — Últimos 7 días
/grafico — Gráfico visual del mes

*Por cuenta:*
/bcp · /bn · /efectivo — Resumen de la cuenta este mes
/bcp DD/MM — Desde esa fecha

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

def teclado_acciones() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Editar", callback_data="edit"),
        InlineKeyboardButton("Borrar", callback_data="del"),
    ]])

# ── Utilidades ─────────────────────────────────────────────────────────────────

def es_autorizado(update: Update) -> bool:
    return update.effective_user.id == TU_CHAT_ID

async def alerta_presupuesto(context, chat_id: int, cuenta_nombre: str):
    key = CUENTA_KEY.get(cuenta_nombre.lower())
    limite = PRESUPUESTOS.get(key) if key else None
    if not limite:
        return
    gastado = obtener_total_gastado_cuenta_mes(cuenta_nombre)
    porcentaje = (gastado / limite) * 100
    if porcentaje >= 100:
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"*Limite superado!*\n{cuenta_nombre}: S/ {gastado:.2f} / S/ {limite:.2f}\n"
                 f"Llevas un {porcentaje:.0f}% del presupuesto mensual.", parse_mode="Markdown")
    elif porcentaje >= 80:
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"*Alerta de presupuesto*\n{cuenta_nombre}: S/ {gastado:.2f} / S/ {limite:.2f}\n"
                 f"Llevas un {porcentaje:.0f}% del presupuesto mensual.", parse_mode="Markdown")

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

async def mes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text("Consultando...")
    await update.message.reply_text(obtener_resumen_mes(), parse_mode="Markdown")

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
            PRESUPUESTOS[key] = None
            guardar_presupuestos()
            await update.message.reply_text(f"{CUENTAS[key]}: presupuesto eliminado (sin limite).")
            return
        try:
            valor = float(valor_str)
            if valor <= 0:
                raise ValueError
        except ValueError:
            await update.message.reply_text("Monto invalido. Ej: `/presupuesto bcp 200`", parse_mode="Markdown")
            return
        PRESUPUESTOS[key] = valor
        guardar_presupuestos()
        await update.message.reply_text(
            f"Presupuesto de *{CUENTAS[key]}* fijado en *S/ {valor:.2f}* al mes.", parse_mode="Markdown")
        return

    lineas = [f"*Presupuesto - {mes_actual()}* _(sobre gastos)_\n"]
    hay = False
    for key, limite in PRESUPUESTOS.items():
        if not limite:
            continue
        hay = True
        nombre = CUENTAS[key]
        gastado = obtener_total_gastado_cuenta_mes(nombre)
        restante = limite - gastado
        porcentaje = (gastado / limite) * 100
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

async def ultimos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    filas = obtener_ultimos(5)
    if not filas:
        await update.message.reply_text("No hay movimientos registrados todavia.")
        return
    lineas = ["*Ultimos movimientos:*\n"]
    botones = []
    for n, (fila, reg) in enumerate(filas, start=1):
        tipo = reg.get("Tipo", "")
        monto = reg.get("Monto", "?")
        desc = (reg.get("Descripción", "") or "")[:20]
        lineas.append(f"*{n}.* {reg.get('Fecha','')} · {tipo} · S/ {monto} · {reg.get('Cuenta','')} · _{desc}_")
        botones.append([
            InlineKeyboardButton(f"Editar {n}", callback_data=f"editrow:{fila}"),
            InlineKeyboardButton(f"Borrar {n}", callback_data=f"delrow:{fila}"),
        ])
    await update.message.reply_text("\n".join(lineas), parse_mode="Markdown",
                                    reply_markup=InlineKeyboardMarkup(botones))

async def editar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    fila = fila_ultimo()
    if not fila:
        await update.message.reply_text("No hay movimientos para editar.")
        return
    context.user_data["editando_fila"] = fila
    await update.message.reply_text(
        "Enviame el movimiento corregido (ej: `25 bcp almuerzo`) y reemplazare el ultimo.\n"
        "_O usa /ultimos para editar cualquiera._", parse_mode="Markdown")

async def borrar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    ok, info = borrar_ultimo()
    if ok:
        await update.message.reply_text(f"Ultimo movimiento eliminado:\n_{info}_", parse_mode="Markdown")
    else:
        await update.message.reply_text(f"No se pudo eliminar: {info}")

# ── Flujo de registro ───────────────────────────────────────────────────────────

async def registrar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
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
        await enviar(f"S/ {p['monto']:.2f}  ·  {desc}\n\nQue *tipo* de movimiento?",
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
            f"Descripcion: {p['descripcion'] or '-'}\n\n"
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
        f"Monto: S/ {p['monto']:.2f}\nDescripcion: {descripcion}")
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
        fecha = datetime.now().strftime("%d/%m/%Y")
        hora = datetime.now().strftime("%H:%M")
        ok = registrar_transferencia(fecha, hora, p["origen"], p["destino"], monto, p["descripcion"])
        texto = (f"Transferencia registrada\n{p['origen']} -> {p['destino']}\n"
                 f"Monto: S/ {monto:.2f}" if ok
                 else "Error al guardar. Revisa la conexion con Google Sheets.")
        markup = teclado_acciones() if ok else None
        if query:
            await query.edit_message_text(texto, reply_markup=markup)
        else:
            await message.reply_text(texto, reply_markup=markup)
        return

    error = "Error al guardar. Revisa la conexion con Google Sheets."
    if edit_row:
        ok, info_edit = editar_fila(edit_row, tipo, cuenta, metodo, monto, descripcion)
        if not ok and info_edit:
            error = f"No se pudo editar: {info_edit}"
        verbo = "editado"
    else:
        fecha = datetime.now().strftime("%d/%m/%Y")
        hora = datetime.now().strftime("%H:%M")
        ok = registrar_movimiento(fecha, hora, tipo, cuenta, metodo, monto, descripcion)
        verbo = "registrado"

    if ok:
        texto = (f"Movimiento {verbo}\n"
                 f"Tipo: {tipo}\nCuenta: {cuenta} ({metodo})\n"
                 f"Monto: S/ {monto:.2f}\nDescripcion: {descripcion}")
        markup = None if edit_row else teclado_acciones()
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

async def boton(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.from_user.id != TU_CHAT_ID:
        await query.answer("No autorizado")
        return
    await query.answer()
    data = query.data

    if data == "cancel":
        context.user_data.pop("pending", None)
        context.user_data.pop("editando_fila", None)
        await query.edit_message_text("Operacion cancelada.")
        return

    if data == "confirm":
        if not context.user_data.get("pending"):
            await query.edit_message_text("Esta operacion expiro. Enviame el movimiento de nuevo.")
            return
        await finalizar_registro(context, query.message, query)
        return

    if data == "del":
        ok, info = borrar_ultimo()
        await query.edit_message_text(
            f"Ultimo movimiento eliminado:\n_{info}_" if ok else f"No se pudo eliminar: {info}",
            parse_mode="Markdown")
        return

    if data == "edit":
        fila = fila_ultimo()
        if fila:
            context.user_data["editando_fila"] = fila
        await query.edit_message_text(
            "Enviame el movimiento corregido (ej: `25 bcp almuerzo`) y reemplazare el ultimo.",
            parse_mode="Markdown")
        return

    if data.startswith("delrow:"):
        ok, info = borrar_fila(int(data.split(":", 1)[1]))
        await query.edit_message_text(
            f"Movimiento eliminado:\n_{info}_" if ok else f"{info}", parse_mode="Markdown")
        return

    if data.startswith("editrow:"):
        context.user_data["editando_fila"] = int(data.split(":", 1)[1])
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

# ── Resumen semanal automático (domingos 8pm) ─────────────────────────────────

async def resumen_automatico(context: ContextTypes.DEFAULT_TYPE):
    await context.bot.send_message(
        chat_id=TU_CHAT_ID,
        text=f"*Resumen automatico semanal*\n\n{obtener_resumen_semana()}",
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
        BotCommand("bcp", "Resumen BCP este mes"),
        BotCommand("bn", "Resumen Banco de la Nación este mes"),
        BotCommand("efectivo", "Resumen efectivo este mes"),
        BotCommand("presupuesto", "Ver / fijar presupuesto"),
        BotCommand("ultimos", "Últimos movimientos (editar/borrar)"),
        BotCommand("editar", "Editar el último movimiento"),
        BotCommand("borrar", "Borrar el último movimiento"),
        BotCommand("ayuda", "Ver la ayuda"),
    ])

def main():
    cargar_presupuestos()
    app = Application.builder().token(TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ayuda", ayuda))
    app.add_handler(CommandHandler("hoy", hoy))
    app.add_handler(CommandHandler("mes", mes))
    app.add_handler(CommandHandler("semana", semana))
    app.add_handler(CommandHandler("grafico", grafico))
    app.add_handler(CommandHandler("bcp", cuenta_handler))
    app.add_handler(CommandHandler("bn", cuenta_handler))
    app.add_handler(CommandHandler("efectivo", cuenta_handler))
    app.add_handler(CommandHandler("presupuesto", presupuesto))
    app.add_handler(CommandHandler("ultimos", ultimos))
    app.add_handler(CommandHandler("editar", editar))
    app.add_handler(CommandHandler("borrar", borrar))
    app.add_handler(CallbackQueryHandler(boton))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, registrar))
    app.add_error_handler(on_error)

    app.job_queue.run_daily(
        resumen_automatico,
        time=datetime.strptime("01:00", "%H:%M").time(),  # 8pm Perú = 1am UTC
        days=(6,),
    )

    print("Bot corriendo...")
    app.run_polling()

if __name__ == "__main__":
    main()
