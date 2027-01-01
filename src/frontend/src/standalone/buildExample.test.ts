/**
 * The examples' build (REQ-I2): `scripts/build-example.mjs` puts the
 * standalone viewer beside the article and the sample, so that the directory
 * is what a host uploads. It removes its own previous build, and nothing else
 * that is kept there.
 */

import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, expect, test } from "vitest";
import { EXAMPLES } from "../replay/onDisk.test-support";

const FRONTEND = fileURLToPath(new URL("../..", import.meta.url));

let out = "";
afterAll(() => {
  if (out) rmSync(out, { recursive: true, force: true });
});

test("the viewer is built beside the article and the sample, over its own last build and over nothing else", { timeout: 150_000 }, () => {
  out = mkdtempSync(join(tmpdir(), "agentciv-replay-example-"));
  // The directory as the repository holds it, then what a last build left, and files of someone's own: one
  // beside the build, and two in assets/, a name others use too
  cpSync(join(EXAMPLES, "article.html"), join(out, "article.html"));
  cpSync(join(EXAMPLES, "data"), join(out, "data"), { recursive: true });
  mkdirSync(join(out, "assets"));
  writeFileSync(join(out, "assets", "replay-OLDHASH.js"), "// the last build\n");
  writeFileSync(join(out, "assets", "replay-OLDHASH.css"), "/* the last build */\n");
  writeFileSync(join(out, "assets", "logo.png"), "not the build's to touch\n");
  writeFileSync(join(out, "assets", "site.css"), "/* not the build's to touch */\n");
  writeFileSync(join(out, "replay.html"), "<!doctype html><title>the last build</title>");
  writeFileSync(join(out, "keep-me.txt"), "not the build's to touch\n");

  const build = spawnSync(process.execPath, [join(FRONTEND, "scripts/build-example.mjs"), out], {
    cwd: FRONTEND,
    encoding: "utf8",
    timeout: 120_000,
  });
  // A failing build says so in its own words
  expect(build.status, `the build exited ${build.status}:\n${build.stderr}`).toBe(0);

  expect(readdirSync(out).sort()).toEqual(["article.html", "assets", "data", "keep-me.txt", "replay.html"]);
  expect(readFileSync(join(out, "keep-me.txt"), "utf8")).toBe("not the build's to touch\n");
  expect(readFileSync(join(out, "article.html"), "utf8")).toBe(readFileSync(join(EXAMPLES, "article.html"), "utf8"));
  expect(existsSync(join(out, "data", "sample", "manifest.json"))).toBe(true);
  // The last build's files are gone; this build's are here, addressed relatively; the host's own files stay
  expect(existsSync(join(out, "assets", "replay-OLDHASH.js"))).toBe(false);
  expect(existsSync(join(out, "assets", "replay-OLDHASH.css"))).toBe(false);
  const built = readdirSync(join(out, "assets")).filter((name) => name.startsWith("replay-")).sort();
  expect(built).toHaveLength(2);
  expect(built.some((name) => name.endsWith(".js"))).toBe(true);
  expect(built.some((name) => name.endsWith(".css"))).toBe(true);
  expect(readFileSync(join(out, "assets", "logo.png"), "utf8")).toBe("not the build's to touch\n");
  expect(readFileSync(join(out, "assets", "site.css"), "utf8")).toBe("/* not the build's to touch */\n");
  const html = readFileSync(join(out, "replay.html"), "utf8");
  expect(html).not.toContain("the last build");
  expect(html).toContain('src="./assets/');
  expect(build.stdout).toContain(out);
});
