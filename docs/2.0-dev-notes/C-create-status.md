# Session C (Create, run locally): status

## Files (all mine, uncommitted)
- `create/form.py`: schema, 22 ecosystems (SD1, SDXL, Pony, Illustrious, NoobAI, Flux.1, Flux.1 Kontext, Flux.2 Klein 4B/9B,
  Z-Image, Qwen Image, Wan 2.2 5B/14B; Civitai-only Anima, ERNIE, Chroma; API-only GPT Image, Nano Banana, Seedream,
  Grok, Flux.2 Pro, Qwen hosted), `normalize`, `target_support`, `to_orchestration`.
- `create/samplers.py`: Civitai / sdcpp / comfy names → `sampler_name` + `scheduler`.
- `create/graph_builder.py`: the core builder (SD family), `to_ui()` for the UI workflow, and dispatch.
- `create/templates.py`: recipes for the template families, with defaults recorded from the official templates.
- `create/resolve.py`: files, library state, disk, GPU (mps = shared), missing nodes, blockers with `switch_to`,
  `can_run`, and `fill_airs()` for Civitai runs.
- `create/jobs.py`: the full store, persisted in `create_jobs.json` (newest 200), emits `civicomfy.create`.
  Local jobs left unfinished across a restart become failed with code `restarted`.
- `create/local_runner.py`:
  - Downloads through A's `queue_download_items` group.
  - Queues through ComfyUI's own `/prompt` on loopback with a minted `prompt_id` and `extra_data.civicomfy_job`, plus the
    UI workflow in `extra_pnginfo`.
  - Follows events by wrapping `PromptServer.send_sync`.
  - Cancel: downloads, or a queue delete / interrupt.
  - Saves with metadata; JPEG / WebP get EXIF like ComfyUI's WebP saver.
- `server/routes/Create.py`:
  - schema, defaults, resolve, estimate, run (local and civitai, 409 `needs_confirm`), graph, jobs, cancel, delete
    (`?files=1`), save.
  - Civitai saves go through D's `save_outputs`.
- UI:
  - `web/js/app/views/create.js` and `views/create/{state,Generator,Footer,Results,RunCanvas,Picker,styles}.js`.
- Tests:
  - `tests/test_create_{graphs,templates,form,jobs,resolve,routes}.py` and `tests/golden/*.json` (26 cases).

## Verified
- Full suite: 287 tests pass.
- All 26 golden graphs pass the real ComfyUI's `/prompt` validation, with file names swapped for missing ones so
  nothing queues. The only error is the expected missing `AIO_Preprocessor` (comfyui_controlnet_aux).
- The template recipes match the installed official templates: loaders, encoder type, VAE, shift, sampler, scheduler,
  and steps/CFG on the non-Lightning branch.
- Every ecosystem's `to_orchestration` body returns 200 from Civitai's whatif (free).
- Live UI in the dev ComfyUI:
  - Resolve against real Civitai: sizes, hashes, "Installed" through B's library, disk free, "Your GPU: 24 GB shared".
  - Civitai search picker and the "On this machine" library picker.
  - "Open as workflow" opens a correct new tab: every widget, link and the LoRA subfolder path, with a fixed seed.
  - Civitai cost and balance through D.
  - My generations, including civitai.com runs.
  - Upload into `input/civicomfy`.
  - Variation with a source image.
  - Gallery remix mapping.
  - The API-only explanation.
  - Light and Dark palettes.

## Real local generations (SD 1.5, 2026-12-04, dev ComfyUI :8190, Apple mps 24 GB shared)
- **One click from a fresh machine**: DreamShaper 8 wasn't installed. Generate downloaded it (2.13 GB, through A's
  download group), then queued the graph in ComfyUI: 2 images, 512², with a LoRA at 0.4 and CLIP skip 2.
  The card went Downloading (bytes) → Generating (step x of y) → Done.
  Screenshots: `C-sd15-local-done-dark.jpg`, `C-sd15-local-results-light.jpg`; an output is `C-sd15-output-1.png`.
- The PNGs carry ComfyUI's `prompt` chunk and our UI `workflow` chunk.
- **Open as workflow**: the UI graph loaded on the canvas and queued with ComfyUI's own Run → success (`create_00003_.png`).
- **Variation**: from a previous output (`[output]` reference), strength 0.55 → success. Save as WebP → a .webp with the
  metadata in EXIF.
- **Batch actions**: To canvas adds Load Image nodes pointing at the outputs. Save all worked, but it copied PNGs already in
  output/; the fix (report them in place) is tested and goes live at the next restart. Reuse settings works. Cancel mid-sampling → interrupt → Cancelled, and ComfyUI's queue empties.
- **Restart handling**: a dev restart during a run turns the job into Failed with "ComfyUI restarted while this was
  running" and a fix; Retry worked.

## Real ControlNet run (Canny, SD 1.5, approved by the lead)
- In the Create UI: SD 1.5 plus a Canny ControlNet (weight 0.9, end 80%), with the first lighthouse output
  (`[output]` reference) as the control image and a different prompt ("gothic castle, winter night").
- "Before it runs here" listed the ControlNet (689 MB, Hugging Face) as a download. One Generate downloaded it and ran
  LoadImage → Canny (core node) → ControlNetLoader → ControlNetApplyAdvanced → `create_00005_.png`.
- **It follows the edges.** `C-controlnet-canny-compare.png` shows control | ControlNet result | same prompt and seed
  without ControlNet. The horizon, the cliff diagonal and the tower position match the control; the wave became a
  snow drift of the same shape. Edge agreement with the control: F1 0.65 with ControlNet, against 0.50 for the baseline.
- The ControlNet file and its sidecar were deleted from `dev/models/controlnet` afterwards.

## Verified without weights (Flux.1, Flux.1 Kontext, Flux.2 Klein 4B/9B, Z-Image, Qwen Image, Wan 2.2 5B/14B)
The user declined the extra downloads. Each family is checked three ways:
1. **Golden API graphs**, run through the real `/prompt` validation; only missing weights fail.
2. **Recipes against the official templates**: loaders, encoder type, VAE, shift, sampler, scheduler, steps/CFG.
3. **"Open as workflow" round trip** in the dev ComfyUI after the 23:57 restart, 20 cases. Each UI graph came from
   `create/graph`, was loaded on the canvas, and was exported with ComfyUI's own `graphToPrompt`. In every case:
   - the node count matched the API graph;
   - every input value was identical (checked for 10 cases);
   - `/prompt` validation failed only on missing weight files.
   Cases: every family's text to image, Klein edit / variation / base, Z-Image base / variation, Qwen edit,
   Flux.1 schnell variation, Kontext edit, and Pony with a union ControlNet.

## Not done yet / waiting
- Template-family runs with weights: skipped at the user's request (see "Verified without weights").
- DreamShaper 8 (2.13 GB) stays in the dev checkpoints folder; the lead deletes it after integration.
- Flux.1, Qwen-Image and Wan 2.2 are **verified without weights**: golden graphs, the template-match test and ComfyUI's
  `/prompt` validation. They don't fit on this disk.
- All of C's code is live since the last dev restart (session C, via `preview_start dev-comfyui`):
  - `fill_airs`: the estimate for SD 1.5 plus a LoRA picked from this machine is now 3 Buzz instead of a refusal.
  - `graph_for_form`.
  - The priority fees (+10 / +20 Buzz; Standard = no fee, may queue longer).
  - The "already in output/" save fix.
- Preprocessors other than None and Canny need comfyui_controlnet_aux. That pack isn't installed in dev, by decision:
  Create says so and names the fix (accepted behaviour).
