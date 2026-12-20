"""Botones de las notificaciones automáticas (definidos una sola vez).

El lector de correos los envía con la API de Telegram y el bot (mismo token) recibe
los clics. callback_data: "n:<accion>:<fila>:<huella>[:<extra>]" (máx. 64 bytes).
  n:del   -> borrar el movimiento (si es transferencia, sus 2 filas)
  n:trf   -> "Es transferencia mía": pregunta la otra cuenta (n:trfc:...:<cuenta>)
  n:desc  -> cambiar la descripción (el siguiente mensaje de texto es la nueva)
"""

def botones(fila, h, tipo):
    """Filas de botones [(texto, callback_data), ...] para un movimiento recién registrado."""
    fila = fila or 0  # 0 = buscar solo por huella
    base = f"{fila}:{h}"
    if str(tipo).lower() == "transferencia":
        return [[("Borrar", f"n:del:{base}")]]
    return [
        [("Borrar", f"n:del:{base}"), ("Es transferencia mia", f"n:trf:{base}")],
        [("Cambiar descripcion", f"n:desc:{base}")],
    ]

def a_json(filas):
    """Formato reply_markup de la API de Telegram."""
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in fila] for fila in filas]}

def parsear(data: str):
    """'n:trfc:131:ab12cd34:BN' -> ('trfc', 131, 'ab12cd34', 'BN')"""
    partes = data.split(":")
    extra = partes[4] if len(partes) > 4 else None
    return partes[1], int(partes[2]), partes[3], extra
