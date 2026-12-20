# Asset Director — Product Ad Pipeline

## When to Use

Fourth stage of `product-ad`. You generate one image-to-video clip per shot
from its prepared photo, gather music (and narration only if the script has
it), and build the side-by-side review sheet the owner approves.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/asset_manifest.schema.json` | Artifact validation |
| Prior artifact | `scene_plan` (approved), `metadata.shots` | Photo + motion prompt per shot |
| Tools | `video_selector` (operation `image_to_video`), `pixabay_music` (free, default), `freesound_music`, `music_gen` (paid), `tts_selector` | Clips and audio |
| Helper | `python -m frameforge.contact_sheet` | Clip-beside-photo review sheet |
| Cost tracker | `tools/cost_tracker.py` | Reserve before each paid call |

## Process

### 1. Generate clips — photo-locked

For each entry in `scene_plan.metadata.shots`:

```python
video_selector.execute({
    "operation": "image_to_video",
    "reference_image_path": "<project>/" + shot["source_photo"],
    "last_image_path": "<project>/" + shot["source_photo"],   # only if pin_last_frame and the provider supports it
    "prompt": shot["motion_prompt"],                           # motion only, copied unchanged
    "duration_seconds": shot["clip_seconds"],
    "aspect_ratio": "9:16",
    "output_path": "<project>/assets/video/<scene_id>.mp4",
})
```

- Copy `motion_prompt` exactly. Do not append product words, style words or
  a negative prompt that names product features.
- Never fall back to `text_to_video`. If image-to-video fails for a shot,
  record it in `metadata.failed_shots` and tell the owner at the gate.
- Reserve cost before each call and reconcile after. Stop at the cap.

### 2. Record provenance

Each `assets[]` entry: `id`, `type: "video"`, `path`, `source_tool`,
`scene_id`, `prompt`, `provider`, `model`, `cost_usd`, `duration_seconds`,
`resolution`. In `metadata.source_photos` map each asset id to its photo path
and `photo_id` from `photos.json`.

### 3. Music and voice

Default to `pixabay_music`; reach for `music_gen` only if the owner approved
it in the proposal. Narration only if the script has narration lines, spoken
exactly as written.

### 4. Build the review sheet (mandatory before the gate)

```bash
python -m frameforge.contact_sheet projects/<project_id>
```

It writes `artifacts/asset_review/<asset_id>.png` — the source photo on the
left, then the first, middle and last frame of the clip — and
`artifacts/asset_review/index.json`. Open every sheet yourself first. Reject
and regenerate (within the revision limit and budget) any clip where:

- the wax finish, color or drips changed,
- the contents changed (herbs, powder) or new items appeared (beads, layers),
- the bottle or vial shape, cap or label changed,
- any letters or text appeared in the frame.

Write each verdict to `metadata.product_match` as
`{asset_id: {"matches_photo": true|false, "notes": "..."}}`.

## Gate

Write `awaiting_human`. The question to the owner: "Does the product in each
clip match its photo?" Point at `artifacts/asset_review/`. List spend so far
against the cap. End your turn. Only the owner's approval confirms
"product matches the photo"; your own check is a first pass, not the verdict.
