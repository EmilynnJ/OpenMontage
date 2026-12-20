# Scene Director — Product Ad Pipeline

## When to Use

Third stage of `product-ad`. You turn the beat map into shots, each tied to
one prepared product photo and one motion-only prompt.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/scene_plan.schema.json` | Artifact validation |
| Prior artifact | `script` (approved) | Beats and timings |
| Project input | `assets/images/product/photos.json` | Photo ids and prepared paths |
| Project input | `product_sheet.md` | What must not change |
| Style | active playbook | Motion vocabulary and pacing |

## Process

1. Write `scene_plan` with `version: "1.0"` and one `scenes[]` entry per
   shot. Each scene needs the schema's required fields: `id` (`"s01"`,
   `"s02"`, … in order; this is the `scene_id` used everywhere below),
   `type: "generated"`, `description` (what the viewer sees, for the owner —
   never sent to a model), `start_seconds`, `end_seconds`; then `movement`
   and `transition_in/out`.
   - The scenes cover 0 to 62 s with no gaps and no overlaps: the first starts
     at 0, each next one starts exactly where the one before it ends, and the
     last ends at 62.
   - Keep the script's beat times: a scene boundary may sit inside a beat,
     but a beat's line must be on screen for its whole hold.
   - Most providers make 5–10 s clips; plan shots of 4–8 s and let edit trim
     them.
2. In `metadata.shots`, add one entry per scene:

   ```json
   {
     "scene_id": "s01",
     "source_photo": "assets/images/product/<photo_id>.png",
     "photo_id": "<photo_id>",
     "pin_last_frame": true,
     "motion_prompt": "slow push-in, thin smoke drifting left to right, warm candle flicker in background",
     "clip_seconds": 6,
     "caption_safe_zone": "bottom"
   }
   ```

3. **Motion prompt rules** (the reviewer rejects any breach):
   - Allowed: camera moves (push-in, pull-back, orbit a few degrees, rack
     focus, parallax), ambience (smoke, dust motes, candle glow, light sweep,
     shadows moving), slow surface motion that is not the product (cloth,
     petals, herbs scattered around it).
   - Forbidden: any adjective or noun about the product itself — its color,
     wax, gloss, layers, beads, glass, contents, label, size or shape. Also
     forbidden: "make it look", "add", "more", "beautiful bottle".
   - Check every prompt against `product_sheet.md`'s "must never" list. If a
     prompt word appears there, remove it.
4. `caption_safe_zone` says where captions can sit without covering the
   product label (`top`, `bottom` or `center`). Look at the photo to decide.
   Captions render in the bottom band and a caption page stays on screen
   until the next one starts, so it can sit over any scene, not only the one
   its words are timed to. Every scene therefore needs `"bottom"`: choose a
   photo and a camera move that keep the label out of the bottom quarter for
   the whole shot. If no photo can do that, list the scene in
   `metadata.questions_for_owner` and ask at this gate.
5. Use every photo at least once if there is time, and do not repeat the same
   photo in two adjacent shots.

## Gate

Write `awaiting_human`. Show the owner each shot as: time, photo, motion
prompt. End your turn.
