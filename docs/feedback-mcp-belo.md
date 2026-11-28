# Feedback para belo: Agentic Banking MCP V1.0

> Desde la experiencia real de integrar el MCP de belo en **Elo**, un acompañante financiero
> para el apoyo familiar. Medido el 28 de noviembre de 2026, durante la hackathon.
> Lo escribimos con cariño y con datos: queremos que el próximo equipo integre más rápido.

## Resumen

**Lo que funcionó muy bien:**

- **Montos como strings decimales.** Las descripciones de las herramientas lo advierten de
  forma explícita («never parse them as floats»). Es la práctica correcta para dinero y nos
  ahorró una clase entera de errores de redondeo.
- **Descripciones de herramientas claras y con guía de uso.** Explican la paginación y cuándo
  hacer polling después de una confirmación. Un agente puede usarlas sin leer documentación
  aparte.
- **Código por correo en cada operación.** Es una garantía sólida de control humano y encaja
  con el principio de Elo: «Tú decides».
- **Las 8 herramientas de lectura cubren lo esencial.** Elo usa las 8, verificadas con una cuenta real (28-nov):
  saldos, movimientos, detalle de movimiento, alcancías, detalle de alcancía, contactos,
  detalle de contacto y direcciones de depósito.

**Lo que más nos frenó**, en orden de impacto: la lista cerrada de redirect URIs en el
registro dinámico (bloqueante para apps web), la falta de sandbox, la dificultad de cargar
saldo desde Perú y la imposibilidad de descubrir las herramientas de escritura sin pedir
permisos de escritura.

## Hallazgos, ordenados por impacto

### 1. El registro dinámico rechaza redirect URIs https de apps web propias

- **Problema:** el registro dinámico de clientes (DCR) solo acepta redirects http en loopback,
  hosts https de una lista permitida o esquemas de app.
- **Evidencia:** registrar `https://elo.raulvergara.com/api/v1/belo/callback` devuelve
  `400 invalid_redirect_uri` con el mensaje «Redirect URIs must be http on the loopback
  interface, or an allowed https host or app scheme». La guía pública no menciona esta
  restricción. Pedimos el alta del host por el grupo de la hackathon.
- **Impacto para quien integra:** una app web desplegada no puede conectar usuarios reales
  hasta que alguien de belo agregue su host. Se descubre tarde, al primer intento de conexión,
  y bloquea la demo de punta a punta.
- **Sugerencia:** documentar la restricción en la guía; publicar un proceso de alta de hosts
  para participantes (formulario o canal con tiempo de respuesta), o permitir hosts verificados
  por dominio (por ejemplo, con un registro DNS o un archivo en `/.well-known/`).

### 2. No hay ambiente de pruebas (sandbox)

- **Problema:** no existe cuenta de prueba ni saldo ficticio para probar herramientas de
  escritura.
- **Evidencia:** para leer datos reales tuvimos que cargar saldo real a la cuenta del autor, y una
  prueba de «mover a alcancía» tendría que hacerse con ese dinero real. Elo no movió dinero: la escritura
  no se concede a apps de terceros (ver el hallazgo añadido al final), así que la fase 2 quedó
  construida y probada con un adaptador simulado, sin correr nunca contra belo.
- **Impacto para quien integra:** cada prueba de escritura tendría costo y riesgo reales. Eso
  empuja a probar menos, justo en las operaciones que más conviene probar.
- **Sugerencia:** un sandbox con saldos ficticios para la hackathon, aunque sea limitado
  (alcancías y transferencias entre cuentas de prueba).

### 3. Cargar saldo desde Perú no es directo

- **Problema:** la app no ofrece carga con tarjeta ni transferencia local en Perú. belo lo
  reconoció en el kickoff: Yape y Plin están pendientes.
- **Evidencia:** la única vía que encontramos fue recibir USDT o USDC desde otra billetera.
- **Impacto para quien integra:** junto con el hallazgo 2, probar cualquier escritura desde
  Perú exige tener cripto en otra billetera. Es una barrera alta para equipos sin esa
  experiencia.
- **Sugerencia:** mientras llegan Yape y Plin, el sandbox resolvería esto; como alternativa,
  un pequeño saldo de cortesía para las cuentas inscritas en la hackathon.

### 4. Los scopes ocultan las herramientas que no autorizan

- **Problema:** `list_tools` solo devuelve las herramientas que permiten los scopes otorgados.
- **Evidencia:** con scopes de lectura, `list_tools` devuelve 8 herramientas. Las de escritura
  no aparecen y no hay forma de conocer sus nombres ni sus esquemas sin pedir permisos de
  escritura.
- **Impacto para quien integra:** para diseñar con mínimo privilegio necesitas saber qué
  existe antes de pedirlo. Hoy la única forma es pedir más permisos de los que necesitas, lo
  contrario de lo que conviene en banca.
- **Sugerencia:** publicar un catálogo de herramientas con sus esquemas de entrada y salida,
  o un modo de descubrimiento sin permisos que liste todas las herramientas marcando cuáles
  requieren qué scope.

### 5. El SDK de MCP sobreescribe el scope pedido

- **Problema:** el SDK oficial de MCP para Python (versión 2.3) reemplaza el scope que pide
  el cliente por el que publican los metadatos del recurso (`scopes_supported`).
- **Evidencia:** como los metadatos anuncian todos los scopes, el flujo estándar del SDK pide
  todos. Para pedir solo lectura tuvimos que armar a mano la URL de authorize.
- **Impacto para quien integra:** quien use el SDK sin revisar la URL termina pidiendo
  permisos de escritura sin saberlo, y el usuario ve una pantalla de consentimiento más
  amplia de lo necesario.
- **Sugerencia:** no anunciar todos los scopes como default en los metadatos del recurso, o
  documentar el comportamiento y el ajuste necesario en la guía.

### 6. La confirmación por código no se refleja en el esquema

- **Problema:** el código por correo es una gran decisión de diseño, pero el esquema no dice
  dónde se completa la confirmación ni en qué estado queda la operación mientras tanto.
- **Evidencia:** desde la definición de la herramienta no queda claro si el usuario debe
  pegar el código en el cliente (el agente) o confirmarlo en la app de belo.
- **Impacto para quien integra:** el agente no sabe qué decirle al usuario ni cuándo
  reintentar. Termina adivinando o haciendo polling a ciegas.
- **Sugerencia:** indicar en el esquema el canal de confirmación (cliente o app de belo) y
  exponer un estado consultable, por ejemplo `pending_confirmation`, con su vencimiento.

### 7. Los tipos de movimiento no tienen vocabulario documentado

- **Problema:** los movimientos traen un tipo (por ejemplo `deposit`, `payment`, `transfer`
  con `direction`) sin una lista oficial de valores posibles.
- **Evidencia:** clasificamos los movimientos por inferencia a partir de los datos que vimos.
- **Impacto para quien integra:** un tipo nuevo o poco frecuente puede quedar mal
  clasificado; en un producto que muestra cuánto se envía a la familia, eso es un número
  equivocado frente al usuario.
- **Sugerencia:** documentar un enum con todos los tipos, el significado de `direction` y
  una regla para valores futuros (por ejemplo, «ignorar o tratar como `other`»).

## Lo que haríamos con más herramientas

Elo hoy lee y propone; con escrituras disponibles (y siempre con la confirmación por código
como freno), podríamos cerrar el ciclo del apoyo familiar:

- **Transferir para el apoyo familiar.** Enviar el monto acordado a un contacto, con el
  usuario aprobando cada envío.
- **Convertir ARS.** Proponer el momento y el monto de conversión, y ejecutarlo con
  confirmación.
- **Pagos fijos.** Programar el envío mensual a la familia como un compromiso visible, no
  como un débito oculto.
- **Congelar la tarjeta como freno de emergencia.** Que el usuario pueda decirle a Elo
  «congela mi tarjeta» ante un gasto que no reconoce, y que ocurra en segundos.

Gracias al equipo de belo por abrir el MCP y por la apertura en el grupo. Si algún hallazgo
no se reproduce de su lado, con gusto compartimos más detalle.

## Hallazgo añadido (28-nov-2026, 13:05): la escritura no se concede a apps de terceros

- **Problema:** al pedir `vaults:read vaults:write` en el registro dinámico, la pantalla de consentimiento muestra solo «Ver las alcancías y lo que rindió cada una», y el canje del code devuelve `scope: vaults:read`. El permiso de escritura se descarta sin aviso.
- **Evidencia:** consentimiento y canje reales con la cuenta del autor (flujo loopback con PKCE). Una app no puede depositar ni en una alcancía propia del usuario.
- **Impacto para quien integra:** no se puede probar ninguna operación que mueva dinero, aunque el usuario quiera darle el permiso. Elo tiene construido el depósito a alcancía con doble firma, topes y el código por correo de belo, pero queda apagado.
- **Sugerencia:** documentar qué scopes de escritura se conceden y a quién, y ofrecer un camino de verificación de apps para la hackathon (o un sandbox) para que el usuario pueda autorizar escrituras acotadas, por ejemplo solo `vaults:write` hacia alcancías propias.
