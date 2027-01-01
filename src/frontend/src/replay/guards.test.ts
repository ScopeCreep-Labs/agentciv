/**
 * Guards (the specification's REQ-T5): nothing on the replay path imports the
 * live client or the socket; no component on it renders raw markup; the one
 * place the site's replay package is addressed by name is its own page.
 */

import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { test } from "vitest";

const SRC = join(import.meta.dirname, "..");

function filesUnder(relative: string, extension: string): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) walk(path);
      else if (path.endsWith(extension) && !path.includes(".test.")) out.push(path);
    }
  };
  walk(join(SRC, relative));
  return out;
}

const read = (path: string) => readFileSync(path, "utf8");
const relative = (path: string) => path.slice(SRC.length + 1);

// Any way a module can be brought in by value: a named or default import, a
// namespace, a re-export, a dynamic import or a require; only `import type` is left out
// (`/api` alone, with or without its last slash, is a barrel that may re-export either;
// a path that merely ends in those letters, like `mysimulationapi`, is not it.)
const API_PATH = String.raw`\/api(?:\/(?:client|websocket)(?:\/index)?)?\/?(?:\.ts)?["'\`]`;
const NAMED = new RegExp(String.raw`(?:^|[^\w.])(?:import|export)\s+(?!type\b)[^;]*?from\s+["'\`][^"'\`]*` + API_PATH, "m");
const DYNAMIC = new RegExp(String.raw`import\s*\(\s*["'\`][^"'\`]*` + API_PATH + String.raw`\s*\)`);
const REQUIRE = new RegExp(String.raw`require\s*\(\s*["'\`][^"'\`]*` + API_PATH + String.raw`\s*\)`);
const bringsIn = (source: string): boolean => NAMED.test(source) || DYNAMIC.test(source) || REQUIRE.test(source);
const TYPE_ONLY = /import\s+type\s+\{[^}]*\}\s+from\s+["'][^"']*api\/websocket(?:\.ts)?["']/;

test("the replay path, the fishbowl's components and the context import neither the live client nor the socket", () => {
  const guarded = [
    ...filesUnder("replay", ".ts"),
    ...filesUnder("replay", ".tsx"),
    ...filesUnder("standalone", ".ts"),
    ...filesUnder("standalone", ".tsx"),
    ...filesUnder("components/fishbowl", ".tsx"),
    join(SRC, "hooks/useReplayEngine.tsx"),
    join(SRC, "simulation/context.ts"),
  ];
  assert.ok(guarded.length > 20, "the guard sees the files");
  for (const path of guarded) {
    const source = read(path);
    assert.ok(!bringsIn(source), `${relative(path)} brings in the live client or the socket`);
    assert.ok(!/api\/client/.test(source), `${relative(path)} names the live client at all`);
  }
  // The socket's connection status reaches the context as a type only, gone once built
  assert.match(read(join(SRC, "simulation/context.ts")), TYPE_ONLY);
  // The live client is brought in for what it does by the live provider alone
  const importers = filesUnder(".", ".tsx")
    .concat(filesUnder(".", ".ts"))
    .filter((path) => bringsIn(read(path)) && !relative(path).startsWith("api/"));
  assert.deepEqual(importers.map(relative), ["simulation/SimulationProvider.tsx"]);
});

test("the guard's eye: each way of bringing a module in is seen, and a type import is not", () => {
  const seen = [
    'import { fetchState } from "../../api/client";',
    'import * as api from "../../api/client";',
    'import client from "../../api/client";',
    'import { useWebSocket as u } from "../../api/websocket.ts";',
    'export { useWebSocket } from "../../api/websocket";',
    'const load = () => import("../../api/websocket");',
    'const client = require("../../api/client");',
    'import { fetchState } from "../../api";',
    'const load = () => import(`../../api/websocket`);',
    'import client from "../../api/client.ts";',
    'import { fetchState } from "../api/";',
    'import x from "../api/client/index";',
  ];
  for (const line of seen) assert.ok(bringsIn(line), line);
  assert.ok(!bringsIn('import type { ConnectionStatus } from "../api/websocket";'), "a type import of the socket is allowed");
  assert.ok(!bringsIn('import type { X } from "../api/client";'), "a type import of the client is not a value import (the first test names it)");
  assert.ok(!bringsIn('import type { ConnectionStatus } from "../api/websocket.ts";'), "with its extension too");
  assert.ok(!bringsIn('const path = "/api/client/thing"; import x from "../replay/source";'), "a path in a string is not an import");
  assert.ok(!bringsIn('import x from "../mysimulationapi";'), "a path that merely ends in those letters is not the API");
  assert.ok(!bringsIn('import x from "../apiary/client";'), "nor one that begins with them");
});

test("no raw markup is rendered by the viewer or its components", () => {
  const guarded = [...filesUnder("replay", ".tsx"), ...filesUnder("standalone", ".tsx"), ...filesUnder("components/fishbowl", ".tsx")];
  assert.ok(guarded.length > 8, "the guard sees the files");
  for (const path of guarded) {
    const source = read(path);
    assert.ok(!/dangerouslySetInnerHTML/.test(source), `${relative(path)} renders raw markup`);
    assert.ok(!/\binnerHTML\s*=/.test(source), `${relative(path)} sets innerHTML`);
    assert.ok(!/document\.write\(/.test(source), `${relative(path)} writes the document`);
  }
});

test("the site's replay package is addressed by name in its own page alone", () => {
  // The packages the tests hold in memory are addressed at that path too, and are not the viewer
  const guarded = ["replay", "standalone", "components/fishbowl", "simulation", "hooks"]
    .flatMap((dir) => [...filesUnder(dir, ".ts"), ...filesUnder(dir, ".tsx")])
    .concat(join(SRC, "pages/Fishbowl.tsx"))
    .filter((path) => !path.endsWith("replay/fixtures.ts"));
  const named = guarded.filter((path) => read(path).includes("/replay_data"));
  assert.deepEqual(named.map(relative), ["pages/Fishbowl.tsx"]);
});
