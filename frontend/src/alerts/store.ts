import type { AlertPayload } from "@jarvis/protocol";
import {
  applyAlert,
  dismissAlert,
  NO_ALERTS,
  type Alert,
  type Alerts,
} from "./alerts.ts";

type Listener = () => void;

/** Holds the agent's alerts for React (useSyncExternalStore). */
export class AlertStore {
  private state: Alerts = NO_ALERTS;
  private readonly listeners = new Set<Listener>();

  readonly subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getSnapshot = (): Alerts => this.state;

  readonly apply = (payload: AlertPayload): void => {
    this.set(applyAlert(this.state, payload));
  };

  readonly dismiss = (alert: Alert): void => {
    this.set(dismissAlert(this.state, alert));
  };

  private set(next: Alerts): void {
    if (next === this.state) return;
    this.state = next;
    for (const listener of this.listeners) listener();
  }
}
