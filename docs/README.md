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
| [seguridad.md](seguridad.md) | Guardián de tres estados, topes, kill switch, palabra secreta, OAuth con belo, rate limit |
| [integracion-belo-mcp.md](integracion-belo-mcp.md) | Cómo se conecta Elo con belo: scopes, solo lectura, vínculo por operador y el código por correo |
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

- El dinero que mueve la app es **simulado**, también en las cuentas propias. La integración real con
  belo es de **solo lectura** (saldos, movimientos y alcancías).
- Mover dinero real exigiría que cada operación pase por el código que belo envía por correo a la
  persona. Esa parte no está construida; ver [integracion-belo-mcp.md](integracion-belo-mcp.md).
- Los límites de frecuencia y los bloqueos por espacio viven en memoria del proceso, así que el backend
  corre con **un solo worker**. Es una restricción consciente, explicada en [decisiones.md](decisiones.md).

Los documentos están escritos contra el código de esta rama. Si encuentras una diferencia, el código manda:
abre un issue o un PR corrigiendo el texto.
