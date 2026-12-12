import { describe, expect, it, vi } from "vitest";
import {
  NETWORK_COMMAND,
  NETWORK_EVENT,
  networkLabel,
  onNetworkStatus,
  type NetworkBridge,
  type NetworkStatus,
} from "./status.ts";

const wifi: NetworkStatus = {
  connectivity: "full",
  kind: "wifi",
  connection: "WiFi-8A34",
  bars: 3,
};

describe("networkLabel", () => {
  it("names the Wi-Fi when online", () => {
    expect(networkLabel(wifi)).toEqual({
      text: "Wi-Fi: WiFi-8A34",
      tone: "ok",
    });
  });

  it("says no internet when associated without full connectivity", () => {
    for (const connectivity of ["limited", "portal"] as const) {
      expect(networkLabel({ ...wifi, connectivity })).toEqual({
        text: "Wi-Fi: no internet",
        tone: "warn",
      });
    }
  });

  it("is offline without a connection or connectivity", () => {
    const off = { text: "Offline", tone: "down" };
    expect(
      networkLabel({
        connectivity: "none",
        kind: "none",
        connection: null,
        bars: null,
      }),
    ).toEqual(off);
    expect(networkLabel({ ...wifi, connectivity: "none" })).toEqual(off);
  });

  it("says Ethernet when that is the route", () => {
    const eth: NetworkStatus = {
      connectivity: "full",
      kind: "ethernet",
      connection: "Wired connection 1",
      bars: null,
    };
    expect(networkLabel(eth)).toEqual({ text: "Ethernet", tone: "ok" });
    expect(networkLabel({ ...eth, connectivity: "limited" }).text).toBe(
      "Ethernet: no internet",
    );
  });

  it("trusts the connection when connectivity checks are off", () => {
    expect(networkLabel({ ...wifi, connectivity: "unknown" }).tone).toBe("ok");
  });

  it("names other connection types by their name", () => {
    expect(
      networkLabel({ ...wifi, kind: "other", connection: "usb0", bars: null }),
    ).toEqual({ text: "usb0", tone: "ok" });
  });
});

function fakeBridge(current: NetworkStatus | null) {
  let handler: ((s: NetworkStatus | null) => void) | null = null;
  const unlisten = vi.fn();
  const bridge: NetworkBridge = {
    invoke: vi.fn(() => Promise.resolve(current)),
    listen: vi.fn((_event, h) => {
      handler = h;
      return Promise.resolve(unlisten);
    }),
  };
  return { bridge, unlisten, emit: (s: NetworkStatus | null) => handler?.(s) };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

describe("onNetworkStatus", () => {
  it("does nothing outside Tauri", () => {
    const onStatus = vi.fn();
    onNetworkStatus(onStatus, null)();
    expect(onStatus).not.toHaveBeenCalled();
  });

  it("listens, then reads the current status", async () => {
    const { bridge } = fakeBridge(wifi);
    const onStatus = vi.fn();
    onNetworkStatus(onStatus, bridge);
    await flush();
    expect(bridge.listen).toHaveBeenCalledWith(
      NETWORK_EVENT,
      expect.any(Function),
    );
    expect(bridge.invoke).toHaveBeenCalledWith(NETWORK_COMMAND);
    expect(onStatus).toHaveBeenCalledWith(wifi);
  });

  it("passes on changes and null (no NetworkManager)", async () => {
    const { bridge, emit } = fakeBridge(null);
    const onStatus = vi.fn();
    onNetworkStatus(onStatus, bridge);
    await flush();
    expect(onStatus).toHaveBeenLastCalledWith(null);
    emit(wifi);
    expect(onStatus).toHaveBeenLastCalledWith(wifi);
  });

  it("stops reporting once unsubscribed", async () => {
    const { bridge, unlisten, emit } = fakeBridge(wifi);
    const onStatus = vi.fn();
    const off = onNetworkStatus(onStatus, bridge);
    await flush();
    off();
    emit({ ...wifi, connectivity: "none" });
    expect(unlisten).toHaveBeenCalled();
    expect(onStatus).toHaveBeenCalledTimes(1);
  });
});
