# Civicomfy end-to-end smoke test

`smoke.mjs` drives a real ComfyUI with Civicomfy in Google Chrome (through `playwright-core`, pinned in
`package.json`; it downloads no browser) and checks the 2.0 window end to end:

1. ComfyUI loads and the action-bar button **Civicomfy: find and download models** appears.
2. The button opens the window (a modal dialog named "Civicomfy").
3. Keyboard: 40 × Tab keeps focus inside the window; Esc closes it; the button opens it again.
4. Every visible button, input and select in the window has a label.
5. A Civitai search for `badhandv4` (a 19 KB embedding) shows matching cards.
6. Its model page opens with the Download panel.
7. Bookmark: the model page shows the state and toggles on and off (D's route is mocked; the account is never touched).
8. Download runs the precheck and queues the file (it ticks "Download again" when it's already installed).
9. The file shows as completed in Downloads, newer than the click.
10. The Light palette applies, then Dark is restored.
11. No page errors from Civicomfy code.

Screenshots land in `artifacts/` (git-ignored): `discover-dark.png`, `detail-dark.png`, `downloads-dark.png`,
`downloads-light.png`, `detail-light.png`, and `failure.png` when a step fails.

## Run

Use a throwaway ComfyUI, never one with models you care about: the test downloads a small file into its
`embeddings` folder and switches the colour palette.

```bash
cd tools/e2e && npm install
```

```bash
COMFY_URL=http://127.0.0.1:8190 npm run smoke
```

Options: `SMOKE_QUERY` (another small model to search for), `HEADED=1` (watch it run).

For the Civicomfy 2.0 build sessions, the dev ComfyUI is at `http://127.0.0.1:8190` (base dir
`<dev base dir>`, started with the `dev-comfyui` launch configuration).
