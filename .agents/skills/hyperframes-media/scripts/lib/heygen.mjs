// HeyGen audio compatibility boundary.
//
// OpenMontage has no governed HeyGen TTS, music-library, or sound-library
// adapter. This legacy module remains fail-closed for external callers.

const UNAVAILABLE =
  "HeyGen audio is unavailable: OpenMontage has no governed HeyGen audio adapter.";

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