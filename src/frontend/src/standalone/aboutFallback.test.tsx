/**
 * The about panel's own boundary: a panel that cannot be shown is said so,
 * with the way back, and the page keeps its toolbar.
 *
 * @vitest-environment jsdom
 */

import { afterEach, expect, test, vi } from "vitest";

vi.mock("./AboutPanel", () => ({
  default: function AboutPanel() {
    throw new Error("a figure the panel cannot render");
  },
}));

import ReplayApp from "./ReplayApp";
import { package_v1, PILOT, served } from "../replay/fixtures";
import { type Rendered, renderForTest, stubObservers } from "../replay/renderForTest";

const mounted: Rendered[] = [];
afterEach(async () => {
  for (const rendered of mounted.splice(0)) await rendered.unmount();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

test("an about panel that cannot be shown is said so, with the way back, and the page goes on", async () => {
  stubObservers();
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  vi.stubGlobal("fetch", served(package_v1()).fetch);
  window.history.replaceState(null, "", `/?replay=${encodeURIComponent(PILOT)}&tick=1`);
  const rendered = await renderForTest(<ReplayApp />);
  mounted.push(rendered);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="viewer-toolbar"]') !== null, "the toolbar");
  const about = [...rendered.container.querySelectorAll("button")].find((b) => b.textContent === "About") as HTMLButtonElement;
  await rendered.click(about);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="about-failed"]') !== null, "the words");
  expect(rendered.text()).toContain("The about panel could not be shown.");
  expect(console.error).toHaveBeenCalledWith("The about panel could not be drawn:", expect.any(Error), expect.anything());
  expect(rendered.container.querySelector('[data-testid="viewer-holder"]')?.hasAttribute("inert")).toBe(true);
  const close = [...rendered.container.querySelectorAll("button")].find((b) => b.textContent === "Close") as HTMLButtonElement;
  await rendered.click(close);
  await rendered.wait(() => rendered.container.querySelector('[data-testid="about-failed"]') === null, "closed");
  expect(rendered.container.querySelector('[data-testid="viewer-holder"]')?.hasAttribute("inert")).toBe(false);
  expect(rendered.container.querySelector('[data-testid="viewer-toolbar"]')).not.toBeNull();
});
