// Builds the standalone viewer into the examples' directory, beside the
// article and the sample package, so that the directory is what a host
// uploads: examples/replay/{replay.html, assets/, article.html, data/sample/}.
//
//   npm run build:example            # into examples/replay/
//   node scripts/build-example.mjs DIR   # into DIR instead (the tests do)
//
// The viewer's previous build there, and nothing else, is removed first. The
// directory holds whatever a host keeps beside the viewer (the article and
// the sample here), and `assets/` is a name others use too: so only the
// files the viewer's build names are removed, `replay.html` and the assets
// whose names begin with `replay-`. `npm run preview:example` serves the
// directory afterwards.
import { readdir, rm } from "node:fs/promises";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite";

const DEFAULT_OUT = fileURLToPath(new URL("../../../examples/replay/", import.meta.url));
const outDir = process.argv[2] ? resolve(process.argv[2]) : DEFAULT_OUT;

/** The viewer's own last build: its page, and the assets its build names. */
async function removeLastBuild(directory) {
  await rm(join(directory, "replay.html"), { force: true });
  const assets = join(directory, "assets");
  const names = await readdir(assets).catch(() => []);
  await Promise.all(names.filter((name) => /^replay-.+\.(js|css)$/.test(name)).map((name) => rm(join(assets, name), { force: true })));
}

await removeLastBuild(outDir);
await build({
  configFile: fileURLToPath(new URL("../vite.replay.config.ts", import.meta.url)),
  build: { outDir, emptyOutDir: false },
});
console.log(`The viewer is built into ${outDir}`);
console.log("Serve that directory (npm run preview:example) and open article.html, or replay.html?replay=data/sample/manifest.json");
