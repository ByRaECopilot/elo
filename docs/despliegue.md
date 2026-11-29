# Despliegue

Elo se despliega como tres contenedores con Docker Compose: el backend, el frontend estático y Caddy como
puerta de entrada con HTTPS automático. Este documento es genérico: sirve para cualquier servidor Linux con
Docker. En el repositorio hay un script de ejemplo (`deploy/deploy-hetzner.sh`) que automatiza un caso
concreto, descrito al final.

## Qué necesitas

- Un servidor con Docker y el plugin de Compose.
- Un dominio con registro DNS apuntando al servidor (Caddy lo necesita para emitir el certificado) y los
  puertos 80 y 443 abiertos.
- Una máquina desde donde construir las imágenes (puede ser el mismo servidor, o tu equipo si el servidor es
  pequeño).

## Los tres servicios

| Servicio | Imagen | Responsabilidad | Límite de memoria |
|---|---|---|---|
| `backend` | Se construye de `backend/Dockerfile` (Python 3.12 slim, uv) | API, scheduler, bot de Telegram | 384 MB |
| `frontend` | Se construye de `frontend/Dockerfile` (compila con Node 22 y sirve con nginx) | Archivos estáticos con respaldo a `index.html` | 64 MB |
| `caddy` | `caddy:2` | TLS, cabeceras, tope de cuerpo y reparto de rutas | 128 MB |

Detalles que importan:

- **Solo Caddy publica puertos.** El backend y el frontend usan `expose` y solo son alcanzables dentro de la
  red de Compose.
- **El backend corre sin privilegios** (usuario sin root) y con **un solo worker** de uvicorn: los límites
  de frecuencia, los locks y el scheduler viven en memoria. No subas `--workers`.
- **La IP real del cliente** (para el límite de frecuencia) se toma de `X-Forwarded-For` solo si la
  petición viene de la subred interna del compose, que está fijada en `docker-compose.yml`. Si cambias esa
  subred, cambia también `--forwarded-allow-ips` en el `Dockerfile` del backend.
- **El `healthcheck` del backend** consulta `/api/health`; Caddy espera a que esté sano antes de arrancar.
- Los datos viven en el volumen nombrado `apoyo-data`, montado en `/data`. Los certificados de Caddy viven
  en `caddy-data` y `caddy-config`.

## Caddy

El `Caddyfile` hace cuatro cosas:

1. Sirve el dominio de `DEMO_DOMAIN` (o `localhost`) con compresión y TLS automático.
2. Agrega `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options: DENY` y `Permissions-Policy: microphone=(self)`; y HSTS solo cuando la
   conexión ya es HTTPS.
3. Envía `/api/*` al backend con un **tope de 16 KB** para el cuerpo, que también aplica a cuerpos por
   fragmentos.
4. Envía todo lo demás al frontend.

El webhook de Telegram (`/api/telegram/webhook`) está declarado **antes** y **sin tope**: un 413 de Caddy
haría que Telegram reintente el mismo update sin fin. La aplicación autentica el secreto y descarta con 200
lo que pase de 16 KB.

## Variables de entorno

Se leen del archivo `.env` junto a `docker-compose.yml`. La plantilla comentada es `env.example.txt`; copia
a `.env`, completa los valores y limita sus permisos (`chmod 600`). **Nunca lo subas al repositorio.**

Con solo las obligatorias, la app arranca con la demo, sin LLM, sin bot y sin conexión a belo.

### Obligatorias

| Variable | Qué es |
|---|---|
| `DEMO_DOMAIN` | Dominio sin esquema. Caddy lo usa para el certificado y Compose deriva de él `PUBLIC_ORIGIN` |
| `SESSION_SALT` | Aleatoria y propia, por ejemplo `openssl rand -hex 32`. Con el valor por defecto el backend no arranca |

### Opcionales, por función

| Función | Variables |
|---|---|
| Modelo de lenguaje | `DEEPSEEK_API_KEY`, `LLM_ENABLED`, `LLM_MODEL`, `LLM_BASE_URL` (cualquier API compatible con OpenAI) |
| Telegram | `TELEGRAM_MODE` (`off`, `polling` o `webhook`), `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_WEBHOOK_SECRET`, `PUBLIC_BASE_URL` |
| Cuentas con Firebase | `FIREBASE_PROJECT_ID` (backend) y `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_AUTH_DOMAIN`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_APP_ID`, `VITE_APPLE_ENABLED` (frontend) |
| Lectura de belo | `BELO_TOKEN_KEY` |
| Mover el ahorro a una alcancía (apagado por defecto) | `VAULT_MOVES_ENABLED`, `VAULT_MOVES_SPACE_ID`, `BELO_WRITE_TOKEN_KEY`, `BELO_WRITE_TOOLS`, `VAULT_FIRST_TIME_CAP`, `VAULT_FIRST_TIME_COUNT`, `VAULT_PER_MOVE_CAP`, `VAULT_DAILY_CAP`, `VAULT_MONTHLY_CAP`, `VAULT_MOVE_CODE_WINDOW_MIN` |
| Órdenes con transferencia por belo (apagado por defecto) | `ORDERS_TRANSFER_ENABLED`, `ORDERS_TRANSFER_SPACE_ID` (vacío o `*` = cualquier espacio con su permiso guardado; un id = solo ese), `BELO_WRITE_TOKEN_KEY` (el vínculo de escritura) y, si quieres otra ruta, `APOYO_ORDERS_TRANSFER_DB_PATH` (`belo_transfers.sqlite`). `ORDERS_TRANSFER_CAP_MINOR` (opcional; centavos de USDT, entero mayor que 0): tope por operación y por 24 h de cada espacio. **Sin la variable no hay tope.** Cada transferencia exige además la aceptación escrita de la persona. Cambiar la variable exige reiniciar el backend |
| Cambio de moneda por belo (apagado por defecto) | `ORDERS_SWAP_ENABLED`, `ORDERS_SWAP_SPACE_ID` (el mismo valor que `ORDERS_TRANSFER_SPACE_ID`), `BELO_WRITE_TOKEN_KEY`. Comparte el registro `belo_transfers.sqlite` con las transferencias; su tope es propio y fijo en el código: 1 USDT por operación y por día (por espacio, contando solo cambios) |
| Bolsa para Elo | `BAG_REPORT_HOUR` (hora local desde la que sale el reporte de la mañana por Telegram; 8 por defecto). La hora de la noche la fija cada persona en su plan (03:00 por defecto) |
| Aviso de faltante | `SHORTFALL_NOTICE_DAYS` (días antes del pago en que avisa por Telegram; 3 por defecto) |
| Operación | `APP_ENV`, `SCHEDULER_ENABLED`, `SESSION_RATE_PER_HOUR`, `DEMO_CLOCK_START`, `KILL_SWITCH_FILE`, `HTTP_PORT`, `HTTPS_PORT` |

Notas:

- Las variables `VITE_*` se **incrustan al compilar** la imagen del frontend: tras cambiarlas hay que
  reconstruirla. La configuración web de Firebase es pública por diseño; no es un secreto.
- Compose fija por su cuenta `APP_ENV=prod` y `PUBLIC_ORIGIN=https://$DEMO_DOMAIN` para el backend, y el
  `Dockerfile` fija `APOYO_DATA_DIR=/data`.
- Con `TELEGRAM_MODE=webhook`, `PUBLIC_BASE_URL` debe empezar con `https://` y `TELEGRAM_WEBHOOK_SECRET`
  debe tener de 1 a 256 caracteres de `A-Za-z0-9_-`. Si falta algo, el backend no arranca.
- Otras variables que reconoce el backend: `APOYO_DATA_DIR`, `APOYO_DB_PATH`, `APOYO_SIM_DB_PATH`,
  `APOYO_BELO_LINK_DB_PATH`, `APOYO_BELO_MOVES_DB_PATH`, `APOYO_SHORTFALL_DB_PATH`, `APOYO_BAG_DB_PATH`, `APOYO_ASSISTANT_DB_PATH`, `PRICE_STATIC_FALLBACK` y `COOKIE_SECURE` (esta última solo en `dev`).
- Los secretos son: `SESSION_SALT`, la clave del LLM, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`
  y `BELO_TOKEN_KEY` (más `BELO_WRITE_TOKEN_KEY` si prendes la fase 2). Guárdalos en un gestor de secretos
  y no los pegues en tickets ni en el historial de comandos.

## Primer despliegue

```bash
git clone <url-del-repositorio> elo && cd elo
cp env.example.txt .env && chmod 600 .env     # completa los valores
docker compose up -d --build
docker compose ps
curl -s https://<tu-dominio>/api/health        # {"status":"ok"}
```

Si el servidor tiene poca memoria, no compiles en él: construye las imágenes en otra máquina, súbelas con
`docker save` y `docker load`, y levanta con `docker compose up -d --no-build`.

## Actualizar

```bash
git pull
docker compose up -d --build
```

Los datos del volumen no se tocan al redeplegar. **Excepción:** si la versión nueva cambia el esquema del
registro, el backend no arrancará en producción hasta que lo recrees; ver [datos.md](datos.md).

## Verificar

```bash
docker compose ps
docker compose exec -T backend python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health').read().decode())"
curl -s https://<tu-dominio>/api/v1/health                                   # público: solo {"status":"ok"}
curl -s -H "X-Health-Token: $HEALTH_TOKEN" https://<tu-dominio>/api/v1/health # con el detalle
docker compose logs --tail=100 -f backend      # también caddy y frontend
```

`HEALTH_TOKEN` (opcional, en `.env`) es el token de operador del detalle; sin él, el detalle solo se ve con la llamada
directa desde el contenedor. El sondeo del host (`elo-healthcheck.sh`) solo mira el código 200 y no necesita el token.
En el detalle de `/api/v1/health` revisa que `db` esté bien, que `llm` y `telegram` estén en `ok` si los activaste, y que
`provider` sea el esperado.

## Respaldo

Todo el estado está en hasta cuatro archivos SQLite del volumen `/data` (el de movimientos reales solo existe si prendiste la fase 2), en modo WAL. No copies los archivos con
`cp` mientras el servicio escribe: usa la API de respaldo de SQLite, que genera una copia consistente.

```bash
docker compose exec -T backend python - <<'PY'
import sqlite3, os
os.makedirs("/tmp/respaldo", exist_ok=True)
for name in ("apoyo", "sim_belo", "belo_link", "belo_moves"):
    src_path = f"/data/{name}.sqlite"
    if not os.path.exists(src_path):
        continue
    dst = sqlite3.connect(f"/tmp/respaldo/{name}.sqlite")
    sqlite3.connect(src_path).backup(dst)
    dst.close()
PY
docker compose cp backend:/tmp/respaldo ./respaldo-$(date +%F)
docker compose exec -T backend rm -rf /tmp/respaldo
```

Guarda la copia fuera del servidor y **cifrada**: contiene tokens (cifrados con tu `BELO_TOKEN_KEY`, pero esa
llave no va en el respaldo) y datos de las personas. Para restaurar, detén el backend, reemplaza los archivos
dentro del volumen y vuelve a arrancar. Prueba la restauración antes de necesitarla.

Respalda también tu `.env` y, sobre todo, `BELO_TOKEN_KEY` (y `BELO_WRITE_TOKEN_KEY`, si la usas): sin ellas,
los vínculos con belo guardados no se pueden leer.

## Revertir

- **Imágenes:** antes de actualizar, etiqueta las actuales (`docker tag elo-backend:latest
  elo-backend:prev`, y lo mismo con el frontend). Para volver atrás, devuelve la etiqueta a `latest` y
  `docker compose up -d --no-build`.
- **Sin etiquetas:** vuelve al commit anterior y reconstruye.
- **Datos:** el volumen no se toca al redeplegar. Si la versión nueva ya migró algo a mano, restaura el
  respaldo de antes de actualizar.

## Kill switch

Para detener **todo movimiento de dinero** de inmediato, sin reiniciar nada, crea el archivo del interruptor
dentro del contenedor del backend:

```bash
docker compose exec -T backend touch /data/KILL_SWITCH      # detiene
docker compose exec -T backend rm /data/KILL_SWITCH          # reactiva
```

La ruta sale de `KILL_SWITCH_FILE`. El panel muestra que el operador detuvo los movimientos y las
aprobaciones responden 409 mientras exista.

## Telegram

Arranca con `TELEGRAM_MODE=off`, o con `polling` si quieres probar sin un dominio público. Para producción,
`webhook`:

1. Define `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `PUBLIC_BASE_URL` (con `https://`) y
   `TELEGRAM_MODE=webhook` en el `.env`.
2. Recrea el backend: `docker compose up -d --force-recreate backend`. Al arrancar registra el webhook
   solo.
3. Asegúrate de que ningún otro proceso haga polling con el mismo bot: Telegram solo admite un consumidor.

Para volver a apagarlo, `TELEGRAM_MODE=off` y recrea el backend.

## Convivir con otros servicios en el mismo servidor

- Elo usa su propio proyecto de Compose (`name: elo`), su propia red y sus propios volúmenes.
- Solo un proceso puede enlazar los puertos 80 y 443. Si el servidor ya tiene otro proxy, ponlo delante y
  apunta a Caddy, o cambia `HTTP_PORT` y `HTTPS_PORT`.
- No uses `docker system prune` ni `docker compose down` fuera del directorio de Elo en un host compartido.
- Para cerrar la entrada pública sin tocar el resto: `docker compose stop caddy`.

## El script de ejemplo

`deploy/deploy-hetzner.sh` automatiza un despliegue concreto: construye las imágenes en tu máquina, las sube
por SSH, escribe el `.env` en el servidor con permisos `600`, copia `docker-compose.yml` y `Caddyfile`, y
levanta con `--no-build`. Es útil como referencia, pero está escrito para ese flujo.

```bash
ELO_SSH_HOST=usuario@host SEC=/ruta/a/tus/secretos bash deploy/deploy-hetzner.sh [dominio]
```

- `ELO_SSH_HOST` y `SEC` son obligatorias; el dominio es el argumento opcional.
- `SEC` es una carpeta con un archivo por secreto. El script genera y conserva los que faltan (sal de sesión
  y secreto del webhook), conserva el `TELEGRAM_MODE` que ya haya en el servidor y no imprime ningún valor.
- En Windows con Git Bash, no nombres una variable `TMP` (Docker la toma como directorio temporal) y guarda
  `docker save` a un archivo, no a un pipe.

`deploy/deploy.sh` es un script más simple: clona el repositorio en el servidor, escribe solo `DEMO_DOMAIN`,
`SESSION_SALT` y la clave del LLM, y compila allí mismo. No configura Telegram ni la lectura de belo (esas
variables las agregas tú al `.env`) y solo conviene si el servidor tiene memoria de sobra.
