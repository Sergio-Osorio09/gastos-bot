# Gastos Bot

Bot de Telegram para registrar **finanzas personales** (ingresos, gastos y ahorro) directamente en una hoja de **Google Sheets**, con flujo conversacional por botones, dashboard mensual, gráficos, presupuestos con alertas y resumen semanal automático.

Pensado para uso personal de un solo usuario (el bot solo responde al `TELEGRAM_CHAT_ID` autorizado).

---

## Características

- **Registro en lenguaje natural** — envías `30 pollo a la brasa` y el bot te guía con botones para completar Tipo, Cuenta y Confirmación.
- **Tipos de movimiento:** Gasto, Ingreso, Ahorro y **Transferencia** entre cuentas propias (`60 bn a bcp`). Una transferencia se guarda en 2 filas (salida negativa en el origen, entrada positiva en el destino, con la misma `Ref`) y no cuenta como gasto ni ingreso.
- **Cuentas:** BCP (débito / Yape), BN — Banco de la Nación (débito, donde llega el sueldo) y Efectivo.
- **Auto-registro por correo** (`src/email_watcher.py`, servicio aparte): consumos BCP, yapeos (`notificaciones@yape.pe`), compras con tarjeta BN y transferencias desde la App BN. Una transferencia BN a tu propio Yape se registra como Transferencia BN -> BCP (requiere `MI_CELULAR` / `TITULAR_NOMBRE` en `.env`). Importar correos pasados: `python src/email_watcher.py --desde 2026-12-01` (simulación) y luego con `--aplicar`.
- **Correos reconocidos además:** recargas de la tarjeta del Corredor y pagos de servicio por Yape, Yape Promos, yapeos recibidos (Ingreso BCP; los que te envías tú desde el BN se ignoran para no duplicar la transferencia), devoluciones BCP (Gasto negativo), pagos de servicio BCP y Pago QR del BN.
- **Botones en las notificaciones automáticas:** cada registro por correo llega con *Borrar*, *Es transferencia mia* (convierte el gasto/ingreso en transferencia entre tus cuentas, conservando el `Op`) y *Cambiar descripcion*.
- **Ingresos fijos** (`/ingresos`): para ingresos sin correo (p. ej. la subvención). Desde el día de pago, el bot pregunta cada mañana (10 am) si ya llegó, con botones *Llegó*, *Llegó otro monto*, *Aún no* y *Este mes no*; si ya lo registraste a mano no pregunta. `/saldo` también lo reconoce al cuadrar. Se guarda en `ingresos_fijos.json` (no versionado).
- **Análisis sin categorías** (por comercio): `/top` (dónde más gastaste), `/suscripciones` (cobros mensuales repetidos, si se atrasan o parecen canceladas; el lector avisa si una sube de precio), `/mes` con ritmo vs. el mes pasado y proyección al cierre, `/mes 11` para otros meses y `/tendencia` (gráfico de 6 meses).
- **Vigilancia del lector** (`/estado`): si el lector de correos falla 3 ciclos seguidos (o pierde el permiso de Gmail) te avisa por Telegram, y el bot avisa si deja de dar señales 20 min (servicio detenido o colgado); también avisa cuando se recupera.
- **Atajos** (`/atajo pasaje 1.50 bcp yape`, `/atajos`): gastos repetidos sin correo registrados con un toque desde un mensaje fijado arriba del chat, o escribiendo solo el nombre (`pasaje`). Se guardan en `atajos.json` (no versionado).
- **Saldos** (`/saldos`, `/saldo bcp 8.30`): saldo estimado por cuenta desde un saldo inicial real; al cuadrar con tu app, la diferencia se registra como "Gastos no registrados (cuadre)" (pagos chicos sin correo, p. ej. el bus). Se guarda en `saldos.json` (no versionado).
- **Dashboard del mes** (`/mes`): ingresos, gastos, ahorro, saldo, % de ahorro y desglose por cuenta.
- **Gráficos** (`/grafico`): barras Ingresos/Gastos/Ahorro y gastos por día (matplotlib).
- **Presupuestos por cuenta** con alertas automáticas al 80 % y 100 % del límite.
- **Editar / borrar** cualquiera de los últimos movimientos con botones (`/ultimos`).
- **Resumen semanal automático** cada domingo (vía `job-queue`).
- **Resiliencia de red:** reintentos automáticos en las operaciones contra Google Sheets.

---

## Stack

| Componente | Tecnología |
|------------|------------|
| Lenguaje | Python 3.12 |
| Telegram | `python-telegram-bot[job-queue]==20.7` (polling) |
| Hoja de cálculo | Google Sheets vía `gspread` + `google-auth` (service account) |
| Gráficos | `matplotlib` (backend `Agg`) |
| Config | `python-dotenv` (`.env`) |

---

## Estructura

```
gastos-bot/
├── src/
│   ├── bot.py           # Entry point: handlers, flujo de registro, comandos
│   ├── sheets.py        # Acceso a Google Sheets: registrar/leer/editar/borrar + resúmenes
│   ├── email_watcher.py # Lector de correos BCP / Yape / BN -> Sheet
│   ├── analisis.py      # /top, /suscripciones, ritmo y proyección
│   ├── graficos.py      # Gráficos PNG (mes y tendencia)
│   ├── saldos.py · ingresos.py · presupuestos.py · notif.py · vigia.py · atajos.py
├── tests/
│   ├── correr.py        # Corre todas las pruebas: python tests/correr.py
│   └── test_*.py        # Pruebas con Sheet/Gmail/Telegram simulados y datos inventados
├── deploy/
│   ├── desplegar.sh         # Despliegue: pruebas -> respaldo -> copia -> reinicio -> verificación
│   ├── vm.conf.example      # Plantilla de deploy/vm.conf (IP y clave de la VM; no se versiona)
│   ├── setup.sh             # Instala Python 3.12 y crea el venv (Ubuntu)
│   ├── install-service.sh   # Registra los 2 servicios systemd (bot y lector)
│   └── gastos-*.service     # Plantillas de los units de systemd
├── requirements.txt
├── Procfile            # worker: python src/bot.py
├── .env.example        # Plantilla de variables de entorno
├── GUIA.md             # Guía de creación del bot / Sheet desde cero
└── MANUAL.md           # Manual de uso de los comandos
```

---

## Configuración

El bot se configura con **4 variables de entorno** en un archivo `.env` (copia `.env.example`):

```env
TELEGRAM_TOKEN=tu_token_de_@BotFather
TELEGRAM_CHAT_ID=tu_chat_id_numerico
SPREADSHEET_ID=id_de_tu_google_sheet
GOOGLE_CREDENTIALS_JSON={"type":"service_account", ... }
```

- **`TELEGRAM_TOKEN`** — lo da [@BotFather](https://t.me/BotFather) al crear el bot.
- **`TELEGRAM_CHAT_ID`** — tu ID numérico de Telegram (el bot solo responde a este usuario).
- **`SPREADSHEET_ID`** — el ID que aparece en la URL del Google Sheet.
- **`GOOGLE_CREDENTIALS_JSON`** — el JSON completo de la **service account** de Google Cloud (en una sola línea). Comparte el Sheet con el email de esa service account.

> Importante: nunca subas el `.env` ni el JSON de credenciales al repositorio. Ya están en `.gitignore`.

### La hoja de Google Sheets

El bot escribe en una pestaña llamada **`Movimientos`** con estos 13 encabezados (columnas A–M):

```
Fecha | Hora | Tipo | Cuenta | Método de pago | Monto | Descripción | Observaciones | Mes | Año | Origen | Op banco | Ref
```

- **Fecha** es una fecha real (formato `dd/mm/aaaa` en la columna): se puede ordenar, filtrar por rango y usar en tablas dinámicas.
- **Observaciones** es para tus notas; el bot no depende de lo que diga.
- **Origen** (`Correo`, `Manual`, `Atajo`, `Cuadre`, `Ingreso fijo`), **Op banco** (número de operación, evita duplicados) y **Ref** (une las 2 filas de una transferencia) los llena el bot: no los edites a mano.
- Hojas creadas con el formato anterior (10 columnas, fecha como texto) se convierten una sola vez con `python src/migracion.py` (simulacro) y `--aplicar`, con el bot y el lector detenidos; antes de escribir copia la pestaña como respaldo.

> Para crear el bot, la hoja y la service account desde cero, sigue [`GUIA.md`](GUIA.md).

---

## Ejecutar en local

```bash
# 1. Clonar y entrar
git clone https://github.com/Sergio-Osorio09/gastos-bot.git
cd gastos-bot

# 2. Crear entorno virtual e instalar dependencias
python -m venv venv
# Windows:
venv\Scripts\activate
# Linux/Mac:
source venv/bin/activate
pip install -r requirements.txt

# 3. Crear el .env (copiando .env.example) y rellenar las 4 variables

# 4. Arrancar
python src/bot.py
```

Verás `Bot corriendo...` y podrás hablarle al bot por Telegram.

> Nota: solo una instancia puede hacer polling a la vez. Si el bot ya corre en un servidor, deténlo antes de arrancarlo en local o Telegram devolverá `409 Conflict`.

---

## Despliegue 24/7 (Oracle Cloud Always Free / Ubuntu)

En una VM Ubuntu:

```bash
# 1. Copiar el proyecto a la VM (scp o git clone) en, p.ej., /home/ubuntu/gastos-bot
# 2. Instalar dependencias y crear el venv
bash deploy/setup.sh

# 3. Crear el archivo .env con las 4 variables en la raíz del proyecto

# 4. Registrar el servicio systemd (corre 24/7 y se reinicia solo)
sudo bash deploy/install-service.sh
```

Gestión de los servicios:

```bash
journalctl -u gastos-bot -u gastos-email -f   # Ver logs en vivo
sudo systemctl restart gastos-bot gastos-email # Reiniciar
```

### Actualizar el código en la VM

Desde tu PC (Git Bash), con `deploy/vm.conf` completado a partir de `deploy/vm.conf.example`:

```bash
python tests/correr.py              # (opcional) correr las pruebas
bash deploy/desplegar.sh            # despliega el último commit
bash deploy/desplegar.sh --revertir # vuelve a la versión anterior
```

El script corre las pruebas, respalda la versión actual en la VM (`backups/`, guarda las 10 últimas), copia `src/`, reinicia los servicios y, si no quedan bien, restaura solo la versión anterior.

---

## Comandos

**Registrar un movimiento:** envía el monto y una descripción; el bot pregunta lo que falte con botones.
- `30 pollo a la brasa` -> eliges tipo/cuenta tocando.
- `15.50 bcp almuerzo` -> si incluyes la cuenta, se salta ese paso.
- `60 bn a bcp` -> transferencia entre tus cuentas (también con el botón *Transferencia*).

| Comando | Descripción |
|---------|-------------|
| `/hoy` | Movimientos de hoy |
| `/mes` | Dashboard del mes (ingresos, gastos, ahorro, saldo, % ahorro) |
| `/semana` | Últimos 7 días |
| `/grafico` | Gráfico visual del mes |
| `/bcp` · `/bn` · `/efectivo` | Resumen de la cuenta este mes (`/bcp DD/MM` desde una fecha) |
| `/atajo pasaje 1.50 bcp yape` · `/atajos` | Crear un atajo · botones de un toque (mensaje fijado) |
| `/saldos` · `/saldo bcp 8.30` | Saldo estimado por cuenta · cuadrar con tu saldo real |
| `/ingresos` · `/ingresos subvencion 1000 bn 1` | Ingresos fijos: ver / crear o cambiar (nombre, monto, cuenta, día) |
| `/top` · `/top 11` | Comercios donde más gastaste (este mes u otro) |
| `/suscripciones` | Cobros que se repiten cada mes y su estado |
| `/tendencia` | Gráfico de gastos de los últimos 6 meses |
| `/estado` | Si el lector de correos está funcionando |
| `/presupuesto` | Ver estado · `/presupuesto bcp 200` fijar · `/presupuesto efectivo off` quitar |
| `/ultimos` | Últimos 5 movimientos con botones de editar / borrar |
| `/editar` · `/borrar` | Editar / borrar el último movimiento (borrar una transferencia elimina sus 2 filas; las transferencias no se editan) |
| `/ayuda` | Ver la ayuda |

> Manual de uso detallado en [`MANUAL.md`](MANUAL.md).

---

## Seguridad

- El bot **solo responde al `TELEGRAM_CHAT_ID` autorizado**; ignora a cualquier otro usuario.
- Secretos (`.env`, credenciales `*.json`) están en `.gitignore` y **nunca** deben subirse al repo.

---

## Licencia

Proyecto personal. Sin licencia explícita — todos los derechos reservados por el autor.
