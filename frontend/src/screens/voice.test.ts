import type { AddressInfo } from "node:net";
import { afterEach, describe, expect, it, vi } from "vitest";
import { WebSocketServer, type WebSocket as ServerSocket } from "ws";
import { AgentClient } from "../agent/client.ts";
import { SCREEN_IDS } from "./catalogue.ts";
import { announceScreens, bindScreenCommands } from "./voice.ts";

const cleanup: (() => unknown)[] = [];
afterEach(async () => {
  for (const fn of cleanup.splice(0)) await fn();
});

interface Frame {
  type: string;
  payload: Record<string, unknown>;
}

/** A fake agent: says hello, records what the app sends, and can send commands. */
async function fakeAgent() {
  const server = new WebSocketServer({ port: 0, host: "127.0.0.1" });
  await new Promise<void>((resolve) => server.once("listening", resolve));
  const received: Frame[] = [];
  let socket: ServerSocket | null = null;
  server.on("connection", (s) => {
    socket = s;
    s.on("message", (data: Buffer) => {
      received.push(JSON.parse(data.toString()) as Frame);
    });
    s.send(
      JSON.stringify({
        v: 0,
        type: "hello",
        id: null,
        payload: { protocol: 0, agent: "1.2.3" },
      }),
    );
  });
  const { port } = server.address() as AddressInfo;
  const agent = new AgentClient({ url: `ws://127.0.0.1:${port}/ws` });
  cleanup.push(
    () => agent.stop(),
    () => {
      for (const client of server.clients) client.terminate();
      return new Promise((resolve) => server.close(resolve));
    },
  );
  const command = (payload: object) =>
    socket?.send(JSON.stringify({ v: 0, type: "command", id: null, payload }));
  const screens = () => received.filter((f) => f.type === "screens");
  return { agent, command, screens };
}

describe("screens over the agent connection", () => {
  it("announces the catalogue on connect and on every switch", async () => {
    const { agent, screens } = await fakeAgent();
    announceScreens(agent, "face"); // before connecting: sent once connected
    agent.start();
    await vi.waitFor(() =>
      expect(screens()).toEqual([
        {
          v: 0,
          type: "screens",
          id: null,
          payload: { available: [...SCREEN_IDS], active: "face" },
        },
      ]),
    );
    announceScreens(agent, "orb");
    await vi.waitFor(() => expect(screens()).toHaveLength(2));
    expect(screens()[1]?.payload.active).toBe("orb");
  });

  it("shows the screen the agent asks for and ignores unknown ones", async () => {
    const { agent, command } = await fakeAgent();
    const show = vi.fn();
    cleanup.push(bindScreenCommands({ agent, show }));
    agent.start();
    await vi.waitFor(() => expect(agent.getSnapshot().state).toBe("open"));
    command({ name: "presence.show", screen: "hologram" });
    command({ name: "presence.show" });
    command({ name: "window.minimize" });
    command({ name: "presence.show", screen: "orb" });
    await vi.waitFor(() => expect(show).toHaveBeenCalled());
    expect(show).toHaveBeenCalledExactlyOnceWith("orb");
  });
});
