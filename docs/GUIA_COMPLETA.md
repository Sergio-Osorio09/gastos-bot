# Guía completa — Bot de Finanzas Personales (Telegram + Google Sheets + auto-captura de correos)

Este documento explica **de principio a fin** cómo está construido este proyecto y **cómo recrearlo desde cero**. Está pensado para que cualquier persona con conocimientos básicos pueda entenderlo y montarlo por su cuenta.

> ⚠️ **Seguridad:** en esta guía todos los datos sensibles aparecen como *placeholders* entre `< >` (tokens, IDs, correos, IPs). Nunca subas tus valores reales a GitHub. Ver la sección [Seguridad](#10-seguridad-y-buenas-prácticas).

---

## Índice
1. [¿Qué hace el sistema?](#1-qué-hace-el-sistema)
2. [Arquitectura](#2-arquitectura)
3. [Requisitos previos](#3-requisitos-previos)
4. [Parte 1 — El bot de Telegram](#4-parte-1--el-bot-de-telegram)
5. [Parte 2 — Google Cloud + Google Sheets (Service Account)](#5-parte-2--google-cloud--google-sheets-service-account)
6. [Parte 3 — El código y cómo correrlo localmente](#6-parte-3--el-código-y-cómo-correrlo-localmente)
7. [Parte 4 — Auto-captura de consumos por correo (Gmail API)](#7-parte-4--auto-captura-de-consumos-por-correo-gmail-api)
8. [Parte 5 — Despliegue 24/7 en Oracle Cloud (gratis)](#8-parte-5--despliegue-247-en-oracle-cloud-gratis)
9. [Parte 6 — Operación y mantenimiento](#9-parte-6--operación-y-mantenimiento)
10. [Seguridad y buenas prácticas](#10-seguridad-y-buenas-prácticas)
11. [Costos](#11-costos)
12. [Solución de problemas](#12-solución-de-problemas)

---

## 1. ¿Qué hace el sistema?

Es un sistema de **finanzas personales** con dos formas de registrar movimientos, ambas guardando en una misma hoja de **Google Sheets**:

- **Registro manual por Telegram:** le escribes al bot (ej. `30 pollo a la brasa`) y con botones eliges *Tipo* (Gasto/Ingreso/Ahorro) y *Cuenta* (BCP/Efectivo). Además da resúmenes y gráficos (`/mes`, `/grafico`, etc.).
- **Registro automático por correo:** un servicio lee tu Gmail, detecta los correos de consumo que envía el banco (BCP), extrae el monto/comercio/fecha y **los registra solo**, sin que hagas nada.

Todo corre **24/7 gratis** en una máquina virtual de Oracle Cloud.

---

## 2. Arquitectura

```
        [ Tu celular / Telegram ]                 [ Tu banco → tu Gmail ]
                  │                                          │
                  │ mensajes/botones                         │ correos de consumo
                  ▼                                          ▼
   ┌─────────────────────────────────────────────────────────────────────┐
   │                 VM Ubuntu en Oracle Cloud (24/7)                       │
   │                                                                        │
   │   servicio: gastos-bot            servicio: gastos-email               │
   │   (src/bot.py)                    (src/email_watcher.py)               │
   │   python-telegram-bot             Gmail API (solo lectura)             │
   │        │                                  │                            │
   │        └──────────────┬───────────────────┘                           │
   │                       ▼  (src/sheets.py, gspread)                      │
   └───────────────────────┼────────────────────────────────────────────── ┘
                           ▼
                 [ Google Sheets — pestaña "Movimientos" ]
```

**Componentes:**
- **Telegram Bot API** — el bot con el que hablas.
- **Google Sheets** — la base de datos (una hoja de cálculo).
- **Google Cloud** — provee dos accesos a Google: un **Service Account** (para escribir en Sheets) y credenciales **OAuth** (para leer Gmail).
- **Oracle Cloud** — el servidor gratis donde corren los dos servicios 24/7.

**Stack:** Python 3.10+, `python-telegram-bot[job-queue]`, `gspread`, `google-auth`, `python-dotenv`, `matplotlib`, `google-api-python-client`.

---

## 3. Requisitos previos

- Una cuenta de **Telegram**.
- Una cuenta de **Google** (para Google Cloud, Sheets y Gmail).
- Una cuenta de **Oracle Cloud** (gratis; pide tarjeta para verificar pero no cobra en "Always Free").
- En tu PC: **Python 3.10+**, **git**, y un editor de texto. (Windows, Mac o Linux.)

---

## 4. Parte 1 — El bot de Telegram

### 4.1 Crear el bot
1. En Telegram, busca **@BotFather**.
2. Envía `/newbot`, elige un nombre y un usuario (termina en `bot`).
3. BotFather te da el **token** (algo como `1234567890:AAH...`). Guárdalo → será `TELEGRAM_TOKEN`.

### 4.2 Obtener tu Chat ID
El bot solo responderá a **tu** cuenta. Necesitas tu ID numérico:
1. Busca **@userinfobot** en Telegram y envíale cualquier mensaje.
2. Te responde tu **Id** (un número). Guárdalo → será `TELEGRAM_CHAT_ID`.

Con esto el bot puede autenticarte (en el código, `es_autorizado()` compara el id del que escribe con tu `TELEGRAM_CHAT_ID`).

---

## 5. Parte 2 — Google Cloud + Google Sheets (Service Account)

Para que el bot **escriba** en tu hoja necesita una identidad de máquina: un **Service Account**.

### 5.1 Crear proyecto y habilitar APIs
1. Entra a **https://console.cloud.google.com** e inicia sesión.
2. Crea un proyecto (ej. `bot-gastos`).
3. Menú **APIs y servicios → Biblioteca**. Habilita:
   - **Google Sheets API**
   - **Google Drive API**

### 5.2 Crear el Service Account
1. **APIs y servicios → Credenciales → Crear credenciales → Cuenta de servicio**.
2. Ponle un nombre (ej. `bot-gastos-sa`) → Crear y continuar → Listo.
3. Entra a la cuenta de servicio creada → pestaña **Claves → Agregar clave → Crear clave nueva → JSON**.
4. Se descarga un archivo `.json`. **Ese archivo es un secreto** — su contenido irá en la variable `GOOGLE_CREDENTIALS_JSON` (ver Parte 3). Dentro del JSON hay un campo `client_email` (ej. `bot-gastos-sa@<proyecto>.iam.gserviceaccount.com`).

### 5.3 Crear la hoja y compartirla
1. Crea una hoja en **Google Sheets**.
2. En la URL está el **ID** de la hoja: `https://docs.google.com/spreadsheets/d/<ID_DE_TU_GOOGLE_SHEET>/edit`. Guárdalo → será `SPREADSHEET_ID`.
3. **Comparte** la hoja (botón "Compartir") con el `client_email` del service account, con permiso de **Editor**. *(Sin esto, el bot no puede escribir → error `APIError 403`.)*
4. Renombra la pestaña a **`Movimientos`** y pon estos encabezados en la fila 1 (columnas A–M):

   | A | B | C | D | E | F | G | H | I | J | K | L | M |
   |---|---|---|---|---|---|---|---|---|---|---|---|---|
   | Fecha | Hora | Tipo | Cuenta | Método de pago | Monto | Descripción | Observaciones | Mes | Año | Origen | Op banco | Ref |

   - **Fecha:** selecciona la columna A → Formato → Número → Formato personalizado → `dd/mm/aaaa`. El bot guarda fechas reales.
   - **Origen / Op banco / Ref:** los llena el bot (de dónde vino el movimiento, número de operación del banco y el código que une las 2 filas de una transferencia). **Observaciones** queda para tus notas.

   - **Tipo:** `Ingreso`, `Gasto` o `Ahorro`.
   - **Cuenta:** `BCP`, `BN` o `Efectivo`.
   - **Mes:** texto tipo `Julio 2026` (mes + año, para no mezclar años).
   - **Año:** número (para segmentar por año con filtros/tablas dinámicas en el propio Sheet).

---

## 6. Parte 3 — El código y cómo correrlo localmente

### 6.1 Estructura del proyecto
```
gastos-bot/
├── src/
│   ├── bot.py            ← bot de Telegram (handlers, flujo de registro, comandos)
│   ├── sheets.py         ← todas las operaciones con Google Sheets (gspread)
│   ├── graficos.py       ← genera la imagen de /grafico (matplotlib)
│   └── email_watcher.py  ← servicio que lee Gmail y auto-registra consumos
├── deploy/
│   ├── setup.sh              ← instala deps del sistema + venv en el servidor
│   ├── install-service.sh    ← registra el servicio del bot en systemd
│   ├── gastos-bot.service    ← plantilla del servicio del bot
│   └── gastos-email.service  ← plantilla del servicio lector de correos
├── docs/GUIA_COMPLETA.md ← este documento
├── requirements.txt
├── .env.example
└── .gitignore
```

### 6.2 El archivo `.env` (variables y secretos)
El código **no** trae secretos escritos; los lee de un archivo `.env` (que **nunca se sube a GitHub**). Copia `.env.example` a `.env` y llénalo:

```env
TELEGRAM_TOKEN=<TU_TOKEN_DE_BOTFATHER>
TELEGRAM_CHAT_ID=<TU_CHAT_ID>
SPREADSHEET_ID=<ID_DE_TU_GOOGLE_SHEET>
GOOGLE_CREDENTIALS_JSON=<CONTENIDO_DEL_JSON_DEL_SERVICE_ACCOUNT_EN_UNA_SOLA_LINEA>

# Solo para la auto-captura por correo (Parte 4):
GMAIL_CLIENT_ID=<ID_CLIENTE_OAUTH>
GMAIL_CLIENT_SECRET=<SECRETO_CLIENTE_OAUTH>
GMAIL_REFRESH_TOKEN=<REFRESH_TOKEN>
```

> El `GOOGLE_CREDENTIALS_JSON` es el **contenido completo** del JSON del service account, en **una sola línea**. El código hace `load_dotenv()` al inicio para cargar estas variables.

### 6.3 Instalar y correr localmente
```bash
cd gastos-bot
python -m venv venv
# Windows:  venv\Scripts\activate      | Linux/Mac: source venv/bin/activate
pip install -r requirements.txt
python src/bot.py        # arranca el bot de Telegram
```
Si todo está bien, verás `Bot corriendo...` y podrás escribirle desde tu celular.

### 6.4 Cómo funciona el registro (flujo)
1. Le envías un mensaje con un **monto** y una descripción: `30 pollo a la brasa` (opcional: incluir la cuenta, ej. `20 bcp taxi`).
2. El bot pregunta el **Tipo** con botones (Gasto / Ingreso / Ahorro).
3. Pregunta la **Cuenta** (BCP / Efectivo) — si ya la pusiste en el texto, se salta este paso.
4. Muestra un resumen y pide **Confirmar / Cancelar**.
5. Al confirmar, escribe la fila en la pestaña `Movimientos`. El **Método de pago** se rellena solo según la cuenta (BCP → Tarjeta débito, Efectivo → Efectivo).

### 6.5 Comandos del bot
| Comando | Qué hace |
|---|---|
| `/hoy` | Movimientos de hoy |
| `/mes` | Dashboard del mes: ingresos, gastos, ahorro, saldo, % de ahorro, gastos por cuenta |
| `/semana` | Últimos 7 días |
| `/grafico` | Imagen con barras Ingresos/Gastos/Ahorro + gastos por día |
| `/bcp`, `/efectivo` | Resumen de esa cuenta este mes (`/bcp DD/MM` para desde una fecha) |
| `/presupuesto` | Ver estado; `/presupuesto bcp 200` fija un límite; `/presupuesto bcp off` lo quita |
| `/ultimos` | Lista los últimos 5 con botones para editar/borrar cualquiera |
| `/editar`, `/borrar` | Editar / borrar el último |
| `/ayuda` | Ayuda |

---

## 7. Parte 4 — Auto-captura de consumos por correo (Gmail API)

Objetivo: que un servicio lea tu Gmail y, cuando el banco te envíe un correo de consumo, lo registre solo en el Sheet. Usa **Gmail API con permiso de solo lectura** (no puede enviar ni borrar correos).

### 7.1 Habilitar Gmail API
En tu proyecto de Google Cloud: **APIs y servicios → Biblioteca → "Gmail API" → Habilitar**.

### 7.2 Configurar la pantalla de consentimiento (OAuth)
1. **APIs y servicios → Pantalla de consentimiento de OAuth** (interfaz "Google Auth Platform" → **Comenzar**).
2. Nombre de la app (ej. `Gastos Bot`), correo de asistencia, tipo de usuario **Externo**, correo de contacto → Crear.
3. **Publica la app en producción** (sección **Público → "Publicar app"**). ⚠️ Importante: en modo "prueba", el acceso **caduca a los 7 días**; en producción es permanente. Para uso personal con tu propia cuenta, es seguro aunque figure como "no verificada".

### 7.3 Crear el cliente OAuth (App de escritorio)
1. **Credenciales → Crear credenciales → ID de cliente de OAuth → Tipo: App de escritorio**.
2. Descarga el **JSON** del cliente (`client_secret_....json`). Contiene `client_id` y `client_secret`.

### 7.4 Autorizar una vez y obtener el `refresh_token`
Se ejecuta **una sola vez** un pequeño script que abre el navegador, pides permiso, y devuelve un *refresh token* (que permite renovar el acceso sin volver a iniciar sesión):

```python
from google_auth_oauthlib.flow import InstalledAppFlow
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
flow = InstalledAppFlow.from_client_secrets_file("client_secret_....json", SCOPES)
creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
print("REFRESH TOKEN:", creds.refresh_token)
print("CLIENT ID:", creds.client_id)
print("CLIENT SECRET:", creds.client_secret)
```
Al abrirse el navegador verás un aviso de "app no verificada" → **Configuración avanzada → Ir a la app** → aceptar el permiso de solo lectura.

Copia los tres valores a tu `.env`: `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`.

### 7.5 Cómo funciona el lector (`email_watcher.py`)
- Cada ~3 minutos consulta Gmail por correos del remitente del banco (`notificacionesbcp.com.pe`).
- **Parsea** el HTML del correo y extrae: **monto**, **comercio/empresa**, **fecha y hora**, **método** (Tarjeta de débito o Yape) y **N° de operación**.
- Inserta una fila como **Gasto / cuenta BCP**, con el comercio en Descripción.
- **Anti-duplicados:** guarda los N° de operación ya procesados en `estado_correos.json`. En la **primera ejecución fija un "punto de partida" y omite el historial** (solo captura consumos nuevos).
- Envía un aviso por Telegram: *"Registrado automáticamente: S/ X en [comercio]"*.

> Para adaptarlo a **otro banco**, ajusta el remitente (`REMITENTE`) y las expresiones regulares de `parsear()` según el formato de sus correos.

---

## 8. Parte 5 — Despliegue 24/7 en Oracle Cloud (gratis)

Para que corra sin depender de tu PC, se usa una **VM "Always Free"** de Oracle Cloud.

### 8.1 Crear la cuenta y la VM
1. Crea cuenta en **https://www.oracle.com/cloud/free/** (pide tarjeta para verificar; no cobra en Always Free).
2. **Compute → Instances → Create Instance**:
   - **Image:** Canonical **Ubuntu 22.04**.
   - **Shape:** `VM.Standard.E2.1.Micro` (AMD) — debe decir **"Always Free-eligible"**.
   - **Networking:** crea una VCN nueva con **subred pública** y asigna **IP pública** (en Oracle la IP es gratis).
   - **SSH keys:** "Generate a key pair for me" → **descarga la clave privada** (la necesitas para conectarte).
3. Crea la instancia. Cuando esté **RUNNING**, anota su **IP pública** → `<IP_PUBLICA_DE_TU_VM>`.

> Si el asistente no deja activar la IP pública, créala luego desde **Instancia → Networking → VNIC → IP administration → editar → "Ephemeral public IP"**.

### 8.2 Conectarse por SSH
```bash
ssh -i <ruta/clave_privada.key> ubuntu@<IP_PUBLICA_DE_TU_VM>
```
(El usuario por defecto en imágenes Ubuntu es `ubuntu`.)

### 8.3 Subir el proyecto e instalar
Sube el código a la VM (por `git clone` de tu repo privado, o por `scp` desde tu PC). Coloca el proyecto en `/home/ubuntu/gastos-bot`. Crea el `.env` en el servidor con tus valores reales. Luego:
```bash
cd /home/ubuntu/gastos-bot
bash deploy/setup.sh          # instala python3-venv + crea venv + pip install -r requirements.txt
```

### 8.4 Dejarlo corriendo con systemd (2 servicios)
Se usan servicios de systemd para que arranquen solos y se reinicien si fallan.

**Bot de Telegram:**
```bash
sudo bash deploy/install-service.sh   # crea y arranca el servicio "gastos-bot"
```

**Lector de correos:** crea el servicio a partir de la plantilla `deploy/gastos-email.service` (reemplazando el usuario y la ruta), habilítalo y arráncalo:
```bash
sed -e 's|__PROJECT_DIR__|/home/ubuntu/gastos-bot|g' -e 's|__USER__|ubuntu|g' \
    deploy/gastos-email.service | sudo tee /etc/systemd/system/gastos-email.service
sudo systemctl daemon-reload
sudo systemctl enable --now gastos-email
```

Comprobar que ambos corren:
```bash
systemctl is-active gastos-bot
systemctl is-active gastos-email
```

> ⚠️ **Regla importante:** solo puede haber **una** instancia del bot haciendo *polling* a Telegram a la vez. Si dejas el bot corriendo en tu PC y también en la VM, Telegram da error `409 Conflict`. Apaga uno antes de arrancar el otro.

---

## 9. Parte 6 — Operación y mantenimiento

**Ver logs en vivo:**
```bash
journalctl -u gastos-bot -f       # bot de Telegram
journalctl -u gastos-email -f     # lector de correos
```

**Reiniciar / detener:**
```bash
sudo systemctl restart gastos-bot
sudo systemctl stop gastos-email
```

**Actualizar el código** (tras editar y hacer commit en tu PC):
```bash
cp deploy/vm.conf.example deploy/vm.conf   # una sola vez: pon la IP y la clave de tu VM
bash deploy/desplegar.sh                   # pruebas -> respaldo -> copia -> reinicio -> verificación
bash deploy/desplegar.sh --revertir        # volver a la versión anterior
```
El script instala dependencias si cambió `requirements.txt` y, si los servicios no quedan bien, restaura solo la versión anterior.

**Pruebas:** `python tests/correr.py` (todo simulado: no toca tu Sheet, Gmail ni Telegram).

**Avisos automáticos:** si el lector de correos falla o se detiene, el bot te avisa por Telegram; `/estado` muestra su situación.

**Consultar meses/años pasados:** abre el Google Sheet y filtra por las columnas `Mes` o `Año`.

---

## 10. Seguridad y buenas prácticas

- **Nunca subas secretos a GitHub.** El `.gitignore` excluye `.env`, `venv/`, `*.json` y archivos de estado. Los secretos (tokens, JSON del service account, credenciales de Gmail) viven **solo** en el `.env` del servidor.
- **No pongas secretos en la documentación ni en el código.** Usa placeholders.
- **Gmail: permiso de solo lectura.** El lector no puede enviar ni borrar correos. Puedes **revocar** el acceso cuando quieras desde tu cuenta de Google (`myaccount.google.com` → Seguridad → Acceso de terceros).
- **El bot responde solo a tu Chat ID** (los mensajes de otros usuarios se ignoran).
- **Repositorio privado** en GitHub, y aún así con cuidado de qué se versiona.
- **Clave SSH privada:** guárdala segura; con ella se accede a la VM.

---

## 11. Costos

Diseñado para ser **$0** de verdad:
- **Telegram Bot API:** gratis.
- **Google Sheets / Drive / Gmail API:** gratis (cuotas amplísimas para uso personal).
- **Google Cloud (service account + OAuth):** gratis; solo da acceso, no ejecuta nada.
- **Oracle Cloud "Always Free":** la VM `E2.1.Micro`, su disco (≤200 GB) y la IP pública son gratis para siempre. La cuenta pide tarjeta para verificar pero no cobra mientras te quedes en recursos "Always Free" (no pulses "Upgrade to Pay As You Go").

> Nota: **Google Cloud sí cobra ~$3.65/mes por una IP pública de VM** desde 2024 — por eso el servidor está en **Oracle** (cuya IP es gratis), no en una VM de Google.

---

## 12. Solución de problemas

| Síntoma | Causa probable | Solución |
|---|---|---|
| El bot no responde | Chat ID incorrecto | Verifica `TELEGRAM_CHAT_ID` con @userinfobot |
| `Unauthorized` al iniciar | Token incorrecto | Verifica `TELEGRAM_TOKEN` |
| `APIError 403` al escribir en Sheets | Hoja no compartida | Comparte la hoja con el `client_email` del service account (Editor) |
| `WorksheetNotFound` | Pestaña mal nombrada | Renómbrala exactamente a `Movimientos` |
| `409 Conflict` en Telegram | Dos instancias del bot a la vez | Deja solo una corriendo (VM o PC) |
| El lector deja de registrar tras 7 días | App OAuth en modo "prueba" | Publica la app en **producción** |
| No entra ningún correo | Aún no llega un consumo nuevo, o cambió el formato/remitente | Revisa `journalctl -u gastos-email -f`; ajusta `REMITENTE`/`parsear()` |
| El `/mes` no encuentra gastos | Desajuste en la columna `Mes` | El código usa un nombre de mes fijo en español ("Julio 2026") y guarda como texto (RAW) para evitarlo |

---

*Documento generado como parte del proyecto. Reemplaza todos los `< >` por tus propios valores al recrearlo.*
