# Arquitectura

Elo es una aplicación web con un backend en Python que concentra toda la lógica de dinero, un frontend
React que solo muestra lo que el backend le dice, y un bot de Telegram que comparte el mismo guardián que
la web. Este documento describe las piezas, quién puede hablar con quién y qué pasa cuando llega la hora
de repartir un cobro.

## Vista general

```mermaid
flowchart LR
    subgraph Cliente
        PWA["Frontend React (PWA)"]
        TG["Telegram"]
    end

    subgraph Borde
        CADDY["Caddy (HTTPS, cabeceras, tope de cuerpo)"]
    end

    subgraph Backend["Backend FastAPI (1 worker)"]
        API["API REST /api/v1"]
        BOT["Bot de Telegram"]
        SCH["Scheduler (cada 15 s)"]
        PIPE["Pipeline: run_cut"]
        PLAN["Planificador (puro)"]
        POL["Política (pura)"]
        GUARD["Guardián"]
        EXEC["Ejecutor"]
        VER["Verificación (palabra secreta)"]
        AG["Agente + cliente LLM"]
    end

    DB[("Registro SQLite append-only")]
    LLM["Modelo de lenguaje (API compatible con OpenAI)"]
    SIM["Simulador de belo"]
    MCP["MCP de belo (lectura)"]
    VM["Movimientos a una alcancía (apagado por defecto)"]
    WR["Firmante belo_write"]

    PWA --> CADDY --> API
    TG --> CADDY --> BOT
    API --> GUARD
    API --> PIPE
    API --> VER
    BOT --> GUARD
    BOT --> VER
    BOT --> AG
    API --> AG
    AG --> LLM
    SCH --> PIPE
    PIPE --> PLAN
    PIPE --> GUARD
    GUARD --> POL
    GUARD --> EXEC
    EXEC --> SIM
    API -. lectura .-> MCP
    API -- contrato --> VM
    VM --> WR
    WR -. escritura .-> MCP
    PIPE --> DB
    GUARD --> DB
    VER --> DB
```

Lo importante del diagrama es lo que **no** tiene: no hay flecha del LLM al ejecutor, ni del bot al
ejecutor, ni del bot al pipeline. Esas ausencias están impuestas por tests (ver más abajo).

## Los componentes

| Componente | Carpeta | Qué hace |
|---|---|---|
| Dominio | `backend/apoyo/domain` | Tipos puros, `Money`, formato de montos, códigos de política y los puertos entre módulos (`ports.py`). No importa nada del resto |
| Configuración | `backend/apoyo/config.py` | `Settings` tipado; la fuente son variables de entorno. Valida el arranque (en producción exige una sal de sesión propia) |
| Registro | `backend/apoyo/ledger` | Esquema SQLite, repositorios, la barrera de versión del esquema y las consultas que arman el estado de la política |
| Calendario | `backend/apoyo/cuts` | Funciones puras que calculan el próximo corte y cuáles pagos propios tocan en cada uno |
| Planificador | `backend/apoyo/planner` | Código puro, sin E/S ni reloj: dado el cobro, el plan firmado y el estado, calcula montos y orden |
| Política | `backend/apoyo/policy` | Función pura `evaluate`: aplica todas las reglas y devuelve el peor resultado |
| Guardián | `backend/apoyo/guardian` | Veredictos, aprobaciones, recomprobación justo antes de ejecutar y llamada al ejecutor |
| Ejecutor | `backend/apoyo/executor` | El único que invoca la operación sobre belo |
| Pipeline | `backend/apoyo/pipeline` | `run_cut`: orquesta un corte y es el único que crea intenciones de pago |
| Scheduler | `backend/apoyo/scheduler` | Tarea asyncio del ciclo de vida: sincroniza, caduca aprobaciones y dispara los cortes que tocan. Los cortes de demo vencidos de todos los espacios corren primero, antes de categorizar gastos con el modelo, para que el «Simular corte» de una persona no espere a otra |
| Verificación | `backend/apoyo/verification` | Palabra secreta del destinatario: normalizar, hash con scrypt, rondas e intentos |
| Agente y LLM | `backend/apoyo/agent`, `llm` | Borrador del plan, clasificación de mensajes y categoría de gastos; cliente compatible con OpenAI, por defecto DeepSeek |
| Telegram | `backend/apoyo/telegram` | Bot (polling o webhook), invitaciones, avisos y bandeja de salida |
| Belo | `backend/apoyo/belo` | Puerto de lectura y operación, simulador, cliente MCP de solo lectura, datos reales con su modo propuesta (`real.py`) y herramienta de operador |
| Contrato de movimientos | `backend/apoyo/vault_contract` | Tipos y un puerto (`VaultMovesPort`) que es lo único que la API conoce de mover el ahorro. Sin E/S, sin llaves, sin cliente de belo |
| Movimientos a una alcancía | `backend/apoyo/vault_moves` | Política pura de movimientos reales, servicio (proponer, firma 1, inicio, código, sondeo —también desde el scheduler—, conciliación), registro propio `belo_moves.sqlite` y comando de operador. Con el flag apagado no se construye ni abre nada |
| Firmante | `backend/apoyo/belo_write` | Único camino de escritura hacia belo: lista blanca de herramientas con hash del esquema, adaptador MCP, cifrado del token de escritura y un adaptador falso para tests |
| Aviso de faltante | `backend/apoyo/shortfall` | Compara lo libre con los pagos que vencen antes del próximo cobro esperado (cálculo puro en `domain/shortfall.py`), alimenta la tarjeta del Panel y avisa por Telegram una vez por faltante. Archivo propio `shortfall.sqlite` |
| Gastos | `backend/apoyo/expenses` | Categoriza lo que pagas con la tarjeta y lo deja a disposición de «Tu mes» |
| Cuentas | `backend/apoyo/auth` | Verifica ID tokens de Firebase en el servidor |
| API | `backend/apoyo/api` | Routers, sesión, CSRF, límites de frecuencia y formato de errores |
| Raíz de composición | `backend/apoyo/app.py` | Único lugar que ve todo a la vez y conecta los puertos |
| Frontend | `frontend/src` | React 18, Vite, TypeScript y Tailwind 4; PWA instalable |

### Fronteras que verifican los tests

`backend/tests/test_import_boundaries.py` recorre el árbol de sintaxis de cada módulo y falla si alguien
cruza una línea prohibida. Las tres que sostienen el diseño:

1. `apoyo.agent` y `apoyo.llm` nunca alcanzan al ejecutor ni a belo. El modelo no tiene camino hacia el
   dinero.
2. `apoyo.telegram` y `apoyo.verification` no alcanzan, ni de forma transitiva, al ejecutor, a belo ni al
   pipeline. Un mensaje de chat no puede crear un pago; recibe el guardián y el verificador como puertos.
3. `Ledger.insert_intent` solo se llama desde el pipeline. Toda intención de pago nace de un corte, y todo
   corte de un plan firmado.

Y una cuarta, `backend/tests/test_import_boundaries_signer.py`, que aísla al firmante: solo
`apoyo.vault_moves` importa a `apoyo.belo_write`, y solo la raíz de composición importa a `vault_moves`. La
API, el LLM, Telegram, el lector de belo, el guardián y el pipeline no lo alcanzan, ni directa ni
transitivamente. La API habla con el servicio a través de `apoyo.vault_contract`. Cada forma de import tiene
su sonda negativa.

## Un corte, de punta a punta

Un corte es el momento en que Elo reparte lo cobrado desde el corte anterior. Lo dispara el calendario del
plan firmado o, solo en la demo, el botón «Simular corte en 10 s». Nunca lo dispara un cobro, un mensaje
de Telegram ni el modelo.

```mermaid
sequenceDiagram
    autonumber
    participant S as Scheduler
    participant P as Pipeline (run_cut)
    participant O as Observador
    participant PL as Planificador
    participant G as Guardián
    participant E as Ejecutor
    participant D as Registro
    participant N as Notificador

    S->>P: corte vencido (espacio, instante)
    P->>D: ¿ya existe un corte para ese instante?
    P->>P: pausa o kill switch → registra «paused» y termina
    P->>O: sincronizar movimientos
    O->>D: cobros nuevos (idempotente por id externo)
    P->>D: cobros sin repartir hasta el instante
    P->>PL: build_menu(plan, base, estado, tasas, pagos propios que tocan)
    PL-->>P: opciones de reparto
    P->>D: UNA transacción: corte, cobros repartidos, plan, intenciones
    loop cada intención, en orden
        P->>G: evaluar
        G->>G: política: auto, needs_approval o blocked
        alt auto
            G->>D: relee kill switch, pausa, topes y verificación (BEGIN IMMEDIATE)
            G->>E: ejecutar con clave de idempotencia
            E->>D: execution_starts, luego execution_results
        else needs_approval
            G->>D: approval_requests con vencimiento
        end
    end
    P-->>N: aviso fuera del lock (Telegram)
```

En palabras:

1. **Idempotencia.** Hay una restricción única `(espacio, instante programado)`: correr dos veces el mismo
   corte devuelve el reporte del primero y no hace nada.
2. **Pausa y kill switch.** Si el espacio está en pausa o existe el archivo del interruptor global, el
   corte se registra como `paused` y no mueve nada. Lo cobrado queda para el siguiente.
3. **Base del reparto.** Son los cobros que ningún corte repartió todavía y que ocurrieron hasta el
   instante del corte. Lo ahorrado, el colchón y lo libre de cortes anteriores nunca vuelven a entrar.
4. **Plan.** El planificador recorre los cubos en el orden firmado (por defecto pagos propios, tu equipo,
   apoyo, reserva y ahorro). «Tu equipo» paga a cada colaborador cuyo proyecto aparece en un cobro del corte
   (`cuts.team_due_at`); es una intención de apoyo con propósito «proyecto», completa (no se recorta), y no
   gasta el tope mensual del apoyo familiar. Si el dinero no alcanza, la opción segura recorta el apoyo en la misma proporción para
   cada beneficiario.
5. **Registro atómico.** El corte, la lista de cobros repartidos, el plan y cada intención se escriben en
   una sola transacción. Un fallo antes de ese punto deja el corte como `error` y los cobros intactos; un
   fallo después deja el corte `planned` y cada intención con su estado real.
6. **Veredicto.** Cada intención pasa por la política. Un apoyo por encima del umbral queda pendiente de
   aprobación y reserva su monto; el resto del corte sigue.
7. **Ejecución.** Antes de mover algo, el guardián relee en una transacción exclusiva el interruptor, la
   pausa, los topes y la verificación del destino, y vuelve a evaluar. Si sigue en `auto`, registra el inicio
   y llama al ejecutor con una clave de idempotencia.
8. **Aviso.** Fuera de cualquier lock, el notificador manda el resumen y, si hay aprobaciones abiertas,
   los botones **Aprobar** y **No enviar**.

Una aprobación se decide con la misma función desde la web y desde Telegram; solo cambia cómo se autentica
quien decide. Si dos canales deciden lo mismo, el segundo recibe un 409.

## Aviso de faltante

Antes de cada corte (y siempre que se abre el Panel) Elo se pregunta si lo libre alcanza para los pagos propios
que vencen antes del **próximo cobro esperado**. Todo es lectura y texto: nada de esto mueve dinero.

- **El cálculo es puro** (`domain/shortfall.py`, `Decimal`, sin reloj ni E/S). Toma los pagos sin cubrir que
  vencen desde hoy y antes del cobro, los acumula por fecha y los compara con lo **libre**: saldo menos lo ya
  reservado y menos la reserva objetivo. Los cobros que entraron y siguen sin repartir ya están dentro del
  saldo, así que no se suman otra vez. La reserva se evalúa aparte: si alcanza para el hueco, aparece la opción
  «usar tu reserva».
- **Sin fechas de cobro esperadas no hay aviso.** Elo no supone una fecha ni usa el próximo corte como
  sustituto. Tampoco avisa con un cobro esperado ya vencido, un saldo ilegible o un pago sin cotización.
- **Los insumos** los junta `ShortfallService`: plan firmado, saldo de `guardian.read_balance` (en una cuenta
  con belo real es el saldo real leído), `Ledger.reserved_minor` y la cotización de `prices`. En una cuenta real
  el aviso lleva `proposal_mode: true` y su texto lo dice: Elo solo propone.
- **Dónde se ve.** `GET /period` trae `shortfall` (la tarjeta del Panel) y el scheduler llama a
  `notify_due` en cada vuelta de cada espacio: si el pago vence en `SHORTFALL_NOTICE_DAYS` días o menos
  (3 por defecto) manda **un** mensaje por Telegram. «Una vez» es por faltante (pago, vencimiento y cobro
  esperado); si cambia la fecha del cobro es otro faltante. Sin chat vinculado no se marca como enviado.
  Un envío fallido no se reintenta. Como `notifications` tiene un `CHECK` con los tipos del registro, este
  aviso sale sin fila ahí (se anota en el log).
- **Dónde viven los datos.** Las fechas de cobro esperadas y los avisos ya enviados están en `shortfall.sqlite`
  (`expected_collection` y `shortfall_notice_sent`), aparte del registro porque su huella obligaría a
  recrearlo. Hoy solo la demo escribe fechas (ver abajo); belo no expone cobros por venir.
- **La demo.** Lucía arranca sin fechas de cobro esperadas: el Panel, el corte y las cifras de las tomas son
  idénticas a las de antes. El botón «Simular cobro atrasado» (`POST /demo/late-collection`) fija el cobro
  esperado 3 días después del próximo pago que vence (el alquiler del día 5, cobro el 8) y el aviso aparece.
  Un cobro que entra y alcanza lo apaga.

## Concurrencia

- El backend corre con **un solo worker**. Los límites de frecuencia, los locks por espacio y los topes del
  LLM viven en la memoria del proceso.
- Un `asyncio.Lock` por espacio serializa cortes, decisiones y firmas del plan.
- Las lecturas de saldo van fuera de la transacción; la escritura de topes y reservas va en
  `BEGIN IMMEDIATE`.
- scrypt es CPU: el hash de la palabra secreta corre en un hilo para no frenar el event loop.

## Belo: simulador, lectura real y escritura apagada

`apoyo.belo` separa **leer** de **operar**. Hay tres situaciones:

- **Demo.** Ambos los atiende un **simulador** con su propia base SQLite.
- **Cuenta propia con belo vinculado (modo real).** La lectura va a belo por MCP: un `RoutedReader` decide,
  por espacio, si leer del simulador o de belo. Los cobros y gastos reales alimentan al observador, el corte
  reparte sobre ellos y cada línea queda como **propuesta** (`ProposalStore`, en `belo_link.sqlite`): no pasa
  por el ejecutor y no se mueve dinero. El pipeline solo se bifurca al final del paso de registro: lo
  planificado se escribe igual y, en modo real, en lugar de evaluar y ejecutar se anotan las propuestas.
- **Mover el ahorro a una alcancía (fase 2, apagada por defecto).** Un camino aparte: la tarjeta de la web
  llama a `/api/v1/vault-moves`, la API pasa por el contrato y el servicio de `vault_moves` evalúa la
  política, registra todo en `belo_moves.sqlite` y, solo entonces, usa al firmante para una llamada a
  belo. No pasa por el guardián, el pipeline ni el ejecutor: tiene su propia política, su propio registro y
  su propia doble firma.

Los detalles están en [integracion-belo-mcp.md](integracion-belo-mcp.md) y las guardas en
[seguridad.md](seguridad.md).

## Frontend

- Rutas por hash (`#/panel`, `#/plan`, `#/plan/cuentame`, `#/actividad`, `#/resumen`), sin servidor de
  rutas. Cambiar de pantalla con cambios sin firmar pregunta antes de descartar.
- El dinero se pinta con el campo `display` que manda la API. El frontend solo formatea las reglas del
  plan (que llegan en unidades mínimas) y los porcentajes.
- Un service worker precachea el cascarón estático; las llamadas a `/api/` nunca se cachean.
- La pantalla consulta el estado cada 3 s mientras haya una aprobación abierta, algo en ejecución o falten
  cinco minutos o menos para el corte, y cada 1 s mientras espera un corte de demo recién pedido (también
  consulta de una vez al volver a la pestaña).
- La animación del corte tiene un presupuesto de 6 s (`frontend/src/lib/revealTiming.ts`): cabe en ese
  tiempo con cuantas filas tenga el reparto. Las cifras y los textos no dependen de ella.
- En la Actividad de la cuenta `owner` vive la tarjeta `VaultMoveCard` («Tu ahorro a tu alcancía»). Solo
  se dibuja si la fase 2 está encendida para ese espacio y hay un vínculo de escritura; si no, la API
  responde 404 y no aparece.

## Qué hay en cada contenedor

| Servicio | Imagen | Notas |
|---|---|---|
| `backend` | Python 3.12 + uv, usuario sin privilegios | Un worker de uvicorn; datos en el volumen `/data`; sin puerto publicado |
| `frontend` | build con Node 22, sirve nginx | Solo archivos estáticos con respaldo a `index.html` |
| `caddy` | `caddy:2` | Único con puertos publicados; termina TLS y reparte `/api/*` al backend y el resto al frontend |

Más detalles de despliegue en [despliegue.md](despliegue.md).
