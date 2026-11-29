import { useMemo, useRef } from "react";
import { api, ApiError } from "../../api";
import type { DestinationKind } from "../../api/types";
import { useToast } from "../../components/Toast";
import { useStore } from "../../store/AppStore";
import { isTeamRole } from "../../lib/team";
import { BeloContactPicker } from "./BeloContactPicker";
import { EditSheet, type Field } from "./EditSheet";

export type RegisterKind = "biller" | "person" | "collaborator";

export const required = (msg: string) => (v: string) => (v.trim() ? null : msg);
// El servidor exige al menos 4 letras y descarta las triviales («1234», «abcd»); aquí se avisa lo primero sin viajar.
export const secretWord = (v: string) =>
  (v.match(/\p{L}/gu) ?? []).length >= 4 ? null : "Elige una palabra de al menos 4 letras (no solo números).";
export const KINDS: { value: DestinationKind; label: string }[] = [
  { value: "bank_account", label: "Cuenta bancaria" },
  { value: "phone", label: "Celular" },
  { value: "belo_tag", label: "Usuario de belo" },
];

const BILLER_FIELDS: Field[] = [
  { name: "label", label: "Cómo lo llamas", kind: "text", validate: required("Escribe cómo lo llamas, por ejemplo Alquiler.") },
  { name: "address", label: "A quién se paga", kind: "text", validate: required("Escribe el servicio o proveedor.") },
];
const PERSON_FIELDS: Field[] = [
  { name: "display_name", label: "Nombre", kind: "text", validate: required("Escribe su nombre.") },
  { name: "relationship", label: "Quién es para ti", kind: "text", validate: required("Escribe el parentesco, por ejemplo mamá.") },
  {
    name: "kind",
    label: "Dónde recibe",
    kind: "select",
    options: KINDS,
    // un colaborador siempre recibe en su belo: se elige solo
    validate: (v, all) => (isTeamRole(all.relationship) || v.trim() ? null : "Elige dónde recibe."),
  },
  {
    name: "address",
    label: "Cuenta, celular o usuario de belo (colaborador: su usuario de belo o dirección USDT)",
    labelFor: (all) =>
      isTeamRole(all.relationship)
        ? "Su usuario de belo o dirección USDT"
        : all.kind === "bank_account"
          ? "Número de cuenta bancaria"
          : all.kind === "phone"
            ? "Número de celular"
            : all.kind === "belo_tag"
              ? "Usuario de belo"
              : "Cuenta, celular o usuario de belo (colaborador: su usuario de belo o dirección USDT)",
    kind: "text",
    validate: required("Escribe dónde recibe."),
  },
  {
    name: "secret_word",
    label: "Palabra secreta (díctasela por llamada, no por mensaje)",
    kind: "text",
    validate: secretWord,
  },
];

const COLLABORATOR_FIELDS: Field[] = [
  { name: "display_name", label: "Nombre", kind: "text", validate: required("Escribe su nombre.") },
  { name: "address", label: "Su usuario de belo o dirección USDT", kind: "text", validate: required("Escribe dónde recibe.") },
  {
    name: "secret_word",
    label: "Palabra secreta (díctasela por llamada, no por mensaje)",
    kind: "text",
    validate: secretWord,
  },
];

/**
 * Registro de destinos desde el plan: un pago propio (alquiler, servicios) o una persona a la que apoyas, con su
 * palabra secreta. Lo registrado aparece enseguida entre las opciones del plan.
 */
export function RegisterSheet({ kind, onClose }: { kind: RegisterKind | null; onClose: () => void }) {
  const { refreshMandate } = useStore();
  const toast = useToast();
  /** Si el destino falla tras crear a la persona, el reintento no la duplica. */
  const created = useRef<{ key: string; id: string } | null>(null);
  const fields = kind === "person" ? PERSON_FIELDS : kind === "collaborator" ? COLLABORATOR_FIELDS : BILLER_FIELDS;
  const initial = useMemo(() => ({ kind: "bank_account" }), []);

  async function save(v: Record<string, string>) {
    try {
      if (kind === "person" || kind === "collaborator") {
        const relationship = kind === "collaborator" ? "colaborador" : v.relationship.trim();
        const team = isTeamRole(relationship);
        const destKind: DestinationKind = team ? "belo_tag" : (v.kind as DestinationKind);
        const key = `${v.display_name.trim()}|${relationship}`;
        if (created.current?.key !== key) {
          const b = await api.createBeneficiary({ display_name: v.display_name.trim(), relationship });
          created.current = { key, id: b.id };
        }
        await api.createDestination({
          kind: destKind,
          address: v.address.trim(),
          label: `${v.display_name.trim()} · ${team ? "belo" : (KINDS.find((k) => k.value === v.kind)?.label ?? "")}`,
          beneficiary_id: created.current.id,
          secret_word: v.secret_word.trim(),
          secret_shared_by_call: true,
        });
      } else {
        await api.createDestination({ kind: "biller", address: v.address.trim(), label: v.label.trim() });
      }
      created.current = null;
      await refreshMandate();
      toast(kind === "collaborator" ? "Colaborador registrado." : kind === "person" ? "Persona registrada." : "Destino de pago registrado.");
      onClose();
    } catch (e) {
      toast(
        e instanceof ApiError && e.code === "DESTINATION_EXISTS"
          ? "Ya tienes una cuenta con esa dirección."
          : e instanceof ApiError && (e.code === "DESTINATION_INVALID" || e.code === "VALIDATION_ERROR")
            ? "Revisa los datos: no pude registrar esa cuenta. No se movió nada de tu dinero."
            : "No pude registrarlo ahora. No se movió nada de tu dinero.",
      );
    }
  }

  return (
    <EditSheet
      key={kind ?? "closed"}
      open={kind !== null}
      title={kind === "person" ? "Nueva persona" : kind === "collaborator" ? "Nuevo colaborador" : "Nuevo destino de pago"}
      fields={fields}
      initial={kind === "person" ? initial : {}}
      onSave={(v) => void save(v)}
      onClose={onClose}
      header={kind === "person" ? (fill, vals) => <BeloContactPicker fill={fill} hasName={Boolean(vals.display_name?.trim())} /> : undefined}
    />
  );
}
