"""Sampler names: Civitai's generator names and orchestration enums -> ComfyUI `sampler_name` + `scheduler`.

Civitai shows A1111-style names ("Euler a", "DPM++ 2M Karras"); the orchestration API uses sdcpp enums
(`sampleMethod` + `schedule`: "euler_a", "dpm++2m" + "karras") or ComfyUI's own names on the comfy engine.
`to_comfy()` accepts any of them and returns what a KSampler needs. Pure Python, no ComfyUI imports.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

# Civitai display name -> (comfy sampler_name, comfy scheduler). Scheduler "normal" is ComfyUI's default and
# what A1111 used for names without a schedule suffix.
CIVITAI_SAMPLERS: Dict[str, Tuple[str, str]] = {
    "Euler a": ("euler_ancestral", "normal"),
    "Euler": ("euler", "normal"),
    "LMS": ("lms", "normal"),
    "Heun": ("heun", "normal"),
    "DPM2": ("dpm_2", "normal"),
    "DPM2 a": ("dpm_2_ancestral", "normal"),
    "DPM++ 2S a": ("dpmpp_2s_ancestral", "normal"),
    "DPM++ 2M": ("dpmpp_2m", "normal"),
    "DPM++ SDE": ("dpmpp_sde", "normal"),
    "DPM++ 2M SDE": ("dpmpp_2m_sde", "normal"),
    "DPM++ 3M SDE": ("dpmpp_3m_sde", "normal"),
    "DPM fast": ("dpm_fast", "normal"),
    "DPM adaptive": ("dpm_adaptive", "normal"),
    "LMS Karras": ("lms", "karras"),
    "DPM2 Karras": ("dpm_2", "karras"),
    "DPM2 a Karras": ("dpm_2_ancestral", "karras"),
    "DPM++ 2S a Karras": ("dpmpp_2s_ancestral", "karras"),
    "DPM++ 2M Karras": ("dpmpp_2m", "karras"),
    "DPM++ SDE Karras": ("dpmpp_sde", "karras"),
    "DPM++ 2M SDE Karras": ("dpmpp_2m_sde", "karras"),
    "DPM++ 3M SDE Karras": ("dpmpp_3m_sde", "karras"),
    "DPM++ 2M SDE Exponential": ("dpmpp_2m_sde", "exponential"),
    "DPM++ 3M SDE Exponential": ("dpmpp_3m_sde", "exponential"),
    "DDIM": ("ddim", "ddim_uniform"),
    "PLMS": ("ipndm", "normal"),  # ComfyUI has no PLMS; iPNDM is the closest linear multistep sampler
    "UniPC": ("uni_pc", "normal"),
    "LCM": ("lcm", "sgm_uniform"),
    "TCD": ("lcm", "sgm_uniform"),
    # Names used by newer families on Civitai's generator.
    "Euler Simple": ("euler", "simple"),
    "Euler Beta": ("euler", "beta"),
    "Res Multistep": ("res_multistep", "simple"),
    "UniPC Simple": ("uni_pc", "simple"),
}

# sdcpp `sampleMethod` -> comfy sampler_name.
SDCPP_SAMPLE_METHODS: Dict[str, str] = {
    "euler": "euler",
    "euler_a": "euler_ancestral",
    "heun": "heun",
    "dpm2": "dpm_2",
    "dpm++2s_a": "dpmpp_2s_ancestral",
    "dpm++2m": "dpmpp_2m",
    "dpm++2mv2": "dpmpp_2m",
    "ipndm": "ipndm",
    "ipndm_v": "ipndm_v",
    "lcm": "lcm",
    "ddim_trailing": "ddim",
    "tcd": "lcm",
    "res_multistep": "res_multistep",
}

# sdcpp `schedule` -> comfy scheduler.
SDCPP_SCHEDULES: Dict[str, str] = {
    "default": "normal",
    "discrete": "normal",
    "karras": "karras",
    "exponential": "exponential",
    "ays": "simple",
    "gits": "simple",
    "simple": "simple",
    "sgm_uniform": "sgm_uniform",
    "smoothstep": "simple",
    "kl_optimal": "kl_optimal",
    "lcm": "sgm_uniform",
}

# Comfy -> Civitai name, for "Reuse settings" from a local graph and for showing a comfy pair in the form.
_COMFY_TO_CIVITAI = {v: k for k, v in CIVITAI_SAMPLERS.items() if k not in ("TCD", "PLMS")}

# Fallback lists when ComfyUI isn't importable (tests). Kept in step with ComfyUI 0.47.
KNOWN_COMFY_SAMPLERS = [
    "euler", "euler_cfg_pp", "euler_ancestral", "euler_ancestral_cfg_pp", "heun", "heunpp2", "dpm_2",
    "dpm_2_ancestral", "lms", "dpm_fast", "dpm_adaptive", "dpmpp_2s_ancestral", "dpmpp_2s_ancestral_cfg_pp",
    "dpmpp_sde", "dpmpp_sde_gpu", "dpmpp_2m", "dpmpp_2m_cfg_pp", "dpmpp_2m_sde", "dpmpp_2m_sde_gpu",
    "dpmpp_2m_sde_heun", "dpmpp_2m_sde_heun_gpu", "dpmpp_3m_sde", "dpmpp_3m_sde_gpu", "ddpm", "lcm", "ipndm",
    "ipndm_v", "deis", "res_multistep", "res_multistep_cfg_pp", "res_multistep_ancestral",
    "res_multistep_ancestral_cfg_pp", "gradient_estimation", "er_sde", "seeds_2", "seeds_3", "sa_solver",
    "sa_solver_pece", "ddim", "uni_pc", "uni_pc_bh2",
]
KNOWN_COMFY_SCHEDULERS = ["simple", "sgm_uniform", "karras", "exponential", "ddim_uniform", "beta", "normal",
                          "linear_quadratic", "kl_optimal"]


def comfy_samplers() -> List[str]:
    try:
        import comfy.samplers  # type: ignore
        return list(comfy.samplers.KSampler.SAMPLERS)
    except Exception:
        return list(KNOWN_COMFY_SAMPLERS)


def comfy_schedulers() -> List[str]:
    try:
        import comfy.samplers  # type: ignore
        return list(comfy.samplers.KSampler.SCHEDULERS)
    except Exception:
        return list(KNOWN_COMFY_SCHEDULERS)


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip()).lower()


_CIVITAI_BY_KEY = {_key(k): v for k, v in CIVITAI_SAMPLERS.items()}


def to_comfy(sampler: Optional[str], scheduler: Optional[str] = None,
             default: Tuple[str, str] = ("euler", "normal")) -> Tuple[str, str]:
    """Any sampler name (Civitai display, sdcpp enum, or comfy) -> (sampler_name, scheduler) for KSampler.

    `scheduler` (a comfy scheduler or sdcpp schedule) overrides the one implied by the sampler name.
    Unknown names fall back to `default`.
    """
    name = str(sampler or "").strip()
    sched_override = _scheduler_to_comfy(scheduler) if scheduler else None
    pair: Optional[Tuple[str, str]] = None
    if name:
        if name in comfy_samplers() or name in KNOWN_COMFY_SAMPLERS:
            pair = (name, default[1])          # exact ComfyUI name: keep the caller's scheduler
        elif name in SDCPP_SAMPLE_METHODS:
            pair = (SDCPP_SAMPLE_METHODS[name], default[1])
        else:
            pair = _CIVITAI_BY_KEY.get(_key(name))
    if pair is None:
        pair = default
    return (pair[0], sched_override or pair[1])


def _scheduler_to_comfy(scheduler: str) -> Optional[str]:
    s = str(scheduler or "").strip()
    if not s:
        return None
    low = s.lower()
    if low in comfy_schedulers() or low in KNOWN_COMFY_SCHEDULERS:
        return low
    return SDCPP_SCHEDULES.get(low)


def to_civitai(sampler_name: str, scheduler: str) -> Optional[str]:
    """(comfy sampler, scheduler) -> Civitai display name, or None when Civitai has no exact match."""
    return _COMFY_TO_CIVITAI.get((sampler_name, scheduler))


# comfy sampler -> sdcpp sampleMethod (for Civitai runs on the sdcpp engine).
_COMFY_TO_SDCPP = {
    "euler": "euler", "euler_ancestral": "euler_a", "heun": "heun", "dpm_2": "dpm2",
    "dpmpp_2s_ancestral": "dpm++2s_a", "dpmpp_2m": "dpm++2m", "ipndm": "ipndm", "ipndm_v": "ipndm_v",
    "lcm": "lcm", "ddim": "ddim_trailing",
}
_COMFY_SCHED_TO_SDCPP = {"normal": "discrete", "karras": "karras", "exponential": "exponential",
                         "simple": "simple", "sgm_uniform": "sgm_uniform", "ddim_uniform": "discrete",
                         "kl_optimal": "kl_optimal"}


def to_sdcpp(sampler: Optional[str], scheduler: Optional[str] = None) -> Tuple[str, str]:
    """Any sampler name -> (sampleMethod, schedule) for the orchestration sdcpp engine.
    Comfy samplers sdcpp lacks fall back to the nearest one (dpmpp_sde -> dpm++2m)."""
    s, sch = to_comfy(sampler, scheduler)
    method = _COMFY_TO_SDCPP.get(s)
    if method is None:
        method = "euler_a" if "ancestral" in s else ("dpm++2m" if s.startswith("dpmpp") else "euler")
    return method, _COMFY_SCHED_TO_SDCPP.get(sch, "discrete")
