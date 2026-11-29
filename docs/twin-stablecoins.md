# Twin Stablecoins (solo lectura)

Elo lee de la red datos de referencia de las Twin Stablecoins y los pone al lado de lo que ya propone con tu belo:
**cuánto cuesta cambiar de moneda dentro de belo**, **cuánto costaría cambiar en el pool de Twin** y **cuánto rinde hoy el
vault de Twin** de esa moneda. Es solo lectura y solo referencia: Elo propone y tú decides; no envía transacciones, no
firma, no guarda llaves y no mueve dinero.

## Qué se lee y de dónde sale

| Dato | Cómo se lee | Fuente |
|---|---|---|
| Costo de cambiar **dentro de belo** (la bolsa) | Bid y ask del par `USDT/<token>` de belo frente a su mid (el promedio de ambos). Dólares → moneda local paga el bid: `(1 − bid/mid) × 100`; moneda local → dólares cobra el ask: `(1 − mid/ask) × 100`. La bolsa lee las dos puntas: la de entrada a la moneda y la de salida de ella | `https://api.belo.app/public/price` (belo sí publica bid, ask y spread por par) |
| Costo de cambiar **en el pool de Twin** (solo «dónde ahorrar») | `get_dy` del pool de Curve del token (Arbitrum) para USD 100 (dólares → moneda local), contra el mid de belo | Pool de la tabla de Twin + el mismo precio público de belo |
| Rendimiento del vault «<token> Prime» | Cálculo desde la cadena con la fórmula publicada de Morpho: cada mercado paga `(e^(tasa·segundos) − 1) × utilización × (1 − comisión)`; el vault rinde lo que presta sobre lo que tiene depositado, menos sus comisiones y con su tope `maxRate` | Vault Morpho V2 de la tabla de Twin y los mercados de Morpho Blue a los que presta |

Todo son llamadas `eth_call` (de lectura) a un RPC público de Arbitrum, siempre sobre el bloque `latest`. Las direcciones
viven en una sola tabla con su fuente, `backend/apoyo/twin/registry.py`; la fuente es la página oficial de Twin:
<https://twinfinance.notion.site/hackathon-belo-twin-stablecoins>.

Tokens: ARGt, BRAt, COLt, PERt, MEXt, CHLt y BOLt (1:1 con la moneda local, ERC-20 de 18 decimales). Elo usa el de la
moneda de la persona: en la demo, Lucía vive en Lima, así que compara con **PERt**.

### Cómo se calcula

- **Costo en el pool.** Para 100 USD (monto de referencia fijo: la caché no depende del monto), `get_dy(i, j, dx)` da
  cuánto saldría. Costo = `(1 − recibido / (entregado × mid)) × 100`, en `Decimal`. El orden de las monedas **no se supone**: se lee con `coins(i)` y debe ser
  exactamente el token y USDT0 de la tabla; si el pool no coincide, no se cotiza. Es el costo de la ida (dólares → moneda local); volver tiene su propio costo, que puede ser mayor, y en «dónde ahorrar» el
  texto lo aclara. Un costo del pool que no es positivo
  (el pool da más que el mid) **no se muestra como cifra**: ni «0 %» ni «menos de 0,01 %». Ese costo es solo una parte de
  mover el ahorro a Twin (faltan el retiro de belo y el gas de Arbitrum, que Elo no calcula), así que el texto dice qué
  falta en vez de dar un número que sugiera un cambio casi gratis. El pool de estos tokens es de tipo twocrypto: `get_dy` usa
  `uint256` (la variante `int128` revierte).
- **Rendimiento del vault.** Los vaults de Twin son Morpho Vault V2 con un adaptador que presta en mercados de Morpho Blue.
  Elo lee cuánto tiene el vault en cada mercado y la tasa de cada uno (`borrowRateView` de la IRM). El rendimiento del vault
  es lo prestado × lo que paga cada mercado, **dividido entre todo lo depositado**: lo que está sin prestar no rinde. Por eso
  Elo muestra tres cifras: lo que rinde el vault hoy, cuánto paga el mercado donde sí presta y qué parte está prestada.
  No hay indexador ni API de Morpho para estos vaults (no están listados), por eso se calcula desde la cadena; si el vault
  no tiene la forma esperada (otra versión u otro adaptador), no se calcula nada y Elo lo dice.

## Dónde aparece

- **Bolsa para Elo.** El movimiento es dentro de belo, así que el costo que muestra y pesa es el de belo, no el del pool:
  «Cambiar te costaría ~X % hoy (precio público de belo, compra contra venta; belo te muestra el costo final antes de
  confirmar)». El perfil **arriesgado** descuenta ese costo de la mejora de un año antes de decidir si compensa (y cotiza
  también la salida de la moneda, no solo la entrada); los perfiles conservador y moderado nunca salen de los dólares. Sin
  precio, o sin un costo positivo, vuelve al texto de siempre y al criterio de siempre.
- **Elo elige dónde ahorrar** (la pantalla del corte y «Tu mes»; el feed, las órdenes, las decisiones y el aviso de Telegram
  no consultan Twin). Después de la propuesta de belo, que no cambia,
  agrega una frase como «En Twin (PERt) el vault rinde hoy X % frente a Y % en tu alcancía de belo… Para moverlo hace falta
  salir de belo: tú decides». Con el costo del pool, si es positivo, dice «sin contar el retiro de belo ni el gas de
  Arbitrum»; si no, dice que no calcula cuánto costaría moverlo porque faltan el cambio, el retiro de belo y el gas.
- **Si Twin no responde**, el texto vuelve al de antes y lo dice («No pude consultar Twin ahora, así que esta propuesta es solo
  con tus alcancías de belo»). Nunca se inventa una cifra.

## Qué no es

- **No es una promesa de rendimiento.** El rendimiento de Twin lo genera DeFi de terceros: es variable, no está garantizado y
  puede bajar o perderse. Está en moneda local (PERt), no en dólares: sumaría el riesgo del tipo de cambio.
- **No es una recomendación de mover el ahorro.** Mover implica salir de belo; Elo no lo hace ni lo propone ejecutar.
- **Los pools y los vaults son de terceros.** Operan de forma independiente de Twin: «cualquier rendimiento, retorno o
  resultado financiero de usar Twin Stablecoins en protocolos DeFi lo determinan esos protocolos, no Twin. Twin no avala,
  garantiza ni asume responsabilidad por ninguna aplicación DeFi de terceros» (página oficial de Twin).
- **No es el costo final.** Es la cotización de referencia de un pool; el precio que paga la persona lo muestra belo antes de
  confirmar.

## Capacidades

El adaptador `twin` (`backend/apoyo/twin/`) declara `read_fx_quote` (nueva) y `read_vault_yields` y **nada más**: ni
`transfer`, ni `swap`, ni `write_vault_deposit`, ni `move_between_vaults`. Con `TWIN_ENABLED=0` no declara nada y las
funciones vuelven al texto de antes. Un test fija que el conjunto declarado no incluye ninguna capacidad de escritura.

## Defensas

- Solo `eth_call` sobre `latest` (y `eth_chainId`, una vez, en el primer lote); no hay camino a transacciones ni a llaves.
  El RPC debe ser `https://` y responder la cadena Arbitrum One (42161); si no, no se lee nada.
- Tiempo: 3 s por solicitud y hasta **6 s por lectura entera** (el vault necesita varios lotes seguidos en frío). Una lectura
  que falla espera 60 s antes de volver a la red. Caché de 5 minutos por lectura; la forma fija del vault (adaptadores,
  mercados y sus parámetros) se lee una vez por hora, así que una lectura en caliente son dos lotes.
- Las lecturas simultáneas comparten una sola consulta (seis pantallas abiertas con la caché fría hacen una lectura).
- Tope de 600 llamadas por hora al RPC (el público no es nuestro).
- Tope de verosimilitud: un rendimiento mayor a 1000 % anual, un vault que presta más de lo que dice tener o un pool que
  pagara más del doble del precio medio son datos rotos de la fuente y se tratan como «sin dato», nunca como una cifra.
- La URL del RPC no se escribe en los logs (algunos proveedores llevan la clave en la ruta).
- Cualquier falla (red, timeout, JSON ilegible, un contrato que revierte, el tope) termina en «sin dato» y el texto de respaldo.

## Variables

| Variable | Qué hace |
|---|---|
| `TWIN_ENABLED` | `1` por defecto. Con `0` el adaptador no declara capacidades y no sale a la red |
| `ARBITRUM_RPC_URL` | RPC público de Arbitrum (solo lectura). Por defecto `https://arb1.arbitrum.io/rpc` |

## Cómo verificar una cifra

Cualquiera puede repetir las lecturas contra la cadena (Arbitrum One, chainId 42161) con cualquier cliente de `eth_call`:
`coins(0)`, `coins(1)` y `get_dy(1, 0, 100000000)` en el pool; `adaptersLength()`, `adapters(0)` y `totalAssets()` en el vault;
`marketIds(i)` en el adaptador; `market(id)`, `position(id, adaptador)` e `idToMarketParams(id)` en Morpho Blue y
`borrowRateView(params, market)` en la IRM del mercado. Los selectores de cada función están fijados en
`backend/apoyo/twin/abi.py` y un test comprueba que son el keccak256 de su firma.
