# Desarrollo local

Con esto levantas Elo en tu máquina, corres los tests y pruebas el stack completo con Docker.

## Requisitos

- **Python 3.12** y [uv](https://docs.astral.sh/uv/).
- **Node 22** o superior, con npm.
- **Docker** con Compose, solo si quieres probar el stack igual que en producción.

No necesitas ninguna clave para desarrollar: sin variables opcionales la app arranca con la demo, sin LLM,
sin bot de Telegram y sin conexión a belo.

## Puertos

| Servicio | Puerto |
|---|---|
| Backend (uvicorn) | 8000 |
| Frontend de desarrollo (Vite) | 5173 |
| Caddy, en el stack completo | 80 y 443 (se cambian con `HTTP_PORT` y `HTTPS_PORT`) |

## Backend

```bash
cd backend
uv sync                                       # crea .venv con las dependencias y las de desarrollo
APP_ENV=dev uv run uvicorn apoyo.main:app --port 8000
```

`APP_ENV=dev` es obligatorio en local. El valor por defecto es `prod`, y en producción el backend se niega a
arrancar sin una `SESSION_SALT` propia. En modo `dev`:

- la cookie de sesión no exige `Secure`, y se llama `apoyo_sid`;
- los orígenes permitidos para los `POST` son `http://localhost:5173`, `http://127.0.0.1:5173`,
  `http://localhost` y `http://localhost:8000`;
- los archivos de datos se crean en `./data`;
- si el esquema del registro cambió, los archivos viejos se apartan solos como `*.old-<huella>-<fecha>.sqlite`
  y se crean nuevos.

En PowerShell, define la variable antes: `$env:APP_ENV = "dev"`.

Comprueba que está vivo:

```bash
curl http://127.0.0.1:8000/api/health      # {"status":"ok"}
curl http://127.0.0.1:8000/api/v1/health   # en local (sin proxy) trae el detalle: base, feed de precios, LLM y Telegram
```

## Frontend

```bash
cd frontend
npm ci            # instala exactamente lo que dicta package-lock.json
npm run dev
```

Abre `http://localhost:5173` y entra con **«Entrar a la demo de Lucía»**. Vite reenvía `/api` al backend en
`127.0.0.1:8000`; si tu backend corre en otro puerto, arranca Vite con
`API_PROXY_TARGET=http://127.0.0.1:<puerto>`.

Para validar el frontend antes de subir cambios:

```bash
npm run build     # chequeo de tipos con tsc y compilación de producción
```

No hay un linter ni una suite de tests de interfaz: la validación es la compilación con TypeScript estricto.

### Probar desde el celular

La PWA y las cookies seguras piden HTTPS. Para abrir tu servidor local en un teléfono puedes usar un túnel
rápido, por ejemplo `cloudflared tunnel --url http://127.0.0.1:5173`. Vite ya permite los dominios
`*.trycloudflare.com` y su proxy ajusta el `Origin` para que pase la protección anti-CSRF del backend. Si
cambias `vite.config.ts` o las dependencias, reinicia Vite por completo; el reinicio en caliente puede
fallar.

## Tests del backend

```bash
cd backend
uv run pytest -q
```

Son más de 1.000 pruebas automáticas y corren en un par de minutos. No necesitan red, claves ni servicios externos: los
fixtures de `backend/tests/conftest.py` arman una aplicación completa con relojes falsos, un LLM falso,
cotizaciones fijas y bases temporales. Cubren:

- planificador, política y cortes (incluido el calendario y el scheduler);
- el guardián, la concurrencia y el registro append-only;
- el bot de Telegram, la palabra secreta y los gastos;
- autenticación y seguridad de la API;
- el vínculo con belo, la herramienta de operador y el modo propuesta sobre datos reales;
- mover el ahorro a una alcancía (política, servicio, API y firmante), siempre contra un adaptador falso;
- las fronteras entre módulos (`test_import_boundaries.py`).

Para correr uno solo: `uv run pytest tests/test_scheduler.py -q`. Para filtrar por nombre:
`uv run pytest -k verificacion -q`.

## Telegram y el modelo en local

Para probar el bot y el LLM necesitas tus propias claves; guárdalas fuera del repositorio.

```bash
export APP_ENV=dev
export TELEGRAM_MODE=polling
export TELEGRAM_BOT_TOKEN=...          # el de tu bot de prueba
export TELEGRAM_BOT_USERNAME=...       # sin la arroba
export LLM_ENABLED=1
export DEEPSEEK_API_KEY=...            # o la clave del proveedor compatible con OpenAI que uses
```

- Solo un proceso puede hacer polling con un mismo bot; si hay otro, Telegram responde 409.
- Cambia de proveedor del modelo con `LLM_BASE_URL` y `LLM_MODEL`.
- `DEMO_CLOCK_START` (ISO-8601 con zona) fija el reloj de la demo, útil para que las cifras del guion no
  dependan del día en que corres la demo.
- Con `/api/v1/health` verás `llm` y `telegram` en `ok` cuando todo esté conectado.

## Stack completo con Docker

Igual que producción: backend, frontend con nginx y Caddy.

```bash
cp env.example.txt .env     # completa DEMO_DOMAIN y SESSION_SALT; nunca subas este archivo
docker compose up -d --build
curl -k https://localhost/api/health
```

- `DEMO_DOMAIN=localhost` hace que Caddy use su autoridad certificadora interna; el navegador avisará de un
  certificado no confiable (es lo esperado) y con `curl` usas `-k`.
- Si los puertos 80 y 443 están ocupados, define `HTTP_PORT` y `HTTPS_PORT` en el `.env`.
- Valida la sintaxis sin levantar nada con `docker compose config -q`.

## Cambios de esquema

Cada cambio en `backend/apoyo/ledger/schema.py` mueve la huella del esquema. En `dev`, el registro anterior
se aparta solo. Si trabajas con datos que quieres conservar, respáldalos antes. Más contexto en
[datos.md](datos.md).

## Problemas frecuentes

| Síntoma | Causa y solución |
|---|---|
| El backend no arranca con `SESSION_SALT falta…` | Falta `APP_ENV=dev` (o una sal propia en producción) |
| Un `POST` devuelve `403 CSRF_FAILED` | El `Origin` de la petición no está permitido. En local usa `http://localhost:5173`, no la IP |
| Telegram responde 409 | Hay otro proceso haciendo polling con el mismo bot |
| El backend no arranca por «el registro no coincide con el esquema» | Estás en producción con un registro de otra versión; revisa [datos.md](datos.md) |
| `npm run build` falla con errores de tipos | Corre `npm ci` para alinear las dependencias con el lockfile |
