# API

La API es REST con JSON, vive bajo `/api/v1` y comparte origen con el frontend, así que **no hay CORS**.
La única ruta fuera de ese prefijo con lógica propia es el webhook de Telegram. Este documento resume lo
que necesitas para consumirla; los tipos exactos están en `frontend/src/api/types.ts`, que se mantiene en
espejo con los modelos del backend.

## Convenciones

- **Nombres** en `snake_case` en ambos lados; no hay capa de mapeo.
- **Dinero:** siempre un objeto `Money`:

  ```json
  { "amount_minor": 120000, "currency": "USD", "display": "USD 1.200,00" }
  ```

  `amount_minor` es un entero en la unidad mínima de la moneda y sirve para ordenar y comparar. Para
  mostrar, usa `display`: ya viene con formato es-AR y dos decimales truncados. El frontend no redondea ni
  convierte. Las cripto (USDT, USDC) se muestran como `USD`. Los montos que vienen de belo en la tarjeta
  «Tu belo» son **cadenas decimales**, nunca números de coma flotante.
- **Fechas:** ISO-8601 en UTC con `Z`. Donde la pantalla necesita hora local hay un campo `*_local` ya
  formateado en la zona del espacio.
- **Identificadores:** UUID v4 en hexadecimal.
- **Cuerpos:** máximo 16 KB. Los modelos de entrada rechazan campos desconocidos (422).

## Sesión, cookies y CSRF

Cada visitante trabaja dentro de un **espacio** aislado. Hay dos clases:

| Clase | Cómo se obtiene | Qué contiene |
|---|---|---|
| `demo` | `POST /session` | Un espacio nuevo con la persona de ejemplo ya sembrada y dinero simulado |
| `owner` | `POST /session/firebase` con un ID token de Firebase | Un espacio propio, vacío en el primer ingreso; el mismo en los siguientes, desde cualquier dispositivo |

Reglas:

1. La sesión viaja en una cookie `HttpOnly` y `SameSite=Strict`. En producción se llama
   `__Host-apoyo_sid` (y exige `Secure`); en desarrollo, `apoyo_sid`. Dura 12 horas.
2. Todo `GET` exige la cookie.
3. Todo `POST` de `/api/v1` exige además:
   - el encabezado `X-CSRF-Token`, que sale de `POST /session`, de `POST /session/firebase` o de
     `GET /session`. Se deriva con HMAC del token de sesión, así que no se guarda aparte;
   - un `Origin` (o, si falta, el origen del `Referer`) que esté en `PUBLIC_ORIGIN`. Si la variable está
     vacía en producción, **todo POST falla cerrado**.
4. Excepciones, porque todavía no hay sesión: `POST /session`, `POST /session/firebase` y
   `POST /session/logout` solo comprueban el `Origin`.
5. `POST /api/telegram/webhook` no usa cookie ni CSRF: lo autentica el secreto del encabezado
   `X-Telegram-Bot-Api-Secret-Token`.

`POST /session/logout` solo borra la cookie del navegador. Las sesiones son filas del registro y caducan
solas, así que una cookie ya copiada sigue siendo válida hasta entonces (riesgo aceptado y documentado en
[seguridad.md](seguridad.md)).

Un recurso de otro espacio **responde 404**, nunca 403, para no revelar que existe.

## Errores

Todos los errores tienen la misma forma:

```json
{ "error": { "code": "CSRF_FAILED", "message": "Origen no permitido." } }
```

Los 422 añaden `details: [{ "path": "...", "code": "..." }]` dentro de `error`.

| HTTP | `code` | Cuándo |
|---|---|---|
| 401 | `NO_SESSION` | Falta la cookie o caducó |
| 401 | `INVALID_TOKEN` | El ID token de Firebase no pasó la verificación (el motivo no se devuelve) |
| 403 | `CSRF_FAILED` | Falta o no coincide `X-CSRF-Token`, o el `Origin` no está permitido |
| 404 | `NOT_FOUND` | No existe **o es de otro espacio**; `/demo/*` si el proveedor no es el simulado; el webhook con secreto inválido |
| 405 | `METHOD_NOT_ALLOWED` | Método no soportado |
| 409 | `APPROVAL_ALREADY_DECIDED`, `APPROVAL_EXPIRED`, `AGENT_PAUSED`, `MANDATE_VERSION_CONFLICT`, `DESTINATION_ALREADY_VERIFIED`, `DESTINATION_EXISTS`, `TELEGRAM_DISABLED`, `CARD_DECLINED` | Carreras, estados finales y configuración |
| 413 | `PAYLOAD_TOO_LARGE` | Cuerpo de más de 16 KB (el webhook no responde 413; ver abajo) |
| 422 | `VALIDATION_ERROR`, `MANDATE_INVALID`, `DESTINATION_INVALID` | Cuerpo inválido, plan no firmable o destino no registrable |
| 429 | `RATE_LIMITED` | Límite de frecuencia; incluye `Retry-After` |
| 500 | `INTERNAL_ERROR` | Fallo no controlado; la traza va al log, nunca a la respuesta |
| 502 | `BELO_UNAVAILABLE` | No se pudo leer belo |
| 503 | `AUTH_UNAVAILABLE`, `BELO_SITE_NOT_ENABLED` | No se pudieron obtener los certificados de Google; belo aún no habilita este dominio |

## Endpoints

### Sesión

| Método y ruta | Cuerpo | Respuesta | Notas |
|---|---|---|---|
| `POST /session` | — | `{space_id, csrf_token, kind: "demo"}` | Siempre crea un espacio demo nuevo. Solo `Origin`. 300 por hora y por IP |
| `GET /session` | — | `{space_id, csrf_token, kind}` | Reabre el token CSRF de la sesión actual |
| `POST /session/firebase` | `{id_token}` (1 a 4096 caracteres) | `{space_id, csrf_token, kind: "owner", created}` | 404 si el backend no tiene `FIREBASE_PROJECT_ID`. 30 por hora y por IP |
| `POST /session/logout` | — | `{ok: true}` | Solo borra la cookie |

### Lectura del estado

| Método y ruta | Respuesta | Notas |
|---|---|---|
| `GET /state` | `AppState` | Saldos, mes, período, aprobaciones pendientes, estado del LLM y de Telegram, versión del plan |
| `GET /feed?limit=50` | `{intents: Intent[]}` | De 1 a 200, más nuevo primero |
| `GET /period` | `PeriodView` | Cobros sin repartir, próximo corte y vista previa de lo que haría un corte ahora. No escribe |
| `GET /cuts?limit=20` | `{cuts: CutRunBrief[]}` | De 1 a 100 |
| `GET /cuts/{id}` | `CutRun` | El detalle de un corte, con sus intenciones en orden de ejecución |
| `GET /summary?month=YYYY-MM` | `MonthInSimple` | «Tu mes, en simple»; por defecto el mes en curso del espacio |
| `GET /expenses?month=YYYY-MM` | `ExpensesView` | Gastos categorizados del mes |
| `GET /health` | `{db, price_feed, llm, llm_model, provider, telegram}` | Estado interno |
| `GET /api/health` | `{status: "ok"}` | Sonda para Docker; está fuera de `/api/v1` |

### Plan, cuentas de destino y gastos

| Método y ruta | Cuerpo | Notas |
|---|---|---|
| `GET /mandate` | — | El plan vigente, beneficiarios, cuentas propias, zona horaria y el último borrador de Telegram |
| `POST /mandate/draft` | `{text}` (1 a 2000) | Única llamada al modelo desde la web. Devuelve un borrador sin identificadores; **no se aplica** |
| `POST /mandate` | `{base_version, rules, acknowledged_warnings}` | Firma el plan. 409 si `base_version` no es la vigente; 422 `MANDATE_INVALID` con la lista completa de problemas |
| `POST /beneficiaries` | `{display_name, relationship}` | Alta de un familiar |
| `POST /destinations` | ver abajo | Única vía para crear o cambiar una cuenta de destino |
| `POST /destinations/{id}/secret` | `{secret_word, secret_shared_by_call: true}` | Abre una ronda nueva de verificación (solo si está pendiente o retenida) |
| `POST /expenses/{id}/label` | `{category?, note?}` | Cambia la categoría o deja un detalle de hasta 60 caracteres |

`POST /destinations` recibe, por ejemplo:

```json
{
  "beneficiary_id": "…",
  "kind": "bank_account",
  "address": "…",
  "label": "Cuenta nueva",
  "secret_word": "…",
  "secret_shared_by_call": true,
  "replaces_destination_id": "…"
}
```

Con `beneficiary_id`, el tipo puede ser `phone`, `belo_tag` o `bank_account`, y la palabra secreta es
obligatoria. Sin `beneficiary_id`, el tipo es `biller` (un pago propio, como el alquiler) y no lleva
palabra. Los códigos de `422 DESTINATION_INVALID` (`SECRET_REQUIRED`, `SECRET_NOT_ALLOWED`,
`SECRET_TOO_WEAK`, `SHARED_BY_CALL_REQUIRED`, `KIND_NOT_ALLOWED`, `INVALID_REPLACEMENT`,
`UNKNOWN_BENEFICIARY`) explican qué falló. La respuesta incluye una invitación de Telegram para el
familiar cuando aún no tiene chat vinculado.

Al firmar el plan (`POST /mandate`), un destino pendiente o retenido **se acepta**: el bloqueo ocurre al
enviar, para que puedas firmar mientras tu familiar confirma. Los problemas que reporta el 422 son, entre
otros: `SUPPORT_BEFORE_OBLIGATIONS` (falta el acuse en `acknowledged_warnings`),
`UNREGISTERED_DESTINATION`, `UNKNOWN_BENEFICIARY`, `DESTINATION_BENEFICIARY_MISMATCH`,
`OBLIGATION_DESTINATION_KIND`, `DUPLICATE_KEY` y `DUPLICATE_CUT_RULE`.

### Aprobaciones y pausa

| Método y ruta | Cuerpo | Notas |
|---|---|---|
| `POST /approvals/{approval_id}/decision` | `{decision: "approve" \| "reject"}` | Devuelve la intención. 404 si no es del espacio; 409 si ya se decidió, venció o el agente está en pausa |
| `POST /pause` | `{paused: boolean}` | Pausa o reanuda al agente del espacio |

El orden de las comprobaciones al decidir es fijo: la aprobación existe y es del espacio (si decide un
chat de Telegram, ese chat debe ser el dueño vigente del espacio); luego, si ya se registró como vencida o
decidida, responde 409; después, si hay pausa o kill switch, 409 `AGENT_PAUSED` sin escribir nada; si el
plazo ya pasó, se registra el vencimiento y responde 409 `APPROVAL_EXPIRED`. Solo entonces se guarda la
decisión y, si fue aprobar, se ejecuta.

### Telegram

| Método y ruta | Notas |
|---|---|
| `POST /telegram/owner-invite` | Devuelve `{url, expires_at, expires_local}` para vincular tu chat. 10 por hora y por sesión |
| `POST /beneficiaries/{id}/telegram-invite` | Lo mismo, para el chat de un familiar |
| `POST /api/telegram/webhook` | Recibe los updates. 404 si el secreto no coincide o el modo no es `webhook` |

Con `TELEGRAM_MODE=off`, las invitaciones responden 409 `TELEGRAM_DISABLED`.

El webhook responde **200 siempre** una vez autenticado. Si el cuerpo supera 16 KB lo descarta sin procesar
y lo registra: un 413 haría que Telegram reintente el mismo update indefinidamente. Esto vale tanto con
`Content-Length` como con cuerpos por fragmentos.

### Conexión de solo lectura con belo

Existe solo para espacios `owner` y solo si el servidor tiene una `BELO_TOKEN_KEY` válida; si no, responde
404.

| Método y ruta | Notas |
|---|---|
| `GET /belo/connect` | `{url}` de autorización. 502 si belo no responde; 503 `BELO_SITE_NOT_ENABLED` si belo aún no acepta este dominio |
| `GET /belo/callback?code&state` | Redirección `303` al panel con `?belo=ok` o `?belo=error`. No usa la cookie de sesión; lo liga el `state` más una cookie propia |
| `GET /belo/summary` | `BeloSummary`: saldos, hasta 10 movimientos y alcancías. Si la conexión caducó, devuelve `{connected: false, reauth: true}` |
| `POST /belo/disconnect` | Borra los tokens guardados |

Cupos por espacio: `connect` 10 y `summary` 30, cada uno en ventanas de 10 minutos.

### Controles de demo

Solo funcionan con el proveedor simulado; con otro, responden 404.

| Método y ruta | Cuerpo | Notas |
|---|---|---|
| `POST /demo/collection` | `{payer, amount_minor?, client_request_id}` | Inyecta un cobro de prueba (`us_client` o `freelance_project`). **No corre ningún corte**; es idempotente por `client_request_id` |
| `POST /demo/cut` | `{in_seconds?}` | De 10 a 3600, por defecto 120. Programa un corte de prueba y despierta al scheduler; corre a más tardar un segundo después de la hora |
| `POST /demo/card-purchase` | — | Simula una compra con la tarjeta y la categoriza. 409 `CARD_DECLINED` si no hay saldo |
| `POST /demo/beneficiary-reply` | `{destination_id, word}` | Hace de familiar que responde la palabra secreta, con el mismo servicio que usa Telegram |

Estos cuatro controles comparten con `POST /mandate/draft` un cupo de 30 solicitudes cada 10 minutos por
sesión.

## Límites de frecuencia

Ventana deslizante en memoria, válida con un solo worker.

| Qué | Límite |
|---|---|
| `POST /session` | 300 por hora y por IP (configurable con `SESSION_RATE_PER_HOUR`). No cuenta si ya hay sesión válida |
| `POST /session/firebase` | 30 por hora y por IP; cuenta también los intentos con token inválido |
| Borrador, controles de demo | 30 cada 10 minutos por sesión |
| Invitaciones de Telegram | 10 por hora por sesión |
| Texto libre por Telegram | 10 por hora por chat |
| `/belo/connect` y `/belo/summary` | 10 y 30 cada 10 minutos por espacio |

La IP se guarda solo como hash con la sal de sesión. Detrás de Caddy, el backend toma la IP real del
encabezado `X-Forwarded-For` únicamente si viene de la subred interna del compose.
