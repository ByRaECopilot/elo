# Decisiones clave

Estas son las decisiones que más condicionan el código. Cada una dice qué se decidió, por qué y qué
cuesta. Si vas a cambiar alguna, entiende primero la razón: casi todas existen para que un error, un
mensaje malicioso o una caída no termine moviendo dinero de forma equivocada.

## 1. El modelo interpreta; el guardián decide

**Qué.** El LLM solo convierte texto libre en datos: borrador de plan, clasificación de mensajes del bot,
categoría de un gasto. Calcular montos, ordenar pagos y permitir o frenar un movimiento lo hace código
determinista: un planificador puro (sin E/S, sin reloj, sin `float`) y una política pura que evalúa todas
las reglas.

**Por qué.** Un modelo de lenguaje puede equivocarse con total seguridad y es manipulable con texto. Si
puede escribir en el camino del dinero, un mensaje bien armado es un ataque. Con esta separación, lo peor
que puede hacer el modelo es proponer un borrador malo, que tú ves y firmas (o no). Su salida se valida
contra un esquema, nunca trae ni recibe identificadores de cuentas, y el reparto no depende de que el modelo
responda.

**Costo.** El producto es menos «mágico»: el agente propone y la persona firma. Es deliberado.

**Cómo se hace cumplir.** Un test sobre el árbol de sintaxis falla si los módulos del agente o del LLM
importan al ejecutor o a belo.

## 2. Registro append-only y estado derivado

**Qué.** Ninguna fila del registro se actualiza ni se borra (triggers que abortan). Un cambio es una fila
nueva, y el estado vigente es la última. El estado de una intención no se guarda: se deriva con una consulta.

**Por qué.** Cuando el sistema decide sobre dinero, necesitas poder reconstruir qué sabía en cada momento y
por qué actuó. Además elimina una clase entera de errores: no existe «se me olvidó actualizar el estado».
Un historial inmutable también hace evidente cualquier intento de reescribirlo.

**Costo.** Consultas con «la última fila» y un esquema con más tablas. Las correcciones de datos son filas
nuevas, no parches.

## 3. Dinero con enteros y `Decimal`; el backend entrega el texto

**Qué.** Los montos son enteros en la unidad mínima y las cotizaciones son `Decimal` construidos desde
texto. `float` no existe en el camino del dinero. La API manda cada monto con un campo `display` ya
formateado y el frontend lo pinta sin tocarlo.

**Por qué.** La suma de decimales binarios no es exacta, y en un reparto las cuentas deben cuadrar al
centavo. Mostrar exactamente lo que calculó el backend evita que la pantalla y el registro diverjan. Los
redondeos tienen dirección explícita: un porcentaje baja (un tope no se excede) y un débito sube (se
reserva de más).

**Costo.** El frontend no puede reformatear montos por su cuenta; si necesita otro formato, el backend lo
provee.

## 4. Fallar cerrado y tratar lo desconocido como gastado

**Qué.** La ejecución se registra en dos pasos (inicio y resultado). Un inicio sin resultado es `unknown` y
cuenta como dinero comprometido. Saldo ilegible, sin cotización o con un destino sin verificar: se bloquea.
Una aprobación que nadie decide a tiempo no se envía.

**Por qué.** Entre «mandé la orden» y «el proveedor confirmó» hay un hueco donde se puede caer la red. Si
en ese hueco asumes éxito, pierdes el rastro de un pago que quizá no salió; si asumes fallo, puedes pagar
dos veces. Asumir «ocupado» es el único default seguro. Una clave de idempotencia por intención y una
ejecución por intención cierran el resto.

**Costo.** A veces Elo reserva dinero de más durante un rato. Es preferible a lo contrario.

## 5. Nada dispara un pago salvo el corte de un plan firmado

**Qué.** Un cobro, un mensaje de Telegram o el modelo no pueden crear una orden de pago. Toda intención nace
de un plan, y todo plan de un corte, que lo dispara el calendario firmado (o, en la demo, tu sesión). Cada
corte es único por `(espacio, instante)`.

**Por qué.** Reduce la superficie de ataque a un solo punto de entrada que es predecible, idempotente y
auditable. Un atacante que controle un chat, una cuenta de destino o hasta el modelo no encuentra un
camino que cree un pago. Se verifica con tests: el bot no alcanza al pipeline, y `insert_intent` solo se
llama desde el pipeline.

**Costo.** No hay «paga esto ahora» por chat. Para la mayoría de las personas es una ventaja, no una
limitación.

## 6. Palabra secreta acordada por llamada, verificada antes del modelo

**Qué.** Cada cuenta de destino nueva de un familiar queda retenida hasta que el familiar confirma por
Telegram una palabra que la persona le dijo por teléfono. Se guarda solo un hash (scrypt, con sal por
ronda), tres fallos en 24 horas retienen la cuenta, y el texto de una verificación abierta se trata como
intento antes de cualquier llamada al modelo.

**Por qué.** El fraude típico es cambiar la cuenta de destino. Una confirmación por un canal distinto
(llamada) prueba que quien recibe es quien la persona espera, y que no la cargó mal. Que la palabra nunca
llegue al modelo, ni a logs ni a tablas, evita fugas por el lado menos controlable del sistema. Nadie puede
confirmar su propia palabra: el dueño del espacio no puede abrir la invitación de su familiar.

**Costo.** Una fricción inicial por cada cuenta nueva, y la seguridad depende de que la palabra no sea
trivial (riesgo aceptado, documentado en [seguridad.md](seguridad.md)).

## 7. Un solo worker, con el estado en memoria

**Qué.** Los límites de frecuencia, los locks por espacio y los topes diarios del modelo viven en la
memoria del proceso. El backend corre con un worker de uvicorn.

**Por qué.** Un proyecto de este tamaño no justifica una cola ni un almacén externo, y SQLite con un único
escritor lo hace simple y correcto. Las transacciones críticas usan `BEGIN IMMEDIATE`, y un `asyncio.Lock`
por espacio serializa cortes, decisiones y firmas sin infraestructura extra.

**Costo.** No escala horizontalmente tal cual. Escalar exigiría mover los límites y los locks a un almacén
compartido y cambiar la base de datos. Está declarado como límite del diseño, no como un descuido.

## 8. belo en lectura por defecto; el movimiento real pide a la persona

**Qué.** La integración real con belo para leer pide únicamente permisos de lectura, y el cliente rechaza
cualquier herramienta fuera de una lista cerrada de tres. El reparto opera sobre un simulador detrás del
mismo puerto; sobre tu belo real, el corte solo propone. La escritura, que llegó después, es un camino
aparte con sus propias guardas (decisión 11).

**Por qué.** En belo, mover dinero exige que la persona lo apruebe en la app de belo, que le manda una notificación.
Es una barrera de seguridad real y encaja con el principio de Elo: el agente propone y ordena, **tú decides**. Construir una
escritura que la rodee sería contraproducente. Leer ya da valor (ver tu saldo y tus movimientos) con un
riesgo mucho menor, y deja la ruta clara para una integración de escritura futura.

**Costo.** El corte no reparte dinero real: sobre datos reales propone, y la demo lo muestra con un
simulador y lo rotula así. Lo único que podrá mover dinero es el depósito del ahorro, y está apagado.

## 9. Barrera de versión por huella del esquema, sin migrar en sitio

**Qué.** Al arrancar se compara un hash del esquema esperado con el del archivo. Si no coinciden, en
desarrollo se aparta el archivo viejo y se crea uno nuevo; en producción el backend no arranca.

**Por qué.** Evita tener que acordarse de subir un número de versión: cualquier cambio mueve la huella.
Y en producción, arrancar con un esquema distinto sobre dinero es peor que no arrancar. Nunca se borra ni se
migra automáticamente: la persona operadora decide qué hacer con los datos.

**Costo.** Cada cambio de esquema en producción es una operación consciente (respaldar, apartar y
recrear), y no hay migraciones automáticas.

## 10. Fronteras entre módulos comprobadas por tests

**Qué.** Un test recorre el árbol de sintaxis de cada módulo y prueba, con casos negativos para cada forma
de `import`, que ciertas dependencias no existen (por ejemplo, el bot no importa al ejecutor ni al
pipeline). El módulo `app.py` es la única raíz de composición que ve todo.

**Por qué.** Las reglas de arquitectura que solo viven en un documento se erosionan con el primer atajo. Si
el compilador de tests las rechaza, no dependen de que alguien las recuerde en una revisión. Los puertos
(`ports.py`) permiten que un módulo use a otro sin importarlo.

**Costo.** Cuando necesitas una dependencia nueva entre módulos, debes pensarla: o la expones como un puerto
o discutes el cambio de la regla.

## 11. Mover dinero real solo hacia una alcancía propia, con doble firma y el código de belo

**Qué.** La única escritura que Elo puede hacer en belo es depositar el ahorro de un corte en **una
alcancía tuya** (USDT o USDC). No hay transferencias a terceros, ni swaps, ni retiros. Cada movimiento
lleva dos firmas: la tuya en la web, sobre el hash exacto de la propuesta, y el código que belo manda a tu
correo. Corre con lista blanca de herramientas y hash de su esquema, permisos mínimos, topes por operación,
día y mes, un primer movimiento de 1.00, una sola llamada sin reintentos, conciliación contra la alcancía y
una llave de cifrado distinta de la de lectura. Todo está **apagado por defecto** (`VAULT_MOVES_ENABLED=0`)
y habilitado para un único espacio.

**Por qué.** Repartir de verdad es lo que el producto promete, pero el costo de equivocarse con dinero real
es alto y asimétrico. Elegir como destino una alcancía **propia** acota el peor caso: un error mueve plata
de una cuenta tuya a otra tuya, no a un tercero. La doble firma pone a la persona dos veces en el camino
y deja fuera al modelo, a Telegram y a cualquier agente. El código de belo es una barrera real que no
intentamos esquivar. No reintentar y contar lo incierto como gastado aplican la decisión 4: ante la duda,
reservamos de más, nunca pagamos dos veces. La lista blanca con hash del esquema hace que un cambio en las
herramientas de belo detenga el envío en lugar de enviar algo distinto de lo firmado. El firmante vive
detrás de una frontera de imports comprobada por tests (decisión 10), y su registro es aparte y
append-only para no obligar a recrear el principal.

**Costo.** Es más complejo que «ejecutar el reparto»: otro registro, otra política, otro archivo y varias
llaves. Y está **construida y probada con un adaptador simulado; nunca corrió contra belo, porque belo no tiene un permiso para mover dinero a una alcancía (se pidió `vaults:write` y volvió solo `vaults:read`)**, así
que los nombres de herramientas, las respuestas y la variante del código se confirman en la primera prueba
real, con el tope más bajo. Hasta entonces permanece apagada.

**Cómo se hace cumplir.** Tests de política y de servicio con el adaptador falso (incluidos los fallos
ambiguos y la conciliación), un test de configuración que impide encenderla a medias, y un test sobre el
árbol de sintaxis que aísla al firmante y a su llave.

## Decisiones menores que conviene conocer

- **Espacios aislados por visitante** en la demo: cada quien tiene el suyo, sembrado, y no hay forma de
  afectar a otro.
- **404 y nunca 403** para recursos de otro espacio, para no revelar que existen.
- **Un solo guardián para web y Telegram.** El canal solo cambia cómo se identifica quien decide.
- **Sin reintentos en los avisos de Telegram.** La web muestra lo mismo y nada depende del aviso.
- **Sobre tu belo real, el corte propone.** Una cuenta con belo vinculado reparte con tus cobros y gastos
  reales, pero cada línea es una propuesta rotulada, sin ejecutar, y vale hasta el fin del mes.
- **El corte de la demo es rápido.** Los cortes de demo vencidos corren antes que otras tareas del
  scheduler y la pantalla los espera con una consulta por segundo; la animación del reparto cabe en 6 s.
- **El LLM es opcional.** Si falta, el bot cae a reglas sin red y el reparto sigue igual.
- **El correo de las cuentas no se guarda.** Se ata el espacio al `uid`.
