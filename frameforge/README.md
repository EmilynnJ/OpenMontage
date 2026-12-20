# FrameForge Studio additions

This fork adds two things to OpenMontage, all in new files so upstream merges
stay clean:

1. **The product-ad pipeline** (Build Guide, Phase 2) —
   `pipeline_defs/product-ad.yaml`, `skills/pipelines/product-ad/*.md`,
   `styles/apothecary-noir.yaml`.
2. **The unattended runner** (Build Guide, Phase 1) — the `frameforge/`
   package: start a production from one command, take approvals from outside,
   stop it, and resume it from its last checkpoint. A small private HTTP API
   lets the FrameForge web app drive it.

The licence is AGPLv3, like the rest of OpenMontage. Keep `LICENSE`.

## What a product-ad project needs

| File in `projects/<id>/` | Written by | Purpose |
|---|---|---|
| `product_sheet.md` | You | What the products really look like and must never look like. See `frameforge/examples/product_sheet.md`. |
| `on_screen_text.md` | You | Every on-screen word, one caption per line, used exactly as typed. |
| `brief.md` | You | Mood, goal, anything else. |
| `assets/images/product/originals/` | You | Your product photos. |
| `assets/images/product/*.png` + `photos.json` | `python -m frameforge.product_photos projects/<id>` | Photos fitted onto a clean 1080x1920 canvas, with hashes. |

The runner's `start` command copies all of these in for you.

## The rules the pipeline enforces

- Every clip is image-to-video from one of your prepared photos, pinned as
  first (and last, where the provider allows) frame. Never text-to-video.
- Clip prompts describe camera and ambient motion only. The video model is
  never told what the product looks like.
- The asset gate shows each clip beside its source photo
  (`python -m frameforge.contact_sheet projects/<id>` →
  `artifacts/asset_review/`). The gate question is "Does the product in this
  clip match its photo?"
- All on-screen words come from `on_screen_text.md` and are drawn at compose
  time as word-level captions (`CinematicRenderer` + `CaptionOverlay`).
- The render must be 1080x1920 and at least 62 seconds.
  `python -m frameforge.checks publish projects/<id>` blocks publishing when
  it is shorter, silent or outside the project folder, when a clip has no
  "matches its photo" verdict, when the compose self-review did not pass, or
  when the caption data is not exactly your typed lines. It checks the caption
  words the render is built from, not the pixels of the finished video (there
  is no text reader on the worker), so the final look at the video before you
  post is still yours. The runner runs this check itself before it passes your
  publish approval to the director.

## Running a production unattended

```bash
python -m frameforge.runner start --project-id vials-01 --title "Spell vials" \
    --brief frameforge/examples/brief.md \
    --product-sheet my/product_sheet.md --on-screen-text my/on_screen_text.md \
    --photos my/photos --budget 2.00
```

The director (Claude Code in print mode by default) works until the first
approval gate, then the runner writes `pending.json` and exits. Approve from
anywhere that can reach the worker:

```bash
python -m frameforge.runner approve --project-id vials-01 --stage proposal --decision approve --notes "Go"
python -m frameforge.runner resume  --project-id vials-01
```

An approval is for the exact version of the stage that is waiting: the
command signs the `revision` shown in `pending.json` (a hash of that
checkpoint's artifacts). If the stage is rewritten after you looked, the old
approval is refused and the stage waits for a new one.

`--decision revise --notes "..."` sends the stage back for changes;
`reject` stops the run. Add `--wait` to `start` or `resume` to keep the
process alive and poll for approvals instead of exiting.

```bash
python -m frameforge.runner stop   --project-id vials-01   # Stop button
python -m frameforge.runner status --project-id vials-01
python -m frameforge.runner resume --project-id vials-01   # carries on from the last checkpoint
```

Run state lives outside the project folder, in `FRAMEFORGE_STATE_DIR`
(default `~/.frameforge/state/<id>/`): `state.json`, `pending.json`,
`events.jsonl`, `turns/NNNN.json` (each director turn, secrets redacted),
the approval `inbox/` and the signed `ledger.jsonl`.

### What the runner guards, outside the director

| Guard | How |
|---|---|
| Gates | Approvals are signed (HMAC-SHA256) with `FRAMEFORGE_APPROVAL_SECRET`, which the director never sees, and name the checkpoint revision they approve. Each approval id is used once; a copied or replayed file is rejected. A gated stage marked completed stops the run with `gate_violation` unless the last decision in the ledger for that stage approves exactly the revision on disk. A stage whose gate policy cannot be read counts as gated, and an unknown pipeline is refused at `start`. |
| Budget | `--budget` caps provider spend (clips, music, voice) and is stored in the runner's state. Spend at the cap stops the run (`budget_reached`); a `cost_log.json` whose total was raised above the cap stops it (`budget_tampered`); a cost log or a turn cost that cannot be read stops it (`budget_unreadable`). The AI director's own model usage is added up in `director_cost_usd`; `--director-budget` caps it separately (`director_budget_reached`), because a Claude plan may already cover that usage. |
| Publish | A publish approval is refused unless the publish check passes (62 s video stream, 1080x1920, audible audio, a verdict of `true` for every clip, a passing final review, captions equal to your lines). |
| Stop | `stop` ends the running director turn (the whole process group) and the loop. |
| Secrets | The director's environment drops the runner and web-shell secrets, and passes a secret-looking variable (a name with KEY, TOKEN, SECRET, PASSWORD, CREDENTIAL or PRIVATE) only when it is listed in `FRAMEFORGE_PROVIDER_KEYS`, for example `FRAMEFORGE_PROVIDER_KEYS=FAL_KEY,ELEVENLABS_API_KEY`, plus the director's own sign-in. `FRAMEFORGE_PROVIDER_KEYS=*` passes them all (local use only). Turn logs and events are redacted. Do not keep a `.env` file with keys on the worker: OpenMontage loads `.env` itself, which would bypass this filter. |
| One run at a time | A file lock per project. |
| Project ids | Letters, digits, `-` and `_` only, so an id can never point outside the state or projects folder. |

### Keep the director away from the runner's state (required for real runs)

The signatures only mean something if the director cannot read the approval
secret or edit `state.json` and the ledger. The runner does what it can from
the inside: the director is not told `FRAMEFORGE_STATE_DIR`, its environment
drops `FRAMEFORGE_APPROVAL_SECRET`, and Claude Code is started with
`--disallowedTools` rules that block its file tools from the state folder.
But a director that can run shell commands **as the same OS user** can still
reach that folder. For unattended runs:

1. Set `FRAMEFORGE_APPROVAL_SECRET` in the runner's environment (the web
   worker refuses to start without it). Do not rely on the generated
   `.approval_secret` file; set `FRAMEFORGE_REQUIRE_APPROVAL_SECRET=1` to turn
   that fallback off for the command line too.
2. Run the director as a different OS user (or in a container) that cannot
   read `FRAMEFORGE_STATE_DIR`: for example
   `FRAMEFORGE_DIRECTOR_CMD="sudo -u frameforge-director claude ..."`, with
   the state folder owned by the runner's user and mode `700`. The director
   user only needs the OpenMontage folder.

Without step 2, treat the gates as protection against mistakes, not against a
director that is trying to get around them.

## The worker API (for the web app)

```bash
export FRAMEFORGE_WORKER_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export FRAMEFORGE_APPROVAL_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
uvicorn frameforge.worker_api:app --host 0.0.0.0 --port 8787
```

Keep both values in the worker's secret settings, not in a file in the repo.
The command-line `approve` command must run with the same
`FRAMEFORGE_APPROVAL_SECRET` as the worker, or its approvals are rejected.

Every project call needs `Authorization: Bearer <FRAMEFORGE_WORKER_TOKEN>`;
only `GET /health` is open. Only the web app's server should hold that token;
the browser never should.

| Call | Body | Does |
|---|---|---|
| `POST /projects` | `project_id, title, brief, product_sheet, on_screen_text, budget_usd, photos: [{name, base64}]` | Creates the project and starts the run in the background; it returns before the first gate exists, so poll `GET /projects/{id}` until `pending` appears. Only the product-ad pipeline is accepted; photo names must be unique. |
| `GET /projects/{id}` | — | State, pending approval, stage list, provider spend |
| `POST /projects/{id}/approvals` | `stage, decision (approve/revise/reject), notes, revision` (the `revision` from the pending approval; defaults to the version waiting now) | Signs the approval and resumes the run |
| `POST /projects/{id}/stop` | — | Stop button |
| `POST /projects/{id}/run` | — | Resume |
| `GET /projects/{id}/files/artifacts/asset_review/<asset>.png` | — | Clip-beside-photo sheets for the phone |
| `GET /projects/{id}/files/renders/final.mp4` | — | The finished ad |

## Director settings

| Variable | Default | Meaning |
|---|---|---|
| `FRAMEFORGE_DIRECTOR_CMD` | Claude Code | Another director command (prompt on stdin, JSON on stdout) |
| `FRAMEFORGE_CLAUDE_BIN` | `claude` | Path to the Claude Code CLI |
| `FRAMEFORGE_PERMISSION_MODE` | `acceptEdits` | Claude Code permission mode |
| `FRAMEFORGE_ALLOWED_TOOLS` | `Bash Read Write Edit Glob Grep WebSearch WebFetch` | Tools the director may use without asking |
| `FRAMEFORGE_MODEL` | unset | Passed to Claude Code as `--model` |
| `FRAMEFORGE_MAX_TURNS` | unset | Passed as `--max-turns`; check your Claude Code version still accepts it |
| `FRAMEFORGE_TURN_TIMEOUT_SECONDS` | `3600` | Longest single director turn |

The director needs its own sign-in (for Claude Code, `ANTHROPIC_API_KEY`).
Check Anthropic's current terms for running it automatically on a server.

## Tests

```bash
python -m pytest tests/frameforge tests/contracts/test_pipeline_catalog.py -q
```

The runner tests use `tests/frameforge/fake_director.py` instead of a real AI,
so they cost nothing and need no keys.
