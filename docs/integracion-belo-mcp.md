# Integración con belo (MCP)

belo publica un servidor MCP (Model Context Protocol) con el que una aplicación puede leer una cuenta con
permiso de la persona. Elo lo usa para mostrar tu saldo, tus movimientos, tus alcancías y lo que rinden, para
mostrar tus contactos y tus direcciones de depósito, para armar tu mes con datos reales y, apagada y sin correr nunca
contra belo (construida y probada con un adaptador simulado; belo no ofrece un permiso para mover dinero a una alcancía), para mover tu ahorro a una alcancía. Esta página
cuenta qué hace, qué no hace y por qué está pensado así.

## Resumen honesto

| Tema | Estado |
|---|---|
| Lectura real de saldo, movimientos y alcancías | Funciona y está verificada con una cuenta real |
| Las 8 herramientas de lectura | 8 de 8 herramientas de lectura del MCP verificadas con una cuenta real (28-nov), en producción. Contactos y direcciones de depósito piden permisos nuevos: un vínculo anterior debe **reconectarse** (ver abajo) |
| «Tu mes con tu belo real» | Construido. En cuentas `owner` con belo vinculado, tus cobros y gastos reales alimentan el corte y «Tu mes». El corte corre en **modo propuesta**: no mueve dinero |
| Conexión desde el navegador (OAuth) | Construida. En el hackathon belo acepta solo logins que vuelven a una app local (loopback), así que hoy se usa el puente de operador; si belo habilita `elo.raulvergara.com`, cualquier persona conecta su cuenta desde la web |
| Vínculo por operador | Funciona hoy: un script en la máquina del operador completa el OAuth con un cliente en loopback |
| Escritura que belo ofrece | La pantalla de consentimiento (28-nov) ofrece, desmarcadas por defecto, **hacer pagos con Pix, convertir entre monedas y enviar transferencias**; cada operación que mueve plata la apruebas tú en tu app de belo. El puente de descubrimiento (`--discover`) listó las herramientas reales. Elo tiene construidas las **transferencias belo→belo** y el **cambio USDT↔soles** para las órdenes (apagados por defecto, tope de 1 USDT compartido; [transferencias](#transferencias-por-belo-para-las-órdenes), [cambio](#cambio-de-moneda-por-belo-usdt--soles)); Pix no se usa. Elo no ha movido dinero real |
| Lecturas que aún no usamos | Ver las transferencias, buscar destinatarios de Pix y ver el precio de un pago |
| Mover a una alcancía (fase 2) | **Existe y está apagada: belo no tiene un permiso para mover dinero a una alcancía** (se pidió `vaults:write` y volvió solo `vaults:read`, 28-nov; ver [feedback-mcp-belo.md](feedback-mcp-belo.md#hallazgo-añadido-28-nov-2026-1305-lo-que-ofrece-de-verdad-la-pantalla-de-consentimiento)). Está construida y probada con un adaptador simulado y nunca corrió contra belo. Elo no ha movido dinero real |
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
permiso, pasa lo mismo. Para reconectar: botón «Reconectar belo» (si el dominio está habilitado en belo) o repetir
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

En el hackathon, belo acepta como redirección las direcciones `http` en loopback; los dominios `https`
dependen de su lista. Mientras el dominio no esté en esa lista, el registro del cliente falla con
`invalid_redirect_uri` y Elo responde `503 BELO_SITE_NOT_ENABLED`. La pantalla lo muestra como «sitio no
habilitado». Reintentar no sirve: la conexión se hace por el puente de operador. Si belo habilita el dominio, el
flujo web funciona **sin cambios de código**.

## Vínculo por operador

Con los accesos que hay en el hackathon, el operador vincula la cuenta de una persona a su espacio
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

## Transferencias por belo para las órdenes

**Estado: apagadas por defecto (`ORDERS_TRANSFER_ENABLED=0`); construidas y probadas contra un belo simulado que sirve el esquema real; todavía no corrieron contra belo. Elo no ha movido dinero real.**

Las herramientas y sus esquemas salen del descubrimiento hecho con el dueño (`--discover`, 28-nov), guardado en
[`belo-mcp-tools.json`](belo-mcp-tools.json): 18 herramientas, 7 de escritura (cotizar y confirmar una transferencia, un swap y
un pago de Pix, más la aceptación de los términos del pago de Pix). El scope concedido fue `account:read contacts:read
deposits:read pix:read pix:write swaps:execute transactions:read transfers:initiate transfers:read vaults:read`. En esta
etapa Elo usa cinco: `belo_preview_transfer`, `belo_confirm_transfer`, `belo_preview_swap`, `belo_confirm_swap` y `belo_get_transaction`. Pix no se usa.

### Cómo aprueba belo (Elo no maneja códigos)

`belo_confirm_transfer` no ejecuta nada: belo le pide al titular que apruebe. En su propia cuenta responde
`awaiting_approval` con `approvalExpiresAt` y el titular aprueba o rechaza desde la app de belo, que le manda una notificación; en
otros casos devuelve un enlace de belo para revisar y confirmar. Después belo pasa a `pending` y a `success` o `failed`; un
`failed` con `approval.status` `rejected` o `expired` no ejecutó nada. Por eso Elo no pide ni recibe ningún código: le dice a la
persona «aprueba en tu app de belo» (o le muestra el enlace) y lee el resultado con `belo_get_transaction`. Elo no llama a
`confirm` con `waitForApproval`: sondea el estado, que solo lee.

### El flujo, paso a paso

1. **Orden.** «Paga 1 dólar a Arjun» (web o Telegram). El modelo solo lee: el destino sale de los ya registrados, el monto y la
   moneda salen de lo que la persona escribió. Todo pedido espera su OK.
2. **Reglas duras, en código.** Solo belo→belo (BELOTAG), solo USDT, solo a un destino de tipo usuario de belo ya registrado y
   con su palabra secreta confirmada. Tope por operación y por día (24 horas móviles) solo si se configura `ORDERS_TRANSFER_CAP_MINOR`; sin la variable no hay tope. Si el destino es una
   cuenta bancaria u otra moneda, no hay riel: queda como **propuesta** y el texto lo explica («belo no tiene un riel hacia
   cuentas bancarias de Perú»).
3. **Cotización.** `belo_preview_transfer(address, addressType, currency, quoteAmount)`. Elo exige que belo cotice exactamente lo
   pedido: el mismo monto, comisión 0 (belo→belo es gratis) y al menos 45 segundos de vida. Si no, no se ofrece.
4. **Se muestra** el monto, la comisión, el cambio, lo que se descuenta (`debits`) y cuándo vence, junto con la tarjeta de OK.
5. **OK final en Elo** (la aprobación del guardián: pausa, kill switch y ventana de aprobación siguen valiendo).
6. **Confirmación, una sola vez.** Si la cotización venció, no se confirma: la orden falla («repite la orden para pedir otra»).
   Elo anota el inicio **antes** de llamar a belo y nunca reenvía un `confirm`.
7. **«Aprueba en tu app de belo»** (o el enlace de belo). La orden queda en «sin confirmar» (cuenta como gastada).
8. **Cierre.** Un trabajo del planificador lee `belo_get_transaction` hasta `success` o `failed` y anota el resultado en el
   registro principal (`execution_results`) y en el registro de eventos de las transferencias.

La orden «Paga 200 a mi cuenta del BCP» sigue en modo propuesta: belo no tiene un riel a bancos peruanos.

### Qué se enciende y cómo

1. Importar el token de escritura con el puente en su modo de **mínimo privilegio**: `belo-write-local.py --transfers --paste
   --space-id <id> --host usuario@host`. Pide solo `account:read transactions:read transfers:read transfers:initiate` (nada de
   Pix ni de swap), se niega a entregar un token con algo más y lo importa con `import-write --transfers`, que también lo
   rechaza. El modo `--discover` (descubrimiento) puede traer Pix y swap y solo entra con `--discovery`: sirve para descubrir,
   no para operar.
2. En el servidor: `ORDERS_TRANSFER_ENABLED=1` y `BELO_WRITE_TOKEN_KEY` (la misma llave del vínculo de escritura); sin la llave
   el backend no arranca con el flag prendido. `ORDERS_TRANSFER_SPACE_ID`: con un id fija el único espacio que puede operar; vacío
   o `*` abre a **cualquier** espacio que tenga guardado su propio permiso de escritura (F-34). En el modo abierto cada espacio
   opera solo con SU token (cada llamada a belo lo pide por el id del espacio; sin token propio no hay llamada), con SU propio
   tope y con su propio candado de confirmación.
3. La capacidad `transfer` se declara para belo real **solo** si la bandera está prendida, el espacio está habilitado (el id fijo,
   o cualquiera si la variable está vacía o es `*`), la cuenta sigue permitida por `BELO_WRITE_ALLOWED_EMAILS` y el vínculo
   de escritura vigente de ese espacio incluye `transfers:initiate`. Con ella, las órdenes de ese espacio se ejecutan por belo; **el corte
   automático sigue solo proponiendo** (la transferencia real existe únicamente para lo que la persona pide y aprueba).
4. Con dinero real, el servicio y el vínculo miden el tiempo con el reloj del sistema, nunca con el de la demo: con
   `DEMO_CLOCK_START` definido, el backend no arranca con las transferencias encendidas.
5. Los datos viven en `belo_transfers.sqlite` (tabla de eventos append-only). Cada orden deja además su `execution_starts`
   (proveedor `mcp`) y su `execution_results` en el registro principal.

## Cambio de moneda por belo (USDT ↔ soles)

**Estado: apagado por defecto (`ORDERS_SWAP_ENABLED=0`); construido y probado contra un belo simulado que sirve el esquema real; todavía no corrió contra belo. Elo no ha movido dinero real.**

La orden «Pasa 1 USDT a soles» (o «cambia», «convierte»; y la vuelta, «Convierte 3.45 soles a USDT») usa `belo_preview_swap`
y `belo_confirm_swap`, con los hashes del catálogo ([`belo-mcp-tools.json`](belo-mcp-tools.json)). Es el mismo camino que la
transferencia: el guardián, la cotización antes del OK, el OK final en Elo, **un solo** `confirm`, la aprobación del titular en
la app de belo y el sondeo de `belo_get_transaction`. El candado, el sondeo, el reloj real, el kill switch y «lo desconocido cuenta
como gastado» son los mismos, porque es el mismo servicio.

- **Se lee con código, sin modelo.** La frase se interpreta con una expresión cerrada (`parse_swap_order`): el monto y las
  monedas son lo que la persona escribió. Cualquier otra moneda («a euros»), un monto con más de dos decimales o una frase que
  mezcla otra orden no es un cambio.
- **Un solo par:** `USDT/PERt` (los soles de belo), en las dos direcciones. USDT → soles es `SELL` con el monto en USDT; soles →
  USDT es `BUY` con el monto en soles. El cliente rechaza cualquier otro par o combinación antes de abrir una conexión.
- **La cotización** trae `id`, `price`, los montos de las dos patas y `expiresAt`. Elo exige: la pata pedida igual al monto; el
  `price` coherente (0,5 %) con las dos patas; y el precio **dentro de la banda bid/ask pública de belo** (la misma lista de
  precios públicos que usa la cotización del peso) con una holgura de 2 %. Si el precio se sale, o si belo no publica el par y no
  hay con qué comparar, la cotización queda `unavailable` y no se crea nada. Una respuesta cuyas patas no se pueden leer
  exactamente una vez cada una (USDT y soles) también.
- **La intención** nace como un pago propio hacia la meta del espacio, por su valor en USDT: no es un ahorro del corte
  (`savings_conversion`), así que ni el corte, ni la bolsa ni los movimientos a alcancías la ven como suya. Un ahorro del corte
  en un espacio real no tiene riel (`NO_RAIL`).
- **El tope es UNO solo, compartido con las transferencias y propio de cada espacio:** 1 USDT (o su equivalente en soles, medido
  en la pata de USDT de la cotización) por operación y **1 USDT al día en total** entre transferencias y cambios (24 horas
  móviles) **por espacio**: lo que gasta un espacio nunca consume el de otro. Elegí un tope
  compartido, y no uno propio, porque lo que cuida es cuánto dinero real puede mover Elo en un día, no por qué riel sale.
- **Se enciende** con `ORDERS_SWAP_ENABLED=1`, `ORDERS_SWAP_SPACE_ID` (el mismo valor que `ORDERS_TRANSFER_SPACE_ID`, si
  ambos están prendidos: un id, o vacío/`*` para cualquier espacio con permiso guardado) y `BELO_WRITE_TOKEN_KEY`. La capacidad `swap` se declara solo con la bandera, el espacio y un vínculo
  vigente que incluya `swaps:execute`. El vínculo se importa con el puente `--swaps` (solo `account:read transactions:read
  swaps:execute`), o `--transfers --swaps` si también transfieres.

## Mover el ahorro a una alcancía (fase 2)

**Estado: apagada por defecto (`VAULT_MOVES_ENABLED=0`); construida y probada con un adaptador simulado; nunca corrió contra belo, porque belo no tiene un permiso para mover dinero a una alcancía (se pidió `vaults:write` y volvió solo `vaults:read`, 28-nov; ver [feedback-mcp-belo.md](feedback-mcp-belo.md#hallazgo-añadido-28-nov-2026-1305-lo-que-ofrece-de-verdad-la-pantalla-de-consentimiento)).** Todo lo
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

## Descubrir las escrituras que belo ofrece (`--discover`)

La pantalla de consentimiento de belo ofrece, desmarcadas, pagos con Pix, convertir y enviar transferencias. Los nombres
y esquemas reales de esas herramientas solo aparecen con el permiso concedido, así que hay un modo para verlos sin
fijar `vaults:write` (que no existe):

```
uv run --with httpx --with mcp python deploy/belo-write-local.py --discover --paste --space-id <id> --host usuario@host
```

- **Qué pide:** los scopes que belo publica en sus metadatos, sin `offline_access` ni `vaults:write`. Con `--scope "a b"`
  pide los que indiques (nunca esos dos) y con `--no-scope` no manda scope: belo decide qué mostrar. La pantalla sale
  completa y el titular marca «Enviar transferencias» (y lo que quiera) con su propia mano; nada se marca por él.
- **Qué imprime:** el scope concedido y, de cada herramienta de escritura que el MCP lista, nombre, hash del `inputSchema` y
  el esquema. Si no lista ninguna, avisa que falta marcar la casilla. Nunca imprime tokens, `code` ni `verifier`.
- **Qué guarda:** el listado completo (lecturas y escrituras, con descripción y pistas) en `docs/belo-mcp-tools.json`
  (`--tools-out` lo cambia). Es la entrada para integrar las órdenes; revísalo antes de commitearlo.
- **Qué entrega:** con `--space-id`, el token (sin refresh token) por ssh y entrada estándar a
  `python -m apoyo.vault_moves.operator import-write --space-id <id> --discovery`, que lo guarda cifrado con
  `BELO_WRITE_TOKEN_KEY`. `--discovery` acepta los scopes reales concedidos, solo con forma válida de nombre; sin esa
  bandera el comando sigue aceptando solo los de alcancías. Un vínculo así no habilita mover a una alcancía.
- **`--paste`** funciona igual que en los demás modos, para aprobar desde el celular.
- **Variables:** `BELO_WRITE_TOKEN_KEY` en el servidor y `ELO_SSH_HOST` (o `--host`) en la PC del dueño.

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

## La aprobación en la app de belo

En belo, cualquier operación que mueve dinero exige que **la persona la apruebe en la app de belo**, que le manda una
notificación (la guía de belo habla de un código por correo; en la cuenta propia lo que se vio es esta aprobación en la app).
Es una decisión de belo y encaja con el principio de Elo: el agente propone y ordena, **tú decides**.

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

Aparte de belo, Elo puede leer de la red (solo lectura, solo referencia) el costo de cambiar de moneda y el rendimiento del
vault de Twin: no es parte de esta conexión ni usa su token; ver [twin-stablecoins.md](twin-stablecoins.md) (`TWIN_ENABLED`,
`ARBITRUM_RPC_URL`).

Si cambias o pierdes `BELO_TOKEN_KEY`, los vínculos de lectura existentes dejan de poder leerse y cada
persona tiene que reconectar. Lo mismo vale para `BELO_WRITE_TOKEN_KEY` con el vínculo de escritura.

## Conectar pegando la dirección de vuelta

belo acepta como redirección solo `http` en loopback o los dominios `https` de su lista, y no agregará el
dominio de Elo durante el hackathon. Por eso, con `LOOPBACK_PASTE_ENABLED` encendido (por defecto en prod),
cualquier persona vincula su cuenta desde la web sin pasar por un operador: Elo registra el cliente con
`http://127.0.0.1:8765/callback` y la persona le pega a Elo la dirección a la que belo intentó volver. No es el
mismo cliente que el del puente de operador: el puente registra `http://localhost:<puerto>/callback`, este modo
`http://127.0.0.1:8765/callback`, y cada uno tiene su propio `client_id`. Verificado contra belo: el registro dinámico con
`redirect_uris: ["http://127.0.0.1:8765/callback"]` responde `201`.

```mermaid
sequenceDiagram
    participant U as Navegador (Elo)
    participant T as Pestaña nueva (belo)
    participant E as Elo (backend)
    participant B as belo (OAuth)
    U->>E: GET /api/v1/belo/connect
    E->>B: registro dinámico (redirect http://127.0.0.1:8765/callback; una vez)
    E->>E: guarda state + verifier PKCE cifrado, ligados al espacio
    E-->>U: {url, mode: "paste"}
    U->>T: abre url (pestaña nueva)
    T->>B: aprueba (solo lectura)
    B-->>T: intenta volver a http://127.0.0.1:8765/callback?code&state (no carga: es normal)
    T-->>U: la persona copia la dirección de la barra
    U->>E: POST /api/v1/belo/paste {url} (sesión + CSRF)
    E->>E: valida la dirección, el state de esta sesión y su vigencia
    E->>B: canjea el code (PKCE)
    E->>E: guarda los tokens cifrados con Fernet
    E-->>U: {connected: true}
```

- **La ventana guía** (tarjeta «Tu belo» y «Reconectar belo») dice, antes de aprobar, que se hace así porque belo no
  aprobó el dominio de Elo. Avisa también de lo que belo va a mostrar: «belo no verificó esta app ni su nombre. Si la
  autorizás, el acceso se entrega a localhost:8765». Es normal: ese acceso termina en Elo, el servidor de este sitio.
  La frase «Este acceso es de solo lectura» solo aparece si los permisos pedidos son de lectura (`read_only` en la
  respuesta de `/belo/connect`). Tres pasos: aprueba en belo, la página no va a cargar y es normal, toca la barra de
  direcciones y copia. Junto al campo de pegado: «Esta dirección abre tu belo: pégala solo aquí. Nadie de Elo ni de belo
  te la va a pedir.»
- El campo de texto para pegar la dirección está visible desde el inicio. Al volver a la pestaña de Elo
  (`visibilitychange` o `focus`) aparece además «Pegar desde belo», que lee el portapapeles con el permiso del
  navegador. Si el navegador lo niega, o lo copiado no es la dirección de belo, un mensaje dice cómo copiarla. Los
  caracteres invisibles que arrastra el copiado (ancho cero, marcas bidireccionales) se quitan antes de leerla.
- En este modo el `state` vence a los **5 minutos** (10 en el flujo directo).
- El cliente OAuth (`client_id`) se guarda **por `redirect_uri`**: si el redirect vigente cambia (de loopback al dominio), el
  cliente se vuelve a registrar solo con el nuevo y los vínculos ya guardados siguen sirviendo con el suyo. Con
  `LOOPBACK_PASTE_ENABLED=0`, o el día que belo apruebe el dominio, `/belo/connect` y `/belo/write/connect` usan el dominio y
  el flujo directo funciona solo (ver «Los dos modos» abajo). Si belo entrega un cliente fijo al aprobar la aplicación, basta
  `BELO_CLIENT_ID` (y `BELO_CLIENT_SECRET` si emitió uno) para usarlo en vez del registro, **solo con el redirect directo**
  (`LOOPBACK_PASTE_ENABLED=0`): en modo pegar se ignora y rige el registro dinámico. Un vínculo ya hecho con el cliente fijo se sigue
  renovando con su secreto aunque se vuelva a modo pegar. Con el cliente fijo, un token de **lectura** cuyo permiso concedido se
  salga del de lectura no se guarda, y una renovación con permisos de más borra el vínculo y pide reconectar.
- El puerto (8765) y la ruta (`/callback`) son fijos y tienen que coincidir con lo registrado. Si el puente de
  operador corre a la vez en esa PC con su servidor local, la vuelta le llega a él y no a la página de error; el
  `state` no le corresponde y la dirección copiada sigue sirviendo.
- Los códigos de error de `POST /belo/paste` están en [api.md](api.md); por qué es seguro, en
  [seguridad.md](seguridad.md#conectar-belo-pegando-la-dirección-de-vuelta).

| Variable | Qué hace |
|---|---|
| `LOOPBACK_PASTE_ENABLED` | `1` (por defecto con `APP_ENV=prod`): registro loopback y dirección pegada. `0`: redirección directa al dominio, para la lectura **y** la escritura |
| `BELO_CLIENT_ID` / `BELO_CLIENT_SECRET` | Opcionales: el cliente OAuth fijo que belo entregue al aprobar la aplicación. Con id y `LOOPBACK_PASTE_ENABLED=0`, no hay registro dinámico (en modo pegar se ignoran para conexiones nuevas). El secreto (si existe) solo viaja al endpoint de tokens de belo y solo con ese cliente; nunca sale en `repr` ni en logs |
| `LOOPBACK_PASTE_ALLOWED_EMAILS` | Lista separada por comas de emails (se comparan en minúsculas) a los que se ofrece el modo pegar. Vacía: todas las cuentas. Gobierna solo la lectura. Ver abajo |
| `BELO_WRITE_ALLOWED_EMAILS` | Gobierna solo el permiso de **escritura** desde la web, igual en modo pegar y en redirect. Lista de emails, o `*` (solo, sin más emails; mezclarlos impide el arranque) = toda cuenta con email **verificado**. Vacía: **nadie** (fail-closed). Sin definir: toma el valor de `LOOPBACK_PASTE_ALLOWED_EMAILS` (un `*` ahí no abre la escritura), **salvo** con `ORDERS_*_SPACE_ID` abierto (vacío o `*`): ahí sin definir = nadie, y el backend lo avisa en el log al arrancar |

### Permitir que Elo opere desde la web (F-30)

Hasta ahora el permiso de escritura solo entraba por el puente de la PC (`belo-write-local.py --paste`). Con la tarjeta «Tu belo» ya
conectada, la persona puede darlo desde la web con el botón **«Permitir que Elo opere»**, que reutiliza el modo pegar:

1. El botón solo aparece si el servidor lo ofrece (`GET /belo/write/status`): el email verificado está en
   `BELO_WRITE_ALLOWED_EMAILS` (o la variable es `*` y la cuenta tiene email verificado; vacía = nadie), hay vínculo de
   lectura y las transferencias (`ORDERS_TRANSFER_*`) o los cambios (`ORDERS_SWAP_*`) están encendidos para ese espacio.
2. La ventana explica antes de aprobar: «Este permiso deja que Elo prepare cambios y transferencias; cada uno lo apruebas tú en la
   app de belo», lista los permisos que pide en palabras, repite el aviso de no pegar la dirección en otro sitio y guía
   «Compartir → Copiar».
3. Se pide el scope mínimo (`account:read transactions:read`, más `transfers:read transfers:initiate` y/o `swaps:execute` según lo
   encendido), con un `state` de escritura de 5 minutos y de un solo uso. La dirección pegada se canjea en `POST /belo/write/paste`.
4. Antes de guardar, Elo comprueba que la cuenta de belo que aprobó el permiso es **la misma** del vínculo de lectura (si no, o si no se
   puede comprobar, `400 BELO_WRITE_ACCOUNT_MISMATCH` y no se guarda nada). belo no expone una identidad (no hay herramienta de perfil),
   así que se compara con ambos tokens una huella de lo que leen con `account:read` y `transactions:read`: los saldos por moneda
   (iguales) y los últimos movimientos (coinciden, con tolerancia de uno nuevo entre las dos lecturas). Una cuenta sin movimientos no
   se puede comprobar: se rechaza hasta que tenga uno.
5. El token se guarda **cifrado en el vínculo de escritura** (el mismo que llena el puente), con la misma validación que
   `import-write`: un permiso de más (Pix, `offline_access`…) o la falta del que habilita la función lo rechazan y no se guarda nada.
   El vínculo de lectura no se toca.
6. **Quitar el permiso:** el botón «Quitar el permiso de escritura» (`POST /belo/write/revoke`) borra el token local. Elo no puede
   revocar dentro de belo: el mensaje dice cómo quitarlo también allí (revocar el acceso de «Elo» en las aplicaciones conectadas).

7. **Sin lectura no hay escritura.** Desconectar la lectura también revoca el permiso de escritura, y las funciones de escritura exigen
   que la lectura siga vinculada: si se pierde, lo ya aprobado no se confirma y lo nuevo no se cotiza.

El puente de la PC sigue funcionando igual y sirve como respaldo.

### Los dos modos de conexión (lectura y escritura)

| | Pegar (`LOOPBACK_PASTE_ENABLED=1`) | Redirect (`=0`, cuando belo apruebe el dominio) |
|---|---|---|
| Redirect pedido a belo | `http://127.0.0.1:8765/callback` | `https://<dominio>/api/v1/belo/callback` |
| Lectura | `GET /belo/connect` → `mode: paste` → `POST /belo/paste` | `GET /belo/connect` → `mode: direct` → `GET /belo/callback` |
| Escritura | `GET /belo/write/connect` → `mode: paste` → `POST /belo/write/paste` | `GET /belo/write/connect` → `mode: direct` → `GET /belo/callback` con un `state` `w.` |
| Qué ata la vuelta a la persona | la sesión (el `state` es de su espacio) | el `state` guardado y una cookie Lax de este navegador (la de sesión es Strict y no viaja) |
| Vida del `state` de escritura | 5 min, un solo uso | 5 min, un solo uso |

Un solo callback atiende a los dos: el prefijo `w.` del `state` lo manda a la escritura, y el resultado vuelve al panel con
`?belo=write_ok` o `?belo=write_error` (la lectura, `ok`/`error`). La escritura **vuelve a comprobar la compuerta** (espacio
`owner`, lista de emails, lectura vinculada, función encendida, mismo permiso que se pidió) antes de canjear el code, porque en
esa vuelta no hay sesión. `POST /belo/write/paste` responde `404` en modo redirect. Runbook del cambio de modo:
`spec/operations/cuando-belo-apruebe-el-dominio.md`.

### Quién puede usar el modo pegar

Con `LOOPBACK_PASTE_ALLOWED_EMAILS` no vacía, solo las cuentas cuyo **email verificado** de Firebase está en la lista
ven el modo: las demás reciben de `GET /belo/connect` el mismo `503 BELO_SITE_NOT_ENABLED` de un sitio no habilitado,
y `POST /belo/paste` responde `404`. El email solo está a la vista al iniciar sesión, así que en ese momento se guarda
una **huella con sal** (no el texto) en `belo_link.sqlite`; en cada inicio de sesión se renueva, y un email sin
verificar la borra. Quien ya tenía sesión abierta antes de poner la lista tiene que volver a iniciar sesión. Quitar un
email de la lista surte efecto de inmediato, sin tocar las cuentas. El email nunca se escribe en los logs.

### Probarlo a mano

1. Con una cuenta `owner` (inicio de sesión de Google), abre «Tu belo» y pulsa «Conectar belo».
2. Lee el aviso, pulsa «Abrir belo» y aprueba en la pestaña nueva. La página siguiente no carga.
3. Toca la barra de direcciones, copia todo y vuelve a Elo: pulsa «Pegar desde belo». El panel se recarga con
   «belo conectado, solo lectura».
