import type { AlertPayload } from "@jarvis/protocol";

/** One alert banner: the agent's code and message, shown as-is. */
export interface Alert {
  code: string;
  message: string;
}

/** What the banner shows, and what the user dismissed while the agent still has it on. */
export interface Alerts {
  shown: readonly Alert[];
  dismissed: readonly Alert[];
}

export const NO_ALERTS: Alerts = { shown: [], dismissed: [] };

/** An alert is identified by code and message: a re-send matches, and so does its end. */
export const sameAlert = (a: Alert, b: Alert): boolean =>
  a.code === b.code && a.message === b.message;

const without = (list: readonly Alert[], alert: Alert): readonly Alert[] =>
  list.filter((a) => !sameAlert(a, alert));

/**
 * Apply an `alert` frame (#299). On: shown once, even when the agent re-sends it on
 * connect, and not again while it stays dismissed. `active: false`: the alert with
 * that code and message is over, so it goes, and a later one shows again.
 */
export function applyAlert(state: Alerts, payload: AlertPayload): Alerts {
  const alert = { code: payload.code, message: payload.message };
  if (payload.active === false) {
    const shown = without(state.shown, alert);
    const dismissed = without(state.dismissed, alert);
    const changed =
      shown.length !== state.shown.length ||
      dismissed.length !== state.dismissed.length;
    return changed ? { shown, dismissed } : state;
  }
  const known = [...state.shown, ...state.dismissed].some((a) =>
    sameAlert(a, alert),
  );
  return known ? state : { ...state, shown: [...state.shown, alert] };
}

/** The user closed the banner; it stays closed until the agent ends that alert. */
export function dismissAlert(state: Alerts, alert: Alert): Alerts {
  if (!state.shown.some((a) => sameAlert(a, alert))) return state;
  return {
    shown: without(state.shown, alert),
    dismissed: [...state.dismissed, alert],
  };
}
