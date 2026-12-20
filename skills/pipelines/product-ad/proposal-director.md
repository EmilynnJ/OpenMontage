# Proposal Director — Product Ad Pipeline

## When to Use

First stage of `product-ad`. You turn the owner's photos, product sheet and
typed on-screen text into a concrete, costed plan for a 62-second vertical
TikTok ad. **This is the first approval gate.** Nothing that costs money runs
until the owner approves it.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/proposal_packet.schema.json` | Artifact validation |
| Schema | `schemas/artifacts/decision_log.schema.json` | Decisions |
| Project input | `projects/<id>/product_sheet.md` | What the products really look like |
| Project input | `projects/<id>/on_screen_text.md` | Every word allowed on screen |
| Project input | `projects/<id>/assets/images/product/photos.json` | Prepared 1080x1920 photos |
| Tool registry | `registry.support_envelope()` | Which image-to-video providers exist now |
| Cost tracker | `tools/cost_tracker.py` | Estimates |
| Style | `styles/apothecary-noir.yaml` (default) | Look and pacing |

## Step 1: Read the inputs (blocking)

1. Read `product_sheet.md` completely. If it is missing or empty, stop: write
   the stage `awaiting_human` with the question "Please add product_sheet.md"
   and end your turn. Never write a product sheet yourself.
2. Read `on_screen_text.md`. Each non-empty line is one caption beat. Keep the
   lines exactly as typed. If it is missing, stop the same way.
3. Read `photos.json`. If it is missing but `assets/images/product/originals/`
   has photos, run `python -m frameforge.product_photos projects/<id>`.
4. Look at every prepared photo yourself (open the image). Note which product
   each one shows and the framing. You will assign one photo per shot.

## Step 2: Choose image-to-video providers

Query `video_selector` for providers that support `image_to_video`. Prefer
ones that accept a last frame (`last_image_path`), because pinning first and
last frame keeps the product from drifting. Record the ranking in
`production_plan.provider_rankings` and a `provider_selection` decision.
The decision names the exact tool (`video_selector`'s tool name) and, when the
provider has more than one, the exact model id, so the asset stage can pin
them. Show both to the owner at the gate.
If no image-to-video provider is available, say so plainly in the proposal;
do not plan text-to-video product shots as a substitute.

## Step 3: Runtime Selection (required field — `render_runtime`)

Read `skills/meta/animation-runtime-selector.md`, `skills/core/hyperframes.md`
and `AGENT_GUIDE.md` → "Present Both Composition Runtimes (HARD RULE)".

This pipeline has one hard requirement that decides the runtime: the owner's
words are drawn as **word-level** captions, and today only Remotion draws
them (`CaptionOverlay`; HyperFrames has no word-level caption burn, see
`tools/video/remotion_caption_burn.py`). So HyperFrames is a **deferred**
runtime for `product-ad`: you still present both, but only Remotion can be
chosen.

**Present both runtimes, don't silently default:**

1. Query `video_compose.get_info()["render_engines"]` and note which runtimes
   are available on this worker.
2. Present both to the owner in the proposal summary:
   - **Remotion** — `CinematicRenderer` plays the clips and draws TikTok-style
     word-level captions with `CaptionOverlay`. Tradeoff: needs Node and a
     headless browser on the worker. This is the runtime this ad will use.
   - **HyperFrames** — strong for kinetic HTML typography. Not available for
     this pipeline: it cannot draw word-level captions yet, so choosing it
     would break the caption requirement. Say so in one line; it is not an
     option the owner can approve here.
3. If Remotion is **not** available on this worker, do not fall back to
   HyperFrames or FFmpeg. Write the stage `awaiting_human` with the blocker in
   `metadata.question` ("Remotion is not installed on the worker") and end
   your turn.
4. Write `production_plan.render_runtime: "remotion"` in the proposal you
   submit. The proposal must be schema-valid at the gate, and the owner's
   approval of the proposal is their approval of the runtime; nothing renders
   before that approval.
5. Log a `render_runtime_selection` decision listing **both** runtimes in
   `options_considered` (plus `ffmpeg`), with HyperFrames and FFmpeg marked
   rejected and the reason ("no word-level captions"), and the availability
   you found in step 1.

## Step 4: Write the proposal

`proposal_packet` must contain every field its schema requires. Check this
list before you write the checkpoint:

- `version: "1.0"`.
- `concept_options`: **at least 3** ways to order the beats (for example:
  mood-first reveal, ritual how-to, three-product lineup). Each uses only the
  owner's photos and lines.
- `selected_concept`: your recommendation with one reason.
- `production_plan`:
  - `pipeline: product-ad`, `playbook`, `stages`
  - `renderer_family: cinematic-trailer` (the family that `video_compose`
    routes to `CinematicRenderer`, the composition that draws word-level
    captions; `product-reveal` routes to `Explainer` and must not be used)
  - `render_runtime: "remotion"`
  - `composition_mode: "templated"` (stock clip cuts; the edit stage carries
    it forward unchanged)
  - `delivery_promise` with all four required fields: `promise_type:
    "motion_led"`, `motion_required: true`, `tone_mode` (for example
    `"moody product ritual"`), `quality_floor: "presentable"`
- `cost_estimate`: `total_estimated_usd`, `line_items` (one per clip,
  provider × seconds, plus music and voice if used), `budget_cap_usd` from the
  run's configured cap, and `budget_verdict`.
- `approval: {status: "pending"}` until the owner answers.
- `metadata`:
  - `product_sheet_read: true`
  - `product_truths` and `product_never`: quoted from the sheet
  - `on_screen_lines`: the lines from `on_screen_text.md`, verbatim
  - `target_duration_seconds: 62`
  - `media_profile: "tiktok"`
  - `shot_count` and which photo each shot uses
  - `narration_enabled`: `false` unless the owner's brief asks for a voice
    reading their lines (the script and asset stages follow this flag)

Validate the artifact against `schemas/artifacts/proposal_packet.schema.json`
before writing the checkpoint; fix any error rather than submitting it.

## Step 5: Gate

Write the checkpoint `awaiting_human`. In your summary to the owner give: the
recommended concept, the photo-per-shot list, both runtimes and why Remotion is
the one used, the cost estimate against the cap, and anything you could not
confirm. End your turn.

## Common Pitfalls

- Describing the product to the video model "to help it" — this is exactly how
  glossy wax and glass beads appear. Motion words only.
- Rewording the owner's lines to fit a beat. Change the beat, not the words.
- Planning more than the budget allows and hoping to trim later.
