/**
 * Compatibility boundary for retired HeyGen catalog search.
 *
 * Provider modules still import this function so existing cache/adopt flows can
 * fall through cleanly. It must remain network-free and credential-free until a
 * governed catalog adapter exists.
 */
export function heygenSearch() {
  return null;
}