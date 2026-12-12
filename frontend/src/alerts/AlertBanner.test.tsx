import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { AlertBanner } from "./AlertBanner.tsx";

const BUDGET = {
  code: "log_budget",
  message: "Logs are at 81% of their 20 GiB budget.",
};

describe("AlertBanner", () => {
  it("is empty without alerts", () => {
    expect(
      renderToStaticMarkup(<AlertBanner alerts={[]} onDismiss={() => {}} />),
    ).toBe("");
  });

  it("shows each message with a dismiss button", () => {
    const html = renderToStaticMarkup(
      <AlertBanner
        alerts={[BUDGET, { code: "disk_full", message: "Disk is full." }]}
        onDismiss={() => {}}
      />,
    );
    expect(html.match(/role="alert"/g)).toHaveLength(2);
    expect(html).toContain(BUDGET.message);
    expect(html).toContain('data-code="disk_full"');
    expect(html).toContain('aria-label="Dismiss: Disk is full."');
  });

  it("dismisses the alert its button belongs to", () => {
    const onDismiss = vi.fn();
    const list = AlertBanner({ alerts: [BUDGET], onDismiss });
    // The rendered tree: <ul><li><span/><button onClick/></li></ul>.
    const [item] = list?.props.children as { props: { children: unknown[] } }[];
    const button = item!.props.children[1] as {
      props: { onClick: () => void };
    };
    button.props.onClick();
    expect(onDismiss).toHaveBeenCalledWith(BUDGET);
  });
});
