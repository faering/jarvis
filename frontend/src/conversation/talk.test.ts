import { afterEach, describe, expect, it, vi } from "vitest";
import { isTypingKey } from "./keys.ts";
import {
  bindTalkKey,
  DEFAULT_TALK_KEY,
  initialTalkKey,
  isTalkKey,
  TALK_KEY_STORAGE_KEY,
} from "./talk.ts";

type Mods = Partial<
  Record<"ctrlKey" | "altKey" | "metaKey" | "shiftKey" | "repeat", boolean>
>;

const key = (code: string, mods: Mods = {}) => ({
  code,
  key: code === "Space" ? " " : code,
  ctrlKey: false,
  altKey: false,
  metaKey: false,
  shiftKey: false,
  repeat: false,
  ...mods,
});

/** A cancelable key event as the window would get it (vitest runs without a DOM). */
function press(type: "keydown" | "keyup", code: string, mods: Mods = {}) {
  return Object.assign(new Event(type, { cancelable: true }), key(code, mods));
}

const store = (value: string | null) => ({
  getItem: (k: string) => (k === TALK_KEY_STORAGE_KEY ? value : null),
  setItem: () => {},
});

const cleanup: (() => unknown)[] = [];
afterEach(() => {
  for (const fn of cleanup.splice(0)) fn();
});

describe("the talk key", () => {
  it("is Space by default, and Space never opens the typing input", () => {
    expect(DEFAULT_TALK_KEY).toBe("Space");
    expect(initialTalkKey("", null, undefined)).toBe("Space");
    expect(isTypingKey(key("Space"))).toBe(false);
  });

  it("is configurable: ?talk= > remembered > build default", () => {
    expect(initialTalkKey("?talk=F2", store("F3"), "F4")).toBe("F2");
    expect(initialTalkKey("", store("F3"), "F4")).toBe("F3");
    expect(initialTalkKey("", store(null), "F4")).toBe("F4");
  });

  it("skips invalid values and blocked storage", () => {
    const blocked = {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {},
    };
    expect(initialTalkKey("?talk=", blocked, "not a key")).toBe("Space");
    expect(initialTalkKey("?talk=%20", null, "F4")).toBe("F4");
  });

  it("matches the key without modifiers only", () => {
    expect(isTalkKey(key("Space"), "Space")).toBe(true);
    expect(isTalkKey(key("KeyT"), "Space")).toBe(false);
    for (const mod of ["ctrlKey", "altKey", "metaKey", "shiftKey"] as const)
      expect(isTalkKey(key("Space", { [mod]: true }), "Space")).toBe(false);
  });
});

describe("bindTalkKey", () => {
  const bind = (connected = true) => {
    const target = new EventTarget();
    const listen = vi.fn(() => connected);
    cleanup.push(bindTalkKey({ agent: { listen }, target, code: "Space" }));
    return { target, listen };
  };

  it("sends listen on a tap and swallows the key, down and up", () => {
    const { target, listen } = bind();
    const down = press("keydown", "Space");
    const up = press("keyup", "Space");
    target.dispatchEvent(down);
    target.dispatchEvent(up);
    expect(listen).toHaveBeenCalledOnce();
    expect(down.defaultPrevented).toBe(true);
    expect(up.defaultPrevented).toBe(true);
  });

  it("sends once per tap, not on key repeat", () => {
    const { target, listen } = bind();
    target.dispatchEvent(press("keydown", "Space"));
    target.dispatchEvent(press("keydown", "Space", { repeat: true }));
    target.dispatchEvent(press("keydown", "Space", { repeat: true }));
    expect(listen).toHaveBeenCalledOnce();
  });

  it("sends again on every tap, whatever Jarvis is doing (the agent decides)", () => {
    const { target, listen } = bind();
    for (let i = 0; i < 3; i++) {
      target.dispatchEvent(press("keydown", "Space"));
      target.dispatchEvent(press("keyup", "Space"));
    }
    expect(listen).toHaveBeenCalledTimes(3);
  });

  it("leaves other keys and modified keys alone", () => {
    const { target, listen } = bind();
    const other = press("keydown", "KeyA");
    const ctrl = press("keydown", "Space", { ctrlKey: true });
    target.dispatchEvent(other);
    target.dispatchEvent(ctrl);
    expect(listen).not.toHaveBeenCalled();
    expect(other.defaultPrevented).toBe(false);
    expect(ctrl.defaultPrevented).toBe(false);
  });

  it("stops once unbound", () => {
    const target = new EventTarget();
    const listen = vi.fn(() => true);
    bindTalkKey({ agent: { listen }, target, code: "Space" })();
    target.dispatchEvent(press("keydown", "Space"));
    expect(listen).not.toHaveBeenCalled();
  });
});
