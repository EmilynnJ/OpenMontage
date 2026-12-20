# Compose Director — Product Ad Pipeline

## When to Use

Sixth stage of `product-ad`. Render the 1080x1920 ad with the owner's words
drawn as word-level captions, then verify it.

## Runtime Routing (MANDATORY first step)

Read `edit_decisions.render_runtime` and compare it with
`proposal_packet.production_plan.render_runtime`. They must match.

- **`render_runtime="remotion"`** — the default for this pipeline.
  `renderer_family` must be `cinematic-trailer`, which `video_compose` routes
  to `CinematicRenderer`. That composition reads captions from a top-level
  `captions` prop, so call `video_compose` with a copy of the edit decisions
  that adds it: `{**edit_decisions, "captions": edit_decisions["metadata"]["captions"]}`.
  Leave the saved `edit_decisions` artifact unchanged (its schema keeps
  captions under `metadata`).
- **`render_runtime="hyperframes"`** — only if the owner chose it at proposal
  and accepted that HyperFrames has no word-level caption burn yet. Captions
  are then drawn as timed HTML text from the same word list. Run
  `hyperframes check` before rendering.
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
2. Never let a clip or image add text. The only words on screen are the
   caption words from `edit_decisions.metadata.captions`.
3. Mix music under any narration; keep music around the playbook's level.
4. Run `python -m frameforge.checks render projects/<id>/renders/final.mp4`.
   It fails if the file is not 1080x1920, shorter than 62.0 s, or has no audio.
   Fix and re-render on failure.
5. Extract frames at 2 s, the midpoint, and 2 s before the end. Confirm the
   captions are readable, spelled as typed, and not covering the label.
6. Write `render_report` (output path, duration, resolution, the check result
   in `metadata.frameforge_check`) and `final_review`.

## Checkpoint

Not gated. Write `completed` and continue to publish.
