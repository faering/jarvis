import { useEffect, useState, useSyncExternalStore } from "react";
import type { AgentClient } from "../agent/client.ts";
import type { Alert } from "./alerts.ts";
import { AlertStore } from "./store.ts";

/** The agent's alerts to show as banners, and a way to dismiss one (#299). */
export function useAlerts(agent: Pick<AgentClient, "onAlert">): {
  alerts: readonly Alert[];
  dismiss: (alert: Alert) => void;
} {
  const [store] = useState(() => new AlertStore());
  useEffect(() => agent.onAlert(store.apply), [agent, store]);
  const { shown } = useSyncExternalStore(
    store.subscribe,
    store.getSnapshot,
    store.getSnapshot,
  );
  return { alerts: shown, dismiss: store.dismiss };
}
