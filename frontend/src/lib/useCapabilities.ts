import { useStore } from "../store/AppStore";
import type { WalletCapability } from "../api/types";
import { can, canOrOnConnect } from "./capabilities";

/** `can(cap)`: ¿la billetera de esta cuenta puede esto ahora? `canOrOnConnect(cap)`: ¿o lo daría al (re)conectar? */
export function useCapabilities() {
  const { app } = useStore();
  return {
    can: (cap: WalletCapability) => can(app, cap),
    canOrOnConnect: (cap: WalletCapability) => canOrOnConnect(app, cap),
  };
}
