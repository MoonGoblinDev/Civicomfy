# Session D: Civitai runs, Gallery and Post (interfaces)

Tests: `tests/test_orchestration_client.py`, `test_orchestration_runner.py`, `test_mcp_client.py`,
`test_gallery_mapping.py`, `test_post_checks.py`. All network-free.

## create/remote_runner.py (for C's Create.py)
All async. Pass the RAW form; D calls `normalize(form, "civitai")[0]` then `to_orchestration`.
- `estimate(form, request) -> {buzz, accounts:[{account, amount}], insufficient, per_second, note, code?, fix?}`
  (free whatif; `code` set when it couldn't estimate: no_key, not_on_civitai, forbidden_scope…)
- `submit(form, request, job, confirm=False)`: whatif → `check_spend` → submit (wait=0) → returns; a background task
  follows the run until it ends. Raises:
  - `SpendRefused` (nothing sent; job untouched) → 409 `e.to_dict()`
  - `remote_runner.RemoteFormError` (`.code/.message/.fix/.to_dict()`; job marked failed) → 400
  - `api.orchestration.OrchestrationError` (`.code/.message/.fix/.status/.to_dict()`; job marked failed) →
    402 for `insufficient_buzz` / `key_buzz_limit`, else `e.status` or 502
- `cancel(job, request)`, `delete(job, request)` (deletes the run on Civitai), `save_outputs(job, request, index=None)
  -> [{filename, subfolder: "civicomfy", type: "output", kind, width, height}]` (UI workflow written back into PNGs).
- Job fields for civitai jobs: `remote_id` = workflow id; `progress` {phase: queued|preparing|generating|finishing|done,
  done, total, label, trace_url?, spent?, max_buzz?}; `outputs[]` {kind, filename (blob id), type: "civitai", url
  (signed; loads in the browser without auth), thumb, width, height, blob_id, available, nsfw_level, blocked};
  `cost` {buzz, account, accounts, estimated?}; `error.code` ∈ insufficient_buzz, key_buzz_limit, content_blocked,
  no_provider, timeout, cancelled, max_buzz_reached, output_withheld, some_withheld, generation_failed, unauthorized,
  forbidden_scope, rate_limited, not_on_civitai, invalid_request, civitai_unavailable, network.

## Routes (D)
| Route | Notes |
|---|---|
| `POST create/run_canvas/check {prompt}` | → `{models:[{name, folder, air, state: on_civitai/not_on_civitai, why?, version_id?}], node_packs:[{name, urn, classes, why?}], missing_nodes, blockers:[{code, message}], can_run, per_second}`. Blocker codes: model_not_on_civitai, nodepack_not_in_registry, unknown_node, no_models, no_output, too_many_resources |
| `POST create/run_canvas {workflow, prompt, min_vram_gb?, max_buzz, confirm?, trace?}` | → `{job}`; 400 `canvas_blocked` (with `check`), 400 `max_buzz_required`, 409 spend refusal |
| `GET create/remote/trace/{job_id}?offset=` | → `{text, offset, available}`; poll with the returned offset |
| `GET create/remote/generations?cursor=&take=&civicomfy_only=1` | My generations (QueryWorkflows) |
| `POST create/enhance {ecosystem, prompt, negative_prompt?, instruction?, confirm?}` | ~1 Buzz; `{prompt, negative_prompt, issues, recommendations, cost}` |
| `GET gallery/status` | `{search, has_key, username}` |
| `GET gallery/images?view=feed|mine|model&model_version_id=&model_id=&q=&sort=&period=&base_model=&type=&browsing_level=&cursor=&civitai_host=` | Search cursors start with `mcp:` |
| `GET gallery/image/{id}` | item + `meta`, `resources[]` (state installed/missing/gated/unavailable/unmatched, `download` = a `/civicomfy/download_files` item), `missing {count, bytes}`, `workflow {has_ui, has_prompt}` |
| `GET gallery/image/{id}/workflow` | `{workflow}` or `{prompt}` |
| `POST post/check`, `POST post/resources`, `POST post/create`, `POST post/delete`, `GET post/me`, `GET post/outputs`, `POST post/from_job {job_id, index?}` | Post dialog |
| `POST social/bookmark {model_id, version_id?, set_to}` | → `{ok, bookmarked}` |
| `GET social/bookmark?model_id=` | → `{bookmarked: true/false}`, or `{bookmarked: null, code}` (no_key, forbidden_scope) |

## Frontend
- `web/js/app/post/PostDialog.js`: `openPostDialog({jobId} | {files:[{filename, subfolder, type}]}, modelVersionId?, title?)`
  → Promise `{post_id, url, published}` or `null`. Civitai jobs are saved into output/civicomfy first.
- Gallery "Remix in Create" → `navigate("create", {remix: {source: "gallery", image_id, thumb, page_url, prompt,
  negative_prompt, width, height, steps, cfg_scale, seed, sampler, scheduler, clip_skip, denoise, base_model,
  resources: [{version_id, model_id, name, version_name, type, weight, air, base_model, installed}]}})`.
  `sampler` is Civitai's display name ("Euler a", "DPM++ 2M Karras"…), scheduler as published.
- Gallery deep links: `navigate("gallery", {model_version_id, model_name})`, `{model_id}`, `{view: "mine"}`, `{image: id}`.
