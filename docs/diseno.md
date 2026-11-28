# Diseño

La interfaz de Elo es sobria: tinta y azul de confianza sobre un fondo cálido, con estados que **nunca
dependen solo del color**. Este documento reúne los tokens, los componentes y las pantallas, con lo que
necesitas para extenderlos sin romper el estilo. La fuente de verdad de los tokens es
`frontend/src/index.css`.

## Principios

1. **Si es complejo, no es de belo.** Sin jerga: nada de «MCP» ni «stablecoin» en pantalla; se dice «Elo»,
   «tu asistente», «dólares digitales», «apartado». La palabra «agente» solo aparece en la frase de marca,
   *El agente que administra tu belo* (belo en minúscula, como escribe su marca). El tono es: **Elo propone y
   tú decides.**
2. **El dinero se lee primero.** Sale en USD y llega en moneda local: el monto en USD va grande y, debajo, más
   pequeño, lo que llega en la moneda local. Todo está rotulado como simulado donde corresponde. El texto
   del dinero es el `display` que manda la API, sin tocarlo.
3. **Toda decisión del asistente trae su porqué** en una frase: qué, cuánto, por qué y bajo qué regla.
4. **El rendimiento es variable.** Siempre se muestra con «variable, puede bajar», nunca con un `+` sin
   contexto y nunca como una promesa.
5. **Un solo color de alarma.** El rojo es para bloqueos. El ámbar significa «es tu turno», no «peligro».
6. **Calma bajo presión.** La cuenta regresiva informa, no apura: sin parpadeos ni rojo antes de caducar.

## Tokens de color

Los tokens son variables CSS definidas en `:root` y expuestas a Tailwind 4 con `@theme inline`; así
`bg-surface` o `text-muted` funcionan como utilidades. La paleta es propia del proyecto y no pretende ser la
de la marca belo; si quieres adaptarla, solo cambian las variables de la sección «Marca».

### Base

| Token | Claro | Uso |
|---|---|---|
| `--bg` | `#F6F5F1` | Fondo de la app |
| `--surface` | `#FFFFFF` | Tarjetas |
| `--surface-2` | `#EEECE6` | Campos, filas anidadas, chips neutros |
| `--border` | `#DDDAD1` | Divisores y bordes de tarjeta |
| `--border-strong` | `#C4C0B4` | Bordes de campos |
| `--text` | `#121A2B` | Texto principal |
| `--text-muted` | `#53607A` | Texto secundario |
| `--text-faint` | `#7A8499` | Solo decorativo o de ayuda; **nunca** información esencial |

### Marca

| Token | Claro | Uso |
|---|---|---|
| `--primary` | `#2547C9` | Acción principal, enlaces, foco |
| `--on-primary` | `#FFFFFF` | Texto sobre el primario |
| `--primary-soft` | `#E6EBFC` | Fondo suave de selección |
| `--inverse-bg` / `--inverse-fg` | `#121A2B` / `#F6F5F1` | Banner de modo demo |
| `--danger-solid` | `#B3261E` | Acción destructiva o bloqueo, con texto blanco |

### Estados

Dos ejes: la **clasificación** (qué decidió el guardián) y el **desenlace** (qué pasó después). Cada estado
combina icono, etiqueta y color.

| Estado | Eje | Icono | Etiqueta | Texto / fondo / borde |
|---|---|---|---|---|
| `auto` | clasificación | `Zap` | Automático | `#12724A` / `#E3F4EB` / `#A9DBC2` |
| `visto` | clasificación | `Hand` | Necesita tu OK | `#8A5300` / `#FFF1D6` / `#F0CD8A` |
| `bloqueado` | clasificación | `ShieldAlert` | Bloqueado | `#B3261E` / `#FDE7E5` / `#F2A9A4` |
| `hecho` | desenlace | `CircleCheck` | Hecho | `#2547C9` / `#E6EBFC` / `#B7C5F5` |
| `caducado` | desenlace | `TimerOff` | Caducó | `#5F6B7A` / `#ECEEF1` / `#CBD0D8` |
| `no-enviado` | desenlace | `TimerOff` | No enviado | igual que `caducado` |
| `en-proceso` | transitorio | `Loader` (gira) | En camino | muted / `--surface-2` / `--border` |

Un movimiento muestra **una** insignia: la del desenlace si ya existe; si no, la de clasificación.

### Tema oscuro

Los tokens oscuros existen bajo `[data-theme="dark"]`, pero **no hay selector de tema** ni se prueba esa
variante: está definida y lista para activarse. Si la activas, el valor guardado por la persona debe mandar
sobre la preferencia del sistema, y conviene fijar `data-theme` con un script antes del primer render para
evitar el destello blanco.

## Tipografía

- **Manrope** (600, 700, 800) para montos y títulos.
- **Inter** (400, 500, 600) para todo lo demás.
- Los montos usan `font-variant-numeric: tabular-nums lining-nums` siempre, para que las columnas alineen.
- Se cargan desde Google Fonts con `display=swap` y fallback a la fuente del sistema.

| Rol | Tamaño / interlínea | Peso | Fuente |
|---|---|---|---|
| Monto extra grande | 40 / 44 | 800 | Manrope |
| Monto grande | 28 / 32 | 700 | Manrope |
| Título de pantalla | 24 / 30 | 700 | Manrope |
| Sección | 20 / 26 | 700 | Manrope |
| Título de fila o tarjeta | 17 / 24 | 600 | Inter |
| Texto | 16 / 24 | 400 | Inter |
| Pequeño | 14 / 20 | 400-500 | Inter |
| Etiqueta | 12 / 16 | 500 | Inter (mínimo absoluto) |

El texto base mide 16 px para que iOS no haga zoom al enfocar un campo.

## Espaciado, radios y movimiento

- Base de 4 px. Móvil de 390 px: margen lateral 16, separación entre tarjetas 12, relleno interno 16.
- Objetivo táctil de al menos 44 × 44 px, incluida el área invisible de los iconos.
- Radios: chips 999, botones y campos 12, tarjetas 16, hojas inferiores 24 arriba.
- Sombras solo en tarjetas flotantes, hojas y elementos arrastrados; el resto se separa con un borde de 1 px.
- Movimiento: 120 ms, 220 ms y 400 ms con `cubic-bezier(0.2, 0.8, 0.2, 1)`. Una fila nueva entra con
  desvanecimiento y un desplazamiento de 8 px. Con `prefers-reduced-motion: reduce` desaparecen las
  traslaciones y los giros.

## Layout responsive

| Ancho | Estructura |
|---|---|
| Menos de 768 px | Una columna, banner de demo fijo arriba y barra de pestañas fija abajo con cuatro secciones |
| 768 px o más | Dashboard a pantalla completa: barra lateral de 240 px con la marca y las mismas cuatro secciones, y la zona de contenido con su propio scroll. Desaparece la barra inferior |
| 1024 px o más | El Panel se organiza en una rejilla de 12 columnas (7 y 5) con ancho útil de hasta 1240 px. Las demás pantallas centran el contenido en una columna legible de 760 px |

Se respetan las áreas seguras (`env(safe-area-inset-bottom)`) en la barra inferior y en las barras de
acción. Nada desborda en horizontal a 390 ni a 1280 px.

## Componentes principales

Están en `frontend/src/components` y `frontend/src/screens`.

| Componente | Qué es |
|---|---|
| `Button` | Variantes `primary`, `secondary`, `ghost` y `danger`. Altura 48 (principal) o 40 (compacto, con área táctil de 44). El deshabilitado baja la opacidad pero nunca desaparece |
| `StatusBadge` | Pastilla con icono y etiqueta para los estados de la tabla anterior |
| `Amount` | Pinta un `Money.display` y, si corresponde, lo que llega en moneda local debajo |
| `MovementRow` | Fila del corazón del producto: título, monto, la frase «qué, cuánto, por qué», la insignia y la regla aplicada |
| `ApprovalCard` | Tarjeta ámbar con la cuenta regresiva y los botones **No enviar** y **Aprobar y enviar** |
| `Countdown` | Anillo con `mm:ss`. Su hora sale del `expires_at` del servidor, no de un reloj local acumulado, y se recalcula al volver a la pestaña |
| `Sheet` | Hoja modal inferior (centrada como diálogo en escritorio) con trampa de foco y cierre con `Esc` |
| `Toast` | Aviso breve de 4 s. Los errores no usan toast: se quedan en pantalla |
| `DemoGuide` | Tarjeta «Prueba a Elo en un minuto» con los cuatro pasos de la demo y sus controles |
| `TelegramCard` | «Conectar Telegram»: el enlace de invitación, un QR y «Conectado» cuando el vínculo se completa |
| `BeloCard` | «Tu belo»: lectura real de saldo, movimientos y alcancías, solo para cuentas propias |
| `MonthSimple` | Las líneas de «Tu mes, en simple» y el total libre |

### Reglas de interacción

- Los verbos de los botones son una lista cerrada: **Guardar**, **Cancelar**, **Regresar**, **Editar**,
  **Descartar cambios**, **Seguir editando**, más los del dominio (**Firmar mi plan**, **Aprobar y enviar**,
  **No enviar**, **Pausar asistente**, **Reanudar**, **Entendido** y los controles de demo). Un verbo nuevo
  se discute antes de agregarlo.
- En los formularios, **Cancelar** va a la izquierda y la acción principal a la derecha, en un pie fijo.
- Las confirmaciones nunca usan `window.confirm`; el foco inicial va a la opción segura.
- Los errores explican qué pasó en lenguaje humano y **qué no pasó con tu dinero**, y nunca muestran mensajes
  técnicos.
- Un reordenamiento por arrastre siempre tiene una alternativa accesible con botones y teclado.
- El texto del rendimiento no se puede omitir: «Rendimiento variable: puede subir o bajar. No está
  garantizado.» Un rendimiento negativo usa el mismo color neutro; no es una alarma ni un premio.

## Pantallas

Las rutas son por hash. Hay cinco pantallas, más la de entrada.

| Ruta | Pantalla | Qué resuelve |
|---|---|---|
| (sin sesión) | **Entrada** | Elegir entre la demo y tu cuenta (Google o correo y contraseña) |
| `#/panel` | **Panel** | Próximo corte con su avance, lo cobrado y una vista previa de lo que haría un corte ahora; la meta de ahorro con su rendimiento; «Tu mes, en simple»; avisos de pausa y de OK pendientes; las tarjetas «Conectar Telegram» y «Prueba a Elo en un minuto» (con los controles de la demo); en tu cuenta, además, «Tu belo» |
| `#/plan` | **Tu plan** | Estado del asistente (con pausa), orden en que se reparte cada corte, umbral de OK y acceso a cambiar el plan en tus palabras |
| `#/plan/cuentame` | **Cuéntame tu plan** | Escribes tu plan con tus palabras, o lo dictas con «Dictar mi plan»; la IA precarga un formulario editable; lo revisas y lo firmas. Si la IA falla, el formulario queda vacío y se llena a mano. También registra cuentas de destino y su palabra secreta |
| `#/actividad` | **Actividad** | El último corte, fila por fila: cada movimiento con su frase, su insignia y su regla. Las aprobaciones pendientes aparecen siempre a la vista |
| `#/resumen` | **Tu mes** | «Tu mes, en simple»: entró, tus pagos, apoyo, guardado, reserva, gastos y lo que queda libre, con una frase que lo explica y el desglose de gastos por categoría |

Detalles:

- **Dictado en «Cuéntame tu plan»:** «Dictar mi plan» usa la Web Speech API del navegador (`SpeechRecognition` o
  `webkitSpeechRecognition`) en español latino (`es-419`; si no está, prueba `es-PE` y `es-MX`). Escribe en la
  caja mientras hablas, con resultados intermedios, y respeta el tope de 600 caracteres (al llegar, se detiene y
  avisa). Mientras escucha, el botón pasa a «Detener», aparece «Escuchando…» (región `aria-live`) y la caja queda
  de solo lectura; al parar, el texto es editable y **nunca se envía solo**: «Preparar mi plan» sigue siendo un
  gesto aparte, con las mismas defensas que el texto escrito. Si el navegador no tiene la API, el botón muestra
  «Toca el micrófono de tu teclado para dictar» y, en iPhone, «Ajustes → General → Teclado → Dictado». Un permiso
  de micrófono denegado, sin micrófono o sin red de voz da un mensaje claro (`role="alert"`). La lógica pura vive
  en `frontend/src/lib/dictation.ts` y el hook en `frontend/src/screens/tell/useDictation.ts`.
- **Firmar en «Cuéntame tu plan»:** con «Firmar mi plan» apagado, el pie dice «Para firmar:» y lista lo que falta; cada
  renglón es un botón que abre el campo. Un apoyo entra al plan solo con persona registrada, su cuenta, un monto y un
  propósito; si no, queda «Pendiente: registra a esta persona para incluirla», no se firma y el pie y la ventana de
  firma avisan «Se firmará sin: mamá, hermano». El servidor no cambia: rechaza un apoyo a alguien no registrado
  (`UNKNOWN_BENEFICIARY`) o sin monto, y un envío exige la cuenta confirmada con su palabra secreta. Al preparar el
  borrador, «mamá» o «alquiler» se emparejan con lo ya registrado solo si hay una única coincidencia; si no, lo eliges tú.
- **Navegación:** pestañas Panel, Plan, Actividad y Tu mes. «Actividad» lleva una insignia ámbar con el
  número de OK pendientes; «Tu mes» lleva un punto cuando hay un corte nuevo.
- **Banner de modo demo:** informa «Modo demo · datos simulados» y no lleva botones. Los controles de demo
  viven en el Panel.
- **Tu mes:** la cuenta es `entró − pagos propios − apoyo − guardado − reserva − gastos − pendiente de OK −
  por repartir = libre`. Las líneas de gastos, pendiente de OK y por repartir aparecen solo si son mayores
  que cero. Si lo libre es negativo, el rótulo cambia a «Usaste de lo que ya tenías» en un tono ámbar. El
  rendimiento va aparte y no entra en la cuenta.
- **Cortes de prueba:** si programas uno desde el Panel, al llegar la hora la app te lleva a Actividad y
  anima el reparto en secuencia; al recargar lo ves ya completo.
- **Estados de carga y error:** cada tarjeta tiene su esqueleto, y un error de una tarjeta ofrece
  «Reintentar» sin afectar al resto. Sin conexión, la app muestra lo último que vio y no actúa hasta volver.
- **Instalación:** es una PWA. Un service worker precachea el cascarón y deja las llamadas a `/api/` siempre
  en red.

## Accesibilidad

- Contraste de al menos 4,5:1 en texto y 3:1 en componentes de interfaz, verificado contra el fondo previsto.
- Cada estado combina icono, etiqueta y posición; se puede entender sin distinguir colores.
- La cuenta regresiva anuncia a un lector de pantalla solo en hitos (5:00, 1:00 y 0:00) en lugar de cada
  segundo.
- Las filas nuevas del historial se anuncian con `aria-live="polite"`.
- Los controles de iconos tienen `aria-label` y objetivo táctil de 44 px.
