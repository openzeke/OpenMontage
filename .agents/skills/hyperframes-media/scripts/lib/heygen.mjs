// HeyGen audio compatibility boundary.
//
// Hyperframes still imports these symbols, but OpenMontage has no governed
// HeyGen TTS, music-library, or sound-library adapter. Keep the boundary
// fail-closed so existing provider selection falls through to approved/local
// routes without authenticating or making a network request.

import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

const UNAVAILABLE =
  "HeyGen audio is unavailable: OpenMontage has no governed HeyGen audio adapter.";

// Retained for the shared audio entrypoint, which also loads non-HeyGen provider
// variables. Shell environment values always win.
export function loadEnvFromDir(startDir) {
  let dir = resolve(startDir);
  for (let i = 0; i < 5; i++) {
    const envPath = join(dir, ".env");
    if (existsSync(envPath)) {
      for (const raw of readFileSync(envPath, "utf8").split("\n")) {
        let line = raw.trim();
        if (!line || line.startsWith("#")) continue;
        if (line.startsWith("export ")) line = line.slice(7).trim();
        const eq = line.indexOf("=");
        if (eq < 1) continue;
        const key = line.slice(0, eq).trim();
        let value = line.slice(eq + 1).trim();
        if (value.startsWith('"') || value.startsWith("'")) {
          const quote = value[0];
          const end = value.indexOf(quote, 1);
          value = end > 0 ? value.slice(1, end) : value.slice(1);
        }
        if (!(key in process.env)) process.env[key] = value;
      }
      return;
    }
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
}

export function heygenCredential() {
  return null;
}

export function heygenAuthHeaders() {
  throw new Error(UNAVAILABLE);
}

export async function heygenJSON() {
  throw new Error(UNAVAILABLE);
}

export async function downloadTo() {
  throw new Error(UNAVAILABLE);
}

export async function searchSounds() {
  throw new Error(UNAVAILABLE);
}