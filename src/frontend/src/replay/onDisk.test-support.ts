/**
 * A package's directory as a static server serves it, for the tests that read
 * what is committed beside the frontend: the examples' sample. Node's file
 * module is used here and nowhere else under `src`. The browser's type check
 * knows no Node modules, so the three places that need one say so; should a
 * Node type ever arrive, each of those says it is no longer needed.
 */

// @ts-expect-error Node's file module, for the tests alone
import { existsSync, readFileSync, statSync } from "node:fs";
// @ts-expect-error Node's path module, for the tests alone
import { join } from "node:path";
import type { Fetch } from "./source";

// @ts-expect-error `dirname` is Node's, for the tests alone
const HERE = import.meta.dirname;

/** The repository's examples, beside the frontend's source: the article and the sample package under it. */
export const EXAMPLES = join(HERE, "..", "..", "..", "..", "examples", "replay");
export const SAMPLE = join(EXAMPLES, "data", "sample");

/** A committed file's text, for a test that reads what the examples say. */
export const committed = (relative: string): string => readFileSync(join(EXAMPLES, relative), "utf8");

/**
 * Each frame's markup in a page, as it is once pasted and set under its
 * element: from a line reading `<iframe` to the next reading `</iframe>`,
 * each line trimmed. Read line by line on purpose: a pattern for the same
 * shape has to guess where a frame ends, and can take longer than a test has.
 */
export function framesIn(markup: string): string[] {
  const lines = markup.split("\n").map((line) => line.trim());
  const frames: string[] = [];
  lines.forEach((line, at) => {
    if (line !== "<iframe") return;
    const end = lines.indexOf("</iframe>", at);
    if (end < 0) throw new Error("a frame in the page is never closed");
    frames.push(lines.slice(at, end + 1).join("\n"));
  });
  return frames;
}

/**
 * Serve a package's directory as a static server does: each file's bytes as
 * they are on disk, with the package's own manifest and index, or 404. Nothing
 * is recomputed, so a file unlike its index is refused as it would be on a
 * server, whatever the origin the page was opened from.
 */
export function servedFromDisk(root: string, marker = "/data/sample/"): { fetch: Fetch; asked: string[] } {
  const asked: string[] = [];
  const fetch: Fetch = async (input) => {
    const path = new URL(String(input)).pathname;
    const at = path.indexOf(marker);
    const name = at < 0 ? "" : decodeURIComponent(path.slice(at + marker.length));
    asked.push(name);
    const file = join(root, name);
    const held = name !== "" && file.startsWith(root) && existsSync(file) && statSync(file).isFile();
    if (!held) return new Response("no such file", { status: 404, headers: { "content-type": "text/plain" } });
    return new Response(readFileSync(file), { status: 200, headers: { "content-type": "application/json" } });
  };
  return { fetch, asked };
}
