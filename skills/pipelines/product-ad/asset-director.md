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

Use only the tool and model the owner approved in the proposal's
`provider_selection` decision. `video_selector` otherwise picks its own
highest-scoring provider on every call, which could spend money somewhere the
owner never approved.

```python
payload = {
    "operation": "image_to_video",
    "preferred_tool": approved_tool,                           # exact tool from provider_selection; never falls back
    "reference_image_path": "<project>/" + shot["source_photo"],
    "prompt": shot["motion_prompt"],                           # motion only, copied unchanged
    "duration": str(shot["clip_seconds"]),                     # video_selector's input is "duration", a string
    "aspect_ratio": "9:16",
    "output_path": "<project>/assets/video/<scene_id>.mp4",
}
if approved_model:                                             # only when provider_selection names a model
    payload["model"] = approved_model
# Pin the last frame only when the shot asks for it AND the provider chosen in
# the proposal lists last-frame support (production_plan.provider_rankings /
# video_selector's capability info). Never send it to a provider that lacks it.
if shot.get("pin_last_frame") and provider_supports_last_frame:
    payload["last_image_path"] = "<project>/" + shot["source_photo"]
video_selector.execute(payload)
```

- Copy `motion_prompt` exactly. Do not append product words, style words or
  a negative prompt that names product features.
- If the approved tool or model is unavailable, stop: record it in
  `metadata.failed_shots` and ask the owner at the gate. Do not let the
  selector choose another provider.
- Never fall back to `text_to_video`. If image-to-video fails for a shot,
  record it in `metadata.failed_shots` and tell the owner at the gate.
- Reserve cost before each call and reconcile after. Stop at the cap.

### 2. Record provenance

Each `assets[]` entry: `id`, `type: "video"`, `path`, `source_tool`,
`scene_id`, `prompt`, `provider`, `model`, `cost_usd`, `duration_seconds`,
`resolution`. In `metadata.source_photos` map each asset id to its photo path
and `photo_id` from `photos.json`.

### 3. Music and voice

Every ad needs a music bed (the render check fails without audio).

1. **Music.** Default to `pixabay_music`: search for a track of at least 62 s
   that fits the playbook's mood, download it to `assets/audio/music.mp3`.
   The search can fall back to shorter results, so check the file with
   `ffprobe -show_entries format=duration` and use a different track if it is
   under 62 s (never loop a short one). Use `music_gen` only if the owner
   approved it in the proposal.
2. **Voice.** Only if the script's `metadata.narration_enabled` is `true`:
   make one `tts` track per narration line, spoken exactly as written, into
   `assets/audio/`. If it is `false` or missing, make no voice track.
3. Register every audio file in `assets[]` like a clip: `id`, `type:
   "music"` or `"narration"`, `path`, `source_tool`, `scene_id` (`"global"`
   for the music bed; the script section id for each voice line), `provider`,
   `duration_seconds`, `cost_usd`, and its licence in `metadata.licenses`
   (`{asset_id: {"source": ..., "license": ..., "url": ...}}`). Reserve and
   reconcile the cost as for clips.
4. Do not write the checkpoint until the music track is registered.

### 4. Build the review sheet (mandatory before the gate)

```bash
python -m frameforge.contact_sheet projects/<project_id>
```

It writes `artifacts/asset_review/<asset_id>.png` — the source photo on the
left, then the first, middle and last frame of the clip — and
`artifacts/asset_review/index.json`. Open every sheet yourself first.

Three frames can miss lettering or a change that comes and goes, so also
sample each clip densely before you give a verdict:

```bash
ffmpeg -v error -i <clip> -vf fps=2,scale=270:-1,tile=6x0 artifacts/asset_review/<asset_id>_strip.png
```

That is one frame every half second in a single strip image. Look at the
whole strip. Reject and regenerate (within the revision limit and budget) any
clip where, in any frame:

- the wax finish, color or drips changed,
- the contents changed (herbs, powder) or new items appeared (beads, layers),
- the bottle or vial shape or cap changed, or the product's own label moved,
  warped, changed or vanished,
- any **new** letters, words or logos appeared (the label already printed on
  the product in the photo is expected and is not a reason to reject).

Write a verdict for **every** video asset to `metadata.product_match` as
`{asset_id: {"matches_photo": true|false, "notes": "..."}}`. Use JSON
`true`/`false`, not text: the publish check counts only a real `true`, and
a clip with no verdict blocks publishing.

## Gate

Write `awaiting_human`. The question to the owner: "Does the product in each
clip match its photo?" Point at `artifacts/asset_review/`. List spend so far
against the cap. End your turn. Only the owner's approval confirms
"product matches the photo"; your own check is a first pass, not the verdict.
