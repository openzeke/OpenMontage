# HeyGen Connector (Retired)

The generic HeyGen Video Agent connector is not supported by OpenMontage.
Do not invoke a provider endpoint or provider tool from a visual-style workflow.

For an explicit avatar or image-presenter speech video, load
**`heygen-avatar-v3`** and pass supported visual, audio, aspect-ratio, and motion
fields through the governed `heygen_video` adapter. For any generic video brief,
route through `create-video` and `video_selector` instead.