import type { AgentClient } from "../agent/client.ts";
import { logger } from "../log/logger.ts";
import { isScreenId, SCREEN_IDS, type ScreenId } from "./catalogue.ts";

const log = logger("screens");

export interface ScreenVoice {
  agent: Pick<AgentClient, "onCommand" | "setScreens">;
  show: (screen: ScreenId) => void;
}

/**
 * Switch the presence screen when the agent asks (`presence.show`, #144; ADR 0013: the
 * agent decides, the app executes). An id this catalogue doesn't have is logged and
 * ignored. Returns an unbind function.
 */
export function bindScreenCommands({ agent, show }: ScreenVoice): () => void {
  return agent.onCommand((command) => {
    if (command.name !== "presence.show") return;
    if (!isScreenId(command.screen)) {
      log.warn("unknown screen ignored", { screen: command.screen });
      return;
    }
    log.info("screen shown by the agent", { screen: command.screen });
    show(command.screen);
  });
}

/** Tell the agent which screens exist and which is shown (on connect and on every switch). */
export function announceScreens(
  agent: Pick<AgentClient, "setScreens">,
  active: ScreenId,
): void {
  agent.setScreens(SCREEN_IDS, active);
}
