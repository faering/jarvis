import type { AgentClient } from "../agent/client.ts";
import type { KeyValueStore } from "../screens/selection.ts";

/**
 * Tap to talk (ADR 0014): a key tap asks the agent to listen. The key is a
 * `KeyboardEvent.code` (the physical key, whatever the layout). Space by default: the
 * biggest key on the Pi's keyboard, and never a typing key (it doesn't open the input).
 */
export const DEFAULT_TALK_KEY = "Space";
export const TALK_KEY_STORAGE_KEY = "jarvis.talkKey";

/** A `KeyboardEvent.code` name: Space, F2, KeyT, ScrollLock, ... */
function isKeyCode(value: string | null | undefined): value is string {
  return typeof value === "string" && /^[A-Za-z][A-Za-z0-9]*$/.test(value);
}

/**
 * The tap-to-talk key: `?talk=` > remembered (`jarvis.talkKey`) > `VITE_TALK_KEY` >
 * Space. Invalid values are skipped.
 */
export function initialTalkKey(
  search: string,
  store: KeyValueStore | null,
  envDefault: string | undefined,
): string {
  let stored: string | null = null;
  try {
    stored = store?.getItem(TALK_KEY_STORAGE_KEY) ?? null;
  } catch {
    // storage can be blocked; fall through to the build default
  }
  const candidates = [
    new URLSearchParams(search).get("talk"),
    stored,
    envDefault,
  ];
  return candidates.find(isKeyCode) ?? DEFAULT_TALK_KEY;
}

type Key = Pick<
  KeyboardEvent,
  "code" | "ctrlKey" | "altKey" | "metaKey" | "shiftKey"
>;

/** The talk key, with no modifier (Ctrl+Space and friends stay free). */
export function isTalkKey(e: Key, code: string): boolean {
  return (
    e.code === code && !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey
  );
}

/** Keys typed into a text field are text, not a tap to talk. */
function isEditable(target: EventTarget | null): boolean {
  if (typeof HTMLElement === "undefined" || !(target instanceof HTMLElement)) {
    return false;
  }
  return (
    target.isContentEditable ||
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement
  );
}

export interface TalkKeyBinding {
  agent: Pick<AgentClient, "listen">;
  /** Where keys are listened for (the window). */
  target: EventTarget;
  /** The `KeyboardEvent.code` that talks. */
  code: string;
}

/**
 * Send `listen` on a tap of the talk key, in any loop state: while Jarvis is routing or
 * speaking the agent decides between continuing the turn and a barge-in (#294). Held
 * keys don't repeat it; while disconnected or incompatible the client sends nothing.
 * The key is swallowed (keydown and keyup), so a focused button doesn't fire on Space.
 * Returns an unbind function.
 */
export function bindTalkKey({
  agent,
  target,
  code,
}: TalkKeyBinding): () => void {
  const onKey = (event: Event) => {
    const e = event as KeyboardEvent;
    if (!isTalkKey(e, code) || isEditable(e.target)) return;
    e.preventDefault();
    if (e.type === "keydown" && !e.repeat) agent.listen();
  };
  target.addEventListener("keydown", onKey);
  target.addEventListener("keyup", onKey);
  return () => {
    target.removeEventListener("keydown", onKey);
    target.removeEventListener("keyup", onKey);
  };
}
