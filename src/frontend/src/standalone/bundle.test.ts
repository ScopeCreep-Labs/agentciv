/**
 * The standalone viewer's bundle (REQ-B1, INV-2): built once into a temporary
 * directory, it is a directory that deploys anywhere (relative asset paths),
 * holds nothing of the site, and reaches neither the live API nor the socket.
 */

import { spawnSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, expect, test } from "vitest";

const FRONTEND = fileURLToPath(new URL("../..", import.meta.url));

let out = "";
afterAll(() => {
  if (out) rmSync(out, { recursive: true, force: true });
});

function filesUnder(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? filesUnder(path) : [path];
  });
}

test("the standalone viewer builds to a directory that deploys anywhere, alone", { timeout: 120_000 }, () => {
  out = mkdtempSync(join(tmpdir(), "agentciv-replay-build-"));
  // The build runs through Node and Vite's own entry, not `npx`, so that it fails with Vite's words
  const build = spawnSync(
    process.execPath,
    [join(FRONTEND, "node_modules/vite/bin/vite.js"), "build", "--config", "vite.replay.config.ts", "--outDir", out, "--emptyOutDir"],
    { cwd: FRONTEND, encoding: "utf8", timeout: 90_000 },
  );
  // A failing build says so in its own words
  expect(build.status, `vite build exited ${build.status}:\n${build.stderr}`).toBe(0);

  const files = filesUnder(out);
  const names = files.map((path) => path.slice(out.length + 1)).sort();
  expect(names).toContain("replay.html");
  // The page and its assets, and nothing else: no page of the site, none of the site's public files
  expect(names.filter((name) => name !== "replay.html" && !name.startsWith("assets/"))).toEqual([]);

  const html = readFileSync(join(out, "replay.html"), "utf8");
  // Relative paths: the directory works at a root or under any subdirectory
  for (const match of html.matchAll(/(?:src|href)="([^"]+)"/g)) {
    const target = match[1];
    if (/^https?:\/\//.test(target)) continue;
    expect(target, `asset ${target} is addressed relatively`).toMatch(/^\.\/[^/]/);
  }
  expect(html).not.toMatch(/src="\/assets\//);

  // Nothing of the live API or the socket is in it: their paths would survive minifying, names would not
  const scripts = files.filter((path) => path.endsWith(".js")).map((path) => readFileSync(path, "utf8"));
  expect(scripts.length).toBeGreaterThan(0);
  for (const script of scripts) {
    expect(script).not.toMatch(/["'`]\/api\//);
    expect(script).not.toContain("/api/ws");
  }
});
