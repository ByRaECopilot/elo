import { Loader } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";

type Variant = "primary" | "secondary" | "ghost" | "danger";

const VARIANT: Record<Variant, string> = {
  primary: "bg-primary text-on-primary border-transparent hover:brightness-95",
  secondary: "bg-surface text-text border-border-strong hover:bg-surface-2",
  ghost: "bg-transparent text-primary border-transparent hover:bg-primary-soft",
  danger: "bg-danger-solid text-white border-transparent hover:brightness-95",
};

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  compact?: boolean;
  full?: boolean;
  loading?: boolean;
  loadingText?: string;
  icon?: ReactNode;
};

/** Verbos de botón: solo los cerrados de design-system §5.1. `disabled` no oculta ni dispara el clic. */
export function Button({
  variant = "secondary",
  compact,
  full,
  loading,
  loadingText,
  icon,
  disabled,
  onClick,
  className = "",
  children,
  type = "button",
  ...rest
}: Props) {
  const off = disabled || loading;
  return (
    <button
      type={type}
      aria-disabled={off || undefined}
      aria-busy={loading || undefined}
      onClick={(e) => {
        if (off) {
          e.preventDefault();
          return;
        }
        onClick?.(e);
      }}
      className={`relative inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md border font-semibold transition-[background-color,filter,transform,opacity] duration-[var(--dur-fast)] active:scale-[.98] ${
        compact ? "min-h-10 px-3 t-small after:absolute after:-inset-1" : "min-h-12 px-4 t-body"
      } ${full ? "w-full" : ""} ${VARIANT[variant]} ${off ? "opacity-45 cursor-not-allowed" : ""} ${className}`}
      {...rest}
    >
      {loading ? <Loader size={16} className="anim-spin shrink-0" aria-hidden /> : icon}
      <span>{loading && loadingText ? loadingText : children}</span>
    </button>
  );
}

/** Acción de fila: icono con borde, 44 px, siempre visible, con nombre accesible. */
export function IconButton({
  label,
  children,
  className = "",
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={`inline-flex size-11 shrink-0 items-center justify-center rounded-md border border-border-strong bg-surface text-text transition-colors hover:bg-surface-2 active:scale-[.97] disabled:opacity-45 ${className}`}
      {...rest}
    >
      {children}
    </button>
  );
}
