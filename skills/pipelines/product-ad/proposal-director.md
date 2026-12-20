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
If no image-to-video provider is available, say so plainly in the proposal;
do not plan text-to-video product shots as a substitute.

## Step 3: Runtime Selection (required field — `render_runtime`)

Read `skills/meta/animation-runtime-selector.md`, `skills/core/hyperframes.md`
and `AGENT_GUIDE.md` → "Present Both Composition Runtimes (HARD RULE)".

**Present both runtimes, don't silently default:**

1. Query `video_compose.get_info()["render_engines"]`.
2. Present both to the owner:
   - **Remotion** — `CinematicRenderer` plays the clips and draws TikTok-style
     word-level captions with `CaptionOverlay`. Tradeoff: needs Node and a
     headless browser on the worker.
   - **HyperFrames** — strong for kinetic HTML typography. Tradeoff: word-level
     caption burn is Remotion-only today (see `tools/video/remotion_caption_burn.py`),
     and this pipeline requires word-level captions.
3. Recommend `remotion` for this pipeline because of the word-level caption
   requirement, unless the owner gives a reason to pick hyperframes and
   accepts sentence-level captions in writing.
4. Do not write `render_runtime` into `production_plan` until the owner approves.
5. Log a `render_runtime_selection` decision listing **both** runtimes in
   `options_considered` (plus `ffmpeg` if it is realistic).

## Step 4: Write the proposal

`proposal_packet` must contain:

- `concept_options`: 2–3 ways to order the beats (for example: mood-first
  reveal, ritual how-to, three-product lineup). Each uses only the owner's
  photos and lines.
- `selected_concept`: your recommendation with one reason.
- `production_plan`: `pipeline: product-ad`, `playbook`, `stages`,
  `renderer_family: cinematic-trailer` (the family that `video_compose`
  routes to `CinematicRenderer`, the composition that draws word-level
  captions; `product-reveal` routes to `Explainer` and must not be used here),
  `render_runtime` (after approval),
  `delivery_promise` with `motion_required: true`.
- `cost_estimate`: one line item per clip (provider × seconds), plus music and
  voice if used; `budget_cap_usd` from the run's configured cap;
  `budget_verdict`.
- `approval: {status: "pending"}` until the owner answers.
- `metadata`:
  - `product_sheet_read: true`
  - `product_truths` and `product_never`: quoted from the sheet
  - `on_screen_lines`: the lines from `on_screen_text.md`, verbatim
  - `target_duration_seconds: 62`
  - `media_profile: "tiktok"`
  - `shot_count` and which photo each shot uses

## Step 5: Gate

Write the checkpoint `awaiting_human`. In your summary to the owner give: the
recommended concept, the photo-per-shot list, both runtimes with your
recommendation, the cost estimate against the cap, and anything you could not
confirm. End your turn.

## Common Pitfalls

- Describing the product to the video model "to help it" — this is exactly how
  glossy wax and glass beads appear. Motion words only.
- Rewording the owner's lines to fit a beat. Change the beat, not the words.
- Planning more than the budget allows and hoping to trim later.
