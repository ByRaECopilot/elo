import { ArrowLeft } from "lucide-react";
import type { ReactNode } from "react";

/** Fecha de esta versión del texto. Cambia solo cuando cambia lo que Elo guarda o a quién se lo manda. */
export const PRIVACY_DATE = "29-nov-2026";
/** Hasta que haya un buzón definido el texto lo deja marcado: nunca se inventa un correo. */
export const PRIVACY_CONTACT = "admin@raulvergara.com";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-6">
      <h3 className="t-h3">{title}</h3>
      <div className="mt-2 space-y-2 t-body">{children}</div>
    </section>
  );
}

function List({ children }: { children: ReactNode }) {
  return <ul className="list-disc space-y-1 pl-5">{children}</ul>;
}

function goBack() {
  if (window.history.length > 1) window.history.back();
  else window.location.hash = "#/";
}

/**
 * Política de privacidad y Términos de uso. Se sirve en `#/privacidad`, con o sin sesión: no usa el router, la tienda ni la
 * sesión, solo su propio contenedor (ocupa toda la ventana y hace scroll por sí mismo, así se ve igual desde la landing
 * que desde dentro de la app).
 */
export function PrivacyScreen() {
  return (
    <div data-scroll className="fixed inset-0 z-40 overflow-y-auto overscroll-contain bg-bg text-text">
      <main className="mx-auto w-full max-w-[720px] px-4 pb-16 pt-4 md:px-8 md:pt-8">
        <button
          type="button"
          onClick={goBack}
          className="-ml-2 inline-flex min-h-11 items-center gap-2 rounded-md px-2 t-small font-semibold text-primary hover:bg-primary-soft"
        >
          <ArrowLeft size={18} aria-hidden /> Regresar
        </button>

        <p className="mt-4 inline-block rounded-md border border-border-strong bg-surface-2 px-3 py-1 t-caption font-semibold">
          Versión preliminar · {PRIVACY_DATE}
        </p>
        <h1 className="t-h1 mt-3">Política de privacidad</h1>
        <p className="mt-2 t-body text-muted">
          Elo te ayuda a repartir lo que cobras con tu plan. Para eso guarda datos tuyos. Aquí te contamos cuáles, para qué y
          cómo borrarlos.
        </p>

        <Section title="Qué datos guarda Elo">
          <List>
            <li>
              <strong>Tu acceso.</strong> Entras con Google (o con correo y contraseña) a través de Firebase. Elo recibe tu
              nombre y un identificador de tu usuario. No guarda tu correo: solo una huella irreversible de él, que sirve para
              decidir qué permisos te ofrece.
            </li>
            <li>
              <strong>Tu plan.</strong> Cuánto quieres apoyar, a quién, qué pagos tienes y cada cuánto, tu meta de ahorro y tus
              topes.
            </li>
            <li>
              <strong>Tus contactos.</strong> Nombre y parentesco de quienes recibes o apoyas, y las cuentas o direcciones de
              pago que registras. La palabra secreta que acuerdas con cada persona se guarda solo como una huella cifrada,
              nunca en claro.
            </li>
            <li>
              <strong>Tus montos.</strong> Cobros y gastos que Elo lee de belo, los cortes, las propuestas, las aprobaciones y
              lo que se ejecutó, con sus montos, fechas y la categoría de cada gasto.
            </li>
            <li>
              <strong>Tu conexión con belo.</strong> Se hace con el inicio de sesión de belo (OAuth). Elo nunca ve ni guarda tu
              contraseña de belo: guarda una autorización cifrada que puedes quitar cuando quieras.
            </li>
            <li>
              <strong>Tu conexión con Telegram.</strong> El identificador de tu usuario y de tu chat, y un registro de los avisos
              que Elo te envió.
            </li>
            <li>
              <strong>Datos técnicos.</strong> Una cookie para mantener tu sesión abierta. En la demo, una huella de tu dirección
              IP para limitar abusos.
            </li>
          </List>
        </Section>

        <Section title="Para qué los usamos">
          <p>
            Solo para darte el servicio: leer tus cobros, proponerte el reparto, pedirte tu OK, avisarte por Telegram y
            mostrarte tu mes. No los usamos para publicidad ni para perfilarte, y no los vendemos ni los compartimos con
            nadie para otros fines.
          </p>
        </Section>

        <Section title="Dónde se guardan">
          <p>
            En un servidor de Hetzner en Alemania. Hacemos una copia de seguridad diaria que se conserva 14 días y queda en
            el mismo servidor.
          </p>
        </Section>

        <Section title="Con quién interactúa Elo">
          <List>
            <li>
              <strong>Google (Firebase):</strong> verifica quién eres cuando entras.
            </li>
            <li>
              <strong>belo:</strong> de ahí leemos tus saldos y movimientos. Solo si tú le das el permiso, Elo prepara o
              ejecuta operaciones, y las que mueven dinero siempre pasan por tu aprobación.
            </li>
            <li>
              <strong>Telegram:</strong> por ahí te mandamos avisos y recibes tus pedidos. Los mensajes viajan por Telegram y
              quedan en tu chat.
            </li>
            <li>
              <strong>DeepSeek (inteligencia artificial):</strong> para entender lo que escribes en lenguaje natural. Solo
              recibe el texto que escribes en «Cuéntame tu plan», tus mensajes y órdenes por chat, y el nombre del comercio de
              un gasto que Elo no reconoce. No recibe tu correo, tus saldos ni tus cuentas guardadas. Si en ese texto
              escribes datos personales, viajan tal como los escribiste.
            </li>
            <li>
              <strong>Dictado por voz:</strong> si lo usas, lo procesa el servicio de voz de tu navegador o de tu celular, no
              Elo.
            </li>
          </List>
        </Section>

        <Section title="Cómo borrar tu cuenta">
          <p>
            Entra a <strong>Configuración</strong> y usa <strong>Borrar mi cuenta</strong>. Elo borra tu plan, tus contactos,
            tus montos, tus conexiones con belo y Telegram y todo lo demás de tu espacio, y también tu usuario de acceso cuando
            Google lo permite. Es definitivo. Tu dinero en belo no se toca. Si hay una operación de dinero que belo todavía no
            cerró, tendrás que esperar a que termine. Las copias de seguridad dejan de contener tus datos en un máximo de 14
            días.
          </p>
          <p>También puedes quitar el permiso de Elo desde la app de belo cuando quieras.</p>
        </Section>

        <Section title="Contacto">
          <p>
            Para preguntas sobre tus datos escríbenos a <strong>{PRIVACY_CONTACT}</strong>.
          </p>
        </Section>

        <h2 className="t-h1 mt-10">Términos de uso</h2>
        <Section title="Qué es Elo">
          <p>
            Elo es un producto en etapa preliminar. Te ayuda a organizar y proponer cómo repartir tus cobros; no es un banco ni
            una entidad financiera, ni te da asesoría financiera, legal ni tributaria. El dinero está en tu cuenta de belo y
            las operaciones las ejecuta belo.
          </p>
        </Section>
        <Section title="Qué puedes esperar y qué no">
          <List>
            <li>Elo propone y tú decides: lo que supera tus topes o sale de lo habitual espera tu aprobación.</li>
            <li>Revisa siempre los montos y los destinos antes de aprobar.</li>
            <li>
              Puede haber errores, cortes del servicio o cambios mientras sea una versión preliminar. No lo uses como único
              respaldo de tus finanzas.
            </li>
            <li>
              Eres responsable de tu cuenta y de lo que apruebas, y de que los datos que registras sean tuyos o los uses con
              permiso de quien corresponda.
            </li>
          </List>
        </Section>
        <Section title="Cambios">
          <p>
            Si cambiamos lo que Elo guarda o a quién se lo manda, actualizaremos esta página y su fecha ({PRIVACY_DATE} es la
            de esta versión).
          </p>
        </Section>
      </main>
    </div>
  );
}
