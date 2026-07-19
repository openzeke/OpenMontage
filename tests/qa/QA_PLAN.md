# Quality Validation Plan — Local QA and Commissioned Provider Smoke

## Purpose

Keep local deterministic QA separate from paid or credentialed provider acceptance. Local scripts may be run repeatedly. Provider generation must run through an approved OpenMontage project with explicit cost, timeout, output, and no-retry contracts.

## Local QA Scripts Present in This Repository

| Script | Tools Tested | Network / API Keys | Cost |
|--------|--------------|--------------------|------|
| `test_04_audio_mix.py` | `audio_mixer` | None | $0 |
| `test_05_video_compose.py` | `video_compose` | None | $0 |
| `test_06_video_stitch.py` | `video_stitch` | None | $0 |
| `test_07_playbook_intelligence.py` | Playbook loader and design rules | None | $0 |
| `test_08_end_to_end.py` | Fixture-backed animated-explainer path | None | $0 |
| `test_09_hyperframes_compose.py` | HyperFrames composition integration | None | $0 |

The table is an inventory, not a blanket verification claim. Check the current test output before reporting a script as passing.

## Commissioned Provider Acceptance

Credentialed TTS, image, music, avatar, and video providers are not represented by reusable paid QA scripts. Accept them through a real project workspace under `projects/<project-id>/` so prompts, decisions, media, costs, and validation reports remain visible to Backlot.

For every paid call:

1. Name the exact OpenMontage selector/provider tool and endpoint or model.
2. Record approval, expected cost, hard total budget, timeout, output path, and success criteria.
3. Complete all local validation before readiness or account access.
4. Invoke the provider once; do not retry or substitute after an ambiguous or billable failure.
5. Validate downloaded media with `ffprobe` before publication.
6. Record the actual result and reported cost in the project ledger.

OpenZeke music policy uses the private ACE-Step service through `music_gen` by default. ElevenLabs music is explicit, paid, and never an automatic fallback. MuAPI video is explicit and non-substitutable.

## Inspection Protocol

For each output:

1. **Audio:** use `ffprobe` for format, duration, sample rate, and channels; then listen for intelligibility, artifacts, clipping, and prompt fit.
2. **Images:** inspect dimensions and view the artifact for composition, legibility, watermarking, and style consistency.
3. **Video:** use `ffprobe` for resolution, frame rate, duration, codecs, and streams; then watch for A/V sync, continuity, transition, subtitle, and framing defects.
4. **Design intelligence:** validate the selected playbook or atelier taste profile, contrast, typography, spacing, and forbidden patterns.

## Local Run Order

```bash
cd /path/to/OpenMontage

# Independent local tools
python tests/qa/test_04_audio_mix.py
python tests/qa/test_05_video_compose.py
python tests/qa/test_06_video_stitch.py
python tests/qa/test_07_playbook_intelligence.py
python tests/qa/test_09_hyperframes_compose.py

# Fixture-backed pipeline after the local tools
python tests/qa/test_08_end_to_end.py
```

## Success Criteria

- [ ] Audio mix keeps speech intelligible, avoids clipping, and applies smooth fades/ducking.
- [ ] Video composition is playable at the requested profile with correct subtitles and A/V sync.
- [ ] Stitching has no frame drops or transition flashes across the tested layouts.
- [ ] Playbook intelligence passes schema, accessibility, and contrast checks.
- [ ] HyperFrames either renders successfully on its locked runtime or reports a clear unavailable-runtime blocker.
- [ ] Fixture-backed end-to-end production completes its checkpoints and renders a valid final artifact.
- [ ] Any commissioned provider smoke has a project-scoped decision log, cost ledger, one-call evidence, media validation, and human review notes.
