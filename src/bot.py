import os
import re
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
    registrar_gasto, obtener_resumen_mes, obtener_resumen_semana,
    obtener_total_categoria, obtener_resumen_tarjeta,
    obtener_resumen_tarjeta_desde, editar_ultimo_gasto, borrar_ultimo_gasto,
    obtener_total_gastado_tarjeta_mes, mes_actual
)

TOKEN = os.environ.get("TELEGRAM_TOKEN")
TU_CHAT_ID = int(os.environ.get("TELEGRAM_CHAT_ID", "0"))

CATEGORIAS = {
    "comida": ["comida", "almuerzo", "desayuno", "cena", "restaurante", "pollo", "delivery"],
    "transporte": ["transporte", "bus", "taxi", "uber", "micro", "pasaje", "moto", "combi"],
    "entretenimiento": ["entretenimiento", "cine", "juego", "netflix", "spotify", "musica"],
    "servicios": ["servicios", "luz", "agua", "internet", "celular", "recarga", "telefono"],
    "salidas": ["salidas", "salida", "bar", "fiesta", "discoteca", "reunion", "cerveza", "trago"],
    "otros": [],
}

TARJETAS = {
    "bcp": "Débito",
    "interbank": "Crédito",
    "efectivo": "Efectivo",
}

PRESUPUESTOS = {
    "bcp": 150.0,
    "interbank": 150.0,
    "efectivo": None,
}

AYUDA = """
📋 *Comandos disponibles:*

*Registrar un gasto (modo fácil 🆕):*
Solo envía el *monto* y una descripción; el bot te preguntará la *categoría* y la *tarjeta* con botones:
• `30 kfc` → eliges categoría y tarjeta tocando 👆
• `12.50 pasaje` → igual, con botones

*Modo rápido (todo en un mensaje):*
• `comida 15.50 bcp almuerzo` → registra directo
• `transporte 2 interbank uber` → con Interbank
Si falta la categoría o la tarjeta, te lo pregunto con botones.

*Tarjetas:* bcp (débito) · interbank (crédito) · efectivo

*Consultas generales:*
/mes — Resumen del mes actual
/semana — Resumen de los últimos 7 días
/categoria [nombre] — Detalle por categoría

*Consultas por tarjeta:*
/bcp — Resumen BCP este mes
/interbank — Resumen Interbank este mes
/efectivo — Resumen efectivo este mes
/bcp DD/MM — Gastos BCP desde esa fecha
/interbank DD/MM — Gastos Interbank desde esa fecha

*Presupuesto:*
/presupuesto — Ver estado del presupuesto mensual

*Editar:*
/editar [monto] [tarjeta] [descripción] — Edita el último gasto
/borrar — Elimina el último gasto registrado

/ayuda — Ver este mensaje
"""

def detectar_categoria(texto: str) -> str:
    texto = texto.lower()
    for categoria, palabras_clave in CATEGORIAS.items():
        for palabra in palabras_clave:
            if palabra in texto:
                return categoria
    return "otros"

def detectar_tarjeta(palabras: list) -> tuple:
    """Busca una tarjeta en la lista de palabras. Retorna (tarjeta, palabras_sin_tarjeta)."""
    for i, palabra in enumerate(palabras):
        if palabra in TARJETAS:
            return palabra, palabras[:i] + palabras[i+1:]
    return "efectivo", palabras

def parsear_mensaje(texto: str):
    """
    Formatos aceptados:
      comida 15.50 bcp almuerzo en el chifa
      transporte 2 interbank
      almuerzo 12
      15.50 comida efectivo
    Retorna (categoria, monto, tarjeta, descripcion) o None.
    """
    texto = texto.strip().lower()
    match = re.search(r'(\d+(?:[.,]\d{1,2})?)', texto)
    if not match:
        return None

    monto_str = match.group(1).replace(",", ".")
    monto = float(monto_str)
    resto = (texto[:match.start()] + texto[match.end():]).strip()
    palabras = resto.split()

    # Detectar tarjeta
    tarjeta, palabras_sin_tarjeta = detectar_tarjeta(palabras)

    # Detectar categoría
    categoria = detectar_categoria(texto)
    if palabras_sin_tarjeta and palabras_sin_tarjeta[0] in CATEGORIAS:
        categoria = palabras_sin_tarjeta[0]
        descripcion = " ".join(palabras_sin_tarjeta[1:])
    else:
        descripcion = " ".join(palabras_sin_tarjeta)

    if not descripcion:
        descripcion = f"Gasto de {categoria}"

    return categoria, monto, tarjeta, descripcion.strip()

def analizar_mensaje(texto: str):
    """
    Como parsear_mensaje, pero distingue lo que el usuario puso EXPLÍCITAMENTE
    de lo que falta, para poder preguntarlo con botones.
    Retorna dict {monto, categoria|None, tarjeta|None, descripcion} o None.
    """
    texto = texto.strip().lower()
    match = re.search(r'(\d+(?:[.,]\d{1,2})?)', texto)
    if not match:
        return None

    monto = float(match.group(1).replace(",", "."))
    resto = (texto[:match.start()] + texto[match.end():]).strip()
    palabras = resto.split()

    # Tarjeta explícita (si aparece una palabra de tarjeta)
    tarjeta = None
    sin_tarjeta = []
    for p in palabras:
        if tarjeta is None and p in TARJETAS:
            tarjeta = p
        else:
            sin_tarjeta.append(p)

    # Categoría: si la primera palabra es un nombre exacto de categoría, la usamos y la quitamos
    categoria = None
    if sin_tarjeta and sin_tarjeta[0] in CATEGORIAS:
        categoria = sin_tarjeta[0]
        sin_tarjeta = sin_tarjeta[1:]
    else:
        # Si no, intentamos detectarla por palabra clave (sin quitar nada de la descripción)
        detectada = detectar_categoria(texto)
        if detectada != "otros":
            categoria = detectada

    descripcion = " ".join(sin_tarjeta).strip()
    return {"monto": monto, "categoria": categoria, "tarjeta": tarjeta, "descripcion": descripcion}

def teclado_categorias() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🍽️ Comida", callback_data="cat:comida"),
         InlineKeyboardButton("🚌 Transporte", callback_data="cat:transporte")],
        [InlineKeyboardButton("🎮 Entretenim.", callback_data="cat:entretenimiento"),
         InlineKeyboardButton("💡 Servicios", callback_data="cat:servicios")],
        [InlineKeyboardButton("🎉 Salidas", callback_data="cat:salidas"),
         InlineKeyboardButton("📦 Otros", callback_data="cat:otros")],
    ])

def teclado_tarjetas() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🏦 BCP", callback_data="card:bcp"),
        InlineKeyboardButton("💳 Interbank", callback_data="card:interbank"),
        InlineKeyboardButton("💵 Efectivo", callback_data="card:efectivo"),
    ]])

def teclado_acciones() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✏️ Editar", callback_data="edit"),
        InlineKeyboardButton("🗑️ Borrar", callback_data="del"),
    ]])

def es_autorizado(update: Update) -> bool:
    return update.effective_user.id == TU_CHAT_ID

async def alerta_presupuesto(context, chat_id: int, tarjeta: str):
    """Envía alerta si se superó el 80% o el 100% del presupuesto."""
    limite = PRESUPUESTOS.get(tarjeta)
    if not limite:
        return
    gastado = obtener_total_gastado_tarjeta_mes(tarjeta)
    porcentaje = (gastado / limite) * 100

    if porcentaje >= 100:
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"🚨 *¡Límite superado!*\n"
                 f"{'BCP (débito)' if tarjeta == 'bcp' else 'Interbank (crédito)'}: "
                 f"S/ {gastado:.2f} / S/ {limite:.2f}\n"
                 f"Llevas un {porcentaje:.0f}% del presupuesto mensual.",
            parse_mode="Markdown"
        )
    elif porcentaje >= 80:
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ *Alerta de presupuesto*\n"
                 f"{'BCP (débito)' if tarjeta == 'bcp' else 'Interbank (crédito)'}: "
                 f"S/ {gastado:.2f} / S/ {limite:.2f}\n"
                 f"Llevas un {porcentaje:.0f}% del presupuesto mensual.",
            parse_mode="Markdown"
        )

# ── Handlers ──────────────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text("👋 Hola! Soy tu bot de gastos.\n\n" + AYUDA, parse_mode="Markdown")

async def ayuda(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text(AYUDA, parse_mode="Markdown")

async def mes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text("⏳ Consultando...", parse_mode="Markdown")
    await update.message.reply_text(obtener_resumen_mes(), parse_mode="Markdown")

async def semana(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    await update.message.reply_text("⏳ Consultando...", parse_mode="Markdown")
    await update.message.reply_text(obtener_resumen_semana(), parse_mode="Markdown")

async def categoria(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    if not context.args:
        await update.message.reply_text("❗ Ejemplo: /categoria comida")
        return
    cat = context.args[0].lower()
    if cat not in CATEGORIAS:
        await update.message.reply_text(f"❗ Categorías válidas: {', '.join(CATEGORIAS.keys())}")
        return
    await update.message.reply_text(obtener_total_categoria(cat), parse_mode="Markdown")

async def tarjeta_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    # El comando es /bcp, /interbank o /efectivo
    tarjeta = update.message.text.lstrip("/").split()[0].lower()

    # Si hay argumento de fecha (DD/MM), filtrar desde esa fecha
    if context.args:
        fecha_desde = context.args[0]
        resumen = obtener_resumen_tarjeta_desde(tarjeta, fecha_desde)
    else:
        resumen = obtener_resumen_tarjeta(tarjeta)

    await update.message.reply_text(resumen, parse_mode="Markdown")

async def presupuesto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    from sheets import obtener_total_gastado_tarjeta_mes
    lineas = [f"💳 *Presupuesto — {mes_actual()}*\n"]

    for tarjeta, limite in PRESUPUESTOS.items():
        if not limite:
            continue
        gastado = obtener_total_gastado_tarjeta_mes(tarjeta)
        restante = limite - gastado
        porcentaje = (gastado / limite) * 100
        nombre = "BCP (débito)" if tarjeta == "bcp" else "Interbank (crédito)"

        if porcentaje >= 100:
            icono = "🚨"
        elif porcentaje >= 80:
            icono = "⚠️"
        else:
            icono = "✅"

        barra = int(porcentaje / 10)
        barra_str = "█" * barra + "░" * (10 - barra)

        lineas.append(
            f"{icono} *{nombre}*\n"
            f"`{barra_str}` {porcentaje:.0f}%\n"
            f"Gastado: S/ {gastado:.2f} / S/ {limite:.2f}\n"
            f"Restante: S/ {max(restante, 0):.2f}\n"
        )

    await update.message.reply_text("\n".join(lineas), parse_mode="Markdown")

async def editar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    if not context.args:
        await update.message.reply_text(
            "❗ Uso: `/editar [monto] [tarjeta] [descripción]`\n"
            "Ejemplo: `/editar 18.50 bcp almuerzo corregido`",
            parse_mode="Markdown"
        )
        return
    texto = " ".join(context.args)
    resultado = parsear_mensaje(texto)
    if not resultado:
        await update.message.reply_text("❗ No entendí. Ejemplo: `/editar 18.50 bcp almuerzo`", parse_mode="Markdown")
        return
    categoria_nueva, monto_nuevo, tarjeta_nueva, desc_nueva = resultado
    ok, info = editar_ultimo_gasto(categoria_nueva, monto_nuevo, tarjeta_nueva, desc_nueva)
    if ok:
        await update.message.reply_text(
            f"✏️ *Último gasto editado*\n"
            f"📂 {categoria_nueva.capitalize()} · 💳 {tarjeta_nueva.upper()}\n"
            f"💰 S/ {monto_nuevo:.2f} · 📝 {desc_nueva}",
            parse_mode="Markdown"
        )
    else:
        await update.message.reply_text(f"❌ No se pudo editar: {info}")

async def borrar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    ok, info = borrar_ultimo_gasto()
    if ok:
        await update.message.reply_text(f"🗑️ Último gasto eliminado:\n_{info}_", parse_mode="Markdown")
    else:
        await update.message.reply_text(f"❌ No se pudo eliminar: {info}")

def nombre_tarjeta_largo(tarjeta: str) -> str:
    return "BCP débito" if tarjeta == "bcp" else "Interbank crédito" if tarjeta == "interbank" else "Efectivo"

async def registrar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not es_autorizado(update): return
    info = analizar_mensaje(update.message.text)

    if not info:
        await update.message.reply_text(
            "❓ No entendí. Envíame al menos un monto, por ejemplo:\n"
            "`30 kfc`  ·  `comida 15.50 bcp almuerzo`",
            parse_mode="Markdown"
        )
        return

    # Guardamos el gasto pendiente y preguntamos solo lo que falte (categoría / tarjeta)
    context.user_data["pending"] = info
    await pedir_o_finalizar(context, update.message, None)

async def pedir_o_finalizar(context, message, query):
    """Pide por botones lo que falte (categoría → tarjeta); si está todo, registra."""
    p = context.user_data.get("pending")
    if not p:
        return
    enviar = query.edit_message_text if query else message.reply_text

    if p["categoria"] is None:
        desc = p["descripcion"] or "—"
        await enviar(
            f"💰 S/ {p['monto']:.2f}  ·  📝 {desc}\n\n📂 *¿Qué categoría?*",
            reply_markup=teclado_categorias(), parse_mode="Markdown"
        )
        return

    if p["tarjeta"] is None:
        await enviar(
            f"💰 S/ {p['monto']:.2f}  ·  📂 {p['categoria'].capitalize()}\n\n💳 *¿Con qué tarjeta?*",
            reply_markup=teclado_tarjetas(), parse_mode="Markdown"
        )
        return

    await finalizar_registro(context, message, query)

async def finalizar_registro(context, message, query):
    p = context.user_data.pop("pending", None)
    if not p:
        return
    categoria, tarjeta, monto = p["categoria"], p["tarjeta"], p["monto"]
    descripcion = p["descripcion"] or f"Gasto de {categoria}"
    fecha = datetime.now().strftime("%d/%m/%Y")
    hora = datetime.now().strftime("%H:%M")

    ok = registrar_gasto(fecha, hora, categoria, monto, tarjeta, descripcion)

    if ok:
        texto = (
            f"✅ *Gasto registrado*\n"
            f"📂 {categoria.capitalize()}\n"
            f"💳 {nombre_tarjeta_largo(tarjeta)}\n"
            f"💰 S/ {monto:.2f}\n"
            f"📝 {descripcion}"
        )
        markup = teclado_acciones()
    else:
        texto = "❌ Error al guardar. Revisa la conexión con Google Sheets."
        markup = None

    if query:
        await query.edit_message_text(texto, parse_mode="Markdown", reply_markup=markup)
        chat_id = query.message.chat_id
    else:
        await message.reply_text(texto, parse_mode="Markdown", reply_markup=markup)
        chat_id = message.chat_id

    if ok and tarjeta in PRESUPUESTOS and PRESUPUESTOS[tarjeta]:
        await alerta_presupuesto(context, chat_id, tarjeta)

async def boton(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Maneja los toques de botones (categoría, tarjeta, editar, borrar)."""
    query = update.callback_query
    if query.from_user.id != TU_CHAT_ID:
        await query.answer("No autorizado")
        return
    await query.answer()
    data = query.data

    if data == "del":
        ok, info = borrar_ultimo_gasto()
        await query.edit_message_text(
            f"🗑️ *Último gasto eliminado:*\n_{info}_" if ok else f"❌ No se pudo eliminar: {info}",
            parse_mode="Markdown"
        )
        return

    if data == "edit":
        await query.edit_message_text(
            "✏️ Para corregir el último gasto, envía:\n"
            "`/editar [monto] [tarjeta] [descripción]`\n"
            "Ejemplo: `/editar 18.50 bcp almuerzo corregido`",
            parse_mode="Markdown"
        )
        return

    p = context.user_data.get("pending")
    if not p:
        await query.edit_message_text("⌛ Esta operación expiró. Envíame el gasto de nuevo.")
        return

    if data.startswith("cat:"):
        p["categoria"] = data.split(":", 1)[1]
    elif data.startswith("card:"):
        p["tarjeta"] = data.split(":", 1)[1]

    await pedir_o_finalizar(context, query.message, query)

# ── Resumen semanal automático (domingos 8pm) ─────────────────────────────────

async def resumen_automatico(context: ContextTypes.DEFAULT_TYPE):
    resumen = obtener_resumen_semana()
    await context.bot.send_message(
        chat_id=TU_CHAT_ID,
        text=f"📬 *Resumen automático semanal*\n\n{resumen}",
        parse_mode="Markdown"
    )

# ── Main ──────────────────────────────────────────────────────────────────────

async def on_error(update, context):
    """Ignora el error benigno de 'mensaje no modificado' (doble-tap de botón); loguea el resto."""
    from telegram.error import BadRequest
    err = context.error
    if isinstance(err, BadRequest) and "not modified" in str(err).lower():
        return
    logging.error("Error no manejado en el bot", exc_info=err)

async def post_init(app: Application):
    """Configura el menú nativo de comandos (el que sale al escribir '/')."""
    await app.bot.set_my_commands([
        BotCommand("mes", "Resumen del mes actual"),
        BotCommand("semana", "Resumen de los últimos 7 días"),
        BotCommand("categoria", "Detalle por categoría"),
        BotCommand("bcp", "Resumen BCP este mes"),
        BotCommand("interbank", "Resumen Interbank este mes"),
        BotCommand("efectivo", "Resumen efectivo este mes"),
        BotCommand("presupuesto", "Estado del presupuesto mensual"),
        BotCommand("editar", "Editar el último gasto"),
        BotCommand("borrar", "Borrar el último gasto"),
        BotCommand("ayuda", "Ver la ayuda"),
    ])

def main():
    app = Application.builder().token(TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ayuda", ayuda))
    app.add_handler(CommandHandler("mes", mes))
    app.add_handler(CommandHandler("semana", semana))
    app.add_handler(CommandHandler("categoria", categoria))
    app.add_handler(CommandHandler("bcp", tarjeta_handler))
    app.add_handler(CommandHandler("interbank", tarjeta_handler))
    app.add_handler(CommandHandler("efectivo", tarjeta_handler))
    app.add_handler(CommandHandler("presupuesto", presupuesto))
    app.add_handler(CommandHandler("editar", editar))
    app.add_handler(CommandHandler("borrar", borrar))
    app.add_handler(CallbackQueryHandler(boton))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, registrar))
    app.add_error_handler(on_error)

    # Resumen automático todos los domingos a las 8pm (hora Perú = UTC-5)
    app.job_queue.run_daily(
        resumen_automatico,
        time=datetime.strptime("01:00", "%H:%M").time(),  # 8pm Perú = 1am UTC
        days=(6,),  # 6 = domingo
    )

    print("Bot corriendo...")
    app.run_polling()

if __name__ == "__main__":
    main()
