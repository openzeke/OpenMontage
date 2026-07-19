# TTS → Captions

When no recorded voiceover exists, generate one with approved ElevenLabs or
local Kokoro, then use Whisper for word-level timing:

```bash
node <MEDIA_DIR>/scripts/audio.mjs --request ./audio_request.json \
  --hyperframes . --out ./audio_meta.json --only tts
npx hyperframes transcribe assets/audio/tts-narration.wav --model small.en
```

Whisper extracts precise word boundaries from the generated audio, so caption
timing matches delivery without hand-tuning. Match `--model` to the voice's
language (use `small.en` for `a`/`b` prefixes, `small --language <code>`
otherwise). Then consume `transcript.json` via the caption references in
`captions/`.
