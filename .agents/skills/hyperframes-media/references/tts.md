# Text to speech

## Provider policy

1. Use ElevenLabs only after explicit paid-call approval and when its key is injected.
2. Otherwise use local Kokoro.
3. HeyGen TTS is unavailable; do not authenticate or call it directly.

```bash
# Local, deterministic route
npx hyperframes tts "Welcome to HyperFrames" \
  --provider kokoro \
  --voice af_heart \
  -o narration.wav

# Paid route, only after approval
npx hyperframes tts "Welcome to HyperFrames" \
  --provider elevenlabs \
  --voice <approved-voice-id> \
  -o narration.wav
```

ElevenLabs and Kokoro do not provide the engine's flat word timestamps. Run the
transcription step after synthesis when captions need `{ id, text, start, end }`.
Always generate a short performance-sensitive sample before batching a full
narration.

Kokoro voice prefixes select language (`a` US English, `b` British English,
`e` Spanish, `f` French, `h` Hindi, `i` Italian, `j` Japanese, `p` Brazilian
Portuguese, `z` Mandarin). Keep provider-specific voice IDs pinned with the
provider to prevent drift.