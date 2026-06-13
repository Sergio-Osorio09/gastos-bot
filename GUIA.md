# Bot de Gastos — Guía de instalación completa

## Estructura del proyecto

```
gastos-bot/
├── src/
│   ├── bot.py        ← lógica del bot de Telegram
│   └── sheets.py     ← conexión con Google Sheets
├── requirements.txt
├── Procfile          ← para Railway
├── .env.example      ← plantilla de variables de entorno
└── .gitignore
```

---

## PASO 1 — Crear el bot en Telegram

1. Abre Telegram y busca **@BotFather**
2. Escríbele `/newbot`
3. Ponle un nombre (ej: "Mis Gastos") y un username (ej: `misgastos_bot`)
4. BotFather te dará un **token** — guárdalo, lo necesitarás

Para obtener tu Chat ID personal:
1. Busca **@userinfobot** en Telegram
2. Escríbele `/start`
3. Te dirá tu ID numérico — guárdalo también

---

## PASO 2 — Preparar Google Sheets

### 2a. Crear la hoja de cálculo

1. Ve a [sheets.google.com](https://sheets.google.com) y crea una hoja nueva
2. Nómbrala como quieras (ej: "Control de Gastos 2026")
3. En la pestaña inferior, renombra "Hoja 1" a **Gastos**
4. Agrega estos encabezados en la fila 1:

| A | B | C | D | E | F |
|---|---|---|---|---|---|
| Fecha | Hora | Categoría | Monto | Descripción | Mes |

5. Copia el **ID** de la hoja desde la URL:
   `https://docs.google.com/spreadsheets/d/`**ESTE_ES_EL_ID**`/edit`

### 2b. Crear cuenta de servicio (Service Account)

1. Ve a [console.cloud.google.com](https://console.cloud.google.com)
2. Crea un proyecto nuevo (o usa uno existente)
3. Activa la **Google Sheets API**:
   - Menú lateral → "APIs y servicios" → "Biblioteca"
   - Busca "Google Sheets API" → Activar
   - Haz lo mismo con "Google Drive API"
4. Crea credenciales:
   - "APIs y servicios" → "Credenciales" → "Crear credenciales" → "Cuenta de servicio"
   - Ponle un nombre cualquiera, termina el proceso
5. Entra a la cuenta de servicio creada → pestaña "Claves"
6. "Agregar clave" → "Crear clave nueva" → JSON → Descargar
7. Ese archivo JSON es tu `GOOGLE_CREDENTIALS_JSON`

### 2c. Dar acceso a la hoja

1. Abre el archivo JSON descargado y copia el valor de `"client_email"` (algo como `nombre@proyecto.iam.gserviceaccount.com`)
2. Ve a tu Google Sheet → botón "Compartir"
3. Pega ese email y dale permisos de **Editor**

---

## PASO 3 — Subir a Railway (hosting gratuito)

### 3a. Preparar el repositorio

```bash
# En tu PC, dentro de la carpeta gastos-bot/
git init
git add .
git commit -m "first commit"
```

Sube el repositorio a GitHub (crea uno privado en github.com)

### 3b. Deployar en Railway

1. Ve a [railway.app](https://railway.app) y crea una cuenta con GitHub
2. "New Project" → "Deploy from GitHub repo"
3. Selecciona tu repositorio
4. Railway detectará el `Procfile` automáticamente

### 3c. Configurar variables de entorno en Railway

En Railway, ve a tu proyecto → pestaña **Variables** y agrega:

| Variable | Valor |
|---|---|
| `TELEGRAM_TOKEN` | El token que te dio BotFather |
| `TELEGRAM_CHAT_ID` | Tu ID numérico de Telegram |
| `SPREADSHEET_ID` | El ID de tu Google Sheet |
| `GOOGLE_CREDENTIALS_JSON` | El contenido completo del archivo JSON (todo en una línea) |

> Nota: para el JSON, ábrelo con un editor de texto, selecciona todo y pégalo tal cual en Railway.

---

## PASO 4 — Probar el bot

Una vez que Railway muestre el deploy como exitoso, ve a Telegram y prueba:

```
comida 15.50 almuerzo en el chifa
transporte 2.50 micro al trabajo
salidas 35 cine con amigos
```

Consultas:
```
/mes
/semana
/categoria comida
```

---

## Comandos del bot

| Mensaje / Comando | ¿Qué hace? |
|---|---|
| `comida 15` | Registra S/ 15 en Comida |
| `transporte 2.50 micro` | Registra con descripción |
| `almuerzo 12` | Detecta categoría automáticamente |
| `/mes` | Resumen del mes actual por categoría |
| `/semana` | Resumen de los últimos 7 días |
| `/categoria comida` | Detalle de gastos en comida este mes |
| `/ayuda` | Ver todos los comandos |

---

## Detección automática de categorías

El bot reconoce palabras clave, así que no siempre necesitas escribir la categoría:

| Si escribes... | Se registra como... |
|---|---|
| `almuerzo 12` | Comida |
| `micro 2` | Transporte |
| `netflix 35` | Entretenimiento |
| `luz 80` | Servicios |
| `bar 25` | Salidas |

---

## Notas de seguridad

- **Nunca** subas el archivo `.env` o el JSON de Google a GitHub
- El bot solo responde a tu Chat ID, nadie más puede usarlo
- La hoja de cálculo solo es accesible por ti y la cuenta de servicio
