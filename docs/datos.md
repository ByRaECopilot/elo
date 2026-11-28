# Datos

Elo guarda todo en SQLite. Hay tres archivos, cada uno con una responsabilidad distinta, y un diseño que
parte de una idea simple: **lo que pasó con el dinero no se edita, se registra**.

## Los archivos

| Archivo | Qué contiene |
|---|---|
| `apoyo.sqlite` | El registro del negocio: espacios, planes, cortes, intenciones, veredictos, aprobaciones, ejecuciones, Telegram, palabra secreta y gastos (27 tablas) |
| `sim_belo.sqlite` | El simulador de belo: saldos, movimientos y operaciones de la demo y de las cuentas propias (3 tablas) |
| `belo_link.sqlite` | Los vínculos con el belo real: cliente OAuth registrado, estados pendientes y tokens **cifrados**. Vive aparte para que activarlo no obligue a recrear el registro |

Los tres usan modo WAL, claves foráneas activas y `busy_timeout`. Las tablas del registro son `STRICT`. El
directorio de datos se controla con `APOYO_DATA_DIR`; cada archivo se puede mover por separado con
`APOYO_DB_PATH`, `APOYO_SIM_DB_PATH` y `APOYO_BELO_LINK_DB_PATH`.

## Registro append-only

Cada tabla del registro tiene dos triggers, `BEFORE UPDATE` y `BEFORE DELETE`, que abortan con
`append-only`. Para cambiar el estado de algo se **inserta una fila nueva**, y el estado vigente es la
última fila. Ejemplos:

| Qué cambia | Cómo se registra |
|---|---|
| El plan | Una `mandate_versions` nueva con la versión siguiente |
| Una pausa | Una fila en `pause_events` |
| Una cuenta de destino | Una `destinations` nueva con `replaces_destination_id`; la vigente es la que nadie reemplazó |
| La verificación de esa cuenta | Una fila en `destination_status_events`; la vigente es la última |
| Una decisión de aprobación | Una fila en `approval_decisions` |
| Una ejecución | `execution_starts` primero y `execution_results` después |
| La categoría de un gasto | Una revisión nueva en `expense_labels`; la vigente es la de número más alto |

Dos consecuencias prácticas:

- **No hay estado «actual» guardado de las intenciones.** Se deriva con una sola consulta
  (`ledger/status.py`), en este orden: resultado exitoso → `executed`; resultado fallido → `failed`; inicio
  sin resultado → `unknown`; veredicto bloqueado → `blocked`; rechazada, vencida o pendiente de OK según la
  aprobación; si nada de eso aplica, `queued`. Se parametriza por la hora para que una aprobación vencida
  se vea como `expired` aunque nadie la haya barrido todavía.
- **Los tests prueban la propiedad.** `tables_missing_append_only` recorre `sqlite_master` y falla si alguna
  tabla de negocio no tiene ambos triggers.

### Por qué un inicio sin resultado cuenta como gastado

La ejecución se registra en dos pasos para que un fallo entre medias no pueda ocultarse. Si hay un
`execution_starts` y nunca llegó un `execution_results`, el estado es `unknown`, y `unknown` **cuenta como
dinero comprometido** para los topes. Un `failed` solo se registra cuando el proveedor afirma que no se
ejecutó. Es mejor reservar de más que gastar dos veces.

## Tablas principales

No es el esquema completo (está en `backend/apoyo/ledger/schema.py`), sino el mapa para orientarte.

| Grupo | Tablas | Idea clave |
|---|---|---|
| Identidad | `spaces`, `sessions`, `pause_events` | Un espacio por visitante o por cuenta. `owner_uid` es único; `owner_uid` y `owner_name` solo existen en espacios `owner`. El correo no se guarda |
| Plan | `beneficiaries`, `mandate_versions` | El plan firmado se guarda como JSON versionado: orden de prioridad, pagos propios, apoyo, topes, umbral, calendario de cortes y plazo de aprobación |
| Destinos y palabra | `destinations`, `destination_secrets`, `verification_attempts`, `destination_status_events` | Solo el hash de la palabra; cada ronda lleva su sal. Los intentos no guardan el texto respondido |
| Lo observado | `observed_movements`, `fx_quotes` | Entradas y salidas leídas del proveedor, clasificadas (cobro, ejecución propia u otro). Las cotizaciones usadas se guardan |
| Cortes | `demo_cut_requests`, `cut_runs`, `cut_incomes`, `plans` | `UNIQUE(space_id, scheduled_for)` impide repetir un corte; `cut_incomes.movement_id` es clave primaria, así que un cobro se reparte una sola vez |
| Dinero que se mueve | `intents`, `policy_verdicts`, `approval_requests`, `approval_decisions`, `execution_starts`, `execution_results` | `intents.plan_id` y `plans.cut_run_id` son `NOT NULL`: no existe un pago sin plan ni un plan sin corte |
| Telegram | `telegram_invites`, `telegram_links`, `telegram_updates`, `notifications`, `mandate_drafts` | De cada invitación se guarda el `sha256` del token; `update_id` es clave primaria para procesar cada update una vez |
| Gastos | `expense_labels` | Un gasto no es una tabla propia: es un movimiento de salida no ejecutado por Elo, más su historial de categorías |

Otras restricciones que viven en el esquema y no en el código de la aplicación:

- `intents.idempotency_key` es único.
- `execution_starts.intent_id` es único: **una ejecución por intención**.
- `destinations` exige por `CHECK` que una cuenta de familiar requiera verificación y una cuenta propia no.
- Los espacios demo nunca llevan `owner_uid` (`CHECK`).

## Dinero: enteros y `Decimal`, nunca `float`

| Qué | Cómo se guarda |
|---|---|
| Montos | Enteros en la unidad mínima: `*_minor INTEGER`. Exponentes: USD, PEN y ARS con 2; USDT y USDC con 6 |
| Porcentajes | Puntos básicos (`bps`): 1500 es 15 % |
| Cotizaciones | Cadena de texto en el registro y `Decimal` en memoria; se construyen desde la cadena, no desde un número |
| Moneda base | USD |

`apoyo/domain/money.py` concentra las reglas:

- `Money` rechaza en su constructor cualquier cosa que no sea `int` (incluso `bool`).
- Un porcentaje se redondea **hacia abajo**, porque un tope nunca debe excederse.
- El débito en USD para pagar un monto fijo en otra moneda se redondea **hacia arriba**: se reserva de más.
- Lo que se paga a partir de un débito se redondea hacia abajo.
- `display` se arma con enteros: separa miles con punto, decimales con coma y trunca a dos decimales. Un
  monto negativo lleva el signo delante.

Los montos que llegan de belo por MCP se parsean como `Decimal` directamente desde el JSON y se exponen
como cadenas. Si la forma de la respuesta no se reconoce, la API responde 502 en lugar de inventar un saldo.

## Tiempo y zona horaria

Todo instante se guarda como texto ISO-8601 en UTC con milisegundos y `Z`. El **mes de negocio** y los
cortes usan la zona del espacio (`spaces.timezone`; Lima en la demo y en las cuentas propias). El mes de un
corte es el de su instante programado en esa zona.

## La barrera de versión del esquema

El registro no se migra en sitio. Al arrancar, el backend calcula una **huella** del esquema esperado (un
`sha256` sobre las filas de `sqlite_master`: tipo, nombre y SQL con espacios colapsados, de tablas, índices
y triggers) y la compara con la del archivo existente:

| Situación | Resultado |
|---|---|
| El archivo no existe o está vacío | Se crea |
| La huella coincide | Arranca normal |
| Distinta, con `APP_ENV=dev` | El registro y el del simulador se renombran a `*.old-<huella>-<fecha>.sqlite` y se crean nuevos |
| Distinta, con `APP_ENV=prod` | `ConfigError` y el backend no arranca; no toca nada |

Cualquier cambio de esquema mueve la huella solo, sin que nadie tenga que acordarse de subir un número. En
producción, para adoptar un esquema nuevo hay que detener el servicio, mover los archivos `.sqlite` (con sus
`-wal` y `-shm`) a una carpeta de respaldo y volver a arrancar. Si necesitas conservar datos, esa
migración la escribes tú: el proyecto no incluye herramientas de migración.

## Qué no se guarda

- Correos de las cuentas: solo el `uid` de Firebase y un nombre para saludar.
- La palabra secreta y lo que responde el familiar: solo el hash y si coincidió.
- El texto de los mensajes de Telegram, ni nombres de usuario: solo `telegram_user_id` y `chat_id`.
- Tokens de belo en claro: se guardan con Fernet y la llave sale del entorno.
- Contraseñas: las maneja Firebase; nunca llegan al backend.
