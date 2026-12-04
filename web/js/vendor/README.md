# Vendored libraries

Civicomfy's frontend has no build step. These ES modules are copied from the npm packages below, so ComfyUI
can serve them as-is. They use the `.mjs` extension on purpose: ComfyUI auto-imports every `.js` file under
`web/` as an extension, and these must only load when `web/js/app/html.js` imports them.

| File | Package | Version | Licence | Source file in the package |
|---|---|---|---|---|
| `preact.mjs` | [preact](https://www.npmjs.com/package/preact) | 11.2.0 | MIT ([LICENSE-preact](LICENSE-preact)) | `dist/preact.mjs` |
| `hooks.mjs` | preact (`preact/hooks`) | 11.2.0 | MIT ([LICENSE-preact](LICENSE-preact)) | `hooks/dist/hooks.mjs` |
| `htm.mjs` | [htm](https://www.npmjs.com/package/htm) | 3.1.1 | Apache-2.0 ([LICENSE-htm](LICENSE-htm)) | `dist/htm.mjs` |

## Integrity

The tarballs were fetched with `npm pack` from `registry.npmjs.org` on 2026-12-04, and their SHA-512 matched the
registry's published `dist.integrity`:

| Tarball | `dist.integrity` |
|---|---|
| `preact-11.2.0.tgz` | `sha512-/HfHI/7N84e6GrWBJ3J280z3mLaRJiDcSvj/A+y/4AbLnND/1UlGHe1sR6oYuTGwId0nP7dqDU9OnLxMPZ7xBg==` |
| `htm-3.1.1.tgz` | `sha512-983Vyg8NwUE7JkZ6NmOqpCZ+sh1bKv2iYTlUkzlWmA5JD2acKoxd4KVxbMmxX/85mtfdnDmTFoNKcg5DGAvxNQ==` |

## Local changes

Only two, both mechanical:
1. `hooks.mjs`: the bare import `from"preact"` is rewritten to `from"./preact.mjs"` (browsers can't resolve bare
   specifiers without an import map).
2. `preact.mjs` and `hooks.mjs`: the trailing `//# sourceMappingURL=` line is removed (the maps aren't shipped).

SHA-256 of the files as committed:

```
225d7a773766e6fb2cfcc45274fe41d2059f5782f3f2c4569aa5132a2d3a2902  preact.mjs
13518e8899847145604866b14612f994ed70d894a423b64694b6e764d7b956c9  hooks.mjs
ab33dd3f38059b9be4d5f5350128eefb2356639c4e0bbe9d9e8b3ba75847e9e4  htm.mjs
```

Check with `shasum -a 256 web/js/vendor/*.mjs`.

## Updating

```bash
npm pack preact@<version> htm@<version>   # in a scratch folder; compare the printed integrity with `npm view`
```

Then repeat the two local changes, update the tables and hashes above, and reload ComfyUI.
