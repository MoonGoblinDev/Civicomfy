"""Compare two companion catalogs and summarise what changed (Markdown).

    python tools/catalog_diff.py OLD.json NEW.json            # Markdown summary on stdout
    python tools/catalog_diff.py OLD.json NEW.json --changed  # prints "true" / "false"

Fields that change on every build (generated_at, version, templates_package) are ignored when deciding whether
anything really changed.
"""
from __future__ import annotations

import argparse
import json
import sys

VOLATILE = ("generated_at", "version", "templates_package")


def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _stable(cat):
    return {k: v for k, v in cat.items() if k not in VOLATILE}


def _variants(cat):
    comps = cat.get("components") or {}
    out = {}
    for key, comp in (comps.items() if isinstance(comps, dict) else ((c.get("key"), c) for c in comps)):
        for v in comp.get("variants") or []:
            out[v["id"]] = (key, v)
    return out


def _families(cat):
    fams = cat.get("families") or {}
    return fams if isinstance(fams, dict) else {f["id"]: f for f in fams}


def _fmt_size(n):
    if not isinstance(n, (int, float)) or n <= 0:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return "?"


def summarize(old, new) -> str:
    lines = []
    ob, nb = old.get("base_models") or {}, new.get("base_models") or {}
    of, nf = _families(old), _families(new)
    ov, nv = _variants(old), _variants(new)

    added_bm = sorted(set(nb) - set(ob))
    removed_bm = sorted(set(ob) - set(nb))
    moved_bm = sorted(b for b in set(ob) & set(nb) if (ob[b] or {}).get("family") != (nb[b] or {}).get("family"))
    added_fam = sorted(set(nf) - set(of))
    removed_fam = sorted(set(of) - set(nf))
    added_var = sorted(set(nv) - set(ov))
    removed_var = sorted(set(ov) - set(nv))
    rehashed = sorted(i for i in set(ov) & set(nv)
                      if (ov[i][1].get("sha256"), ov[i][1].get("size")) != (nv[i][1].get("sha256"), nv[i][1].get("size")))
    moved_src = sorted(i for i in set(ov) & set(nv) if ov[i][1].get("source") != nv[i][1].get("source"))

    def needs(fam):
        return {(r.get("key"), bool(r.get("required"))) for r in fam.get("components") or []}
    changed_needs = sorted(f for f in set(of) & set(nf) if needs(of[f]) != needs(nf[f]))

    lines.append(f"ComfyUI templates package: `{old.get('templates_package')}` → `{new.get('templates_package')}`  ")
    lines.append(f"Families: {len(of)} → {len(nf)} · components: {len(old.get('components') or {})} → "
                 f"{len(new.get('components') or {})} · file variants: {len(ov)} → {len(nv)} · "
                 f"Civitai base models: {len(ob)} → {len(nb)}")
    lines.append("")

    def section(title, items, fmt):
        if items:
            lines.append(f"### {title} ({len(items)})")
            lines.extend(f"- {fmt(x)}" for x in items)
            lines.append("")

    section("New Civitai base models", added_bm, lambda b: f"`{b}` → {nb[b].get('family') or 'unmapped'}")
    section("Removed Civitai base models", removed_bm, lambda b: f"`{b}`")
    section("Base models mapped to a different family", moved_bm,
            lambda b: f"`{b}`: {ob[b].get('family')} → {nb[b].get('family')}")
    section("New families", added_fam, lambda f: f"`{f}` — {nf[f].get('label', '')}")
    section("Removed families", removed_fam, lambda f: f"`{f}` — {of[f].get('label', '')}")
    def needs_change(f):
        before, after = dict(needs(of[f])), dict(needs(nf[f]))
        parts = [f"+{k}" for k in sorted(set(after) - set(before))] + [f"-{k}" for k in sorted(set(before) - set(after))]
        parts += [f"{k}: {'required' if before[k] else 'optional'} → {'required' if after[k] else 'optional'}"
                  for k in sorted(set(before) & set(after)) if before[k] != after[k]]
        return f"`{f}` — " + ", ".join(parts)
    section("Families whose needed files changed", changed_needs, needs_change)
    section("New files", added_var, lambda i: f"`{i}` ({nv[i][0]}, {_fmt_size(nv[i][1].get('size'))}, "
                                              f"{(nv[i][1].get('source') or {}).get('type', '?')})")
    section("Removed files", removed_var, lambda i: f"`{i}` ({ov[i][0]})")
    section("Files whose size or SHA256 changed", rehashed,
            lambda i: f"`{i}`: {_fmt_size(ov[i][1].get('size'))} → {_fmt_size(nv[i][1].get('size'))}, "
                      f"sha256 `{(ov[i][1].get('sha256') or 'none')[:12]}` → `{(nv[i][1].get('sha256') or 'none')[:12]}`")
    section("Files that moved to another source", moved_src, lambda i: f"`{i}`")
    if len(lines) <= 3:
        lines.append("Only mappings, aliases or notes changed; see the diff.")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--changed", action="store_true", help='print "true" if anything but volatile fields changed')
    args = ap.parse_args(argv)
    old, new = _load(args.old), _load(args.new)
    if args.changed:
        print("true" if _stable(old) != _stable(new) else "false")
    else:
        print(summarize(old, new))
    return 0


if __name__ == "__main__":
    sys.exit(main())
