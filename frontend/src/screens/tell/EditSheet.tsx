import { useState, type ReactNode } from "react";
import { Button } from "../../components/Button";
import { Sheet } from "../../components/Sheet";

export type Field = {
  name: string;
  label: string;
  kind: "text" | "number" | "select";
  options?: { value: string; label: string }[];
  /** Devuelve el mensaje de error (se muestra bajo el campo) o null si es válido. */
  validate: (value: string, all: Record<string, string>) => string | null;
  inputMode?: "decimal" | "numeric";
};

const input =
  "min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body placeholder:text-faint";

/** Ventana de edición (≤ 12 campos). Errores bajo el campo; Guardar es el único primario. */
export function EditSheet({
  open,
  title,
  fields,
  initial,
  onSave,
  onClose,
  header,
}: {
  open: boolean;
  title: string;
  fields: Field[];
  initial: Record<string, string>;
  onSave: (values: Record<string, string>) => void;
  onClose: () => void;
  /** Contenido sobre los campos; recibe `fill` para rellenar varios campos de una vez (y limpiar sus errores). */
  header?: (fill: (patch: Record<string, string>) => void, vals: Record<string, string>) => ReactNode;
}) {
  const [vals, setVals] = useState(initial);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const changed = fields.some((f) => (vals[f.name] ?? "") !== (initial[f.name] ?? ""));

  function fill(patch: Record<string, string>) {
    setVals((v) => ({ ...v, ...patch }));
    setErrors((e) => Object.fromEntries(Object.entries(e).filter(([k]) => !(k in patch))));
  }

  function save() {
    const errs: Record<string, string> = {};
    for (const f of fields) {
      const e = f.validate(vals[f.name] ?? "", vals);
      if (e) errs[f.name] = e;
    }
    setErrors(errs);
    if (!Object.keys(errs).length) onSave(vals);
  }

  return (
    <Sheet
      open={open}
      onClose={onClose}
      title={title}
      initialFocus="[data-first]"
      footer={
        <>
          <Button className="flex-1" onClick={onClose}>
            Cancelar
          </Button>
          <Button variant="primary" className="flex-1" disabled={!changed} onClick={save}>
            Guardar
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (changed) save();
        }}
      >
        {header?.(fill, vals)}
        {fields.map((f, n) => {
          const id = `f-${f.name}`;
          const common = {
            id,
            "aria-invalid": errors[f.name] ? true : undefined,
            "aria-describedby": errors[f.name] ? `${id}-err` : undefined,
            ...(n === 0 ? { "data-first": true } : {}),
          };
          return (
            <div key={f.name}>
              <label htmlFor={id} className="mb-1 block t-small font-semibold">
                {f.label}
              </label>
              {f.kind === "select" ? (
                <select
                  {...common}
                  className={input}
                  value={vals[f.name] ?? ""}
                  onChange={(e) => setVals({ ...vals, [f.name]: e.target.value })}
                >
                  <option value="">Elige una opción</option>
                  {f.options?.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  {...common}
                  className={input}
                  type="text"
                  inputMode={f.inputMode}
                  value={vals[f.name] ?? ""}
                  onChange={(e) => setVals({ ...vals, [f.name]: e.target.value })}
                />
              )}
              {errors[f.name] && (
                <p id={`${id}-err`} role="alert" className="mt-1 t-small font-medium text-bloq">
                  {errors[f.name]}
                </p>
              )}
            </div>
          );
        })}
        <button type="submit" className="sr-only" tabIndex={-1}>
          Guardar
        </button>
      </form>
    </Sheet>
  );
}
