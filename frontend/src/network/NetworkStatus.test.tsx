import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { NetworkStatus } from "./NetworkStatus.tsx";

describe("NetworkStatus", () => {
  it("is hidden without a status", () => {
    expect(renderToStaticMarkup(<NetworkStatus status={null} />)).toBe("");
  });

  it("shows the label and signal bars", () => {
    const html = renderToStaticMarkup(
      <NetworkStatus
        status={{
          connectivity: "full",
          kind: "wifi",
          connection: "WiFi-8A34",
          bars: 2,
        }}
      />,
    );
    expect(html).toContain("Wi-Fi: WiFi-8A34");
    expect(html).toContain("network-ok");
    expect(html).toContain('aria-label="signal 2 of 4"');
    expect(html.match(/class="on"/g)).toHaveLength(2);
  });

  it("has no bars without a signal", () => {
    const html = renderToStaticMarkup(
      <NetworkStatus
        status={{
          connectivity: "none",
          kind: "none",
          connection: null,
          bars: null,
        }}
      />,
    );
    expect(html).toContain("Offline");
    expect(html).not.toContain("network-bars");
  });
});
