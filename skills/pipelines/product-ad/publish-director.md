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

1. **Publish block.** Run:

   ```bash
   python -m frameforge.checks publish projects/<project_id>
   ```

   It reads `render_report`, probes the file, and exits non-zero if the
   render is shorter than 62.0 seconds, is not 1080x1920, or if
   `asset_manifest.metadata.product_match` lists any clip that does not match
   its photo. **If it fails, do not write a publish_log.** Write the stage
   `failed` with the check output and tell the owner what is short.
2. If it passes, prepare the export package in `renders/`:
   `final.mp4`, a cover frame (`cover.jpg`, from a frame where the product is
   sharp), and `post.txt` holding the post caption. The post caption is the
   owner's words: use `on_screen_text.md`'s first line unless the owner wrote
   a separate caption in the brief. Never invent hashtags or claims.
3. Write `publish_log` with one entry for the tiktok export (`status:
   "ready"`), the check result, and file paths.

## Gate

Write `awaiting_human`. Tell the owner the file is ready to post, its length,
and the total spend. Posting is the owner's step. End your turn.
