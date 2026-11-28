# Elo — El agente que administra tu belo

[![CI](https://github.com/ByRaECopilot/elo/actions/workflows/ci.yml/badge.svg)](https://github.com/ByRaECopilot/elo/actions/workflows/ci.yml)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-blue.svg)](LICENSE)

Elo es un agente que reparte lo que cobras en belo según un plan que firmas una sola vez.
Cada corte paga tus cuentas, apoya a tu familia, aparta tu reserva y ahorra lo que sobra.
Cuando algo pasa el límite que fijaste, Elo no lo mueve sin ti: te avisa por Telegram.

**Tú decides.**

Proyecto para el reto «Banca agéntica» de belo (Hackathon 30X).

## Demo

- **App:** https://elo.raulvergara.com → botón **«Entrar a la demo de Lucía»**.
  Cada visitante recibe su propio espacio aislado, con Lucía ya sembrada y datos simulados: lo que hagas
  no afecta a nadie más.
- **Bot de Telegram:** [@EloAgent_bot](https://t.me/EloAgent_bot), en producción con webhook. Se vincula
  desde la tarjeta «Conectar Telegram» del Panel (link de invitación o QR).
- También puedes entrar con tu cuenta (Google o correo y contraseña, vía Firebase Auth): tu espacio nace
  vacío, sin Lucía.

## El problema

Lucía es argentina, trabaja como freelance en Lima y cobra en dólares en belo. Cada mes hace lo mismo a
mano: paga sus cuentas, le manda algo a su mamá, aparta una reserva y, si sobra, ahorra. Casi siempre algo
se le olvida, o el dinero se va antes de tiempo.

## La solución

1. **Plan firmado una vez.** Lucía cuenta su plan en lenguaje natural («Cuéntame tu plan», o escribiéndole
   al bot, o dictándolo con el micrófono del navegador) y Elo arma un borrador: sus pagos, a quién apoya, su reserva, su ahorro, los topes y el día y la
   hora de cada corte. Ella lo revisa y lo firma en el panel. Elo nunca firma por ella.
2. **Reparto en cortes.** En cada corte, Elo reparte lo cobrado en orden: **pagos → tu equipo → familia →
   reserva → ahorro**. El ahorro se aparta para su meta; la reserva se queda en su cuenta para imprevistos. En la
   demo, «Simular corte en 10 s» lo muestra en vivo.
3. **Aviso con Aprobar / No enviar.** Si un envío pasa el umbral que ella fijó, queda en espera: el bot le
   manda el aviso con dos botones, **Aprobar** y **No enviar**, y también puede decidir desde la web. Si
   nadie decide a tiempo, la aprobación vence y no se mueve nada.
4. **Tu equipo.** Si Lucía contrata a otros freelancers para un proyecto grande (por ejemplo, un diseñador en
   India), hoy les paga por banco, con una transferencia internacional por cada uno. En la cascada del corte
   hay un paso «Tu equipo»: cuando cobra el proyecto, Elo propone pagarle a cada colaborador en dólares
   digitales, por belo, en vez del banco. Va antes que el apoyo familiar (pagar el trabajo ya hecho antes que lo
   voluntario) y con las mismas guardas: destino registrado con palabra secreta, tope por movimiento y OK sobre
   el umbral. En una cuenta propia con belo real, el pago al equipo es solo una propuesta: Elo no mueve dinero
   en tu belo.
5. **Palabra secreta del destinatario.** Cada cuenta nueva de un familiar queda retenida hasta que el
   destinatario confirma, por Telegram, la palabra que acordaron por llamada. Así nadie desvía el apoyo
   cambiando una cuenta. La palabra se guarda solo como hash (scrypt) y nunca llega al modelo de lenguaje.
6. **«Tu mes, en simple».** Cuánto entró, a dónde fue y cuánto le queda libre. Sus compras con la tarjeta
   de belo aparecen solas, categorizadas por el agente; si una no se reconoce, Elo pregunta. En una cuenta
   propia con tu belo vinculado, lo que cobras y gastas de verdad alimenta este resumen.

7. **Aviso de faltante.** Antes de cada corte, Elo revisa si lo que tienes libre alcanza para los pagos que
   vencen antes de tu próximo cobro esperado. Si no, te lo dice con anticipación: «Tu alquiler vence el 5 y tu
   cobro esperado llega el 8: te faltarían USD 480,00», en una tarjeta del Panel y por Telegram (una sola vez
   por faltante, 3 días antes del pago por defecto). Y te propone salidas: usar tu reserva si alcanza, pedirle
   al cliente que adelante el pago o mover la fecha del corte. Son solo propuestas y texto: Elo no mueve nada
   sin tu OK. Sin fechas de cobro esperadas no avisa nada: no las inventa. En la demo, «Simular cobro atrasado»
   lo muestra en vivo.

Comandos del bot para quien usa el espacio: `/plan`, `/corte`, `/mes` y `/ayuda`.

## Cómo es agéntico y seguro

Elo separa dos trabajos que no deben mezclarse:

- **El LLM interpreta.** Convierte el texto libre en un borrador de plan, clasifica los mensajes del bot,
  categoriza gastos y redacta explicaciones. Su salida se valida contra un esquema; nunca recibe ni
  devuelve ids de destinos, y no ajusta montos.
- **Un guardián determinista decide el dinero.** El planificador es código puro (sin E/S, sin reloj, sin
  `float`) que calcula montos y orden. Antes de cada movimiento, la política evalúa todas las reglas y se
  queda con el peor resultado (`blocked` > `needs_approval` > `auto`): destino registrado y verificado,
  tope por movimiento, tope mensual de apoyo sobre el ingreso, saldo suficiente después de los pagos
  propios, cotización disponible, umbral de aprobación, pausa del agente y **kill switch** global.
- **Dinero exacto.** Montos en enteros de unidad mínima y cotizaciones en `Decimal`; **nunca `float`**.
  Los montos que llegan de belo se leen como `Decimal` desde el JSON. El frontend no formatea ni redondea
  dinero: pinta lo que manda el backend.
- **Defensas de la web.** Cookie de sesión, CSRF por encabezado y verificación de `Origin`, cuerpos de
  hasta 16 KB, límites de frecuencia y un 404 (nunca 403) para recursos de otro espacio.

Si el LLM no está disponible, la app sigue funcionando: el bot cae a reglas sin red y el reparto no
depende del modelo.

Prueba de seguridad ofensiva: 9 hallazgos, 9 corregidos ([detalle](docs/pentest.md)).

## Integración con belo (MCP)

Lo que funciona hoy y lo que no, sin adornos:

- **Lectura real.** Elo se conecta por OAuth (PKCE y registro dinámico de cliente) al MCP de belo en
  `https://b2b.belo.app/mcp` y usa las **8 herramientas de lectura**: saldos, movimientos, detalle de un
  movimiento, alcancías, rendimiento de cada alcancía, contactos, detalle de un contacto y direcciones de
  depósito. La lista está cerrada en el código y todo es solo lectura (ver la
  [tabla herramienta por herramienta](docs/integracion-belo-mcp.md#scopes-y-herramientas-de-lectura)):
  **8 de 8 herramientas de lectura del MCP verificadas con una cuenta real (28-nov)**, en producción, con la
  cuenta del autor. Contactos y direcciones de depósito piden permisos nuevos (`contacts:read`, `deposits:read`): un
  vínculo anterior debe **reconectarse**. **Belo no concede permisos de escritura a apps de terceros:** se pidió
  `vaults:write` y se concedió solo `vaults:read` (28 de noviembre), así que mover dinero queda apagado; el
  detalle está en [feedback-mcp-belo.md](docs/feedback-mcp-belo.md#hallazgo-añadido-28-nov-2026-1305-la-escritura-no-se-concede-a-apps-de-terceros). Se ve en el Panel («Tu belo»,
  «Cobra en belo», rendimiento real), al registrar una persona («Elegir de mis contactos de belo») y en
  Actividad, solo para cuentas propias (no en la demo).
- **Feedback para belo sobre el MCP.** Lo que funcionó y lo que más nos frenó al integrarlo, con evidencia:
  [Feedback para belo sobre el MCP](docs/feedback-mcp-belo.md).
- **«Tu mes con tu belo real» (modo propuesta).** En una cuenta propia con belo vinculado, tus cobros y
  gastos reales alimentan el corte y «Tu mes». El corte reparte sobre esos datos, pero **no mueve dinero**:
  cada línea queda como *propuesta* (vale hasta que termina el mes) y las pantallas lo rotulan así. La
  demo de Lucía sigue siendo simulada.
- **Mover el ahorro a una alcancía: construido y apagado; nunca corrió contra belo.** La fase 2 permite
  llevar el ahorro de un corte a una alcancía propia tuya en USDT o USDC, con tu doble confirmación y el
  código que belo manda a tu correo. Está **apagada por defecto** (`VAULT_MOVES_ENABLED=0`), lleva guardas
  duras (lista blanca de herramientas con hash del esquema, permisos mínimos, topes, primera vez de 1.00,
  nunca reintenta una escritura, lo incierto cuenta como gastado, llave aparte, conciliación). Está
  **construida y probada con un adaptador simulado; nunca corrió contra belo, porque belo no concede escritura a apps de terceros (se pidió `vaults:write` y se concedió solo `vaults:read`)**. Elo no ha movido dinero real. Detalle en
  [integración con belo](docs/integracion-belo-mcp.md) y [seguridad](docs/seguridad.md).
- **La conexión web espera a belo.** Para el flujo desde el navegador, belo debe agregar nuestro dominio a
  su lista de redirects permitidos; mientras tanto responde `invalid_redirect_uri` y la app lo muestra como
  «sitio no habilitado». Por ahora la cuenta se vincula **por operador**, con un cliente OAuth en loopback
  (`deploy/belo-link-local.py`); los tokens se guardan cifrados (Fernet) en el servidor y nunca se
  imprimen. Cuando belo habilite el dominio, el flujo web funciona sin cambios.
- **Mover dinero pide al usuario.** En belo, toda operación que mueve dinero exige un código que llega por
  correo a la persona. Elo no lo esquiva ni lo ve: el agente propone y ordena, **tú decides**.
- **La demo de Lucía usa un simulador** de belo (cobros, cuentas, compras con tarjeta), detrás del mismo
  puerto que el adaptador real.

## Arquitectura

```
 Navegador (React PWA)        Telegram (@EloAgent_bot)
          │                            │
          ▼                            ▼
       Caddy (HTTPS) ──► Backend FastAPI ──► LLM (interpreta: borrador, clasificación, categorías)
                              │
                              ▼
                 Planificador puro ──► Guardián / política ──► Ejecutor
                              │                                   │
                              ▼                                   ▼
                     Registro SQLite                Puerto belo: simulador (demo)
                     (append-only)                  o MCP de belo (lectura; escritura apagada)
```

Carpetas principales:

| Carpeta | Qué hay |
|---|---|
| `backend/apoyo/planner` | reparto del corte: orden de cubos, topes, reserva y ahorro |
| `backend/apoyo/policy` · `guardian` | reglas del dinero, aprobaciones y su vencimiento |
| `backend/apoyo/cuts` · `scheduler` | cortes programados por día y hora |
| `backend/apoyo/agent` · `llm` | uso del LLM (cliente compatible con OpenAI; por defecto DeepSeek) |
| `backend/apoyo/telegram` | bot (webhook o polling), invitaciones y avisos |
| `backend/apoyo/verification` | palabra secreta del destinatario |
| `backend/apoyo/belo` | simulador, cliente MCP de solo lectura, datos reales y propuestas, y CLI de operador |
| `backend/apoyo/vault_contract` | tipos y puerto que la API conoce para mover el ahorro (sin E/S ni llaves) |
| `backend/apoyo/vault_moves` | servicio de movimientos a una alcancía: política, registro propio, doble firma y conciliación |
| `backend/apoyo/belo_write` | el firmante: único camino de escritura hacia belo, aislado por tests de imports |
| `backend/apoyo/expenses` | gastos con la tarjeta y su categoría |
| `backend/apoyo/shortfall` | aviso de faltante: junta los insumos del cálculo (`domain/shortfall.py`, puro) y avisa por el panel y Telegram |
| `backend/apoyo/auth` | verificación de ID tokens de Firebase |
| `backend/tests` | suite de pytest |
| `frontend/src` | React + Vite + TypeScript + Tailwind, PWA instalable |
| `deploy/` | scripts de despliegue y del vínculo con belo por operador |
| `docker-compose.yml` · `Caddyfile` | stack de producción: backend, frontend (nginx) y Caddy |

## Correr en local

Requisitos: Python 3.12 con [uv](https://docs.astral.sh/uv/) y Node 22 o superior.

```bash
# backend (puerto 8000)
cd backend
uv venv --python 3.12 .venv
uv pip install -p .venv -e .
APP_ENV=dev .venv/bin/python -m uvicorn apoyo.main:app --port 8000   # en Windows: .venv/Scripts/python

# frontend (puerto 5173; Vite reenvía /api al backend)
cd frontend
npm install
npm run dev
```

Abre http://localhost:5173 y entra a la demo. `APP_ENV=dev` es necesario en local: el modo por defecto es
producción y exige `SESSION_SALT`. Comprobación: `curl http://127.0.0.1:8000/api/health`.

Stack completo, igual que producción (Docker + Caddy):

```bash
cp env.example.txt .env    # completa los valores; nunca los subas al repo
docker compose up -d --build
```

### Despliegue

`deploy/deploy-hetzner.sh` construye las imágenes en tu máquina, las sube por SSH y levanta el stack en el
servidor. El host y la carpeta de secretos son obligatorios:

```bash
ELO_SSH_HOST=usuario@host SEC=/ruta/a/tus/secretos bash deploy/deploy-hetzner.sh [dominio]
```

La carpeta `SEC` contiene un archivo por secreto (token de Telegram, clave del LLM, configuración web de
Firebase, clave de cifrado de belo); el script genera el resto y no imprime ningún valor. Para vincular una
cuenta belo por operador: `ELO_SSH_HOST=usuario@host uv run --with httpx python deploy/belo-link-local.py
--space-id <id>`.

### Variables de entorno

Solo nombres; la plantilla comentada está en `env.example.txt`. Sin variables opcionales, la app arranca
con la demo, sin LLM, sin bot y sin conexión a belo.

- **Producción:** `DEMO_DOMAIN`, `SESSION_SALT`.
- **LLM:** `DEEPSEEK_API_KEY`, `LLM_ENABLED`, `LLM_MODEL`, `LLM_BASE_URL`.
- **Telegram:** `TELEGRAM_MODE` (`off`, `polling` o `webhook`), `TELEGRAM_BOT_TOKEN`,
  `TELEGRAM_BOT_USERNAME`, `TELEGRAM_WEBHOOK_SECRET`, `PUBLIC_BASE_URL`.
- **Cuentas (Firebase Auth):** `FIREBASE_PROJECT_ID`, `VITE_FIREBASE_API_KEY`,
  `VITE_FIREBASE_AUTH_DOMAIN`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_APP_ID`, `VITE_APPLE_ENABLED`.
- **belo (lectura):** `BELO_TOKEN_KEY`.
- **Mover el ahorro a una alcancía (apagado por defecto):** `VAULT_MOVES_ENABLED`, `VAULT_MOVES_SPACE_ID`,
  `BELO_WRITE_TOKEN_KEY`, `BELO_WRITE_TOOLS`, `VAULT_FIRST_TIME_CAP`, `VAULT_FIRST_TIME_COUNT`,
  `VAULT_PER_MOVE_CAP`, `VAULT_DAILY_CAP`, `VAULT_MONTHLY_CAP`, `VAULT_MOVE_CODE_WINDOW_MIN`.
- **Operación:** `APP_ENV`, `SCHEDULER_ENABLED`, `SESSION_RATE_PER_HOUR`, `DEMO_CLOCK_START`,
  `KILL_SWITCH_FILE`, `HTTP_PORT`, `HTTPS_PORT`.

### Tests

```bash
cd backend
uv run pytest
```

Más de 1.000 pruebas automáticas: planificador y política, cortes y scheduler, guardián y concurrencia, bot de Telegram, palabra
secreta, gastos, autenticación, seguridad de la API, vínculo con belo, modo propuesta, movimientos a una
alcancía (contra un adaptador falso) y fronteras entre módulos.
El frontend se valida con `npm run build` (incluye el chequeo de tipos de TypeScript).

## Documentación

La carpeta [`docs/`](docs/README.md) explica cómo está construido Elo para que puedas entenderlo, correrlo y
continuarlo:

| Documento | Contenido |
|---|---|
| [Arquitectura](docs/arquitectura.md) | Componentes, fronteras entre módulos y el recorrido de un corte de punta a punta |
| [API](docs/api.md) | Endpoints, sesión, CSRF y errores |
| [Datos](docs/datos.md) | Esquema, registro append-only y manejo del dinero |
| [Seguridad](docs/seguridad.md) | Guardián, topes, kill switch, palabra secreta, OAuth, guardas de la escritura en belo y límites de frecuencia |
| [Prueba de seguridad ofensiva](docs/pentest.md) | Qué se probó, los hallazgos por gravedad y su estado, y lo que resistió |
| [Integración con belo (MCP)](docs/integracion-belo-mcp.md) | Lectura real, modo propuesta, mover el ahorro a una alcancía (apagado), vínculo por operador y el código por correo |
| [Desarrollo local](docs/desarrollo-local.md) | Levantar el proyecto y correr los tests |
| [Despliegue](docs/despliegue.md) | Variables, Docker + Caddy, respaldo y reversión |
| [Decisiones](docs/decisiones.md) | Las decisiones clave y su porqué |
| [Diseño](docs/diseno.md) | Tokens visuales y pantallas |

Si quieres aportar, empieza por [CONTRIBUTING.md](CONTRIBUTING.md).

## Propuesta a belo: un piloto de 30 días

- **Qué:** 50 freelancers que cobran en dólares usan Elo durante 30 días sobre su belo real, en **modo propuesta y solo lectura**: Elo lee sus cobros, saldos y alcancías, y propone el reparto de cada corte; nada se mueve sin ellos.
- **Qué se mide:** el **% de cada cobro que sigue en belo a fin de mes** (en saldo o en alcancías) frente al mes anterior.
- **Por qué le conviene a belo:** el ingreso se queda dentro de belo, el ahorro vive en sus alcancías y, cuando el MCP tenga transferencias, cada apoyo en pesos pasaría por su cambio. Para el usuario es gratis.
- **Qué hace falta para arrancar:** solo que belo habilite el dominio para el OAuth web. La escritura y las transferencias quedan para una segunda fase, si el piloto muestra que el dinero se queda.

## Lo que viene

- **Probar la fase 2 contra belo real:** hoy mover a una alcancía (fase 2) está construido y probado con un adaptador simulado; nunca corrió contra belo, porque belo no concede escritura a apps de terceros (se pidió `vaults:write` y se concedió solo `vaults:read`) (ver
  [feedback-mcp-belo.md](docs/feedback-mcp-belo.md)). Si la concede, el siguiente paso es listar las herramientas reales de belo, fijar su hash y hacer
  la primera operación de 1.00 con tu confirmación y el código del correo.
- **Que Elo elija el instrumento del ahorro:** comparar las alcancías y rendimientos de belo y proponer
  dónde poner el ahorro de cada corte.
- **Mover más que el ahorro:** los pagos y el apoyo siguen siendo propuestas sobre datos reales; ejecutarlos
  en belo exigiría una decisión de diseño propia y las mismas guardas.

## Créditos

Construido por Raúl Vergara con un equipo de agentes de IA (Claude Code). El diseño parte de trabajo
previo propio del autor.

## Licencia

MIT. Consulta el archivo [LICENSE](LICENSE).
