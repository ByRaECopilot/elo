# Cómo contribuir a Elo

Gracias por querer aportar. Elo toca dinero, así que el proyecto prefiere cambios pequeños, con pruebas y
fáciles de revisar. Aquí tienes lo necesario para empezar.

Antes de tocar código, lee [docs/arquitectura.md](docs/arquitectura.md) y
[docs/seguridad.md](docs/seguridad.md): explican las fronteras que no se deben cruzar.

## Preparar el entorno

Requisitos: Python 3.12 con [uv](https://docs.astral.sh/uv/) y Node 22 o superior. El detalle completo
está en [docs/desarrollo-local.md](docs/desarrollo-local.md).

```bash
# backend
cd backend
uv sync

# frontend
cd frontend
npm ci
```

## Correr los tests

Los mismos comandos que ejecuta la integración continua:

```bash
# backend: más de 600 tests, sin red ni claves
cd backend
uv run pytest -q

# frontend: chequeo de tipos de TypeScript y compilación
cd frontend
npm run build
```

Los tests del backend arman la aplicación con relojes, LLM y cotizaciones falsos, así que no necesitas
credenciales ni conexión. Si tu cambio agrega comportamiento, agrega su prueba; si corrige un error, escribe
primero la prueba que lo reproduce y comprueba que falla antes de arreglarlo.

Para correr un archivo o filtrar por nombre:

```bash
uv run pytest tests/test_scheduler.py -q
uv run pytest -k verificacion -q
```

## Estilo y reglas del proyecto

Hay reglas de diseño que no son una cuestión de gusto, porque protegen el dinero de las personas.

### El dinero va en enteros y `Decimal`

- Los montos son **enteros en la unidad mínima** (`amount_minor`) y las cotizaciones, `Decimal`
  construidos desde texto. **Nunca `float`** en ningún cálculo de dinero, ni siquiera de paso.
- Un porcentaje redondea hacia abajo (un tope no se excede) y un débito hacia arriba (se reserva de más).
  Usa las funciones de `backend/apoyo/domain/money.py` en lugar de repetir la cuenta.
- El frontend no formatea ni redondea dinero: pinta el campo `display` que manda la API. Si necesitas otro
  formato, agrégalo en el backend.

### El modelo interpreta y el guardián decide

- El LLM solo convierte texto en datos (borradores, clasificaciones, categorías). **Nunca** calcula un
  monto, elige un destino ni dispara un movimiento.
- Todo lo que mueve dinero pasa por la política y el guardián, que son código determinista.
- Respeta las fronteras entre módulos: el agente y el cliente LLM no importan al ejecutor ni a belo; Telegram
  y la verificación no importan al ejecutor, a belo ni al pipeline. `backend/tests/test_import_boundaries.py`
  las hace cumplir. Si crees que una frontera debe cambiar, abre primero una discusión.
- Falla cerrado: ante un dato ilegible o ausente, bloquea y explica; no adivines.

### Registro append-only

Las tablas del registro no se actualizan ni se borran. Un cambio es una fila nueva. Si tocas el esquema en
`backend/apoyo/ledger/schema.py`, cambia la huella y los registros existentes dejarán de coincidir;
describe en el PR cómo se adopta el cambio (ver [docs/datos.md](docs/datos.md)).

### Comentarios y mensajes

- Los comentarios y las docstrings **describen lo que el código hace hoy y por qué**, en presente. No
  cuentan la historia del cambio («antes hacía…», «se agregó para…»): eso va en el mensaje del commit.
- Comenta el porqué de lo que no es evidente, no lo que ya dice el código.
- Los textos que ve la persona están en español latino neutro, con tuteo y sin jerga técnica. Los
  identificadores del código están en inglés o en el idioma que ya use ese módulo.
- Nunca incluyas secretos, tokens ni datos personales en el código, en los tests, en los logs ni en los
  mensajes de error. Los tests usan valores falsos.

### Código

- **Backend:** Python 3.12, tipado, funciones pequeñas y módulos con una responsabilidad. Los modelos de
  entrada de la API rechazan campos desconocidos. No atrapes excepciones en silencio: registra el tipo y
  responde con un error del formato documentado.
- **Frontend:** React con TypeScript estricto y Tailwind. Los colores salen de los tokens de
  `frontend/src/index.css`; no pongas valores sueltos. Cada estado combina icono y texto, no solo color.
  Las decisiones de diseño están en [docs/diseno.md](docs/diseno.md).

## Cómo proponer cambios

1. **Abre un issue** para cambios que no sean triviales, con el problema y tu idea. Así evitamos trabajo
   duplicado o en una dirección que no encaja.
2. **Haz un fork** y crea una rama con un nombre que diga qué hace (`correccion-tope-mensual`,
   `docs-despliegue`).
3. **Haz commits pequeños y claros.** El mensaje dice qué cambia y por qué, en una línea corta y un cuerpo
   si hace falta.
4. **Corre los tests** del backend y la compilación del frontend antes de subir.
5. **Abre un Pull Request** contra `main` explicando qué cambia, por qué y cómo lo probaste. Si toca
   dinero, política o seguridad, dilo de forma explícita y menciona qué prueba lo cubre.
6. La **integración continua** debe quedar en verde. Un PR con tests rojos no se revisa.
7. Atiende los comentarios con commits nuevos; evita reescribir la historia mientras se revisa.

Los cambios de documentación son bienvenidos: si algo en [docs/](docs/README.md) no coincide con el código,
corrígelo y abre el PR.

## Seguridad

Si encuentras una vulnerabilidad, **no abras un issue público**. Usa el reporte privado de GitHub, si está
habilitado, o contacta a la persona responsable del repositorio por un canal privado. Gracias por avisar con
calma.

## Licencia

Al contribuir aceptas que tu aporte se publique bajo la licencia [MIT](LICENSE) del proyecto.
