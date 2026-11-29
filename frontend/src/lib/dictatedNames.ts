// Contactos dictados: de una frase hablada a una lista corta que la persona revisa antes de guardar.
// Sin React ni DOM: se prueba con node:test. Es determinista (comas, « y », « e », «uno… dos…» y palabras clave);
// lo que no reconoce queda vacío para que la persona lo edite. Nunca se dictan cuentas ni palabras secretas.

/** Tope de la frase dictada y de contactos propuestos. */
export const MAX_NAMES_CHARS = 600;
export const MAX_NAMES = 20;
/** Largo máximo de un nombre de contacto (el servidor guarda 60). */
export const MAX_NAME_LEN = 60;
export const MAX_RELATION_LEN = 40;

/** Por dónde recibe: lo que se reconoce por palabra clave. Solo orienta la cuenta que se agrega después. */
export type DictatedChannel = "bank_account" | "phone" | "belo_tag";
export type DictatedContact = { name: string; relationship: string; channel: DictatedChannel | null };

const RELATION =
  "m[aá]m[aá]|pap[aá]|madre|padre|hermano|hermana|hijo|hija|abuelo|abuela|t[ií]o|t[ií]a|primo|prima|esposo|esposa|marido|pareja|novio|novia|amigo|amiga|suegro|suegra|cu[ñn]ado|cu[ñn]ada|sobrino|sobrina|vecino|vecina|jefe|jefa|colaborador|colaboradora";

const SEPARATORS = /\s*[,;\n]+\s*|\s+(?:y|e)\s+/i;
const LEADING_CONNECTOR = /^(?:y|e|también|tambien|además|ademas|luego|pues)(?:\s+|$)/i;
const LEADING_POSSESSIVE = /^(?:mi|mis|su|sus|tu|tus)\s+/i;

const IS_RELATION_ONLY = new RegExp(`^(?:(?:mi|su|tu|la|el)\\s+)?(?:${RELATION})$`, "i");
const LEADING_RELATION = new RegExp(`^(?:mi|su|tu)\\s+(${RELATION})\\s+(.+)$`, "i");
const IS_DETAIL_START = /^(?:recibe|recibo|cobra|le\s+(?:llega|dep[oó]sito|pago|env[ií]o)|en\s|por\s|a\s+su\s|su\s+(?:cuenta|celular|tel[eé]fono|belo|banco))/i;
const TAIL_RECEIVES = /^(.*?)\s+(?:recibe|recibo|cobra)\b(.*)$/i;
const NAME_IS_RELATION = /^(.+?)\s+es\s+(?:(?:mi|su|la|el|un|una)\s+)?(.+)$/i;
const DESCRIPTOR = /^(?:la|el)\s+(?:del?|de\s+la)\s+(.+)$/i;

/** Número hablado o escrito que enumera: «uno», «segundo», «3.», «4)». Solo cuenta si va en orden desde el 1. */
const MARKERS: [RegExp, number][] = [
  [/(?:uno|primero|primera|1\s*[.)])/i, 1],
  [/(?:dos|segundo|segunda|2\s*[.)])/i, 2],
  [/(?:tres|tercero|tercera|3\s*[.)])/i, 3],
  [/(?:cuatro|cuarto|cuarta|4\s*[.)])/i, 4],
  [/(?:cinco|quinto|quinta|5\s*[.)])/i, 5],
  [/(?:seis|sexto|sexta|6\s*[.)])/i, 6],
  [/(?:siete|s[eé]ptimo|s[eé]ptima|7\s*[.)])/i, 7],
  [/(?:ocho|octavo|octava|8\s*[.)])/i, 8],
  [/(?:nueve|noveno|novena|9\s*[.)])/i, 9],
  [/(?:diez|d[eé]cimo|d[eé]cima|10\s*[.)])/i, 10],
];

const cap = (s: string) => (s ? s.charAt(0).toLocaleUpperCase("es") + s.slice(1) : s);
const squash = (s: string) => s.replace(/\s+/g, " ").trim();

function channelOf(text: string): DictatedChannel | null {
  if (/\bbelo\b/i.test(text)) return "belo_tag";
  if (/(celular|tel[eé]fono|m[oó]vil|\byape\b|\bplin\b)/i.test(text)) return "phone";
  if (/(cuenta|banco|bancari)/i.test(text)) return "bank_account";
  return null;
}

function cleanName(raw: string): string {
  let s = squash(raw).replace(/[.!?¡¿:]+$/g, "").trim();
  for (let prev = ""; prev !== s; ) {
    prev = s;
    s = s.replace(LEADING_CONNECTOR, "").replace(LEADING_POSSESSIVE, "").trim();
  }
  return cap(s).slice(0, MAX_NAME_LEN).trim();
}

const cleanRelation = (raw: string): string => cap(squash(raw).replace(/[.!?¡¿:]+$/g, "").trim()).slice(0, MAX_RELATION_LEN).trim();

/** Trozos de una enumeración «uno … dos … tres …» (en orden desde el 1), o null si el texto no enumera. */
function enumerated(text: string): string[] | null {
  const found: { start: number; end: number }[] = [];
  let from = 0;
  for (const [re, n] of MARKERS) {
    const g = new RegExp(`(?:^|[\\s,.;:])(${re.source})(?=[\\s,.;:]|$)`, "i");
    const m = g.exec(text.slice(from));
    if (!m) break;
    const start = from + m.index + m[0].length - m[1].length;
    const end = start + m[1].length;
    found.push({ start, end });
    from = end;
    if (n >= MARKERS.length) break;
  }
  if (found.length < 2) return null;
  return found.map((f, i) => text.slice(f.end, found[i + 1]?.start ?? text.length));
}

type Draft = { name: string; relationship: string; channel: DictatedChannel | null };

/** ¿El trozo completa al contacto anterior (su relación o por dónde recibe) en vez de abrir uno nuevo? */
function applyDetail(frag: string, last: Draft): boolean {
  if (/^(?:es|son|era)\s/i.test(frag)) {
    const rel = frag.replace(/^(?:es|son|era)\s+(?:(?:mi|su|la|el|un|una)\s+)?/i, "");
    if (!last.relationship) last.relationship = cleanRelation(rel);
    return true;
  }
  if (IS_DETAIL_START.test(frag)) {
    last.channel ??= channelOf(frag);
    return true;
  }
  const descriptor = DESCRIPTOR.exec(frag);
  if (descriptor && !last.relationship) {
    last.relationship = cleanRelation(descriptor[1]);
    return true;
  }
  if (IS_RELATION_ONLY.test(frag) && !last.relationship) {
    last.relationship = cleanRelation(frag.replace(LEADING_POSSESSIVE, "").replace(/^(?:la|el)\s+/i, ""));
    return true;
  }
  return false;
}

function newDraft(frag: string): Draft | null {
  let head = frag;
  let channel: DictatedChannel | null = null;
  const tail = TAIL_RECEIVES.exec(frag);
  if (tail) {
    head = tail[1];
    channel = channelOf(tail[2]);
  }
  let name: string;
  let relationship = "";
  const isRel = NAME_IS_RELATION.exec(head);
  const lead = LEADING_RELATION.exec(head);
  if (isRel) {
    name = cleanName(isRel[1]);
    relationship = cleanRelation(isRel[2]);
  } else if (lead) {
    name = cleanName(lead[2]);
    relationship = cleanRelation(lead[1]);
  } else name = cleanName(head);
  return name ? { name, relationship, channel } : null;
}

function parseEntry(entry: string, forceFirstNew: boolean, out: Draft[]): void {
  let first = true;
  for (const piece of entry.split(SEPARATORS)) {
    const frag = squash(piece).replace(LEADING_CONNECTOR, "").trim();
    if (!frag) continue;
    const last = out[out.length - 1];
    const mustOpen = forceFirstNew && first;
    first = false;
    if (!mustOpen && last && applyDetail(frag, last)) continue;
    const d = newDraft(frag);
    if (d) out.push(d);
  }
}

/**
 * «mi mamá Rosa, mi hermano Luis y la señora del alquiler» → Rosa (Mamá), Luis (Hermano), La señora del alquiler.
 * «1. María, es mi mamá, recibe en su cuenta de banco. 2. Luis, mi hermano, recibe en su celular» → con su relación y su canal.
 */
// Si la persona dicta una orden («Quiero enviar un dólar a mi mamá») en vez de nombres, se queda con a quién va.
const ORDER_LEAD =
  /^\s*(?:(?:quiero|quisiera|necesito|voy\s+a)\s+)?(?:enviar|mandar|pagar|transferir|pasar|dar)(?:le|les)?\s+(?:(?:un|una|unos|unas|[\d.,]+)\s+)?(?:d[oó]lar(?:es)?|usdt|usd|soles?|pesos?|reales?)?\s*(?:a|para)\s+/i;

export function parseDictatedContacts(input: string): DictatedContact[] {
  const text = input.replace(ORDER_LEAD, "");
  const drafts: Draft[] = [];
  const parts = enumerated(text);
  if (parts) for (const p of parts) parseEntry(p, true, drafts);
  else parseEntry(text, false, drafts);

  const seen = new Set<string>();
  const out: DictatedContact[] = [];
  for (const d of drafts) {
    const key = d.name.toLocaleLowerCase("es");
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ name: d.name, relationship: d.relationship, channel: d.channel });
    if (out.length >= MAX_NAMES) break;
  }
  return out;
}

/** Solo los nombres, en el orden dictado. */
export const splitDictatedNames = (text: string): string[] => parseDictatedContacts(text).map((c) => c.name);
