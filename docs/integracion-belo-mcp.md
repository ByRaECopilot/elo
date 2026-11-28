# Integración con belo (MCP)

belo publica un servidor MCP (Model Context Protocol) con el que una aplicación puede leer una cuenta con
permiso de la persona. Elo lo usa para mostrar tu saldo, tus movimientos, tus alcancías y lo que rinden, para
mostrar tus contactos y tus direcciones de depósito, para armar tu mes con datos reales y, apagada y sin correr nunca
contra belo (construida y probada con un adaptador simulado; belo no concede escritura a apps de terceros), para mover tu ahorro a una alcancía. Esta página
cuenta qué hace, qué no hace y por qué está pensado así.

## Resumen honesto

| Tema | Estado |
|---|---|
| Lectura real de saldo, movimientos y alcancías | Funciona y está verificada con una cuenta real |
| Las 8 herramientas de lectura | 8 de 8 herramientas de lectura del MCP verificadas con una cuenta real (28-nov), en producción. Contactos y direcciones de depósito piden permisos nuevos: un vínculo anterior debe **reconectarse** (ver abajo) |
| «Tu mes con tu belo real» | Construido. En cuentas `owner` con belo vinculado, tus cobros y gastos reales alimentan el corte y «Tu mes». El corte corre en **modo propuesta**: no mueve dinero |
| Conexión desde el navegador (OAuth) | Construida; espera a que belo habilite el dominio del sitio en su lista de redirecciones |
| Vínculo por operador | Funciona hoy: un script en la máquina del operador completa el OAuth con un cliente en loopback |
| Mover dinero por MCP (fase 2) | **Existe y está apagada: belo no concede permisos de escritura a apps de terceros** (se pidió `vaults:write` y se concedió solo `vaults:read`, 28-nov; ver [feedback-mcp-belo.md](feedback-mcp-belo.md#hallazgo-añadido-28-nov-2026-1305-la-escritura-no-se-concede-a-apps-de-terceros)). Solo deposita el ahorro en una alcancía tuya; está construida y probada con un adaptador simulado y nunca corrió contra belo. Elo no ha movido dinero real |
| Dinero de la demo | Simulado, detrás del mismo puerto de lectura y operación |

## Qué se conecta

- **Servidor MCP:** `https://b2b.belo.app/mcp`.
- **Autorización:** OAuth con PKCE (S256) y registro dinámico de cliente. Los endpoints no están fijos en
  el código: salen de los metadatos que publica el recurso
  (`/.well-known/oauth-protected-resource`) y su servidor de autorización
  (`/.well-known/oauth-authorization-server`). Deben ser `https` y no se siguen redirecciones.
- **Cliente público:** no hay secreto de cliente; la seguridad del intercambio la da PKCE.
- **Solo cuentas propias.** Las rutas `/api/v1/belo/*` solo existen para espacios `owner`, y solo si el
  servidor tiene una `BELO_TOKEN_KEY` válida. En la demo responden 404.

## Scopes y herramientas de lectura

Para leer, Elo pide exactamente estos permisos:

```
account:read transactions:read vaults:read contacts:read deposits:read offline_access
```

`offline_access` permite renovar el acceso sin pedirte que vuelvas a autorizar. Con esos permisos, el
servidor de belo solo expone herramientas de lectura, y Elo usa las **8 de 8**. La lista está cerrada en el
código (`READ_TOOLS` en `backend/apoyo/belo/mcp_link.py`); el lector rechaza cualquier otra aunque alguien la
pidiera:

| Herramienta | Permiso | Para qué la usa Elo |
|---|---|---|
| `belo_get_balances` | `account:read` | Saldo disponible por moneda (tarjeta «Tu belo» y saldo del corte) |
| `belo_list_transactions` | `transactions:read` | Historial: últimos 10 de la tarjeta «Tu belo» y los cobros y gastos reales que alimentan el corte |
| `belo_get_transaction` | `transactions:read` | Detalle y estado actual (`pending`, `success`, `failed`) de un cobro real, al abrirlo en Actividad |
| `belo_list_vaults` | `vaults:read` | Alcancías, su saldo y su tasa; también da los ids para el detalle |
| `belo_get_vault` | `vaults:read` | Rendimiento real de cada alcancía (hoy, mes y total) en el Panel y en «Tu mes» |
| `belo_list_contacts` | `contacts:read` | «Elegir de mis contactos de belo» al registrar una persona: hasta 30, con búsqueda |
| `belo_get_contact` | `contacts:read` | El contacto elegido con sus cuentas completas, solo para rellenar «Dónde recibe» y la cuenta |
| `belo_get_deposit_addresses` | `deposits:read` | La sección «Cobra en belo» del Panel: dirección de depósito USDT y USDC, una por red |

Detalles de cada una:

- **Rendimiento real.** Con belo vinculado, el bloque «Rendimiento de este mes» deja de ser simulado: lleva
  la etiqueta «Datos reales de belo», suma lo ganado en el mes por las alcancías en dólares (USD, USDT,
  USDC) y lista cada alcancía con su tasa y lo ganado hoy y en total. Sin alcancías, lo dice. La demo de Lucía
  sigue con su rendimiento simulado y no llama a belo.
- **Contactos.** La lista muestra solo el nombre y el tipo de cuenta enmascarado (últimas 4 posiciones). El
  número completo solo viaja al elegir a esa persona, para rellenar el formulario, con `Cache-Control:
  no-store`, y no se escribe en los logs. La palabra secreta y la confirmación de la persona nueva no cambian:
  elegir un contacto no registra nada.
- **Direcciones de depósito.** Se muestran con la red indicada, un botón para copiar y el aviso «envía solo
  por esta red».
- **Detalle de un movimiento.** El estado se lee de belo cada vez que se abre (con la caché de 60 segundos de
  todo lo demás). La conciliación de la fase 2 usa su propio lector aislado (`apoyo.belo_write`, que ninguna
  ruta de lectura puede importar); la lectura de Actividad usa el lector de solo lectura y no duplica nada de
  la lógica de escritura.

### Reconectar para los permisos nuevos

Un vínculo hecho antes de pedir `contacts:read` y `deposits:read` sigue funcionando para todo lo anterior,
pero no para contactos ni direcciones de depósito. Elo guarda los permisos con que se obtuvo el vínculo: si
falta alguno, la API responde `{"status": "missing_permission"}` **sin llamar a belo** y la pantalla dice
«Reconecta belo para ver tus contactos» (o tus direcciones de depósito). Si belo mismo responde que falta el
permiso, pasa lo mismo. Para reconectar: botón «Reconectar belo» (cuando el sitio esté habilitado) o repetir
`deploy/belo-link-local.py`, que ya pide los permisos nuevos.

Cosas que conviene saber de las respuestas:

- Los montos son **cadenas decimales**. Se leen como `Decimal` y nunca pasan por `float`.
- Si la forma de `belo_get_balances` no se reconoce, la API responde 502 en vez de mostrar un saldo
  inventado.
- Si leer movimientos o alcancías falla pero el saldo sí llegó, la respuesta marca `partial: true` y
  muestra lo que sí se pudo leer.
- Un error de lectura se registra en el log del servidor por tipo de excepción, sin cuerpo ni tokens, y la
  persona ve un mensaje genérico.

## Tu mes con tu belo real (modo propuesta)

Una cuenta `owner` pasa a **modo real** cuando tiene belo vinculado, o cuando el registro ya guarda
movimientos reales suyos (así, un vínculo que se pierde no la devuelve al simulador). En ese modo:

- **Cobros y gastos reales.** Un ingreso en dólares desde el inicio del período (el último corte o, si aún
  no hay cortes, el inicio del mes) cuenta como cobro por repartir. Lo que pagas con belo aparece como gasto
  categorizado. Se leen movimientos hasta 62 días hacia atrás, con una caché de 60 segundos por espacio;
  antes de cada corte se vuelve a leer sin caché. El saldo es la suma de USD, USDT y USDC disponibles, a 1:1.
- **El corte propone, no ejecuta.** El corte reparte igual que siempre (pagos, familia, reserva, ahorro),
  pero cada línea queda en estado `proposed`: no pasa por el ejecutor y nada sale de tu cuenta. Una
  propuesta vale hasta que termina el mes de negocio del corte; después se ve como vencida.
- **Todo está rotulado.** «Tu mes» marca las líneas como «(propuesta)» y la API lo dice con
  `data_source: "belo_real"` y `proposal_mode: true` (ver [api.md](api.md)). La demo y las cuentas sin belo
  siguen en `data_source: "simulated"`.
- **Sin rendimiento inventado.** Con datos reales no se muestra el rendimiento del simulador: se muestra el
  real de tus alcancías (`belo_get_vault`), rotulado «Datos reales de belo».

El estado de cada propuesta vive en `belo_link.sqlite`, junto al vínculo, y no en el registro principal
(ver [datos.md](datos.md)).

## El flujo web

```mermaid
sequenceDiagram
    participant U as Navegador
    participant E as Elo (backend)
    participant B as belo (OAuth)
    U->>E: GET /api/v1/belo/connect
    E->>B: registro dinámico del cliente (una vez por redirect_uri)
    E->>E: guarda state + verifier PKCE cifrado, ligados al espacio
    E-->>U: {url} y cookie propia de 10 min
    U->>B: autoriza (solo lectura)
    B-->>U: redirige a /api/v1/belo/callback?code&state
    U->>E: callback (sin cookie de sesión)
    E->>E: valida state + cookie propia
    E->>B: canjea el code (PKCE)
    E->>E: guarda los tokens cifrados con Fernet
    E-->>U: 303 al panel
```

- El `state` es aleatorio, de un solo uso y vence a los 10 minutos.
- El callback llega desde otro sitio, así que la cookie de sesión (`SameSite=Strict`) no viaja. Por eso el
  callback se ata al espacio con el `state` guardado en el servidor **más** una cookie propia puesta al
  pedir la conexión. Sin las dos, el código no se canjea.
- Los tokens se guardan cifrados (Fernet) en `belo_link.sqlite`, un archivo aparte del registro. Nunca
  salen del módulo hacia la API ni hacia los logs.
- Si el refresco deja de funcionar porque revocaste el acceso, `GET /belo/summary` responde
  `{connected: false, reauth: true}` y la tarjeta te pide volver a conectar.
- «Desconectar» borra los tokens guardados. belo no ofrece un endpoint de revocación, así que para quitar
  el acceso por completo también debes hacerlo desde tu cuenta de belo.

## Cuando belo no acepta el dominio

belo acepta como redirección las direcciones `http` en loopback o los dominios `https` de su lista. Mientras
tu dominio no esté en esa lista, el registro del cliente falla con `invalid_redirect_uri` y Elo responde
`503 BELO_SITE_NOT_ENABLED`. La pantalla lo muestra como «sitio no habilitado». Reintentar no sirve: hay
que pedirle a belo que agregue el dominio. Cuando lo haga, el flujo web funciona **sin cambios de código**.

## Vínculo por operador (mientras tanto)

Mientras el dominio no está habilitado, el operador puede vincular la cuenta de una persona a su espacio
con un cliente OAuth en loopback, que belo sí acepta. El flujo web no se toca.

Piezas:

- `deploy/belo-link-local.py` corre en la máquina del operador: registra el cliente con redirección
  `http://localhost:8765/callback`, escribe la URL de autorización en un archivo (no abre el navegador),
  espera la vuelta con el código, canjea los tokens y los envía por entrada estándar al servidor. **Nunca
  imprime tokens.**
- `python -m apoyo.belo.operator` corre dentro del contenedor del backend con dos subcomandos:
  - `spaces` lista los espacios `owner` (id, nombre y fecha) en modo solo lectura y sin columnas sensibles;
  - `import --space-id <id>` recibe el vínculo por entrada estándar, lo guarda cifrado con `BELO_TOKEN_KEY`
    y solo imprime `vinculado` o un error fijo.

Pasos:

1. Lista los espacios `owner` en el servidor y elige el de la persona.
2. En tu máquina, corre el script con el id del espacio (el puerto 8765 debe estar libre).
3. Abre la URL que dejó el script en el navegador de la persona, inicia sesión en belo y aprueba.
4. El script canjea los tokens y los entrega al servidor, que responde `vinculado`.
5. Entra a Elo con esa cuenta: la tarjeta «Tu belo» debe mostrar saldo, movimientos y alcancías.

Detalles que importan:

- El vínculo guarda el `client_id` y el `redirect_uri` con que se obtuvo, y el refresco usa **esos**. Por eso
  sigue renovándose aunque el origen público de Elo sea otro.
- Si vinculas de nuevo, el vínculo nuevo reemplaza al anterior.
- Con `--out archivo.json` el script deja el JSON con permisos `0600` para que lo entregues tú; bórralo
  después.
- Errores comunes: `el espacio no existe o no es owner` (id equivocado), `BELO_TOKEN_KEY falta o no es una
  llave válida` (revisa el entorno) y `registro del cliente: HTTP 400` (belo rechazó la redirección; no
  cambies el puerto sin comprobarlo).

## Mover el ahorro a una alcancía (fase 2)

**Estado: apagada por defecto (`VAULT_MOVES_ENABLED=0`); construida y probada con un adaptador simulado; nunca corrió contra belo, porque belo no concede escritura a apps de terceros (se pidió `vaults:write` y se concedió solo `vaults:read`, 28-nov; ver [feedback-mcp-belo.md](feedback-mcp-belo.md)).** Todo lo
que sigue está cubierto por pruebas contra un adaptador simulado; Elo no ha movido dinero real con ella. Lo que
belo responde de verdad (nombres de herramientas, forma de las respuestas, si el código se escribe en Elo o
se aprueba en la app de belo) se descubre en la primera prueba, y por eso el código admite las dos
variantes.

### Qué hace y qué no

- Lleva el **ahorro** de un corte a **una alcancía tuya** en USDT o USDC. Es la única operación de
  escritura: un depósito a una alcancía propia. No hay transferencias a terceros, ni swaps, ni retiros.
- Solo existe para **un** espacio `owner`, el de `VAULT_MOVES_SPACE_ID`. Para cualquier otro (y para la
  demo), `/api/v1/vault-moves` responde 404, igual que con el flag apagado.
- Solo se mueven ahorros **nuevos**: posteriores al momento en que se vinculó la escritura. Cada ahorro
  mueve dinero una sola vez. La fuente puede ser un ahorro ejecutado (simulado) o una propuesta del corte
  sobre tu belo real.
- La tarjeta «Tu ahorro a tu alcancía» está en la Actividad de la cuenta `owner`.

### El camino de un movimiento

```mermaid
sequenceDiagram
    participant P as Persona (web)
    participant E as Elo (servicio)
    participant B as belo (MCP)
    P->>E: fija la alcancía de destino
    P->>E: propone mover un ahorro
    E->>E: política (etapa «proposal») y hash de la propuesta; vale 15 min
    P->>E: firma 1: aprueba ese hash exacto
    E->>E: política (etapa «pre_initiate»), decisión y start en una transacción
    E->>B: UNA llamada de depósito (clave de idempotencia)
    B-->>P: código por correo
    P->>E: firma 2: escribe el código (variante A)
    E->>B: confirma con el código
    E->>B: sondea el estado hasta que belo cierre
    E->>B: lee la alcancía y concilia
```

1. **Fijar la alcancía.** Elo lee tus alcancías (solo USDT y USDC) y tú fijas una. Cada fijación queda
   registrada con la sesión que la hizo. Si la cambias después de proponer, la aprobación falla con
   `PROPOSAL_CHANGED`.
2. **Proponer.** La política evalúa y, si pasa, queda una propuesta con su `proposal_sha256` (espacio,
   ahorro de origen, alcancía, moneda, montos, «primera vez» y versión de la política). Vence a los 15
   minutos.
3. **Firma 1, la tuya en la web.** Apruebas el hash exacto que viste. Nada de este camino lo dispara el
   modelo, Telegram ni un agente.
4. **Inicio.** En una sola transacción exclusiva se vuelve a evaluar la política con lecturas frescas de
   belo (alcancía y saldo), y se registran la decisión, el veredicto y el inicio. Desde aquí el movimiento
   ya cuenta como gastado.
5. **Depósito.** Una sola llamada a belo, con la clave `elo-<id del movimiento>` y un plazo de 60
   segundos.
6. **Firma 2, el código de belo.** En la **variante A**, belo manda un código a tu correo y lo escribes en
   Elo (de 4 a 10 dígitos, 3 intentos, ventana de 10 minutos por defecto). En la **variante B**, apruebas en
   la app de belo y Elo solo consulta. El código pasa por memoria hacia belo y no se guarda ni se registra.
7. **Cierre y conciliación.** Solo belo cierra un movimiento: `succeeded` o `failed` salen del estado que
   belo informa. Tras un éxito, Elo vuelve a leer la alcancía: debe haber subido al menos el monto movido
   (`reconciled`). Si no (`mismatch`), pausa los movimientos reales del espacio hasta que un operador
   revise.

Mientras un movimiento sigue abierto, Elo lo sondea con espera creciente: cada 10 segundos los primeros 10
minutos, cada minuto hasta la hora y cada 10 minutos hasta las 24 horas. Pasado ese plazo solo lo resuelve
un operador. El sondeo lo hace el **scheduler** del servidor en cada vuelta (cada `SCHEDULER_INTERVAL_SECONDS`,
15 por defecto, que es entonces la espera mínima real), aunque nadie tenga la web abierta; abrir el
movimiento en la web también sondea, con la misma espera. Cada llamada a belo respeta la espera de su
etapa, así que varias vueltas seguidas no la multiplican.

La persona ve cuatro estados: **pendiente**, **confirmado**, **fallido** y **en revisión** (belo no
confirmó ni rechazó). Los estados internos están en [api.md](api.md).

### Guardas

El detalle está en [seguridad.md](seguridad.md#escritura-en-belo-mover-el-ahorro-a-una-alcancía). En corto:
lista blanca de herramientas con hash del esquema, permisos mínimos, topes por operación, por día y por
mes, primera vez de 1.00, una escritura nunca se reintenta, lo desconocido cuenta como gastado, llave de
cifrado aparte, firmante aislado por tests de imports y conciliación contra belo.

### Vincular y encender (operador)

1. En tu máquina, `deploy/belo-write-local.py --list-tools` hace el OAuth en loopback pidiendo **solo**
   `vaults:read vaults:write` (sin `offline_access`) y lista las herramientas que belo ofrece, con el hash
   de su esquema. Con eso se arma `BELO_WRITE_TOOLS`.
2. El mismo script entrega el token al servidor (`--space-id`); allí,
   `python -m apoyo.vault_moves.operator import-write --space-id <id>` lo recibe por entrada estándar y lo
   guarda cifrado con `BELO_WRITE_TOKEN_KEY`. Si el permiso trae algo fuera de ese conjunto, lo rechaza y
   deja constancia.
3. El token **no se renueva**: dura lo que dura y se reconecta.
4. Con `VAULT_MOVES_ENABLED=1`, `VAULT_MOVES_SPACE_ID`, `BELO_WRITE_TOKEN_KEY`, `BELO_WRITE_TOOLS` y los
   topes configurados, el backend habilita la función. Los topes por operación, día y mes valen 0 por
   defecto: sin ellos, no se mueve nada.

#### Aprobar desde el celular (`--paste`)

Si solo tienes el celular a mano, ambos scripts (`belo-write-local.py` y `belo-link-local.py`) aceptan `--paste`:

1. El script hace todo igual (descubrimiento, registro con redirect `http://localhost:8765/callback`, PKCE y
   `state`) y escribe la URL de autorización en su archivo de siempre, pero **no levanta servidor**.
2. Abre esa URL en el celular y aprueba. La página de vuelta (`localhost`) da error en el celular: es lo
   esperado. La barra de direcciones muestra la URL completa con `code` y `state`.
3. Esa URL se deja en el archivo de `--paste-file` (por defecto `%TEMP%\belo-callback-url.txt`). El script
   lo revisa cada segundo, hasta 15 minutos. Un archivo viejo se borra al arrancar.
4. Valida `state`, canjea con el verificador y sigue como siempre (progreso n/5, entrega por ssh o `--out`).
   Al terminar borra el archivo pegado, sea cual sea el resultado. Si la URL trae `error`, o el `state` no
   coincide, sale con código distinto de 0 sin canjear. Nunca imprime el `code` ni los tokens.

Listar las herramientas de escritura en este modo:

```
uv run --with httpx --with mcp python deploy/belo-write-local.py --paste --list-tools
```

(`--paste-file RUTA` cambia el archivo; sumando `--space-id <id>` con `--host` o `--out`, entrega el token.)

El mismo comando de operador tiene `moves` (lista el estado de cada movimiento), `pause` (pausa o reanuda los
movimientos del espacio) y `resolve` (cierra a mano un movimiento en estado `unknown` después de mirar la
app de belo; queda auditado).

### Lo que falta

- Probarla contra belo real: la primera operación, con el tope de la primera vez, y confirmar cuál de las
  dos variantes del código usa belo.
- Hasta entonces, no la enciendas con dinero que te importe. No debería cambiarse sin revisar
  [seguridad.md](seguridad.md) y los riesgos aceptados.

## El código por correo

En belo, cualquier operación que mueve dinero exige un **código que llega por correo a la persona**. Es una
decisión de belo y encaja con el principio de Elo: el agente propone y ordena, **tú decides**.

- El corte sobre tu belo real solo propone. El ejecutor sigue operando sobre el simulador.
- Para el movimiento a una alcancía, ese código es la segunda firma, después de la tuya en la web. Elo no
  tiene acceso a ese correo y tampoco busca la forma de esquivar el paso.
- El guardián, los topes y tu aprobación son la primera línea de defensa; el código de belo es la segunda,
  fuera del alcance de Elo.

## Variables y archivos

| Qué | Dónde |
|---|---|
| `BELO_TOKEN_KEY` | Llave Fernet (32 bytes en base64 url-safe). Vacía apaga la función. Se genera con `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `PUBLIC_ORIGIN` | De aquí sale la redirección del flujo web: `{PUBLIC_ORIGIN}/api/v1/belo/callback` |
| `APOYO_BELO_LINK_DB_PATH` | Ruta de `belo_link.sqlite`; por defecto, dentro del directorio de datos |
| `VAULT_MOVES_ENABLED` | `0` por defecto. Con `1` exige las tres siguientes; si falta alguna, el backend no arranca |
| `VAULT_MOVES_SPACE_ID` | El único espacio `owner` habilitado |
| `BELO_WRITE_TOKEN_KEY` | Llave Fernet **distinta** de `BELO_TOKEN_KEY`; cifra el token de escritura. Es un secreto |
| `BELO_WRITE_TOOLS` | JSON con los nombres de las herramientas y el hash de su esquema; sale de `--list-tools` |
| `VAULT_FIRST_TIME_CAP` y `VAULT_FIRST_TIME_COUNT` | Tope de la primera vez (1.00 por defecto) y cuántos movimientos conciliados cuentan como «primera vez» (1) |
| `VAULT_PER_MOVE_CAP`, `VAULT_DAILY_CAP`, `VAULT_MONTHLY_CAP` | Topes por operación, por 24 horas móviles y por mes. Vacío vale 0: no se mueve nada |
| `VAULT_MOVE_CODE_WINDOW_MIN` | Minutos para escribir el código (10) |
| `APOYO_BELO_MOVES_DB_PATH` | Ruta de `belo_moves.sqlite`; solo se abre con la función encendida |

Si cambias o pierdes `BELO_TOKEN_KEY`, los vínculos de lectura existentes dejan de poder leerse y cada
persona tiene que reconectar. Lo mismo vale para `BELO_WRITE_TOKEN_KEY` con el vínculo de escritura.
