/**
 * The repository's sample on the standalone page, at the three addresses the
 * examples' article embeds: each shows its tick with what its address asks
 * selected, read from the sample as it is committed on disk, and has nothing
 * to report.
 *
 * @vitest-environment jsdom
 */

import { afterEach, beforeEach, expect, test, vi } from "vitest";
import ReplayApp from "./ReplayApp";
import { committed, framesIn, SAMPLE, servedFromDisk } from "../replay/onDisk.test-support";
import { type Rendered, renderForTest, stubObservers } from "../replay/renderForTest";

/** The embed addresses as the article writes them, each beside the viewer. */
// An attribute as a browser reads it: `&amp;` in the source is `&`
const embeds = framesIn(committed("article.html")).map((frame) => /^src="([^"]+)"/m.exec(frame)![1].replace(/&amp;/g, "&"));
const address = () => new URL(window.location.href).searchParams;

const mounted: Rendered[] = [];
beforeEach(() => {
  stubObservers();
  vi.stubGlobal("fetch", servedFromDisk(SAMPLE).fetch);
  vi.spyOn(console, "info").mockImplementation(() => undefined);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(650);
});
afterEach(async () => {
  for (const rendered of mounted.splice(0)) await rendered.unmount();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

const tickShown = (rendered: Rendered) =>
  rendered.container.querySelector('[aria-label="Timeline"]')?.getAttribute("aria-valuenow");
const buttonNamed = (rendered: Rendered, label: string) =>
  [...rendered.container.querySelectorAll("button")].find((b) => (b.getAttribute("aria-label") ?? b.textContent?.trim()) === label);

async function mountEmbed(index: number) {
  expect(embeds).toHaveLength(3);
  window.history.replaceState(null, "", `/examples/replay/${embeds[index]}`);
  const rendered = await renderForTest(<ReplayApp />);
  mounted.push(rendered);
  return rendered;
}

test("the first embed's address shows tick 6 with the shelter at (1, 0) selected, paused, in an embed", async () => {
  const rendered = await mountEmbed(0);
  await rendered.wait(
    () => tickShown(rendered) === "6" && rendered.text().includes("[1, 0]"),
    "tick 6, the structure at (1, 0) selected",
  );
  expect(rendered.container.querySelector('[data-testid="reports-line"]')).toBeNull();
  expect(console.info).not.toHaveBeenCalledWith(expect.stringContaining("was not standing"));
  expect(address().get("structure")).toBe("1,0");
  expect(address().get("embed")).toBe("true");
  expect(address().has("autoplay")).toBe(false);
  expect(buttonNamed(rendered, "Play")).toBeTruthy();
  expect(buttonNamed(rendered, "Pause")).toBeUndefined();
  expect(document.documentElement.dataset.embed).toBe("true");
  // The scrubber's ends are named by the run's own first and last ticks, not by a number written into it
  const row = rendered.container.querySelector('[aria-label="Timeline"]')?.parentElement;
  const ends = [...(row?.querySelectorAll("span") ?? [])].map((span) => span.textContent?.trim()).filter((text) => /^Tick \d+$/.test(text ?? ""));
  expect(ends).toEqual(["Tick 0", "Tick 19"]);
});

test("the second embed's address shows tick 12 with Agent 5, the newcomer, selected", async () => {
  const rendered = await mountEmbed(1);
  await rendered.wait(() => tickShown(rendered) === "12" && rendered.text().includes("Agent 5"), "tick 12, Agent 5 selected");
  expect(rendered.container.querySelector('[data-testid="reports-line"]')).toBeNull();
  expect(console.info).not.toHaveBeenCalledWith(expect.stringContaining("did not exist"));
  expect(address().get("agent")).toBe("5");
});

test("the third embed's address shows tick 17 with the rules on show, the one rule established", async () => {
  const rendered = await mountEmbed(2);
  await rendered.wait(
    () => tickShown(rendered) === "17" && rendered.text().includes("Share what you gather with whoever has none."),
    "tick 17, the rules panel",
  );
  expect(rendered.container.querySelector('[data-testid="reports-line"]')).toBeNull();
  expect(address().get("panel")).toBe("rules");
});
