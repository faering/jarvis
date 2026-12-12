import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { logger } from "../log/logger.ts";

const log = logger("network");

/** The Rust side's event and command (src-tauri/src/network.rs). */
export const NETWORK_EVENT = "network-status";
export const NETWORK_COMMAND = "network_status";

/** The device's own network, from NetworkManager (mirrors `NetworkStatus` in network.rs). */
export interface NetworkStatus {
  connectivity: "unknown" | "none" | "portal" | "limited" | "full";
  kind: "wifi" | "ethernet" | "other" | "none";
  /** The connection's name (for Wi-Fi usually the SSID). */
  connection: string | null;
  /** Wi-Fi signal, 0-4. */
  bars: number | null;
}

export type NetworkTone = "ok" | "warn" | "down";

export interface NetworkLabel {
  text: string;
  tone: NetworkTone;
}

/** What the pill says. `unknown` connectivity (checks off) trusts the connection. */
export function networkLabel(status: NetworkStatus): NetworkLabel {
  if (status.kind === "none" || status.connectivity === "none") {
    return { text: "Offline", tone: "down" };
  }
  const online =
    status.connectivity === "full" || status.connectivity === "unknown";
  const name =
    status.kind === "wifi"
      ? "Wi-Fi"
      : status.kind === "ethernet"
        ? "Ethernet"
        : (status.connection ?? "Network");
  if (!online) return { text: `${name}: no internet`, tone: "warn" };
  if (status.kind === "wifi") {
    return { text: `Wi-Fi: ${status.connection ?? "connected"}`, tone: "ok" };
  }
  return { text: name, tone: "ok" };
}

export interface NetworkBridge {
  invoke: (cmd: string) => Promise<unknown>;
  listen: (
    event: string,
    handler: (payload: NetworkStatus | null) => void,
  ) => Promise<() => void>;
}

const tauriBridge: NetworkBridge = {
  invoke: (cmd) => invoke(cmd),
  listen: (event, handler) =>
    listen<NetworkStatus | null>(event, (e) => handler(e.payload)),
};

/**
 * Call `onStatus` with the current network status and every change; null means unknown
 * (no NetworkManager), so the pill hides. Listens first, then reads the current value, so
 * no change is lost in between. Returns an unsubscribe function. Outside Tauri, nothing.
 */
export function onNetworkStatus(
  onStatus: (status: NetworkStatus | null) => void,
  bridge: NetworkBridge | null = isTauri() ? tauriBridge : null,
): () => void {
  if (!bridge) return () => {};
  let stopped = false;
  let unlisten: (() => void) | null = null;
  let changed = false;
  const report = (status: NetworkStatus | null) => {
    if (!stopped) onStatus(status);
  };
  bridge
    .listen(NETWORK_EVENT, (status) => {
      changed = true;
      report(status);
    })
    .then(async (off) => {
      if (stopped) return off();
      unlisten = off;
      const current = (await bridge.invoke(
        NETWORK_COMMAND,
      )) as NetworkStatus | null;
      // An event that arrived meanwhile is at least as new as this read.
      if (!changed) report(current);
    })
    .catch((error: unknown) =>
      log.error("could not read the network status", {}, { error }),
    );
  return () => {
    stopped = true;
    unlisten?.();
  };
}
