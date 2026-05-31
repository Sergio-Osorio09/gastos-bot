# Manual de Construcción — Bot de Gastos Personales

## Resumen del proyecto

Bot de Telegram que registra gastos personales en Google Sheets,
separados por tarjeta (BCP débito / Interbank crédito / efectivo),
con alertas de presupuesto, resumen automático semanal y edición
del último gasto.

---

## Arquitectura

```
[Telegram App - Celular]
        │
        │ mensaje de texto
        ▼
[Bot de Telegram - Railway]
   ┌─────────────┐
   │   bot.py    │  ← handlers, parseo, alertas, job semanal
   │   sheets.py │  ← lectura/escritura Google Sheets
   └─────────────┘
        │
        │ Google Sheets API
        ▼
[Google Sheets - Hoja "Gastos"]
```

---

## Stack tecnológico

| Componente | Tecnología |
|---|---|
| Lenguaje | Python 3.11+ |
| Bot framework | python-telegram-bot[job-queue] 20.7 |
| Google Sheets | gspread 6.0.2 |
| Autenticación Google | google-auth 2.27.0 |
| Hosting | Railway (free tier) |

---

## Estructura de archivos

```
gastos-bot/
├── src/
│   ├── bot.py        ← lógica del bot, handlers, alertas, job semanal
│   └── sheets.py     ← todas las operaciones con Google Sheets
├── requirements.txt
├── Procfile
├── .env.example
└── .gitignore
```

---

## Variables de entorno

| Variable | Valor |
|---|---|
| `TELEGRAM_TOKEN` | _(secreto — ver `.env` local, no se versiona)_ |
| `TELEGRAM_CHAT_ID` | _(secreto — ver `.env` local, no se versiona)_ |
| `SPREADSHEET_ID` | _(secreto — ver `.env` local, no se versiona)_ |
| `GOOGLE_CREDENTIALS_JSON` | contenido completo del JSON en una sola línea _(secreto — ver `.env` local)_ |

### Convertir JSON a una sola línea (para Railway)

```bash
# Linux/Mac
cat bot-gastos-498016-2fd54d050557.json | tr -d '\n'

# Windows PowerShell
(Get-Content bot-gastos-498016-2fd54d050557.json) -join '' | Set-Clipboard
```

---

## Estructura de Google Sheets

**Nombre de la hoja:** `Gastos` (exactamente así)

| A | B | C | D | E | F | G |
|---|---|---|---|---|---|---|
| Fecha | Hora | Categoría | Monto | Tarjeta | Descripción | Mes |

Ejemplo de fila:
```
31/05/2026 | 14:32 | Comida | 15.50 | BCP | almuerzo chifa | Mayo 2026
```

---

## Tarjetas y presupuestos

| Tarjeta | Tipo | Presupuesto mensual |
|---|---|---|
| `bcp` | Débito | S/ 150.00 |
| `interbank` | Crédito | S/ 150.00 |
| `efectivo` | — | Sin límite |

Alertas automáticas al llegar al 80% (⚠️) y al 100% (🚨) del presupuesto.

---

## Categorías y detección automática

| Categoría | Palabras clave |
|---|---|
| comida | comida, almuerzo, desayuno, cena, restaurante, pollo, delivery |
| transporte | transporte, bus, taxi, uber, micro, pasaje, moto, combi |
| entretenimiento | entretenimiento, cine, juego, netflix, spotify, musica |
| servicios | servicios, luz, agua, internet, celular, recarga, telefono |
| salidas | salidas, salida, bar, fiesta, discoteca, reunion, cerveza, trago |
| otros | (cualquier cosa no reconocida) |

---

## Comandos del bot

### Registrar gastos
```
comida 15.50                      → efectivo (por defecto)
comida 15.50 bcp almuerzo         → BCP débito
transporte 2 interbank uber       → Interbank crédito
efectivo 200 bcp retiro           → retiro de cajero BCP
almuerzo 12                       → detecta "comida" automáticamente
```

### Consultas generales
```
/mes              → resumen del mes por categoría y por tarjeta
/semana           → resumen de los últimos 7 días
/categoria comida → detalle de gastos en comida este mes
```

### Consultas por tarjeta
```
/bcp              → resumen BCP este mes
/interbank        → resumen Interbank este mes
/efectivo         → resumen efectivo este mes
/bcp 01/05        → gastos BCP desde el 1 de mayo hasta hoy
/interbank 15/05  → gastos Interbank desde el 15 de mayo hasta hoy
```

### Presupuesto
```
/presupuesto      → estado actual BCP e Interbank con barra de progreso
```

### Editar
```
/editar 18.50 bcp almuerzo corregido  → edita el último gasto registrado
/borrar                                → elimina el último gasto registrado
```

---

## Resumen automático semanal

Todos los domingos a las 8:00pm (hora Perú) el bot envía
automáticamente un resumen de los últimos 7 días sin que
el usuario haga nada.

Configurado en `bot.py` con `job_queue.run_daily` a la 1:00am UTC
(equivalente a 8:00pm Perú, UTC-5).

---

## Flujo interno de un mensaje

```
Usuario: "almuerzo 12.50 bcp"
        │
        ▼
parsear_mensaje()
  → número: 12.50
  → tarjeta detectada: "bcp"
  → categoría detectada: "comida" (por palabra "almuerzo")
  → descripción: "almuerzo"
        │
        ▼
registrar_gasto("31/05/2026", "14:32", "comida", 12.50, "bcp", "almuerzo")
  → append_row en Google Sheets
        │
        ▼
alerta_presupuesto("bcp")
  → obtener_total_gastado_tarjeta_mes("bcp") → ej: 120.0
  → 120/150 = 80% → envía ⚠️ alerta
        │
        ▼
Respuesta al usuario:
  ✅ Gasto registrado
  📂 Comida · 💳 BCP débito
  💰 S/ 12.50 · 📝 almuerzo
```

---

## Pasos para levantar localmente

```bash
cd gastos-bot
python -m venv venv
source venv/bin/activate       # Linux/Mac
venv\Scripts\activate          # Windows
pip install -r requirements.txt
cp .env.example .env
# Editar .env con los 4 valores
python src/bot.py
```

---

## Pasos para desplegar en Railway

1. Subir a GitHub (repositorio privado)
2. Railway → "New Project" → "Deploy from GitHub repo"
3. Pestaña **Variables** → agregar las 4 variables
4. Railway detecta el `Procfile` y levanta automáticamente
5. Verificar en **Deployments** que el estado sea ✅

---

## Tabla de errores comunes

| Error | Causa | Solución |
|---|---|---|
| `Unauthorized` | Token incorrecto | Verificar `TELEGRAM_TOKEN` |
| `SpreadsheetNotFound` | ID incorrecto | Verificar `SPREADSHEET_ID` |
| `APIError 403` | Sheet no compartida | Compartir con el `client_email` del JSON |
| `WorksheetNotFound` | Pestaña mal nombrada | Renombrar a exactamente "Gastos" |
| Bot no responde | Chat ID incorrecto | Verificar con @userinfobot |
| JSON inválido | Saltos de línea en variable | Convertir a una sola línea |
| Job queue no funciona | Falta `[job-queue]` | Instalar `python-telegram-bot[job-queue]` |
