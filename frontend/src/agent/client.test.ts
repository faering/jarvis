import type { AddressInfo } from "node:net";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { WebSocketServer, type WebSocket as ServerSocket } from "ws";
import {
  AgentClient,
  type AgentClientOptions,
  type AgentSnapshot,
} from "./client.ts";
import type { AlertPayload } from "@jarvis/protocol";
import type { LogRecord } from "../log/format.ts";
import { configureLogging, setTurn } from "../log/logger.ts";

interface FakeAgentOptions {
  /** Protocol announced in hello; null sends no hello at all. */
  protocol?: number | null;
  /** Envelope version on the hello frame. */
  helloV?: number;
  /** Envelope version on pong frames. */
  pongV?: number;
  /** Answer pings with a matching pong. */
  pong?: boolean;
}

/** A minimal stand-in for the Python agent's /ws endpoint. */
async function fakeAgent({
  protocol = 0,
  helloV = 0,
  pongV = 0,
  pong = true,
}: FakeAgentOptions = {}) {
  const server = new WebSocketServer({ port: 0, host: "127.0.0.1" });
  await new Promise<void>((resolve) => server.once("listening", resolve));
  const sockets: ServerSocket[] = [];
  const received: unknown[] = [];
  server.on("connection", (socket) => {
    sockets.push(socket);
    if (protocol !== null) {
      socket.send(
        JSON.stringify({
          v: helloV,
          type: "hello",
          id: null,
          payload: { protocol, agent: "1.2.3" },
        }),
      );
    }
    socket.on("message", (data) => {
      const frame = JSON.parse(String(data)) as { type: string; id: string };
      received.push(frame);
      if (frame.type === "ping" && pong) {
        socket.send(
          JSON.stringify({ v: pongV, type: "pong", id: frame.id, payload: {} }),
        );
      }
    });
  });
  const { port } = server.address() as AddressInfo;
  return {
    url: `ws://127.0.0.1:${port}/ws`,
    sockets,
    received,
    close: () =>
      new Promise<void>((resolve) => {
        for (const client of server.clients) client.terminate();
        server.close(() => resolve());
      }),
  };
}

const fast: AgentClientOptions = {
  backoff: () => 20,
  helloTimeoutMs: 500,
  heartbeatIntervalMs: 40,
  pongTimeoutMs: 60,
};

/** Resolve with the first snapshot matching `predicate`. */
function waitFor(
  client: AgentClient,
  predicate: (s: AgentSnapshot) => boolean,
  timeoutMs = 2_000,
): Promise<AgentSnapshot> {
  return new Promise((resolve, reject) => {
    if (predicate(client.getSnapshot())) return resolve(client.getSnapshot());
    const timer = setTimeout(() => {
      unsubscribe();
      reject(new Error(`timeout; last state ${client.getSnapshot().state}`));
    }, timeoutMs);
    const unsubscribe = client.subscribe(() => {
      if (!predicate(client.getSnapshot())) return;
      clearTimeout(timer);
      unsubscribe();
      resolve(client.getSnapshot());
    });
  });
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

const cleanup: (() => unknown)[] = [];
afterEach(async () => {
  for (const fn of cleanup.splice(0)) await fn();
});

async function setup(agent: FakeAgentOptions = {}, options = fast) {
  const server = await fakeAgent(agent);
  const client = new AgentClient({ ...options, url: server.url });
  cleanup.push(
    () => client.stop(),
    () => server.close(),
  );
  return { server, client };
}

describe("AgentClient", () => {
  it("opens after hello and exposes the agent version", async () => {
    const { client } = await setup();
    client.start();
    expect(client.getSnapshot().state).toBe("connecting");
    const snap = await waitFor(client, (s) => s.state === "open");
    expect(snap.agentVersion).toBe("1.2.3");
    expect(snap.agentProtocol).toBe(0);
  });

  it("sends v0 pings and stays open while pongs echo the id", async () => {
    const { client, server } = await setup();
    client.start();
    await waitFor(client, (s) => s.state === "open");
    await sleep(250); // several heartbeat + pong-timeout windows
    expect(client.getSnapshot().state).toBe("open");
    expect(server.sockets).toHaveLength(1);
    expect(server.received.length).toBeGreaterThanOrEqual(2);
    expect(server.received[0]).toEqual({
      v: 0,
      type: "ping",
      id: expect.any(String),
      payload: {},
    });
  });

  it("exposes error frames as lastError", async () => {
    const { client, server } = await setup();
    client.start();
    await waitFor(client, (s) => s.state === "open");
    server.sockets[0]!.send(
      JSON.stringify({
        v: 0,
        type: "error",
        id: "x",
        payload: { code: "unknown_type", message: "unknown type 'foo'" },
      }),
    );
    const snap = await waitFor(client, (s) => s.lastError !== null);
    expect(snap.lastError).toEqual({
      code: "unknown_type",
      message: "unknown type 'foo'",
    });
    expect(snap.state).toBe("open");
  });

  it("stops at incompatible on a protocol mismatch until retry()", async () => {
    const { client, server } = await setup({ protocol: 1 });
    client.start();
    const snap = await waitFor(client, (s) => s.state === "incompatible");
    expect(snap.agentProtocol).toBe(1);
    expect(snap.agentVersion).toBe("1.2.3");
    await sleep(200); // well past the 20ms backoff
    expect(server.sockets).toHaveLength(1);
    expect(client.getSnapshot().state).toBe("incompatible");
    expect(client.listen()).toBe(false); // the talk key does nothing

    client.retry();
    expect(client.getSnapshot().state).toBe("connecting");
    await waitFor(client, (s) => s.state === "incompatible");
    expect(server.sockets).toHaveLength(2);
  });

  it("treats a hello with another envelope version as incompatible", async () => {
    const { client, server } = await setup({ helloV: 1 });
    client.start();
    await waitFor(client, (s) => s.state === "incompatible");
    await sleep(200);
    expect(server.sockets).toHaveLength(1);
  });

  it("ignores a pong with another envelope version and reconnects", async () => {
    const { client, server } = await setup({ pongV: 1 });
    client.start();
    await waitFor(client, (s) => s.state === "open");
    await waitFor(client, (s) => s.state === "reconnecting");
    expect(server.sockets.length).toBeGreaterThanOrEqual(1);
  });

  it("reconnects after the server closes the connection", async () => {
    const { client, server } = await setup();
    client.start();
    await waitFor(client, (s) => s.state === "open");
    server.sockets[0]!.close();
    const waiting = await waitFor(client, (s) => s.state === "reconnecting");
    expect(waiting.retryAt).not.toBeNull();
    await waitFor(client, (s) => s.state === "open");
    expect(server.sockets).toHaveLength(2);
  });

  it("reconnects when a pong does not arrive in time", async () => {
    const { client, server } = await setup({ pong: false });
    client.start();
    await waitFor(client, (s) => s.state === "open");
    await waitFor(client, (s) => s.state === "reconnecting");
    await waitFor(client, (s) => s.state === "open");
    expect(server.sockets.length).toBeGreaterThanOrEqual(2);
  });

  it("reconnects when no hello arrives in time", async () => {
    const { client, server } = await setup(
      { protocol: null },
      { ...fast, helloTimeoutMs: 50 },
    );
    client.start();
    await waitFor(client, (s) => s.state === "reconnecting");
    await waitFor(client, () => server.sockets.length >= 2);
    expect(client.getSnapshot().state).not.toBe("open");
  });

  it("resets the backoff after a successful hello", async () => {
    const attempts: number[] = [];
    const { client, server } = await setup(
      {},
      {
        ...fast,
        backoff: (attempt) => {
          attempts.push(attempt);
          return 20;
        },
      },
    );
    client.start();
    await waitFor(client, (s) => s.state === "open");
    server.sockets[0]!.close();
    await waitFor(client, (s) => s.state === "reconnecting");
    await waitFor(client, (s) => s.state === "open");
    server.sockets[1]!.close();
    await waitFor(client, (s) => s.state === "reconnecting");
    expect(attempts).toEqual([0, 0]);
  });

  it("stop() closes and does not reconnect", async () => {
    const { client, server } = await setup();
    client.start();
    await waitFor(client, (s) => s.state === "open");
    client.stop();
    expect(client.getSnapshot().state).toBe("closed");
    await sleep(100);
    expect(server.sockets).toHaveLength(1);
    expect(client.getSnapshot().state).toBe("closed");
  });
});

describe("AgentClient logging", () => {
  const TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736";
  let records: LogRecord[] = [];
  beforeEach(() => {
    records = [];
    setTurn(null);
    configureLogging({ level: "TRACE", sinks: [(r) => records.push(r)] });
  });
  afterEach(() => configureLogging({ sinks: [] }));

  const find = (message: string) =>
    records.filter((r) => r.message === message);

  it("takes the turn from a traced frame's trace_id", async () => {
    const { client, server } = await setup();
    client.start();
    await waitFor(client, (s) => s.state === "open");
    server.sockets[0]!.send(
      JSON.stringify({
        v: 0,
        type: "error",
        id: null,
        payload: {
          code: "tts_failed",
          message: "no voice",
          trace_id: TRACE_ID,
        },
      }),
    );
    await waitFor(client, (s) => s.lastError !== null);
    const agentError = find("agent reported an error")[0];
    expect(agentError?.turn).toBe(TRACE_ID);
    expect(agentError?.attrs).toBe(
      'error.code=tts_failed error.message="no voice"',
    );
    const received = find("frame received");
    expect(received.at(-1)).toMatchObject({ level: "TRACE", turn: TRACE_ID });
    expect(received[0]?.turn).toBeNull(); // hello is not part of a turn
  });

  it("logs connect, retry with attempt and backoff, and the lost connection", async () => {
    const { client, server } = await setup();
    client.start();
    await waitFor(client, (s) => s.state === "open");
    server.sockets[0]!.close();
    await waitFor(client, (s) => s.state === "reconnecting");
    await waitFor(client, (s) => s.state === "open");

    expect(find("connecting").map((r) => r.attrs)).toEqual([
      `url=${server.url} attempt=1`,
      `url=${server.url} attempt=2`,
    ]);
    expect(find("connected")[0]?.attrs).toBe("agent.version=1.2.3 protocol=0");
    expect(find("connection lost")[0]).toMatchObject({
      level: "WARN",
      attrs: "reason=closed",
    });
    expect(find("retrying")[0]?.attrs).toBe(
      "reason=closed attempt=2 backoff_ms=20",
    );
  });

  it("logs an incompatible agent as ERROR", async () => {
    const { client } = await setup({ protocol: 1 });
    client.start();
    await waitFor(client, (s) => s.state === "incompatible");
    expect(
      find("agent speaks another protocol, not retrying")[0],
    ).toMatchObject({
      level: "ERROR",
      attrs: "agent.version=1.2.3 agent.protocol=1 envelope.v=0 protocol=0",
    });
  });
});

describe("AgentClient conversation", () => {
  it("won't say anything while not connected", async () => {
    const { client, server } = await setup();
    expect(client.say("hello")).toBe(false);
    expect(server.received).toEqual([]);
  });

  it("sends say frames with say-N ids once open", async () => {
    const { client, server } = await setup();
    client.start();
    await waitFor(client, (s) => s.state === "open");
    expect(client.say("What's on today?")).toBe(true);
    expect(client.say("And tomorrow?")).toBe(true);
    for (let i = 0; i < 50 && server.received.length < 2; i++) await sleep(10);
    expect(server.received).toEqual([
      { v: 0, type: "say", id: "say-1", payload: { text: "What's on today?" } },
      { v: 0, type: "say", id: "say-2", payload: { text: "And tomorrow?" } },
    ]);
  });

  it("sends listen frames with listen-N ids once open, and nothing before", async () => {
    const { client, server } = await setup();
    expect(client.listen()).toBe(false); // closed
    client.start();
    await waitFor(client, (s) => s.state === "open");
    expect(client.listen()).toBe(true);
    expect(client.listen()).toBe(true);
    for (let i = 0; i < 50 && server.received.length < 2; i++) await sleep(10);
    expect(server.received).toEqual([
      { v: 0, type: "listen", id: "listen-1", payload: {} },
      { v: 0, type: "listen", id: "listen-2", payload: {} },
    ]);
  });

  it("hands turn frames to onTurnFrame listeners, not other frames", async () => {
    const { client, server } = await setup();
    const types: string[] = [];
    const off = client.onTurnFrame((frame) => types.push(frame.type));
    client.start();
    await waitFor(client, (s) => s.state === "open");
    const frame = (type: string, payload: object) =>
      JSON.stringify({ v: 0, type, id: null, payload });
    server.sockets[0]!.send(frame("state", { state: "routing" }));
    server.sockets[0]!.send(
      frame("reply", { delta: "Hi", done: false, degraded: false }),
    );
    server.sockets[0]!.send(frame("say", { text: "not a turn frame" }));
    for (let i = 0; i < 50 && types.length < 2; i++) await sleep(10);
    await sleep(20);
    expect(types).toEqual(["state", "reply"]);
    off();
    server.sockets[0]!.send(frame("state", { state: "idle" }));
    await sleep(30);
    expect(types).toHaveLength(2);
  });
});

describe("AgentClient commands", () => {
  const TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736";
  let records: LogRecord[] = [];
  beforeEach(() => {
    records = [];
    setTurn(null);
    configureLogging({ level: "TRACE", sinks: [(r) => records.push(r)] });
  });
  afterEach(() => configureLogging({ sinks: [] }));

  const find = (message: string) =>
    records.filter((r) => r.message === message);

  /** Open a client, send each command payload, and collect what listeners got. */
  async function sendCommands(...payloads: object[]) {
    const { client, server } = await setup();
    const got: string[] = [];
    client.onCommand((command) => got.push(command.name));
    client.start();
    await waitFor(client, (s) => s.state === "open");
    for (const payload of payloads) {
      server.sockets[0]!.send(
        JSON.stringify({ v: 0, type: "command", id: null, payload }),
      );
    }
    // Every command, known or not, is logged once handled.
    const handled = () =>
      find("command received").length + find("unknown command ignored").length;
    for (let i = 0; i < 50 && handled() < payloads.length; i++) await sleep(10);
    return got;
  }

  it("hands a known command to onCommand listeners, in its turn", async () => {
    const got = await sendCommands({
      name: "window.minimize",
      trace_id: TRACE_ID,
    });
    expect(got).toEqual(["window.minimize"]);
    expect(find("command received")[0]).toMatchObject({
      level: "INFO",
      turn: TRACE_ID,
      attrs: "name=window.minimize",
    });
  });

  it("ignores and logs an unknown command name", async () => {
    const got = await sendCommands({ name: "shell.run" });
    expect(got).toEqual([]);
    expect(find("unknown command ignored")[0]).toMatchObject({
      level: "WARN",
      attrs: "name=shell.run",
    });
  });

  it("ignores a malformed command payload", async () => {
    const got = await sendCommands({ name: 42 }, {});
    expect(got).toEqual([]);
    expect(find("unknown command ignored")).toHaveLength(2);
  });

  it("stops notifying after unsubscribe", async () => {
    const { client, server } = await setup();
    const got: string[] = [];
    const off = client.onCommand((command) => got.push(command.name));
    off();
    client.start();
    await waitFor(client, (s) => s.state === "open");
    server.sockets[0]!.send(
      JSON.stringify({
        v: 0,
        type: "command",
        id: null,
        payload: { name: "window.minimize" },
      }),
    );
    for (let i = 0; i < 50 && find("command received").length < 1; i++)
      await sleep(10);
    expect(find("command received")).toHaveLength(1);
    expect(got).toEqual([]);
  });
});

describe("AgentClient alerts", () => {
  let records: LogRecord[] = [];
  beforeEach(() => {
    records = [];
    configureLogging({ level: "TRACE", sinks: [(r) => records.push(r)] });
  });
  afterEach(() => configureLogging({ sinks: [] }));

  const find = (message: string) =>
    records.filter((r) => r.message === message);

  /** Open a client, send each alert payload, and collect what listeners got. */
  async function sendAlerts(...payloads: object[]) {
    const { client, server } = await setup();
    const got: AlertPayload[] = [];
    client.onAlert((alert) => got.push(alert));
    client.start();
    await waitFor(client, (s) => s.state === "open");
    for (const payload of payloads) {
      server.sockets[0]!.send(
        JSON.stringify({ v: 0, type: "alert", id: null, payload }),
      );
    }
    const handled = () =>
      find("agent alert").length +
      find("agent alert over").length +
      find("malformed alert ignored").length;
    for (let i = 0; i < 50 && handled() < payloads.length; i++) await sleep(10);
    return got;
  }

  it("hands an alert to onAlert listeners and logs it at WARN with its code", async () => {
    const alert = { code: "log_budget", message: "Logs are at 81%." };
    expect(await sendAlerts(alert)).toEqual([alert]);
    expect(find("agent alert")[0]).toMatchObject({ level: "WARN" });
    expect(find("agent alert")[0]!.attrs).toContain("code=log_budget");
  });

  it("passes the end of an alert on, logged at INFO", async () => {
    const over = {
      code: "log_budget",
      message: "Logs are at 81%.",
      active: false,
    };
    expect(await sendAlerts(over)).toEqual([over]);
    expect(find("agent alert over")[0]).toMatchObject({ level: "INFO" });
  });

  it("logs and ignores a malformed alert", async () => {
    expect(
      await sendAlerts({ code: "log_budget" }, { message: "Hi." }),
    ).toEqual([]);
    expect(find("malformed alert ignored")).toHaveLength(2);
    expect(find("malformed alert ignored")[0]).toMatchObject({ level: "WARN" });
  });
});
