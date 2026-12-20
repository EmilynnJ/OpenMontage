# Edit Director — Product Ad Pipeline

## When to Use

Fifth stage of `product-ad`. You assemble the approved clips into a timeline
of at least 62 seconds and time the owner's words for word-level captions.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/edit_decisions.schema.json` | Artifact validation |
| Prior artifacts | `scene_plan`, `asset_manifest` (approved), `script` | Shots, clips, beat timings |
| Project input | `on_screen_text.md` | Caption words |

## Process

1. `cuts[]`: one per shot, in scene order, trimmed to the scene plan's hold.
   Keep `render_runtime`, `renderer_family` and `composition_mode` exactly as
   locked in the proposal (copy `bespoke` too if the proposal has one; this
   pipeline uses `templated`, so it normally has none). Transitions: at most
   three kinds, from the playbook.
2. Total body duration must be **at least 62.0 seconds**. If clips run short,
   hold the last frame or slow a clip slightly; do not loop the same clip
   twice in a row.
3. Captions: build `metadata.captions` for `CinematicRenderer`:

   ```json
   {
     "words": [{"word": "Hand", "startMs": 1200, "endMs": 1550}, ...],
     "wordsPerPage": 4,
     "highlightColor": "<the active playbook's visual_language.color_palette.primary[0]>"
   }
   ```

   `highlightColor` is the active word's color: read it from the playbook
   chosen in the proposal (`#D9A441`, the amber, for `apothecary-noir`). If
   that color is too close to the caption background to read, use the
   playbook's first accent instead, never the background color.

   - Split each script line on spaces. Each token is one `word`, exactly as
     typed (keep punctuation attached).
   - Spread a line's words across its beat: start at the beat start + 0.2 s,
     give each word an equal share, and end the last word 0.3 s before the
     beat ends.
   - Set `pageBreakAfter: true` on the last word of each line, so one line
     never shares a caption page with the next.
   - `CinematicRenderer` always draws captions in the bottom band; it has no
     placement setting, and a caption page stays visible until the next page
     starts, so moving a line's words to an earlier scene does not keep them
     off a later one. Record each scene's `caption_safe_zone` from the scene
     plan in `metadata.caption_zones`. If any scene's zone is not `bottom`,
     do not write the edit: write the stage `failed`, name those scenes in
     `metadata.questions_for_owner`, and ask the owner at the gate to approve
     a different photo or framing for them. Compose still checks the sampled
     frames for a covered label.
   - Re-read `on_screen_text.md` and confirm that joining the words of each
     line with single spaces gives back that line exactly. Record
     `metadata.captions_verbatim: true` only if every line matches.
4. Also set top-level `subtitles` with `enabled: true` and
   `style: "word-by-word"`.

## Checkpoint

Not gated. Write `completed` after review and continue to compose.
