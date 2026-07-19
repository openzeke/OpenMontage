# Sound effects

Use only the bundled SFX library under `assets/sfx/` with its manifest. HeyGen
catalog retrieval is unavailable; do not authenticate or download remote sounds.

Name cues concretely (`glass shatter`, `keyboard typing`, `soft whoosh`) so the
local matcher can select an asset. Missing matches are logged and skipped; they
never block a render. Keep SFX under narration and BGM (the engine's normal mix
is approximately 0.35) and verify timing against the final voice track.