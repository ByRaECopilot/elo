import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../api";
import type { OnboardingDraft, OnboardingView } from "../../api/types";
import { SAVE_FAILED } from "./copy";

/** Lo que un paso cambia del borrador (el resto se conserva tal cual): el servidor guarda siempre el documento entero. */
export type DraftPatch = Partial<OnboardingDraft> & { intro_seen?: boolean };

/**
 * El avance del onboarding en el servidor: se lee al abrir y se guarda por paso, siempre sobre la revisión vigente.
 * Una escritura a la vez; si otra pestaña guardó antes, se recarga y se avisa.
 */
export function useOnboarding() {
  const [view, setView] = useState<OnboardingView | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const latest = useRef<OnboardingView | null>(null);
  const busy = useRef(false);

  const load = useCallback(async () => {
    setLoadFailed(false);
    try {
      const v = await api.getOnboarding();
      latest.current = v;
      setView(v);
      return v;
    } catch {
      setLoadFailed(true);
      return null;
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const save = useCallback(
    async (patch: DraftPatch): Promise<OnboardingView | null> => {
      const cur = latest.current;
      if (!cur || busy.current) return null;
      busy.current = true;
      setSaving(true);
      setSaveError(null);
      const pick = <K extends keyof OnboardingDraft>(key: K): OnboardingDraft[K] => (key in patch ? (patch[key] as OnboardingDraft[K]) : cur.draft[key]);
      try {
        const next = await api.saveOnboarding({
          base_revision: cur.revision,
          intro_seen: patch.intro_seen ?? cur.intro_seen,
          belo_skipped: pick("belo_skipped"),
          income_goal_minor: pick("income_goal_minor"),
          approval_threshold_minor: pick("approval_threshold_minor"),
          payments: pick("payments"),
          cut_plan: pick("cut_plan") ?? "twice_monthly",
          cut_time: pick("cut_time") ?? null,
        });
        latest.current = next;
        setView(next);
        return next;
      } catch (e) {
        if (e instanceof ApiError && e.code === "ONBOARDING_REVISION_CONFLICT") {
          await load();
          setSaveError("Tu avance cambió en otra pestaña. Lo recargué: revisa y vuelve a intentar.");
        } else if (e instanceof ApiError && e.code === "ONBOARDING_COMPLETED") {
          await load();
          setSaveError("Tu plan ya está firmado. Puedes cambiarlo desde Plan.");
        } else setSaveError(SAVE_FAILED);
        return null;
      } finally {
        busy.current = false;
        setSaving(false);
      }
    },
    [load],
  );

  return { view, loadFailed, load, save, saving, saveError, clearError: () => setSaveError(null) };
}

export type Onboarding = ReturnType<typeof useOnboarding>;
