# Script Director — Product Ad Pipeline

## When to Use

Second stage of `product-ad`. You lay the owner's typed lines onto a
62-second beat map. You do not write copy. You arrange it.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/script.schema.json` | Artifact validation |
| Prior artifact | `proposal_packet` (approved) | Concept, shot list, runtime |
| Project input | `projects/<id>/on_screen_text.md` | The only allowed words |
| Project input | `projects/<id>/product_sheet.md` | Product truths |

## Process

1. Load `on_screen_text.md` again from disk. Do not work from memory or from
   the proposal's copy of it.
2. Build `sections`: one per beat, in the approved concept's order. Each
   section's on-screen text is one line from the file, **character for
   character**: same spelling, capitals, punctuation and emoji.
3. Time the beats so `total_duration_seconds` is 62. Give each line enough
   hold to be read: about 0.35 s per word plus 0.8 s, never less than 1.6 s.
   Lines may sit over more than one shot.
   - Add up those minimum holds first. If they come to **more than 62
     seconds**, the lines cannot all be read in one ad: do not shorten or drop
     a line. Write the stage `awaiting_human` with the totals in
     `metadata.questions_for_owner` ("Your lines need about N s to read; which
     should I leave out, or may the ad run longer?") and end your turn.
   - If they come to less, hold lines longer to fill 62 s and say so at the
     gate.
4. Narration follows the approved proposal's `metadata.narration_enabled`.
   Copy it to `metadata.narration_enabled` in the script. When it is `true`,
   each section's narration is the same owner line as its on-screen text,
   word for word, and the script also gets the schema's `voice_performance`
   block (pace, pauses, emphasis, provider notes) and a `delivery_cues` entry
   on each section, so the voice stage has its direction. When it is `false`
   or missing, write no narration: music and captions carry the ad, and the
   asset stage makes no voice track.
5. Set `metadata.on_screen_text_verbatim: true` only after you have compared
   every section to the file and they match exactly. Put the comparison in
   `metadata.verbatim_check` as a list of `{line_number, text, matches}`.
6. If a line looks like a typo, do not fix it. Add it to
   `metadata.questions_for_owner` and ask at the gate.

## Gate

Write `awaiting_human`. Show the owner the beat map as a short table: time,
line, which photo is on screen. End your turn.

## Common Pitfalls

- "Improving" a line. Even a comma.
- Filling 62 seconds by inventing a call to action. If the lines are too few,
  hold them longer and say so at the gate.
