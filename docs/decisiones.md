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

## 8. belo en solo lectura; el movimiento real pide a la persona

**Qué.** La integración real con belo pide únicamente permisos de lectura, y el cliente rechaza cualquier
herramienta fuera de una lista cerrada de tres. El reparto opera sobre un simulador detrás del mismo puerto.

**Por qué.** En belo, mover dinero exige un código que llega por correo a la persona. Es una barrera de
seguridad real y encaja con el principio de Elo: el agente propone y ordena, **tú decides**. Construir una
escritura que la rodee sería contraproducente. Leer ya da valor (ver tu saldo y tus movimientos) con un
riesgo mucho menor, y deja la ruta clara para una integración de escritura futura.

**Costo.** Hoy Elo no reparte dinero real. La demo lo muestra con un simulador y lo rotula así.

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

## Decisiones menores que conviene conocer

- **Espacios aislados por visitante** en la demo: cada quien tiene el suyo, sembrado, y no hay forma de
  afectar a otro.
- **404 y nunca 403** para recursos de otro espacio, para no revelar que existen.
- **Un solo guardián para web y Telegram.** El canal solo cambia cómo se identifica quien decide.
- **Sin reintentos en los avisos de Telegram.** La web muestra lo mismo y nada depende del aviso.
- **El LLM es opcional.** Si falta, el bot cae a reglas sin red y el reparto sigue igual.
- **El correo de las cuentas no se guarda.** Se ata el espacio al `uid`.
