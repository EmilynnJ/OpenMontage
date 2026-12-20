# Publish Director — Product Ad Pipeline

## When to Use

Last stage of `product-ad`. Package the ad for TikTok and get the owner's
final approval. You do not post anything to TikTok yourself.

## Prerequisites

| Layer | Resource | Purpose |
|-------|----------|---------|
| Schema | `schemas/artifacts/publish_log.schema.json` | Artifact validation |
| Prior artifacts | `render_report`, `final_review` | The finished file |
| Helper | `python -m frameforge.checks publish <project_dir>` | The publish block |

## Process

1. **Self-review first.** Read the compose stage's `final_review`. If it is
   missing, its `status` is not `"pass"`, or its `output_path` is not the
   file in `render_report.outputs[0].path`, do not package: write the stage
   `failed` with what did not match and the review's findings.
2. **Publish block.** Run:

   ```bash
   python -m frameforge.checks publish projects/<project_id>
   ```

   It reads `render_report`, probes the file, and exits non-zero if the
   video stream is shorter than 62.0 seconds (strictly: 61.97 s fails), is not
   1080x1920, has no audio, if any clip in `asset_manifest` has no
   `product_match` verdict or a verdict that is not `true`, or if the captions
   are not the owner's lines. **If it fails, do not write a publish_log.** Write the stage
   `failed` with the check output and tell the owner what is short.
3. If it passes, prepare the export package in `renders/`:
   `final.mp4`, a cover frame (`cover.jpg`, from a frame where the product is
   sharp), and `post.txt` holding the post caption. The post caption is the
   owner's words: use `on_screen_text.md`'s first line unless the owner wrote
   a separate caption in the brief. Never invent hashtags or claims.
4. Write `publish_log` (`version: "1.0"`) with one entry for the tiktok
   export: `platform: "tiktok"`, `status: "pending_review"` (the schema's
   status for "ready, waiting for the owner"), `timestamp`, `export_path`, and
   the check result in the log's `metadata`.

## Gate

Write `awaiting_human`. Tell the owner the file is ready to post, its length,
and the total spend. Posting is the owner's step. End your turn.
