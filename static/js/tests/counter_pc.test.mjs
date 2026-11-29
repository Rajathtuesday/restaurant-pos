/*
 * The counter PC card on Setup, Printers (static/js/setup/counter_pc.js):
 * what its line says from the print agent's last visit, and its Copy.
 *
 * Why (28 Nov 2026): the print key was on no screen and the docs said "ask
 * Rasova"; an owner setting up a PC could not tell whether it worked.
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { copyCommand, describeCounterPc, drawCounterPc } from "../setup/counter_pc.js";

const state = (extra = {}) => ({ agent_seen_seconds: null, waiting: 0, oldest_seconds: null, failed_recent: 0, last_error: "", ...extra });

test("never set up: amber, and red when prints are already waiting for it", () => {
  assert.deepEqual(describeCounterPc(state()), { level: "idle", words: "Not set up yet" });
  assert.deepEqual(describeCounterPc(state({ waiting: 3, oldest_seconds: 900 })), { level: "bad", words: "Not set up yet: 3 prints waiting" });
});

test("collecting: green from the first visit", () => {
  assert.deepEqual(describeCounterPc(state({ agent_seen_seconds: 4 })), { level: "ok", words: "Collecting prints now" });
  assert.deepEqual(describeCounterPc(state({ agent_seen_seconds: 120, waiting: 1, oldest_seconds: 3 })).level, "ok",
    "a print on its way is not a fault");
});

test("gone quiet: red, with when it was last seen and what waits", () => {
  assert.deepEqual(describeCounterPc(state({ agent_seen_seconds: 121 })), { level: "bad", words: "Last seen 2 min ago" });
  assert.equal(describeCounterPc(state({ agent_seen_seconds: 25 * 60, waiting: 1 })).words, "Last seen 25 min ago: 1 print waiting");
  assert.equal(describeCounterPc(state({ agent_seen_seconds: 3 * 3600 })).words, "Last seen 3 hours ago");
  assert.equal(describeCounterPc(state({ agent_seen_seconds: 3700 })).words, "Last seen 1 hour ago");
  assert.equal(describeCounterPc(state({ agent_seen_seconds: 5 * 86400 })).words, "Last seen 5 days ago");
});

test("connected but the printer takes nothing: the printer, not the PC", () => {
  const said = describeCounterPc(state({ agent_seen_seconds: 3, waiting: 2, oldest_seconds: 400 }));
  assert.equal(said.level, "bad");
  assert.match(said.words, /^Connected, but 2 prints will not print: check the printer/);
});

test("nothing to go on: nothing said", () => {
  assert.deepEqual(describeCounterPc(null), { level: "none", words: "" });
  assert.deepEqual(describeCounterPc("x"), { level: "none", words: "" });
});

test("the line is drawn with a class the page styles", () => {
  const el = { className: "", textContent: "" };
  drawCounterPc(el, state({ agent_seen_seconds: 1 }));
  assert.deepEqual(el, { className: "pr-state is-ok", textContent: "Collecting prints now" });
  assert.equal(drawCounterPc(null, state()), null);
});

test("Copy puts the setup line on the clipboard and says where to paste it", async () => {
  const copied = [];
  const said = [];
  const code = { textContent: "  python rasova_agent.py --server https://spice.rasova.net --key abc --install \n" };
  const ok = await copyCommand({
    code, clipboard: { writeText: async (t) => copied.push(t) }, say: (l, w) => said.push([l, w]), selectText: () => assert.fail("not needed"),
  });
  assert.equal(ok, true);
  assert.deepEqual(copied, ["python rasova_agent.py --server https://spice.rasova.net --key abc --install"]);
  assert.equal(said[0][0], "ok");
});

test("where the browser will not copy, the line is selected for Ctrl+C", async () => {
  for (const clipboard of [undefined, { writeText: async () => { throw new Error("denied"); } }]) {
    const selected = [];
    const said = [];
    const code = { textContent: "python rasova_agent.py --install" };
    assert.equal(await copyCommand({ code, clipboard, say: (l, w) => said.push([l, w]), selectText: (el) => selected.push(el) }), false);
    assert.deepEqual(selected, [code]);
    assert.match(said[0][1], /Ctrl\+C/);
  }
});
