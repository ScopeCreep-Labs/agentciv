/**
 * Tests for the standalone page: the run's address in the URL, the view it
 * asks for checked against the run, the address following the view, the
 * toolbar's acts, and the about panel's account of the run.
 *
 * @vitest-environment jsdom
 */

import { afterEach, beforeEach, expect, test, vi } from "vitest";
import ReplayApp from "./ReplayApp";
import { package_legacy, package_v1, PILOT, served } from "../replay/fixtures";
import { type Rendered, renderForTest, stubObservers } from "../replay/renderForTest";

const mounted: Rendered[] = [];
let clipboard: string[];
let opened: string[];
let asked: string[];

beforeEach(() => {
  stubObservers();
  clipboard = [];
  opened = [];
  asked = [];
  Object.defineProperty(navigator, "clipboard", { value: { writeText: async (text: string) => void clipboard.push(text) }, configurable: true });
  vi.spyOn(window, "open").mockImplementation(((url: string) => {
    opened.push(url);
    return null;
  }) as unknown as typeof window.open);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(650);
  vi.spyOn(console, "info").mockImplementation(() => undefined);
});

afterEach(async () => {
  for (const rendered of mounted.splice(0)) await rendered.unmount();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

const ADDRESS = "https://example.com/data/pilot-001/manifest.json";
const OLDER = "https://example.com/replay_data/";

async function mountAt(search: string, files: Record<string, string | object> = package_v1()) {
  const serving = served(files, search.includes("replay_data") ? OLDER : undefined);
  asked = serving.asked;
  vi.stubGlobal("fetch", serving.fetch);
  window.history.replaceState(null, "", search.startsWith("/") ? search : `/${search}`);
  const rendered = await renderForTest(<ReplayApp />);
  mounted.push(rendered);
  return rendered;
}

const tickShown = (rendered: Rendered) => rendered.container.querySelector('[aria-label="Timeline"]')?.getAttribute("aria-valuenow");
const button = (rendered: Rendered, name: string, exact = true) =>
  [...rendered.container.querySelectorAll("button")].find((b) => {
    const label = b.getAttribute("aria-label") ?? b.textContent?.trim() ?? "";
    return exact ? label === name : label.includes(name);
  }) as HTMLButtonElement;
const address = () => new URL(window.location.href).searchParams;
const manifestReads = () => asked.filter((p) => p === "manifest.json").length;
const panelText = (rendered: Rendered) => (rendered.container.querySelector('[data-testid="about-panel"]')?.textContent ?? "").replace(/\s+/g, " ");
const openAbout = async (rendered: Rendered) => {
  // The toolbar comes with the package: until it has opened, there is no About to press
  await rendered.wait(() => button(rendered, "About") !== undefined, "the toolbar's About button");
  await rendered.click(button(rendered, "About"));
  await rendered.wait(() => rendered.container.querySelector('[data-testid="about-panel"]') !== null, "the about panel");
};

test("the view the address asks for is the first view, checked against the run, and the package is opened once", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=1&agent=1&panel=inspector&filter=conversation`);
  await rendered.wait(() => tickShown(rendered) === "1" && rendered.text().includes("Agent 1"), "tick 1 with agent 1 in the inspector");
  // The feed holds only what the filter lets through, up to the tick: no reasoning, and the message is said at tick 2
  expect(rendered.text()).not.toContain("I <think>move</think>");
  expect(rendered.text()).not.toContain("Hello");
  expect(address().get("tick")).toBe("1");
  expect(address().get("panel")).toBe("inspector");
  expect(manifestReads()).toBe(1);
});

test("the address follows the view; a page that is no embed does not become one; and the package is still opened once", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=0`);
  await rendered.wait(() => tickShown(rendered) === "0", "tick 0");
  await rendered.press(rendered.container.querySelector('[aria-label="Timeline"]') as Element, "End");
  await rendered.wait(() => tickShown(rendered) === "2", "tick 2");
  await rendered.flush();
  const params = address();
  expect(params.get("replay")).toBe(ADDRESS);
  expect(params.get("tick")).toBe("2");
  expect(params.has("embed")).toBe(false);
  expect(manifestReads()).toBe(1);
});

test("an embed's own address keeps saying it is one as the view changes, and nothing opens the package again", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=0&embed=true&autoplay=true`);
  await rendered.wait(() => tickShown(rendered) === "0" && button(rendered, "Play") !== undefined, "shown, paused");
  expect(console.info).toHaveBeenCalledWith(expect.stringContaining("autoplay=true is not taken in an embed"));
  expect(address().get("embed")).toBe("true");
  expect(address().has("autoplay")).toBe(false);
  await rendered.press(rendered.container.querySelector('[aria-label="Timeline"]') as Element, "End");
  await rendered.wait(() => tickShown(rendered) === "2", "tick 2");
  await rendered.flush();
  expect(address().get("embed")).toBe("true");
  expect(address().get("tick")).toBe("2");
  expect(manifestReads()).toBe(1);
  // Still an embed, with what its address asked still said
  expect(rendered.container.querySelector('[data-testid="replay-app"]')?.getAttribute("data-embed")).toBe("true");
  await rendered.wait(() => rendered.container.querySelector('[data-testid="reports-line"]') !== null, "the reports line");
  expect(rendered.container.querySelector('[data-testid="reports-line"]')?.textContent).toContain("autoplay=true is not taken in an embed");
});

test("a play through several ticks keeps the package opened once", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=0&autoplay=true&speed=16`);
  await rendered.wait(() => tickShown(rendered) === "2", "played to the end");
  await rendered.flush();
  expect(address().get("tick")).toBe("2");
  expect(address().get("autoplay")).toBe("true");
  expect(address().get("speed")).toBe("16");
  expect(manifestReads()).toBe(1);
});

test("an embed starts paused whatever its address says, and says what it did not take", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&embed=true&autoplay=true&tick=abc&speed=99`);
  await rendered.wait(() => tickShown(rendered) !== null && button(rendered, "Play") !== undefined, "shown, paused");
  expect(button(rendered, "Pause")).toBeUndefined();
  const line = () => rendered.container.querySelector('[data-testid="reports-line"]');
  await rendered.wait(() => line() !== null, "the reports line");
  expect(line()?.textContent).toContain("tick=abc is not a whole number");
  expect(line()?.textContent).toContain("(+2 more)");
  expect(console.info).toHaveBeenCalledWith(expect.stringContaining("autoplay=true is not taken in an embed"));
  expect(rendered.container.querySelector('[data-testid="replay-app"]')?.getAttribute("data-embed")).toBe("true");
  expect(document.documentElement.dataset.embed).toBe("true");
});

test("what the address asked that was not taken is in the about panel, and on the console once for a page", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=99&agent=12`);
  await rendered.wait(() => tickShown(rendered) === "2", "the last tick, the tick beyond brought to its end");
  expect(rendered.container.querySelector('[data-testid="reports-line"]')).toBeNull();
  expect(console.info).toHaveBeenCalledTimes(1);
  expect(console.info).toHaveBeenCalledWith(expect.stringContaining("tick=99 is outside this replay"));
  await openAbout(rendered);
  await rendered.wait(() => panelText(rendered).includes("What the address asked that was not taken"), "the reports in the panel");
  expect(panelText(rendered)).toContain("agent=12 is not in this replay");
});

test("a structure the address names is selected where it stands at the tick, said where it does not, by its tile and not its mirror", async () => {
  // A marker stands at (2, 1) from tick 2; nothing stands at (1, 2)
  const notStanding = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=0&structure=2,1`);
  // The structure gone from the address, as nothing was selected once the tick's world was read
  await notStanding.wait(() => !address().has("structure") && tickShown(notStanding) === "0", "tick 0 shown, no structure selected");
  expect(notStanding.text()).not.toContain("Marker");
  expect(console.info).toHaveBeenCalledWith(expect.stringContaining("structure=2,1 was not standing at tick 0"));
  await notStanding.unmount();
  mounted.pop();
  vi.mocked(console.info).mockClear();
  const mirror = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=2&structure=1,2`);
  await mirror.wait(() => !address().has("structure") && tickShown(mirror) === "2", "tick 2 shown, no structure selected");
  expect(mirror.text()).not.toContain("[1, 2]");
  expect(console.info).toHaveBeenCalledWith(expect.stringContaining("structure=1,2 was not standing at tick 2"));
  await mirror.unmount();
  mounted.pop();
  vi.mocked(console.info).mockClear();
  const standing = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=2&structure=2,1`);
  await standing.wait(() => tickShown(standing) === "2" && standing.text().includes("[2, 1]"), "the structure at (2, 1) selected");
  expect(console.info).not.toHaveBeenCalledWith(expect.stringContaining("was not standing"));
});

test("a structure the address names does not turn a tick that cannot be read into the whole package's refusal", async () => {
  const files = package_v1();
  delete files["world/tick_000000.json"];
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=0&structure=2,1`, files);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="viewer-toolbar"]') !== null, "the toolbar");
  expect(rendered.container.querySelector('[data-testid="replay-problem"]')).toBeNull();
  await rendered.wait(() => rendered.container.querySelector('[data-testid="replay-problem-bar"]') !== null, "the tick's problem, said while the page carries on");
  expect(rendered.container.querySelector('[data-testid="replay-problem-bar"]')?.textContent).toContain("world/tick_000000.json");
  expect(console.info).toHaveBeenCalledWith(expect.stringContaining("structure=2,1 could not be checked against tick 0"));
});

test("an agent not yet born at the tick is said; one of the older layout is checked once its files are read", async () => {
  const late = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=0&agent=1`);
  await late.wait(() => !address().has("agent") && tickShown(late) === "0", "shown at tick 0, the agent gone from the address as nothing is selected");
  expect(console.info).toHaveBeenCalledWith(expect.stringContaining("agent=1 did not exist at tick 0; nothing is selected (it first appears at tick 1)"));
  expect(late.text()).not.toContain("Agent 1 —");
  await late.unmount();
  mounted.pop();
  vi.mocked(console.info).mockClear();
  const older = await mountAt(`?replay=${encodeURIComponent(OLDER)}&tick=1&agent=1`, package_legacy());
  await older.wait(() => address().get("agent") === "1" && older.text().includes("Agent 1"), "the older layout at tick 1 with agent 1 in its inspector");
  expect(console.info).not.toHaveBeenCalledWith(expect.stringContaining("agent=1"));
});

test("without a replay the page says how to link one", async () => {
  const rendered = await mountAt("/");
  await rendered.wait(() => rendered.container.querySelector('[data-testid="no-replay"]') !== null, "the words");
  expect(rendered.text()).toContain("?replay=<address of a package>");
  expect(rendered.text()).toContain("tick=26&agent=4");
});

test("the toolbar copies a link to the view, an embed of it at the current height, and opens the full replay in a new tab", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=1&agent=1&embed=true`);
  // The page's root, whose height an embed carries
  rendered.container.id = "root";
  await rendered.wait(() => tickShown(rendered) === "1", "tick 1");
  await rendered.click(button(rendered, "Copy link"));
  await rendered.wait(() => clipboard.length === 1, "the link copied");
  // Selecting an agent brings the inspector up, and the address says so
  expect(clipboard[0]).toBe(`http://localhost:3000/?replay=${encodeURIComponent(ADDRESS)}&tick=1&agent=1&panel=inspector`);
  expect(button(rendered, "Copied")).toBeTruthy();
  await rendered.click(button(rendered, "Copy embed"));
  await rendered.wait(() => clipboard.length === 2, "the embed copied");
  expect(clipboard[1]).toContain('src="http://localhost:3000/?replay=');
  expect(clipboard[1]).toContain("&amp;tick=1&amp;agent=1&amp;panel=inspector&amp;embed=true&amp;autoplay=false\"");
  expect(clipboard[1]).toContain('height="650"');
  expect(clipboard[1]).toContain('loading="lazy"');
  // So that the embed can copy from inside its frame
  expect(clipboard[1]).toContain('allow="clipboard-write"');
  expect(clipboard[1]).toContain('title="Pilot &lt;b&gt;one&lt;/b&gt;: Agent 1 at tick 1"');
  await rendered.click(button(rendered, "Open in a new tab"));
  expect(opened).toHaveLength(1);
  expect(opened[0]).toContain("tick=1&agent=1");
  expect(opened[0]).not.toContain("embed");
});

test("a clipboard the browser refuses is not said to be copied: the text is laid out to be copied by hand", async () => {
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText: async () => Promise.reject(new DOMException("refused", "NotAllowedError")) },
    configurable: true,
  });
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=1`);
  await rendered.wait(() => tickShown(rendered) === "1", "tick 1");
  const copyLink = button(rendered, "Copy link");
  copyLink.focus();
  await rendered.click(copyLink);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="copy-by-hand"]') !== null, "the text to copy by hand");
  expect(button(rendered, "Copied")).toBeUndefined();
  const dialog = rendered.container.querySelector('[data-testid="copy-by-hand"]') as HTMLElement;
  expect(dialog.getAttribute("role")).toBe("dialog");
  expect(dialog.getAttribute("aria-modal")).toBe("true");
  const area = rendered.container.querySelector("textarea") as HTMLTextAreaElement;
  expect(area.value).toMatch(/^http:\/\/localhost:3000\/\?replay=/);
  expect(area.readOnly).toBe(true);
  expect(document.activeElement).toBe(area);
  expect(rendered.container.querySelector('[data-testid="viewer-holder"]')?.hasAttribute("inert")).toBe(true);
  // Escape closes it, and focus goes back to the button that opened it
  await rendered.press(document as unknown as Element, "Escape");
  await rendered.wait(() => rendered.container.querySelector('[data-testid="copy-by-hand"]') === null, "closed by Escape");
  expect(document.activeElement).toBe(copyLink);
  expect(rendered.container.querySelector('[data-testid="viewer-holder"]')?.hasAttribute("inert")).toBe(false);
});

test("a field of the manifest not written as the format writes one is said so, and costs neither the panel nor the page", async () => {
  const files = package_v1();
  const manifest = files["manifest.json"] as { experiment: { title: unknown }; time: { started: unknown } };
  manifest.experiment.title = "Pilot";
  manifest.time.started = "yesterday";
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}`, files);
  await rendered.wait(() => tickShown(rendered) !== null, "shown");
  await openAbout(rendered);
  const text = panelText(rendered);
  expect(text).toContain("not written as the format writes a field: Pilot");
  expect(text).toContain("not written as the format writes a field: yesterday");
  expect(rendered.container.querySelector('[data-testid="viewer-toolbar"]')).not.toBeNull();
});

test("in an embed the reports line is out of reach while the about panel is open, and focus returns to it", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&embed=true&tick=abc`);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="reports-line"]') !== null, "the reports line");
  const about = [...rendered.container.querySelectorAll('[data-testid="reports-line"] button')].find((b) => b.textContent === "About") as HTMLButtonElement;
  about.focus();
  await rendered.click(about);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="about-panel"]') !== null, "the about panel");
  expect(rendered.container.querySelector('[data-testid="reports-holder"]')?.hasAttribute("inert")).toBe(true);
  expect(document.activeElement?.getAttribute("aria-label")).toBe("Close");
  // A tick behind the dialog does not pull focus back
  await rendered.press(document as unknown as Element, "Escape");
  await rendered.wait(() => rendered.container.querySelector('[data-testid="about-panel"]') === null, "closed");
  expect(document.activeElement).toBe(about);
  expect(rendered.container.querySelector('[data-testid="reports-holder"]')?.hasAttribute("inert")).toBe(false);
});

test("a tick passing behind the about panel does not pull focus out of it", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=0&autoplay=true&speed=16`);
  await rendered.wait(() => tickShown(rendered) === "0", "tick 0 shown, playing");
  const about = button(rendered, "About");
  about.focus();
  await rendered.click(about);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="about-panel"]') !== null, "the about panel");
  // The play goes to the end behind the dialog
  await rendered.wait(() => address().get("tick") === "2", "played to the last tick behind the panel");
  expect(rendered.container.querySelector('[data-testid="about-panel"]')).not.toBeNull();
  expect(document.activeElement?.getAttribute("aria-label")).toBe("Close");
});

test("a package whose lists are empty says none recorded, and one whose lists have entries says them", async () => {
  const files = package_v1();
  const manifest = files["manifest.json"] as { interventions: unknown[]; limitations: unknown[] };
  manifest.interventions = [];
  manifest.limitations = [];
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}`, files);
  await rendered.wait(() => tickShown(rendered) !== null, "shown");
  await openAbout(rendered);
  expect(panelText(rendered)).toMatch(/Interventions\s*none recorded/);
  expect(panelText(rendered)).toMatch(/Limitations\s*none recorded/);
});

test("the about panel closes on Escape and gives focus back to what opened it; the viewer behind it is out of reach", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=1`);
  await rendered.wait(() => tickShown(rendered) === "1", "tick 1");
  const about = button(rendered, "About");
  // A click focuses a button in a browser; a dispatched event does not, so the focus is given
  about.focus();
  await rendered.click(about);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="about-panel"]') !== null, "the about panel");
  expect(rendered.container.querySelector('[data-testid="viewer-holder"]')?.hasAttribute("inert")).toBe(true);
  expect(document.activeElement?.getAttribute("aria-label")).toBe("Close");
  await rendered.press(document as unknown as Element, "Escape");
  await rendered.wait(() => rendered.container.querySelector('[data-testid="about-panel"]') === null, "closed by Escape");
  expect(document.activeElement).toBe(about);
  expect(rendered.container.querySelector('[data-testid="viewer-holder"]')?.hasAttribute("inert")).toBe(false);
});

test("the about panel says what the package does not record as not recorded, and claims nothing for the older layout", async () => {
  const files = package_v1();
  const manifest = files["manifest.json"] as { experiment: { title: unknown; id: unknown } };
  manifest.experiment.title = { value: null, reason: "no title recorded; pass --title" };
  manifest.experiment.id = { value: null, reason: "no identifier recorded; pass --id" };
  const bare = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}`, files);
  await bare.wait(() => tickShown(bare) !== null, "shown");
  await openAbout(bare);
  await bare.wait(() => panelText(bare).includes("not recorded: no title recorded; pass --title"), "the title as not recorded");
  expect(panelText(bare)).toContain("not recorded: no identifier recorded; pass --id");
  expect(panelText(bare)).not.toContain("Untitled replay");
  await bare.unmount();
  mounted.pop();

  const older = await mountAt(`?replay=${encodeURIComponent(OLDER)}`, package_legacy());
  await older.wait(() => tickShown(older) !== null, "the older layout shown");
  await openAbout(older);
  const said = panelText(older);
  expect(said).toContain("Test Civilisationrecorded: metadata.json's name");
  expect(said).toContain("The older layout records nothing of when the run was made");
  expect(said).toContain("The older layout records nothing of the models, the seed, the engine's version, the commit, or the repository");
  expect(said).toContain("The older layout records nothing of interventions, anomalies, limitations, or anything the format asks for");
  expect(said).toContain("declares no format, and this viewer reads it as version 0");
  expect(said).toContain("The files are not checked: this package has no index (the older layout).");
  expect(said).not.toContain("supplied by the operator");
  expect(said).not.toContain("none recorded");
  expect(said).not.toContain("nothing the format asks for is missing");
  expect(said).not.toContain("not recorded: no identifier");
});

test("the about panel says what the package says of the run, each figure with where it comes from", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&theme=dark`);
  await rendered.wait(() => tickShown(rendered) !== null, "shown");
  expect(document.documentElement.dataset.theme).toBe("dark");
  await openAbout(rendered);
  const text = panelText(rendered);
  for (const expected of [
    "Pilot <b>one</b>supplied by the operator",
    "pilot-001supplied by the operator",
    "2026-12-27T05:33:56Z",
    "recorded: the first bus event's timestamp",
    "0 to 2",
    "15 min", // 900 s
    "agentciv-replay, version 1",
    "provider local",
    "gemma-a",
    "not recorded: the engine has no seed",
    "the run does not record the commit it ran with",
    "between fa555f8 and 1b8332a, with 2 commits during it",
    "https://github.com/example/agentciv",
    "tick 1: resumed from a saved state",
    "snapshots_written_together",
    "thinking left on",
    "by its SHA-256 and its byte count",
    "Figures worked out by the viewer",
    "This viewer is light",
    "not recorded: no upstream recorded",
  ]) {
    expect(text, expected).toContain(expected);
  }
  await rendered.click(button(rendered, "Close"));
  await rendered.wait(() => rendered.container.querySelector('[data-testid="about-panel"]') === null, "closed");
});

test("the toolbar's panels and speed work as the layout's own do, and the speed reaches the address", async () => {
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}&tick=0`);
  const spotlight = () => [...rendered.container.querySelectorAll("h4")].some((h) => /^population$/i.test(h.textContent ?? ""));
  await rendered.wait(spotlight, "the spotlight shown with the first tick");
  await rendered.click(button(rendered, "Chronicle"));
  await rendered.wait(() => !spotlight(), "the chronicle panel from the toolbar, in place of the spotlight");
  expect(address().get("panel")).toBe("chronicle");
  expect(button(rendered, "Chronicle").getAttribute("aria-pressed")).toBe("true");
  expect(button(rendered, "Spotlight").getAttribute("aria-pressed")).toBe("false");
  // The speed reaches the address, and a link carries it
  await rendered.select("Speed, ticks a second", "4");
  await rendered.wait(() => address().get("speed") === "4", "the speed in the address");
  await rendered.click(button(rendered, "Copy link"));
  await rendered.wait(() => clipboard.length === 1, "the link copied");
  expect(clipboard[0]).toContain("&speed=4");
  expect(rendered.container.querySelector('[data-testid="tick-of-total"]')?.textContent).toBe("0 / 2");
});

test("a run with no commit before it is said so in words, not as a question mark", async () => {
  const files = package_v1();
  const manifest = files["manifest.json"] as { source: Record<string, unknown> };
  files["manifest.json"] = {
    ...manifest,
    source: {
      ...manifest.source,
      commit_window: {
        value: { before: null, after: "b7d52b1", during: [] },
        source: "derived: the history of the repository at export, by commit time",
      },
    },
  };
  const rendered = await mountAt(`?replay=${encodeURIComponent(ADDRESS)}`, files);
  await openAbout(rendered);
  const text = panelText(rendered);
  expect(text).toContain("the run was made before b7d52b1, with no earlier commit");
  expect(text).not.toContain("between ?");
  expect(text).not.toMatch(/\? and /);
});
