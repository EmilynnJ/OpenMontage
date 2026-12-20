# Compose Director — Product Ad Pipeline

## When to Use

Sixth stage of `product-ad`. Render the 1080x1920 ad with the owner's words
drawn as word-level captions, then verify it.

## Runtime Routing (MANDATORY first step)

Read `edit_decisions.render_runtime` and compare it with
`proposal_packet.production_plan.render_runtime`. They must match.

- **`render_runtime="remotion"`** — the only runtime this pipeline renders.
  `renderer_family` must be `cinematic-trailer`, which `video_compose` routes
  to `CinematicRenderer`. That composition reads captions from a top-level
  `captions` prop, so call `video_compose` with a copy of the edit decisions
  that adds it: `{**edit_decisions, "captions": edit_decisions["metadata"]["captions"]}`.
  Leave the saved `edit_decisions` artifact unchanged (its schema keeps
  captions under `metadata`).
- **HyperFrames is deferred for `product-ad`.** It has no word-level caption
  burn yet, and this pipeline requires word-level captions. If
  `render_runtime` is `hyperframes` (or anything other than `remotion`), do not
  render: write the stage `failed` with "render_runtime must be remotion for
  product-ad" and tell the owner.
- A silent swap between runtimes (including to FFmpeg) is a CRITICAL
  governance violation. If the locked runtime fails, stop and tell the owner.

Pass `proposal_packet` to `video_compose.execute()` so its
`runtime_swap_detected` check can compare runtimes.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/render_report.schema.json` | Artifact validation |
| Prior artifacts | `edit_decisions`, `asset_manifest` | Timeline and media |
| Tools | `video_compose`, `audio_mixer`, `color_grade`, `video_trimmer` | Render and finish |
| Helper | `python -m frameforge.checks render <file>` | Length, size and audio check |
| Media profile | `tiktok` (`lib/media_profiles.py`) | 1080x1920, 30 fps, H.264, AAC |

## Process

1. Render to `projects/<id>/renders/final.mp4` with the tiktok profile.
   Wire the audio into the render props the same way as captions:
   - `music`: `{"src": <path of the asset_manifest music track>, "volume":
     <playbook level, about 0.3 without narration, 0.12 under it>}`.
   - `soundtrack`: only when the script's `metadata.narration_enabled` is
     true: mix the narration tracks in order with `audio_mixer` into
     `assets/audio/narration_mix.wav` and pass `{"src": <that path>}`.
   Resolve each path from the asset ids in `edit_decisions.audio` (or the
   manifest) and confirm the files exist before rendering.
2. Never let a clip or image add text. The only words on screen are the
   caption words from `edit_decisions.metadata.captions`.
3. Mix music under any narration; keep music around the playbook's level.
4. Run `python -m frameforge.checks render projects/<id>/renders/final.mp4`.
   It fails if the video stream is not 1080x1920, is shorter than 62.0 s (no
   tolerance: 61.97 s fails), or there is no audio. Fix and re-render on
   failure. Set the composition to at least 62.0 s plus one frame so rounding
   never leaves it short.
5. Extract at least four frames: the opening (0.5 s), 2 s, the midpoint, and
   2 s before the end. Confirm the captions are readable, spelled as typed,
   and not covering the label. Record `frames_sampled` (4 or more) in
   `final_review`.
6. Write `render_report` (output path, duration, resolution, the check result
   in `metadata.frameforge_check`) and `final_review`. Set
   `final_review.output_path` to the same path as `render_report.outputs[0].path`;
   the publish check refuses a review of any other file.

## Checkpoint

Not gated. Write `completed` and continue to publish.
