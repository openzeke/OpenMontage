# Requirements and caches

| Provider | Configuration | Local dependencies |
| --- | --- | --- |
| ElevenLabs TTS | `ELEVENLABS_API_KEY` plus explicit paid-call approval | `ffmpeg` for WAV output |
| Kokoro TTS | none | `kokoro-onnx`, `soundfile`, and `espeak-ng` for non-English text |
| Lyria BGM | `GEMINI_API_KEY` or `GOOGLE_API_KEY` plus explicit paid-call approval | `google-genai` |
| MusicGen BGM | none | `transformers`, `torch`, `soundfile`, `numpy` |
| Whisper transcription | none | bundled/cached Whisper model |

HeyGen credentials are intentionally ignored because HyperFrames has no governed
HeyGen audio adapter. Do not add provider keys to a project `.env`; use the
repository's approved secret-injection mechanism. Run `npx hyperframes doctor`
for local dependency diagnostics.