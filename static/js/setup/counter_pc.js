/*
 * The counter PC card on Setup, Printers: one line that says whether the
 * PC's print agent is collecting this restaurant's prints, and the Copy
 * button for the setup line.
 *
 * The facts are the same ones the printer chip reads
 * (printing.services.status.printing_state): when the agent last asked for
 * jobs, how many wait and for how long. The page has them when it is drawn
 * (page-data "pc"); after that every 8-second notifications answer brings
 * them again (core/app.js passes them on as a "rasova:printing" event), so
 * the owner who has just run the setup watches the line turn green.
 */
import { AGENT_GONE_SECONDS, STUCK_SECONDS } from "../core/printing_status.js";

function ago(seconds) {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return minutes === 1 ? "1 min ago" : `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return hours === 1 ? "1 hour ago" : `${hours} hours ago`;
  return `${Math.round(hours / 24)} days ago`;
}

const prints = (n) => (n === 1 ? "1 print" : `${n} prints`);

/* {level, words} for the card's line. level is one the page styles: ok, bad, idle, none. */
export function describeCounterPc(state) {
  if (!state || typeof state !== "object") return { level: "none", words: "" };
  const seen = state.agent_seen_seconds;
  const waiting = state.waiting || 0;
  const stuck = state.oldest_seconds !== null && state.oldest_seconds !== undefined && state.oldest_seconds > STUCK_SECONDS;
  if (seen === null || seen === undefined) {
    return waiting
      ? { level: "bad", words: `Not set up yet: ${prints(waiting)} waiting` }
      : { level: "idle", words: "Not set up yet" };
  }
  if (seen > AGENT_GONE_SECONDS) {
    return { level: "bad", words: `Last seen ${ago(seen)}` + (waiting ? `: ${prints(waiting)} waiting` : "") };
  }
  if (stuck) {
    return { level: "bad", words: `Connected, but ${prints(waiting)} will not print: check the printer is on and has paper` };
  }
  return { level: "ok", words: "Collecting prints now" };
}

/* Draw the line into `el` (the card's .pr-state). */
export function drawCounterPc(el, state) {
  if (!el) return null;
  const said = describeCounterPc(state);
  el.className = "pr-state is-" + said.level;
  el.textContent = said.words;
  return said;
}

/* Copy the setup line; where the browser cannot (no clipboard on plain
   http, or refused), select it so the owner can copy it by hand. */
export async function copyCommand({ code, say, clipboard, selectText }) {
  const text = code ? code.textContent.trim() : "";
  if (!text) return false;
  try {
    if (!clipboard || !clipboard.writeText) throw new Error("no clipboard");
    await clipboard.writeText(text);
    say("ok", "Copied. Paste it into a Command Prompt in the folder with rasova_agent.py.");
    return true;
  } catch (refused) {
    selectText(code);
    say("bad", "Could not copy here: the line is selected, press Ctrl+C.");
    return false;
  }
}
