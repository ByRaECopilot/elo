# Integración con belo (MCP)

belo publica un servidor MCP (Model Context Protocol) con el que una aplicación puede leer una cuenta con
permiso de la persona. Elo lo usa para mostrar tu saldo, tus movimientos y tus alcancías reales. Esta
página cuenta qué hace, qué no hace y por qué está pensado así.

## Resumen honesto

| Tema | Estado |
|---|---|
| Lectura real de saldo, movimientos y alcancías | Funciona y está verificada con una cuenta real |
| Conexión desde el navegador (OAuth) | Construida; espera a que belo habilite el dominio del sitio en su lista de redirecciones |
| Vínculo por operador | Funciona hoy: un script en la máquina del operador completa el OAuth con un cliente en loopback |
| Mover dinero por MCP | **No existe.** Ni el código ni los permisos pedidos lo permiten |
| Dinero de la demo y de las cuentas propias en el reparto | Simulado, detrás del mismo puerto de lectura y operación |

## Qué se conecta

- **Servidor MCP:** `https://b2b.belo.app/mcp`.
- **Autorización:** OAuth con PKCE (S256) y registro dinámico de cliente. Los endpoints no están fijos en
  el código: salen de los metadatos que publica el recurso
  (`/.well-known/oauth-protected-resource`) y su servidor de autorización
  (`/.well-known/oauth-authorization-server`). Deben ser `https` y no se siguen redirecciones.
- **Cliente público:** no hay secreto de cliente; la seguridad del intercambio la da PKCE.
- **Solo cuentas propias.** Las rutas `/api/v1/belo/*` solo existen para espacios `owner`, y solo si el
  servidor tiene una `BELO_TOKEN_KEY` válida. En la demo responden 404.

## Scopes y herramientas: solo lectura

Elo pide exactamente estos permisos:

```
account:read transactions:read vaults:read offline_access
```

`offline_access` permite renovar el acceso sin pedirte que vuelvas a autorizar. Con esos permisos, el
servidor de belo solo expone herramientas de lectura. De ellas, Elo llama únicamente a tres, y la lista
está cerrada en el código (`READ_TOOLS` en `backend/apoyo/belo/mcp_link.py`); el lector rechaza cualquier
otra aunque alguien la pidiera:

| Herramienta | Para qué |
|---|---|
| `belo_get_balances` | Saldo disponible por moneda |
| `belo_list_transactions` | Historial de movimientos (Elo pide los últimos 10) |
| `belo_list_vaults` | Alcancías y su rendimiento |

Cosas que conviene saber de las respuestas:

- Los montos son **cadenas decimales**. Se leen como `Decimal` y nunca pasan por `float`.
- Si la forma de `belo_get_balances` no se reconoce, la API responde 502 en vez de mostrar un saldo
  inventado.
- Si leer movimientos o alcancías falla pero el saldo sí llegó, la respuesta marca `partial: true` y
  muestra lo que sí se pudo leer.
- Un error de lectura se registra en el log del servidor por tipo de excepción, sin cuerpo ni tokens, y la
  persona ve un mensaje genérico.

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

## Mover dinero: el código por correo

En belo, cualquier operación que mueve dinero (una transferencia, un cambio) exige un **código que llega por
correo a la persona**. Es una decisión de belo, y encaja con el principio de Elo: el agente propone y
ordena, **tú decides**.

Lo que significa para el diseño:

- Hoy Elo **no ejecuta nada real**. El ejecutor opera sobre el simulador.
- Para repartir de verdad, cada movimiento tendría que pasar por esa confirmación humana. Elo no
  tiene acceso a ese correo y tampoco debe buscar la forma de esquivar el paso.
- El guardián, los topes y la aprobación siguen siendo la primera línea de defensa; el código de belo sería
  la segunda, fuera del alcance de Elo.
- Una futura integración de escritura necesitaría permisos adicionales, una decisión de diseño nueva y
  pruebas con dinero real. No debería hacerse sin revisar [seguridad.md](seguridad.md) y los riesgos
  aceptados.

## Variables y archivos

| Qué | Dónde |
|---|---|
| `BELO_TOKEN_KEY` | Llave Fernet (32 bytes en base64 url-safe). Vacía apaga la función. Se genera con `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `PUBLIC_ORIGIN` | De aquí sale la redirección del flujo web: `{PUBLIC_ORIGIN}/api/v1/belo/callback` |
| `APOYO_BELO_LINK_DB_PATH` | Ruta de `belo_link.sqlite`; por defecto, dentro del directorio de datos |

Si cambias o pierdes `BELO_TOKEN_KEY`, los vínculos existentes dejan de poder leerse y cada persona tiene
que reconectar.
