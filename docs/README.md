# Documentación técnica de Elo

Esta carpeta explica cómo está construido Elo para que otra persona pueda entenderlo, correrlo y seguir
desarrollándolo sin tener que adivinar. Si buscas qué es el producto y por qué existe, empieza por el
[README de la raíz](../README.md); aquí vive lo que viene después.

## Qué es, en tres líneas

Elo reparte lo que cobras en belo siguiendo un plan que firmas una sola vez. Un modelo de lenguaje
**interpreta** (convierte texto libre en borradores y categorías); un **guardián determinista** decide
cada movimiento de dinero. Todo lo que mueve plata queda en un registro que solo se escribe hacia adelante.

## Índice

| Documento | Para qué te sirve |
|---|---|
| [arquitectura.md](arquitectura.md) | Componentes, fronteras entre módulos, el recorrido de un corte de punta a punta y un diagrama |
| [api.md](api.md) | Endpoints, sesión, CSRF, formato de errores y límites |
| [datos.md](datos.md) | Esquema del registro, por qué es append-only y cómo se maneja el dinero con enteros y `Decimal` |
| [seguridad.md](seguridad.md) | Guardián de tres estados, topes, kill switch, palabra secreta, OAuth con belo, guardas de la escritura en belo, rate limit |
| [pentest.md](pentest.md) | Prueba de seguridad ofensiva: alcance, método, hallazgos por gravedad con su estado y lo que resistió |
| [evaluacion-llm.md](evaluacion-llm.md) | Cuánto acierta el modelo al leer un plan, con casos reales, y cómo se mide |
| [twin-stablecoins.md](twin-stablecoins.md) | Lectura de solo referencia de las Twin Stablecoins en Arbitrum: costo del cambio y rendimiento del vault; pools y vaults de terceros |
| [integracion-belo-mcp.md](integracion-belo-mcp.md) | Cómo se conecta Elo con belo: lectura real, modo propuesta, órdenes con transferencia belo→belo (apagadas), mover el ahorro a una alcancía (apagado), vínculo por operador y descubrimiento de herramientas |
| [belo-mcp-tools.json](belo-mcp-tools.json) | Las 18 herramientas del MCP de belo (7 de escritura) con su esquema y su hash, descubiertas con el dueño el 28-nov |
| [feedback-mcp-belo.md](feedback-mcp-belo.md) | Feedback para belo sobre el MCP: lo que funcionó y lo que más nos frenó al integrarlo |
| [desarrollo-local.md](desarrollo-local.md) | Levantar backend y frontend, correr los tests y el stack completo con Docker |
| [despliegue.md](despliegue.md) | Variables de entorno, Docker + Caddy, respaldo y reversión |
| [decisiones.md](decisiones.md) | Las decisiones de diseño más importantes y la razón de cada una |
| [diseno.md](diseno.md) | Tokens visuales, componentes y pantallas |

## Orden de lectura sugerido

1. **Quieres contribuir con código:** [arquitectura](arquitectura.md), [datos](datos.md),
   [desarrollo local](desarrollo-local.md) y [CONTRIBUTING](../CONTRIBUTING.md).
2. **Quieres revisar la seguridad:** [seguridad](seguridad.md) y [decisiones](decisiones.md).
3. **Quieres integrar o consumir la API:** [api](api.md) y [integración con belo](integracion-belo-mcp.md).
4. **Quieres desplegarlo:** [desarrollo local](desarrollo-local.md) y [despliegue](despliegue.md).
5. **Quieres tocar la interfaz:** [diseño](diseno.md).

## Estado del proyecto, sin adornos

- El dinero que reparte el corte es **simulado** en la demo. En una cuenta propia con belo vinculado, el
  corte usa tus cobros y gastos reales pero solo **propone**: no mueve dinero.
- La lectura real de belo (saldos, movimientos y alcancías) funciona y está verificada.
- Mover el ahorro a una alcancía propia **está construido pero apagado por defecto y no se probó contra
  belo real**: lo cubren tests con un adaptador falso. Cada operación exige tu aprobación en la web y el
  aprobación en la app de belo; ver [integracion-belo-mcp.md](integracion-belo-mcp.md).
- Los límites de frecuencia y los bloqueos por espacio viven en memoria del proceso, así que el backend
  corre con **un solo worker**. Es una restricción consciente, explicada en [decisiones.md](decisiones.md).

Los documentos están escritos contra el código de esta rama. Si encuentras una diferencia, el código manda:
abre un issue o un PR corrigiendo el texto.
