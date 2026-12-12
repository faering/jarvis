import { networkLabel, type NetworkStatus as Status } from "./status.ts";

/** Pill showing the device's own network, below the agent pill. Hidden when unknown. */
export function NetworkStatus({ status }: { status: Status | null }) {
  if (!status) return null;
  const { text, tone } = networkLabel(status);
  return (
    <div role="status" className={`connection network-${tone}`}>
      <span className="connection-dot" aria-hidden="true" />
      <span>{text}</span>
      {status.bars !== null && (
        <span
          className="network-bars"
          role="img"
          aria-label={`signal ${status.bars} of 4`}
        >
          {[1, 2, 3, 4].map((bar) => (
            <span
              key={bar}
              className={bar <= (status.bars ?? 0) ? "on" : undefined}
            />
          ))}
        </span>
      )}
    </div>
  );
}
