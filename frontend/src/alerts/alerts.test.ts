import { describe, expect, it, vi } from "vitest";
import { applyAlert, dismissAlert, NO_ALERTS } from "./alerts.ts";
import { AlertStore } from "./store.ts";

const BUDGET = {
  code: "log_budget",
  message: "Logs are at 81% of their 20 GiB budget.",
};
const DAILY = {
  code: "log_budget",
  message: "Today's app log is at 85% of its 500 MiB daily cap.",
};

describe("applyAlert", () => {
  it("shows an alert, any code", () => {
    const later = { code: "disk_full", message: "Disk is full." };
    const state = applyAlert(applyAlert(NO_ALERTS, BUDGET), later);
    expect(state.shown).toEqual([BUDGET, later]);
  });

  it("does not stack the same alert, e.g. re-sent on reconnect", () => {
    const once = applyAlert(NO_ALERTS, BUDGET);
    expect(applyAlert(once, { ...BUDGET })).toBe(once);
    expect(applyAlert(once, { ...BUDGET, active: true })).toBe(once);
  });

  it("keeps alerts of one code with different messages apart", () => {
    const state = applyAlert(applyAlert(NO_ALERTS, BUDGET), DAILY);
    expect(state.shown).toEqual([BUDGET, DAILY]);
  });

  it("drops the alert with the same code and message on active false", () => {
    const state = applyAlert(applyAlert(NO_ALERTS, BUDGET), DAILY);
    const cleared = applyAlert(state, { ...BUDGET, active: false });
    expect(cleared.shown).toEqual([DAILY]);
  });

  it("ignores the end of an alert it does not show", () => {
    const state = applyAlert(NO_ALERTS, BUDGET);
    expect(applyAlert(state, { ...DAILY, active: false })).toBe(state);
  });
});

describe("dismissAlert", () => {
  it("hides it, also when the agent re-sends it", () => {
    const dismissed = dismissAlert(applyAlert(NO_ALERTS, BUDGET), BUDGET);
    expect(dismissed.shown).toEqual([]);
    expect(applyAlert(dismissed, BUDGET)).toBe(dismissed);
  });

  it("shows it again once the agent ended it and raises it anew", () => {
    let state = dismissAlert(applyAlert(NO_ALERTS, BUDGET), BUDGET);
    state = applyAlert(state, { ...BUDGET, active: false });
    expect(state).toEqual(NO_ALERTS);
    expect(applyAlert(state, BUDGET).shown).toEqual([BUDGET]);
  });

  it("is a no-op for an alert not shown", () => {
    expect(dismissAlert(NO_ALERTS, BUDGET)).toBe(NO_ALERTS);
  });
});

describe("AlertStore", () => {
  it("notifies on a change only", () => {
    const store = new AlertStore();
    const listener = vi.fn();
    store.subscribe(listener);
    store.apply(BUDGET);
    store.apply(BUDGET);
    expect(listener).toHaveBeenCalledTimes(1);
    store.dismiss(BUDGET);
    expect(store.getSnapshot().shown).toEqual([]);
    expect(listener).toHaveBeenCalledTimes(2);
  });
});
