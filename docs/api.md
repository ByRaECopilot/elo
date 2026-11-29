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

`POST /session/logout` revoca la sesión en el servidor (queda en `session_revocations.sqlite`) y borra la cookie
del navegador: una cookie ya copiada deja de valer. Abrir una sesión nueva con `POST /session` revoca igual la
anterior.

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
| 409 | `ALREADY_DECIDED`, `PROPOSAL_EXPIRED`, `PROPOSAL_CHANGED`, `NOT_AWAITING_CODE`, `CODE_WINDOW_CLOSED`, `CODE_ATTEMPTS_EXHAUSTED` y los códigos de la política de movimientos (ver «Mover el ahorro a una alcancía») | Solo en `/vault-moves` |
| 413 | `PAYLOAD_TOO_LARGE` | Cuerpo de más de 16 KB (el webhook no responde 413; ver abajo) |
| 422 | `VALIDATION_ERROR`, `MANDATE_INVALID`, `DESTINATION_INVALID`, `INVALID_CODE_FORMAT` | Cuerpo inválido, plan no firmable, destino no registrable o código que no son de 4 a 10 dígitos |
| 429 | `RATE_LIMITED` | Límite de frecuencia; incluye `Retry-After` |
| 500 | `INTERNAL_ERROR` | Fallo no controlado; la traza va al log, nunca a la respuesta |
| 502 | `BELO_UNAVAILABLE` | No se pudo leer belo |
| 503 | `AUTH_UNAVAILABLE`, `BELO_SITE_NOT_ENABLED` | No se pudieron obtener los certificados de Google; belo no aceptó el registro del cliente |

## Endpoints

### Sesión

| Método y ruta | Cuerpo | Respuesta | Notas |
|---|---|---|---|
| `POST /session` | — | `{space_id, csrf_token, kind: "demo"}` | Siempre crea un espacio demo nuevo. Solo `Origin`. 300 por hora y por IP |
| `GET /session` | — | `{space_id, csrf_token, kind}` | Reabre el token CSRF de la sesión actual |
| `POST /session/firebase` | `{id_token}` (1 a 4096 caracteres) | `{space_id, csrf_token, kind: "owner", created}` | 404 si el backend no tiene `FIREBASE_PROJECT_ID`. 30 por hora y por IP |
| `POST /session/logout` | — | `{ok: true}` | Revoca la sesión y borra la cookie |

### Lectura del estado

| Método y ruta | Respuesta | Notas |
|---|---|---|
| `GET /state` | `AppState` | Saldos, mes, período, aprobaciones pendientes, estado del LLM y de Telegram, versión del plan, de dónde salen los datos (`data_source`, `proposal_mode`; ver abajo) y lo que la billetera puede hacer (`capabilities`, `capabilities_on_connect`) |
| `GET /feed?limit=50` | `{intents: Intent[]}` | De 1 a 200, más nuevo primero. En modo propuesta, las líneas del corte llegan con estado `proposed` (o `expired` si ya venció su mes) |
| `GET /period` | `PeriodView` | Cobros sin repartir, próximo corte, vista previa de lo que haría un corte ahora y `shortfall` (los avisos de faltante vigentes; `[]` si no hay). No escribe |
| `GET /cuts?limit=20` | `{cuts: CutRunBrief[]}` | De 1 a 100 |
| `GET /cuts/{id}` | `CutRun` | El detalle de un corte, con sus intenciones en orden de ejecución |
| `GET /summary?month=YYYY-MM` | `MonthInSimple` | «Tu mes, en simple»; por defecto el mes en curso del espacio. Incluye `data_source`, `proposal_mode` y `proposed` (ver abajo) |
| `GET /expenses?month=YYYY-MM` | `ExpensesView` | Gastos categorizados del mes |
| `GET /health` | `{status: "ok" \| "degraded"}` | Público. Con el token de operador (`X-Health-Token` = `HEALTH_TOKEN`) o en una llamada directa desde el propio equipo (sin `X-Forwarded-For`) agrega `{db, price_feed, llm, llm_model, provider, telegram}` |
| `GET /api/health` | `{status: "ok"}` | Sonda para Docker; está fuera de `/api/v1` |

#### De dónde salen los datos: `data_source` y `proposal_mode`

`GET /state` y `GET /summary` dicen si los números son simulados o de tu belo real:

| Campo | Valores | Significado |
|---|---|---|
| `data_source` | `"simulated"` o `"belo_real"` | `belo_real` solo en una cuenta `owner` con belo vinculado (o con movimientos reales ya observados). La demo y las cuentas sin belo son siempre `simulated` |
| `proposal_mode` | `true` o `false` | `true` cuando la billetera no declara `transfer` (hoy, con `data_source` `belo_real`): el corte reparte pero **no mueve dinero**; cada línea es una propuesta |

En `GET /state`, `simulated` es `false` en modo real. En `GET /summary` hay además `proposed`, un `Money` con
lo que está repartido solo como propuesta, y las líneas de pagos, apoyo, ahorro y reserva llevan «(propuesta)»
en su etiqueta. Lo propuesto cuenta como repartido para calcular lo que te queda libre y se sigue
mostrando como propuesta, no como ejecutado.

### Plan, cuentas de destino y gastos

| Método y ruta | Cuerpo | Notas |
|---|---|---|
| `GET /mandate` | — | El plan vigente, beneficiarios, cuentas propias, zona horaria y el último borrador de Telegram |
| `POST /mandate/draft` | `{text}` (1 a 2000) | Única llamada al modelo desde la web. Devuelve un borrador sin identificadores; **no se aplica** |
| `POST /mandate` | `{base_version, rules, acknowledged_warnings}` | Firma el plan. 409 si `base_version` no es la vigente; 422 `MANDATE_INVALID` con la lista completa de problemas |
| `POST /beneficiaries` | `{display_name, relationship}` | Alta de un familiar o, si `relationship` dice «colaborador» (o «colaboradora», «equipo»), de un colaborador de «Tu equipo» |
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
obligatoria. Un colaborador solo recibe en un belo: su tipo es `belo_tag` y la dirección es su usuario de belo
o una dirección USDT (`0x…` o Tron `T…`; la dirección conserva sus mayúsculas), con la misma palabra secreta. Sin `beneficiary_id`, el tipo es `biller` (un pago propio, como el alquiler) y no lleva
palabra. Los códigos de `422 DESTINATION_INVALID` (`SECRET_REQUIRED`, `SECRET_NOT_ALLOWED`,
`SECRET_TOO_WEAK`, `SHARED_BY_CALL_REQUIRED`, `KIND_NOT_ALLOWED`, `INVALID_REPLACEMENT`,
`UNKNOWN_BENEFICIARY`) explican qué falló. La respuesta incluye una invitación de Telegram para el
familiar cuando aún no tiene chat vinculado.

Al firmar el plan (`POST /mandate`), un destino pendiente o retenido **se acepta**: el bloqueo ocurre al
enviar, para que puedas firmar mientras tu familiar confirma. Los problemas que reporta el 422 son, entre
otros: `SUPPORT_BEFORE_OBLIGATIONS` (falta el acuse en `acknowledged_warnings`),
`UNREGISTERED_DESTINATION`, `UNKNOWN_BENEFICIARY`, `DESTINATION_BENEFICIARY_MISMATCH`,
`OBLIGATION_DESTINATION_KIND`, `DUPLICATE_KEY` y `DUPLICATE_CUT_RULE`. Para «Tu equipo» también:
`TEAM_BENEFICIARY_NOT_COLLABORATOR` (una regla de `team` apunta a alguien que no es colaborador) y
`SUPPORT_BENEFICIARY_IS_TEAM` (un colaborador no se paga como apoyo familiar).

#### «Tu equipo» en el plan y en las intenciones

- `rules.team` (opcional, por defecto vacío) es una lista de
  `{beneficiary_id, destination_id, project, pay_amount_minor, pay_currency}`: el colaborador recibe ese monto
  cuando entra un cobro cuyo pagador o descripción contiene `project` (sin distinguir mayúsculas ni tildes). Sale
  una vez por corte.
- `rules.priority_order` ahora tiene cinco cubos (`obligations`, `team`, `support`, `buffer`, `savings`). Un plan
  firmado con cuatro se lee con `team` justo antes de `support`.
- Cada intención trae `team: true` si paga a un colaborador (sigue siendo `kind: "support_transfer"`, con
  `purpose: "proyecto"`); los movimientos de la vista previa traen el mismo `team`.
- `GET /summary` agrega `team` (lo pagado a tu equipo), la línea `{key: "team", label: "Tu equipo"}` (solo cuando
  ya se pagó algo) y `team_payments`. `support_by_purpose` y el tope de apoyo del mes no cuentan al equipo.

### Aprobaciones y pausa

| Método y ruta | Cuerpo | Notas |
|---|---|---|
| `POST /approvals/{approval_id}/decision` | `{decision: "approve" \| "reject", acceptance?: string}` | Devuelve la intención. `acceptance` es obligatorio solo al aprobar una transferencia real a otra cuenta: la frase exacta que trae la intención en `transfer_acceptance` («Acepto transferir 5.00 USDT a otras cuentas»; sin distinguir mayúsculas ni espacios de más). 404 si no es del espacio; 409 si ya se decidió, venció o el agente está en pausa; 422 `TRANSFER_ACCEPTANCE_REQUIRED` si falta la frase o no coincide (no se mueve nada). Por Telegram, el botón Aprobar pide la frase y se aprueba respondiendo al aviso con ella |
| `POST /pause` | `{paused: boolean}` | Pausa o reanuda al agente del espacio |

El orden de las comprobaciones al decidir es fijo: la aprobación existe y es del espacio (si decide un
chat de Telegram, ese chat debe ser el dueño vigente del espacio); luego, si ya se registró como vencida o
decidida, responde 409; después, si hay pausa o kill switch, 409 `AGENT_PAUSED` sin escribir nada; si el
plazo ya pasó, se registra el vencimiento y responde 409 `APPROVAL_EXPIRED`. Solo entonces se guarda la
decisión y, si fue aprobar, se ejecuta.

### Órdenes por chat o voz

| Método y ruta | Cuerpo | Notas |
|---|---|---|
| `POST /orders` | `{text}` (1 a 500 caracteres) | Una llamada al modelo. Lee la orden, la arma y deja la intención esperando tu OK; **no ejecuta**. 404 si las órdenes están apagadas. Con una transferencia por belo (`ORDERS_TRANSFER_ENABLED=1`, espacio habilitado) el `message` trae la cotización de belo (monto, comisión, cambio, vencimiento); `kind` es `blocked` si un tope duro la frena (1 USDT por operación o por día, kill switch), `unavailable` si belo no cotizó (no se movió nada) y `proposed` si no hay riel (cuenta bancaria, otra moneda). Una orden de **cambio** («Pasa 1 USDT a soles», «Convierte 10 soles a USDT») se lee con código y responde igual: `approval` con la cotización y el precio público de belo, `blocked` por el tope (1 USDT por operación y por día, sumado con las transferencias), `unavailable` si belo no cotizó o el precio se sale de la banda pública, y `asked` si el cambio está apagado |

Respuesta (200): `{kind, message, register, intent}`.

| `kind` | Qué pasó | `intent` |
|---|---|---|
| `approval` | Quedó armada y espera tu OK: se decide con `POST /approvals/{id}/decision`, como cualquier envío | La intención con `order: true`, `status: "pending_approval"` y su `approval` |
| `proposed` | La billetera de la cuenta no declara `transfer` (belo de solo lectura), o no hay riel para esa orden (cuenta bancaria u otra moneda con belo real): queda como propuesta y no hay OK que dar | La intención con `status: "proposed"` |
| `blocked` | El guardián la frenó (tope por movimiento, tope mensual de apoyo —en 0 sin un cobro repartido—, kill switch, pausa, saldo, cuenta sin confirmar…); `message` dice por qué | La intención con `status: "blocked"` y su veredicto |
| `new_account` | La cuenta o el nombre no está registrado: no se usa. `register: true` lleva a registrarla con su palabra secreta | `null` |
| `asked` | Falta un dato (monto, moneda, a cuál de dos cuentas, o no era una orden); `message` lo pide. Si ya había una orden igual (mismo destino, monto y moneda) esperando OK desde hace menos de 10 minutos, `message` es «Ya tienes ese pago esperando tu OK.» | `null`, o la tarjeta de esa orden si era repetida |
| `unavailable` | No pude leerla ahora (modelo caído o sin cotización); no se movió nada | `null` |

La intención de una orden lleva `order: true` en todas las rutas que devuelven intenciones (`/feed`, `/cuts/{id}`,
la decisión). Una orden **no es un corte**: no aparece en `GET /cuts`, no cambia `latest_cut` ni mueve el calendario
del plan. Cuenta 30 cada 10 minutos por sesión, como el borrador. Por Telegram, un texto libre que parece una orden
(«Paga…», «Mándale…», «Transfiere…») sigue el mismo camino y el OK llega con los botones Aprobar / No enviar.

### Telegram

| Método y ruta | Notas |
|---|---|
| `POST /telegram/owner-invite` | Devuelve `{url, expires_at, expires_local}` para vincular tu chat. 10 por hora y por sesión |
| `POST /telegram/disconnect` | Desvincula el chat de Telegram de la dueña de TU espacio (sesión + Origin + CSRF; cuerpo vacío). Responde `{connected: false}`, idempotente. La demo recibe 403 `DEMO_NOT_DISCONNECTABLE`. No borra historial: agrega un vínculo de baja. 10 por hora y por espacio |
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
| `GET /belo/connect` | `{url, mode}`: la URL de autorización y cómo termina la conexión. `mode: "direct"`: se navega a `url` y belo vuelve solo a `/belo/callback`. `mode: "paste"` (`LOOPBACK_PASTE_ENABLED`, encendido por defecto en prod): belo solo acepta loopback, así que la persona abre `url` en otra pestaña, aprueba y pega la dirección de vuelta en `POST /belo/paste`. 502 si belo no responde; 503 `BELO_SITE_NOT_ENABLED` si belo rechaza el registro del cliente |
| `POST /belo/paste` | Solo con `mode: "paste"` (si no, 404). Sesión y CSRF. Cuerpo `{url}` (máx. 4096 caracteres): la dirección de la barra de belo tras aprobar. Responde `{connected: true}`. Errores `400` con `error.code` estable: `BELO_PASTE_NOT_BELO_URL` (no es `http://127.0.0.1:<puerto>/callback` ni su variante `localhost`; credenciales, puerto o ruta distintos, parámetros repetidos), `BELO_PASTE_NO_CODE` (sin `code`), `BELO_PASTE_DENIED` (belo devolvió `error`), `BELO_PASTE_STATE_INVALID` (el `state` no existe, venció, ya se usó o es de otra sesión). `502 BELO_PASTE_EXCHANGE_FAILED` si belo rechaza el code: el `state` ya se gastó y hay que pedir `GET /belo/connect` de nuevo. `422` si el cuerpo no es un texto |
| `GET /belo/callback?code&state` | Redirección `303` al panel con `?belo=ok` o `?belo=error`. No usa la cookie de sesión; lo liga el `state` más una cookie propia |
| `GET /belo/summary` | `BeloSummary`: saldos, hasta 10 movimientos y alcancías. Si la conexión caducó, devuelve `{connected: false, reauth: true}` |
| `POST /belo/disconnect` | Borra los tokens guardados **y el permiso de escritura** (si lo hay). Responde `{connected: false}`, más `write_revoked: true` si también quitó el permiso de escritura |
| `GET /belo/write/status` | **Permiso de escritura desde la web (F-30).** `{available, linked, expired, scope, wanted, enabled}`: si la compuerta deja ofrecerlo, si ya hay un permiso, los permisos concedidos y los que se pedirían. Nunca trae tokens. 404 en la demo o sin nada encendido |
| `GET /belo/write/connect` | `{url, mode, scope}`. Solo si pasa la compuerta (abajo); si no, `404`. Abre el consentimiento con el scope mínimo y un `state` de escritura (prefijo `w.`, 5 minutos, de un solo uso). `mode: "paste"` (`LOOPBACK_PASTE_ENABLED=1`): sin cookie, la persona pega la vuelta en `POST /belo/write/paste`. `mode: "direct"` (`=0`): fija una cookie Lax de este navegador, se navega a `url` y belo vuelve a `GET /belo/callback`, que reparte por el prefijo `w.` y deja `?belo=write_ok` o `?belo=write_error`. 502/503 como la lectura |
| `POST /belo/write/paste` | Solo con `mode: "paste"` (en redirect, `404`). Sesión y CSRF. Cuerpo `{url}`: la dirección de la barra de belo tras aprobar. Responde `{linked: true, scope}`. Errores `400` estables: los `BELO_PASTE_*` de la lectura, `BELO_WRITE_STATE_INVALID` (el `state` no es de escritura, venció, ya se usó o es de otro espacio) y `BELO_WRITE_ACCOUNT_MISMATCH` (la cuenta de belo que aprobó no es la del vínculo de lectura, o no se pudo comprobar; no se guarda nada), `BELO_WRITE_SCOPE_REJECTED` (belo concedió de más —`pix:write`, `offline_access`…— o no concedió lo que habilita la función; no se guarda nada). `502 BELO_WRITE_EXCHANGE_FAILED` si belo rechaza el code |
| `POST /belo/write/revoke` | Sesión y CSRF. Borra el token de escritura de Elo y responde `{linked: false, had_token, also_in_belo}`: el texto que dice cómo quitar el permiso también en belo. Su compuerta es más baja a propósito: quitar nunca queda fuera de alcance. No toca el vínculo de lectura |
| `GET /belo/contacts?search=` | Contactos de belo (hasta 30; `search` filtra por nombre, máx. 60 caracteres): `{status, contacts: [{id, name, accounts: [{kind, type_label, masked}]}]}`. Nunca trae el número completo |
| `GET /belo/contacts/{id}` | Un contacto con sus cuentas completas (`address`) para rellenar «Nueva persona». `Cache-Control: no-store`. 400 si el id trae caracteres fuera de `A-Za-z0-9_.:-` |
| `GET /belo/deposit-addresses` | `{status, addresses: [{currency, network, address, memo}]}`: USDT y USDC, una por red |
| `GET /belo/transactions/{id}` | `{status, transaction: {id, date, type, amount, currency, description, counterparty, status, status_label}}`. `status`: `pending`, `success`, `failed` o `unknown`; se lee de belo en cada apertura |

Las cuatro lecturas nuevas responden siempre `200` con un `status` que la pantalla entiende sin excepciones:
`ok`, `not_connected` (sin vínculo), `reauth` (hay que volver a conectar), `missing_permission` (el vínculo se
hizo antes de pedir ese permiso: «Reconecta belo…») o `unavailable` (belo no respondió; no se guarda en
caché). En la demo responden 404. Los montos son cadenas decimales; caché de 60 segundos por espacio.

`GET /summary` agrega `saving_advice` (`null` si no hay ahorro en el mes o no hay de dónde comparar): dónde propone
Elo poner lo ahorrado, siempre como propuesta. Trae `kind` (`goal`: la alcancía de tu meta; `best_rate`: la de mayor
tasa entre tus alcancías en dólares; `create`: no tienes ninguna en dólares; `connect`: la cuenta propia no tiene belo conectado y solo se le invita a conectarlo, sin `vault` ni estimación), `text` (la frase ya armada, con el
porqué, el rótulo «estimado; la tasa es variable y puede bajar» y «Elo propone; no mueve dinero»), `amount` (`Money`
en USD), `vault` (`{name, currency, rate_pct}`, `null` en `create`; `rate_pct` es la tasa anual como cadena
decimal, o `null` si no se pudo leer), `monthly_estimate` (`Money`, `null` si no hay tasa legible) y `data_source`.
Si gana la alcancía de la meta y otra en dólares rinde más, `text` lo dice como dato («rinde más… pero no es la de tu meta: si prefieres rendimiento, cámbialo tú») sin cambiar la propuesta. La misma frase, sin el cierre, va dentro de la explicación de la intención de ahorro del corte
(`explanation.text` de `GET /cuts/{id}` y `GET /feed`) y en el aviso del corte por Telegram. Con belo vinculado las
alcancías son las reales; en la demo son las simuladas de Lucía; con una cuenta propia sin vínculo la frase es «Conecta tu belo para que te diga en qué alcancía rinde más tu ahorro.»; si belo está vinculado pero no responde o falta el permiso, no se propone nada.

`YieldView` (en `GET /state` → `balances.goal.yield_month` y en `GET /summary` → `yield`) agrega, con belo
vinculado, `data_source: "belo_real"` y `real: {status, vaults, total_month, currency, partial}`, donde `status`
es `ok`, `no_vaults`, `missing_permission` o `unavailable` y cada alcancía trae `earned_today`,
`earned_month` y `earned_total` como cadenas decimales. Sin vínculo (demo incluida) el rendimiento sigue siendo
el simulado, sin `real`. Cada `CollectionView` de un cobro real trae además `belo_ref`, el id del movimiento en
belo.

Cupos por espacio: `connect` 10 y `summary` 30, cada uno en ventanas de 10 minutos.

### Bolsa para Elo

La bolsa es una regla del plan: fijarla o quitarla firma una versión nueva (`GET /mandate` trae `rules.bag`, ausente si
no hay). Los cambios exigen sesión y CSRF. Nada mueve dinero real: ver [seguridad](seguridad.md#la-bolsa-de-elo-topes-y-límites).

| Ruta | Cuerpo | Respuesta |
|---|---|---|
| `GET /bag` | — | `BagView`: `configured`, `bag` (`amount`, `amount_minor`, `profile`, `frequency`, `run_at`, `start_vault`), `mode` (`simulated` en la demo, `proposal` con belo, `unlinked` sin belo), `paused`, `agent_paused`, `global_kill_switch`, `location` (dónde está la bolsa), `next_run`, `profiles` (cada perfil con su explicación), `risk_line`, `last` y `runs` (las últimas noches) |
| `PUT /bag` | `{amount_minor ≥ 100, profile: conservative \| moderate \| aggressive, frequency?: daily \| weekly, run_at?: "HH:MM", start_vault?}` | `BagView`. 422 si el monto o el perfil no valen; 409 `NO_MANDATE` sin plan firmado |
| `DELETE /bag` | — | `BagView` sin bolsa (firma un plan sin ella) |
| `POST /bag/pause` | `{paused}` | `BagView`; pausa solo la bolsa |
| `POST /demo/bag-night` | — | Solo demo (404 en otra cuenta): `{run, report, sent_to_telegram, bag}`. `report` es el texto del reporte de la mañana o `null` si no hubo mejora. 409 `BAG_BLOCKED` si Elo está detenido |

Una noche (`run`) trae `mode` (`executed`: simulada en la demo; `proposed`: con belo, `awaiting_code` y `status`
«Esperando tu código en belo»; `none`; `no_data`), `text` (la explicación completa), `amount`, `from`/`to`
(`{name, currency, rate_pct}`), `gain_points`, `extra_monthly` (estimado), `fx_risk` y `reported`. Volver a firmar el plan
(`POST /mandate`) sin `bag` conserva la bolsa que ya había. `POST /demo/bag-night` cuenta contra el cupo de los controles de la demo.

### Mover el ahorro a una alcancía

Existe solo para el espacio `owner` que el servidor habilitó con `VAULT_MOVES_SPACE_ID`. Con la función
apagada (el valor por defecto), para cualquier otro espacio y en la demo, **todas** estas rutas responden
404. Los `POST` exigen sesión, `X-CSRF-Token` y `Origin`, como el resto. Los montos viajan como enteros
en centavos (`*_minor`), no como `Money`. El detalle del proceso está en
[integracion-belo-mcp.md](integracion-belo-mcp.md#mover-el-ahorro-a-una-alcancía-fase-2).

| Método y ruta | Cuerpo | Notas |
|---|---|---|
| `GET /vault-moves` | — | Resumen: `link_present`, `vaults` (la fijada), `sources` (ahorros que se pueden mover, con el monto que se movería), `moves`, `paused`, `per_move_cap_minor` y `first_time_cap_minor` |
| `GET /vault-moves/vaults` | — | `{vaults}`: las alcancías de belo en USDT o USDC, leídas ahora. 502 `BELO_UNAVAILABLE` si no se pueden leer. 30 cada 10 minutos por espacio |
| `POST /vault-moves/vaults/pin` | `{vault_ref}` | Fija la alcancía de destino. 409 si ya no aparece o no es USDT/USDC |
| `POST /vault-moves` | `{source_intent_id}` | Propone mover un ahorro. Devuelve el movimiento en `proposed`, con su `proposal_sha256`. Vence a los 15 minutos. 20 cada 10 minutos |
| `POST /vault-moves/{id}/decision` | `{decision: "approve" \| "reject", proposal_sha256}` | Firma 1. Con `approve`, inicia el depósito en belo si la política lo permite. 409 si el hash no coincide, ya se decidió o venció |
| `POST /vault-moves/{id}/code` | `{code}` (de 4 a 10 dígitos) | Firma 2 (variante en que el código se escribe en Elo). 10 cada 10 minutos |
| `GET /vault-moves/{id}` | — | Estado del movimiento; si sigue abierto, Elo consulta a belo respetando una espera creciente |

Un movimiento (`VaultMove`) trae `id`, `status`, `source_intent_id`, `amount_minor`,
`source_amount_minor`, `currency`, `vault_label`, `first_time`, `proposal_sha256`, `expires_at` y, según el
estado, `second_factor` (`code_in_elo` o `approve_in_belo`), `code_window_ends_at`, `code_attempts_left`,
`reason_code` y `codes` (los códigos de la política que lo bloquearon, también como `details` del 409).

`status` es uno de: `proposed`, `expired`, `rejected`, `approved`, `blocked`, `submitting`,
`awaiting_code`, `settling`, `succeeded`, `reconciled`, `mismatch`, `failed`, `unknown`. Se **deriva** del
registro; no se guarda. La pantalla lo reduce a cuatro: pendiente, confirmado, fallido y «en revisión»
(`unknown` y `mismatch`).

Códigos de bloqueo de la política (409): `VAULT_MOVES_DISABLED`, `GLOBAL_KILL_SWITCH`, `PAUSED`,
`VAULT_MOVES_PAUSED`, `WRITE_LINK_MISSING`, `WRITE_SCOPE_NOT_ALLOWED`, `SOURCE_NOT_EXECUTED_SAVINGS`,
`SOURCE_BEFORE_WRITE_LINK`, `SOURCE_ALREADY_MOVED`, `VAULT_NOT_PINNED`, `VAULT_NOT_FOUND_NOW`,
`VAULT_CURRENCY_NOT_SUPPORTED`, `PROPOSAL_CHANGED`, `INVALID_AMOUNT`, `OVER_FIRST_TIME_CAP`,
`OVER_PER_MOVE_CAP`, `OVER_DAILY_CAP`, `OVER_MONTHLY_CAP`, `MOVE_IN_FLIGHT`, `BALANCE_UNKNOWN` e
`INSUFFICIENT_BALANCE`.

### Aviso de faltante (`period.shortfall`)

Cada elemento avisa de un pago que vence antes del próximo cobro esperado y que lo libre no cubre:
`{key, obligation_key, label, due_on, collection_on, collection_label, payment, shortfall, headline, detail,
proposal_mode, options}`. Las fechas son `YYYY-MM-DD` del día local; `payment` y `shortfall` son `Money` en USD.

```json
{
  "headline": "Ojo: te faltarían USD 480,00 para tu alquiler del día 5",
  "detail": "Tu alquiler vence el 5 de diciembre y tu cobro esperado llega el 8 de diciembre: te faltarían USD 480,00.",
  "options": [
    {"key": "ask_client_advance", "title": "Pedirle al cliente que adelante el pago", "detail": "…", "draft": "Hola, …"},
    {"key": "move_cut", "title": "Mover la fecha del corte", "detail": "…", "draft": null}
  ]
}
```

`options` son solo texto, nunca una acción que mueva dinero. `use_reserve` aparece únicamente si la reserva
alcanza; `draft` es el mensaje al cliente, que se copia y Elo no envía. En una cuenta con belo real
`proposal_mode` es `true`. El aviso por Telegram sale una vez por faltante, `SHORTFALL_NOTICE_DAYS` días
(3 por defecto) antes del vencimiento.

### Controles de demo

Solo funcionan con el proveedor simulado; con otro, responden 404.

| Método y ruta | Cuerpo | Notas |
|---|---|---|
| `POST /demo/collection` | `{payer, amount_minor?, client_request_id}` | Inyecta un cobro de prueba (`us_client`, `freelance_project` o `agency_project`, el «Proyecto con agencia de EE. UU.» que activa el pago a Arjun). **No corre ningún corte**; es idempotente por `client_request_id` |
| `POST /demo/cut` | `{in_seconds?}` | De 10 a 3600, por defecto 120. Programa un corte de prueba y despierta al scheduler; corre a más tardar un segundo después de la hora |
| `POST /demo/late-collection` | — | «Simular cobro atrasado»: fija el cobro esperado 3 días después del próximo pago propio sin cubrir y devuelve `{expected_collection: {label, expected_on}, period}`. Solo guarda una fecha: no mueve dinero ni corta. 409 `NO_PAYMENT_AHEAD` si no hay pago próximo |
| `POST /demo/card-purchase` | — | Simula una compra con la tarjeta y la categoriza. 409 `CARD_DECLINED` si no hay saldo |
| `POST /demo/beneficiary-reply` | `{destination_id, word}` | Hace de familiar que responde la palabra secreta, con el mismo servicio que usa Telegram |

Estos cinco controles comparten con `POST /mandate/draft` un cupo de 30 solicitudes cada 10 minutos por
sesión.

## Límites de frecuencia

Ventana deslizante en memoria, válida con un solo worker.

| Qué | Límite |
|---|---|
| `POST /session` sin sesión válida | 300 por hora y por IP (configurable con `SESSION_RATE_PER_HOUR`) |
| `POST /session` con sesión válida (reiniciar la demo) | 20 por hora y por IP, en un cupo aparte (`RESET_RATE_PER_HOUR`) |
| `POST /session/firebase` | 30 por hora y por IP; cuenta también los intentos con token inválido |
| Borrador, controles de demo | 30 cada 10 minutos por sesión |
| Invitaciones de Telegram | 10 por hora por sesión; un espacio demo emite como máximo 10 en total |
| `POST /orders` | 30 cada 10 minutos por sesión |
| Texto libre por Telegram (incluye las órdenes) | 10 por hora por chat |
| `/belo/connect`, `/belo/paste` y `/belo/summary` | 10, 10 y 30 cada 10 minutos por espacio |
| `/belo/write/connect`, `/belo/write/paste` y `/belo/write/revoke` | 10 cada 10 minutos por espacio, cada una |
| `/belo/contacts`, `/belo/contacts/{id}`, `/belo/deposit-addresses`, `/belo/transactions/{id}` | 30, 60, 30 y 60 cada 10 minutos por espacio |
| `/vault-moves`: alcancías, proponer y código | 30, 20 y 10 cada 10 minutos por espacio |

La IP se guarda solo como hash con la sal de sesión. Detrás de Caddy, el backend toma la IP real del
encabezado `X-Forwarded-For` únicamente si viene de la subred interna del compose.
