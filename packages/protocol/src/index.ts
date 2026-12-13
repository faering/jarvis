/**
 * Agent <-> app WebSocket contract, envelope v0 - the TS side of
 * ../protocol.schema.json (the single source of truth; index.test.ts fails on
 * drift). The Python side is agent/src/jarvis_agent/protocol.py.
 *
 * Every frame is `{ v: 0, type, id, payload }`.
 */

/** Must equal the schema's `properties.v.const`. */
export const PROTOCOL_VERSION = 0;

/** Every message type in the schema's `$defs`. */
export const MESSAGE_TYPES = [
  "hello",
  "ping",
  "pong",
  "error",
  "say",
  "state",
  "transcript",
  "reply",
  "command",
  "listen",
  "alert",
  "screens",
] as const;

export type MessageType = (typeof MESSAGE_TYPES)[number];

export function isMessageType(type: string): type is MessageType {
  return (MESSAGE_TYPES as readonly string[]).includes(type);
}

/** The envelope's properties; the schema allows no others (payload stays open). */
export const ENVELOPE_KEYS = ["v", "type", "id", "payload"] as const;

export interface Envelope {
  v: number;
  type: string;
  id: string | null;
  payload: Record<string, unknown>;
}

/** Server greeting sent on connect. */
export interface HelloPayload {
  protocol: number;
  agent: string;
}

/**
 * The payload key carrying the W3C trace id of the voice turn or request a frame
 * belongs to (state, transcript, reply, error). The agent creates it; both sides
 * log it so one turn can be followed across agent and app (docs/logging.md).
 */
export const TRACE_ID_KEY = "trace_id";

const TRACE_ID = /^[0-9a-f]{32}$/;

/** The frame's trace id, or null when it has none (or a malformed one). */
export function traceIdOf(payload: Record<string, unknown>): string | null {
  const id = payload[TRACE_ID_KEY];
  return typeof id === "string" && TRACE_ID.test(id) ? id : null;
}

export interface ErrorPayload {
  code: string;
  message: string;
}

/**
 * A `listen` frame (app to agent): start listening, as a tap to talk (ADR 0014). The
 * agent treats it like the wake word, and voice activity detection ends the turn.
 */
export function listen(id: string | null = null): Envelope {
  return envelope("listen", id);
}

export function envelope(
  type: string,
  id: string | null = null,
  payload: Record<string, unknown> = {},
): Envelope {
  return { v: PROTOCOL_VERSION, type, id, payload };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Parse one text frame; returns null for anything that is not an envelope.
 *
 * A current-version frame with an unknown top-level key is rejected, as the agent does.
 * A frame of another version is only shape-checked, so a hello from an incompatible agent
 * still gets through and can be reported as such.
 */
export function parseEnvelope(raw: string): Envelope | null {
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isRecord(data)) return null;
  const { v, type, id = null, payload = {} } = data;
  if (
    typeof v !== "number" ||
    !Number.isInteger(v) ||
    typeof type !== "string" ||
    type === ""
  ) {
    return null;
  }
  if ((id !== null && typeof id !== "string") || !isRecord(payload)) {
    return null;
  }
  const known: readonly string[] = ENVELOPE_KEYS;
  if (
    v === PROTOCOL_VERSION &&
    Object.keys(data).some((k) => !known.includes(k))
  ) {
    return null;
  }
  return { v, type, id, payload };
}

export function asHello(payload: Record<string, unknown>): HelloPayload | null {
  const { protocol, agent } = payload;
  if (typeof protocol !== "number" || typeof agent !== "string") return null;
  return { protocol, agent };
}

export function asError(payload: Record<string, unknown>): ErrorPayload {
  const { code, message } = payload;
  return {
    code: typeof code === "string" ? code : "unknown",
    message: typeof message === "string" ? message : "",
  };
}

/**
 * Commands the app executes for the agent: the schema's `$defs.command` name enum
 * (ADR 0013). The agent decides; the app only runs these, and ignores other names so a
 * newer agent can add one. INITIAL APPROACH, to revisit (#223): the agent picks them from
 * fixed phrases for now; the model is meant to decide.
 */
export const COMMAND_NAMES = ["window.minimize", "presence.show"] as const;

export type CommandName = (typeof COMMAND_NAMES)[number];

/** `presence.show` carries the id of a screen the app announced in `screens` (#144). */
export type CommandPayload =
  { name: "window.minimize" } | { name: "presence.show"; screen: string };

/** The schema's screen id pattern (`$defs.screens`, `$defs.command.screen`). */
export const SCREEN_ID = /^[a-z][a-z0-9_-]{0,31}$/;

/**
 * The command in a `command` payload, or null when its name is unknown or missing, or
 * `presence.show` has no well-formed `screen`.
 */
export function asCommand(
  payload: Record<string, unknown>,
): CommandPayload | null {
  const { name, screen } = payload;
  if (name === "window.minimize") return { name };
  if (name === "presence.show") {
    return typeof screen === "string" && SCREEN_ID.test(screen)
      ? { name, screen }
      : null;
  }
  return null;
}

/** The presence screens the app has and the one shown (app -> agent, #144). */
export interface ScreensPayload {
  available: string[];
  active?: string;
}

/**
 * A `screens` frame (app to agent), sent on connect and whenever the shown screen
 * changes, so the agent offers only these ids (ADR 0010). An older agent answers
 * error `unknown_type`, which the app tolerates.
 */
export function screens(
  available: readonly string[],
  active?: string,
  id: string | null = null,
): Envelope {
  const payload: Record<string, unknown> = { available: [...available] };
  if (active !== undefined) payload.active = active;
  return envelope("screens", id, payload);
}

/**
 * Something the user should know outside a turn (agent -> app), shown as a banner, e.g.
 * `log_budget` (#150). Codes are open: an unknown code is shown like any other.
 */
export interface AlertPayload {
  code: string;
  message: string;
  /** false: the alert with this code and message is over (#299); absent means on. */
  active?: boolean;
}

/**
 * The alert in an `alert` payload, or null when code or message is missing or empty. A
 * non-boolean `active` is dropped (the alert counts as on).
 */
export function asAlert(payload: Record<string, unknown>): AlertPayload | null {
  const { code, message, active } = payload;
  if (typeof code !== "string" || code === "") return null;
  if (typeof message !== "string" || message === "") return null;
  return typeof active === "boolean"
    ? { code, message, active }
    : { code, message };
}
