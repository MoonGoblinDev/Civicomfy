# Session C: the Create form and `to_orchestration` (for session D and the lead)

Files: `create/form.py` (schema, rules, `normalize`, `to_orchestration`), `create/samplers.py`, `create/jobs.py` (full store, landed).

## Form shape
See the docstring at the top of `create/form.py`. Key points:
- `ecosystem` is Civicomfy's own id (`sd1`, `sdxl`, `pony`, `illustrious`, `noobai`, `flux1`, `flux1_kontext`,
  `flux2_klein_4b`, `flux2_klein_9b`, `z_image`, `qwen_image`, `wan22_5b`, `wan22_a14b`, `anima`, `ernie`, `chroma`,
  and API-only `gpt_image`, `nano_banana`, `seedream`, `grok`, `flux2_pro`, `qwen_hosted`). `form.ECOSYSTEMS[id]["civitai"]`
  holds the orchestration engine/ecosystem.
- `model`: `{"source":"civitai", version_id, model_id, air, ...}` | `{"source":"builtin","id":...}` (built-in models,
  e.g. Z-Image turbo/base, Klein distilled/base) | `{"source":"local", folder, filename}` (local only).
- Resources carry `air` (LoRA / embedding AIR). Images are `{"filename","subfolder","type"}` (ComfyUI /view refs).

## `to_orchestration(form)` (call it on `normalize(form, "civitai")[0]`)
Returns:
```
{"step": {"$type": "imageGen", "name": "civicomfy", "priority": "low|normal|high", "input": {...}},
 "workflow": {"tags": ["civicomfy"], "allowMatureContent": bool, "upgradeMode", "currencies"?},
 "images": [{"path": ["input","image"] | ["input","images",0] | ["input","controlNets",0,"image"], "image": IMAGE}],
 "unsupported": [str]}
```
- Where `images` lists a path, the input holds `None`: fill it with a URL / data URL of that ComfyUI file (upload) before submitting.
- SD family switches to `engine: "comfy"` automatically when there are ControlNets or the sampler isn't one sdcpp has.
- **Verified with `whatif=true` (free) on 2026-12-04 for every ecosystem**: all return 200 with a cost
  (sd1 13, sdxl 15, flux1 32, klein 14, z-image 20, qwen 42, wan 5b 112, wan 14b 162, anima 25, ernie 42,
  gpt-image 299, nano-banana 116, seedream 72, grok 38, flux2 pro 92, qwen hosted 58 Buzz at defaults).
  Chroma needs a model AIR picked by the user. Kontext / edit / variation need uploaded images, not tested.

## Cost findings from whatif (affects defaults)
- `cost.fixed.priority = 10` Buzz when the step priority is `normal`; **`low` has no fee** (sd1: 13 → 3).
- `cost.fixed.format = 2` for PNG; JPEG has none.
- So the form's default priority is now **`low`, shown as "Standard"**; Normal and High show their fee via whatif.
- `cost.total` is the Buzz number; `transactions.list[].{amount, accountType}` and `transactions.insufficientBuzz`.
