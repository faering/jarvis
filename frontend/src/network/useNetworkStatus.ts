import { useEffect, useState } from "react";
import { onNetworkStatus, type NetworkStatus } from "./status.ts";

/** Subscribe to the device's network status; null until known or without NetworkManager. */
export function useNetworkStatus(): NetworkStatus | null {
  const [status, setStatus] = useState<NetworkStatus | null>(null);
  useEffect(() => onNetworkStatus(setStatus), []);
  return status;
}
