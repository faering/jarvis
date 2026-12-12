import type { Alert } from "./alerts.ts";

export interface AlertBannerProps {
  alerts: readonly Alert[];
  onDismiss: (alert: Alert) => void;
}

/**
 * The agent's alerts (#299), one banner each, in the top-left corner under the title:
 * drawn by the app shell, so every presence screen shows them, and clear of the face.
 */
export function AlertBanner({ alerts, onDismiss }: AlertBannerProps) {
  if (alerts.length === 0) return null;
  return (
    <ul className="alerts" aria-label="Alerts">
      {alerts.map((alert) => (
        <li
          key={`${alert.code}\n${alert.message}`}
          className="alert"
          role="alert"
          data-code={alert.code}
        >
          <span className="alert-message">{alert.message}</span>
          <button
            type="button"
            className="alert-dismiss"
            aria-label={`Dismiss: ${alert.message}`}
            onClick={() => onDismiss(alert)}
          >
            ×
          </button>
        </li>
      ))}
    </ul>
  );
}
