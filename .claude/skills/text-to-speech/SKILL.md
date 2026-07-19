---
name: text-to-speech
description: "Retired HeyGen TTS route. Use an active governed TTS provider or a local speech engine instead."
---

# HeyGen Text to Speech (Retired)

Do not call HeyGen directly through HTTP, SDKs, or MCP tools.

This legacy skill has no governed HeyGen TTS adapter. For new speech generation, use an active TTS tool and read its provider-specific skill; require any applicable paid-call approval. If the user explicitly requests HeyGen TTS, report it as unavailable rather than substituting silently.