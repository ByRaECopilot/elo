# Elo — El agente que administra tu belo

[![CI](https://github.com/ByRaECopilot/elo/actions/workflows/ci.yml/badge.svg)](https://github.com/ByRaECopilot/elo/actions/workflows/ci.yml)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-blue.svg)](LICENSE)

**Elo propone. Tú decides.**

Elo reparte lo que cobras en belo según un plan que firmas una sola vez: paga tus cuentas, apoya a tu
familia, aparta tu reserva y ahorra lo que sobra. Lo que pasa el tope que fijaste no se mueve sin tu OK.

- **App:** https://elo.raulvergara.com
- **Bot de Telegram:** [@EloAgent_bot](https://t.me/EloAgent_bot)

Proyecto nacido en el reto «Banca agéntica» de belo (Hackathon 30X).

## Estado hoy (29-nov-2026)

Elo es una **app para producción y todo funciona**: entras con tu cuenta, conectas tu belo y Elo opera
con dinero real dentro de los límites que eliges.

**Lo único pendiente es de belo:** que apruebe el dominio `elo.raulvergara.com` como app OAuth. Hoy belo
solo acepta direcciones de vuelta en loopback, así que la conexión se hace en **«modo pegar»**: inicias
sesión en belo, copias la dirección a la que vuelve el navegador y la pegas en Elo. Cuando belo apruebe el
dominio, se pasa a redirección directa **cambiando la configuración** (`LOOPBACK_PASTE_ENABLED=0` y, si
belo lo entrega, `BELO_CLIENT_ID`), sin reconstruir la app.

**Recomendación:** hacer más pruebas de QA antes de abrirla a más usuarios.

## Qué puedes hacer

### Landing y acceso
- **Landing** con la marca, el lema y dos salidas: **Entrar** (tu cuenta real) o **Probar la demo** (datos
  simulados de Lucía, en un espacio aislado por visitante).
- **Login con Google** que siempre te deja elegir la cuenta (vía Firebase Auth).

### Asistente de bienvenida
Te guía paso a paso hasta firmar tu plan:
1. **Tu meta.**
2. **Conectar belo** (modo pegar; conectar solo lee).
3. **Contactos:** a quién pagas o apoyas, con dictado por voz o importándolos de tus contactos de belo.
4. **Pagos**, cada uno con su tipo.
5. **Tope de confirmación:** desde qué monto Elo te pide OK. Se puede cambiar **una vez cada 24 horas**.
6. **¿Cuándo reparto?:** el día y la hora del corte.
7. **Firma.** Elo nunca firma por ti.

### Panel
- **Vista previa del corte** («Si el corte fuera ahora»): columnas **Requerido** y **Proyectado**, en el
  orden de tu plan.
- **Cobra en belo:** tus direcciones de depósito, una a la vez, con selector de moneda y red.
- **Saldo y movimientos** de tu belo real.

### Plan
- Contactos, pagos, meta y tope de confirmación.
- **Cortes** («¿Cuándo reparto?») y **orden de reparto** que reordenas arrastrando (o con Subir/Bajar).
- **«Si no alcanza»:** proporcional a cada monto, completo en orden (el primero primero) o retener hasta el
  próximo corte.
- **Reserva y ahorro:** qué porcentaje va a qué alcancía y para qué objetivo.
- **Bolsa para Elo:** un monto que Elo administra entre tus alcancías según un perfil (conservador,
  moderado o arriesgado), con **Guardar** y **Activar/Desactivar**.
- **Repartir ahora** y **Asistente activo** (ver [Dinero real](#dinero-real)).

### Configuración
- **belo:** la cuenta conectada (con su belotag), conectar o desconectar.
- **Permitir que Elo opere:** el permiso de escritura, aparte del de lectura, y quitable con un botón.
- **Telegram:** vincular y desvincular el bot.
- **Privacidad y términos.**
- **Borrar mi cuenta:** borra tus datos de todos los almacenes y tu usuario de Firebase (te pide confirmar
  con Google antes).

### Simulación (solo en la demo)
La pestaña **Simulación** existe solo con datos simulados: simular cobros, cortes, la noche de la bolsa o
un cobro atrasado. Las cuentas reales no la ven.

### Telegram
- **Aprobar o no enviar** lo que pasa tu tope de confirmación.
- **Avisos:** cortes, faltantes antes de un pago, el reporte de la mañana de la bolsa.
- **Gastos** con la tarjeta de belo, categorizados; si uno no se reconoce, Elo pregunta.
- **Órdenes** por texto o voz: «Paga 200 dólares a mi cuenta del BCP», «Pasa 1 USDT a soles».
- Comandos: `/plan`, `/corte`, `/mes` y `/ayuda`.

## Dinero real

Elo mueve dinero real en tu belo, siempre con aprobación tuya en la app de belo (Elo no ve ni maneja tus
códigos).

- **Cambio USDT ↔ soles: encendido** para cualquier cuenta con email verificado. Tope **fijo de 1 USDT por
  operación y por 24 horas**, fijado en el código. Cada cambio se cotiza con belo, se compara con su precio
  público y lo apruebas en la app de belo.
- **Transferencias belo → belo: sin tope**, por decisión del dueño del producto. Quien despliega puede
  poner uno con `ORDERS_TRANSFER_CAP_MINOR` (opcional). Antes de aprobar ves el aviso en rojo
  **«CON ESTA OPERACIÓN SE MOVERÁ REALMENTE TU DINERO»** y tienes que escribir la frase
  **«Acepto transferir X (moneda) a otras cuentas»**, que el servidor también verifica.
- **El corte ejecuta** solo con **«Asistente activo»** encendido (apagado por defecto): así corren el corte
  programado y **«Repartir ahora»**; apagado, proponen y tú decides. Lo que supera tu tope de confirmación espera tu
  OK: en la app, escribiendo la frase, o por Telegram, respondiendo al aviso con la misma frase.
- **Nunca paga dos veces lo mismo en el mes:** lo ya pagado cuenta como comprometido y el corte siguiente
  no lo repite.
- Solo paga a destinos que registraste. Pix no se usa. Mover dinero a una alcancía no está disponible
  porque belo no ofrece ese permiso.

## Cómo es agéntico y seguro

- **El LLM interpreta; no decide el dinero.** Arma el borrador del plan, clasifica mensajes, categoriza
  gastos y redacta. Su salida se valida contra un esquema, nunca ve ids de destinos y no ajusta montos.
- **Un guardián determinista decide.** El planificador es código puro; antes de cada movimiento la política
  evalúa todas las reglas (destino verificado, topes, saldo, cotización, tope de confirmación, pausa y
  kill switch) y se queda con el resultado más estricto.
- **Dinero exacto:** enteros de unidad mínima y `Decimal`, nunca `float`. El frontend no redondea dinero.
- **Defensas de la web:** cookie de sesión, CSRF, verificación de `Origin`, cuerpos de hasta 16 KB, límites de
  frecuencia y 404 para recursos de otro espacio.
- **belo por OAuth** (PKCE y registro dinámico de clientes, DCR), con tokens cifrados y el permiso de
  escritura guardado aparte del de lectura.

Si el LLM no está disponible, la app sigue funcionando. Detalle en [seguridad](docs/seguridad.md) y en la
[prueba de seguridad ofensiva](docs/pentest.md).

## Stack

| Capa | Herramientas |
|---|---|
| Frontend | React + Vite + TypeScript + Tailwind, PWA instalable |
| Backend | FastAPI, Python 3.12, SQLite |
| Cuentas | Firebase Auth (Google) |
| belo | MCP de belo por OAuth |
| LLM | DeepSeek (cliente compatible con OpenAI) |
| Mensajería | Bot de Telegram (webhook) |
| Infraestructura | Docker Compose + Caddy en Hetzner |
| Pruebas | pytest y `node:test`: más de 2.100 pruebas de servidor y más de 160 de pantalla |

Construido con Claude Code y un equipo de agentes de IA.

```
 Navegador (React PWA)        Telegram (@EloAgent_bot)
          │                            │
          ▼                            ▼
       Caddy (HTTPS) ──► Backend FastAPI ──► LLM (interpreta)
                              │
                              ▼
                 Planificador puro ──► Guardián / política ──► Ejecutor
                              │                                   │
                              ▼                                   ▼
                     Registro SQLite                Puerto belo: simulador (demo)
                     (append-only)                  o MCP de belo (lectura y escritura)
```

## Correr en local

Requisitos: Python 3.12 con [uv](https://docs.astral.sh/uv/) y Node 22 o superior. No necesitas claves: sin
variables opcionales la app arranca con la demo, sin LLM, sin bot y sin belo.

```bash
# backend (puerto 8000)
cd backend
uv sync
APP_ENV=dev uv run uvicorn apoyo.main:app --port 8000   # en PowerShell: $env:APP_ENV = "dev"

# frontend (puerto 5173; Vite reenvía /api al backend)
cd frontend
npm install
npm run dev
```

Abre http://localhost:5173. `APP_ENV=dev` es obligatorio en local (el modo por defecto es producción).
Comprobación: `curl http://127.0.0.1:8000/api/health`.

Pruebas:

```bash
cd backend && uv run pytest
cd frontend && npm test && npm run build
```

Stack completo, igual que producción:

```bash
cp env.example.txt .env    # completa los valores; nunca los subas al repo
docker compose up -d --build
```

Variables, despliegue, respaldo y reversión: [despliegue](docs/despliegue.md) y
[desarrollo local](docs/desarrollo-local.md).

## Documentación

| Documento | Contenido |
|---|---|
| [Arquitectura](docs/arquitectura.md) | Componentes, fronteras entre módulos y el recorrido de un corte |
| [API](docs/api.md) | Endpoints, sesión, CSRF y errores |
| [Datos](docs/datos.md) | Esquema, registro append-only y manejo del dinero |
| [Seguridad](docs/seguridad.md) | Guardián, topes, kill switch, OAuth y guardas de la escritura en belo |
| [Prueba de seguridad ofensiva](docs/pentest.md) | Hallazgos por gravedad y su estado |
| [Integración con belo (MCP)](docs/integracion-belo-mcp.md) | Lectura, escritura, modo pegar y redirección directa |
| [Desarrollo local](docs/desarrollo-local.md) | Levantar el proyecto y correr los tests |
| [Despliegue](docs/despliegue.md) | Variables, Docker + Caddy, respaldo y reversión |
| [Decisiones](docs/decisiones.md) | Las decisiones clave y su porqué |
| [Diseño](docs/diseno.md) | Tokens visuales y pantallas |

Si quieres aportar, empieza por [CONTRIBUTING.md](CONTRIBUTING.md).

## Créditos

Construido por Raúl Vergara con Claude Code y un equipo de agentes de IA.

## Licencia

MIT. Consulta el archivo [LICENSE](LICENSE).
