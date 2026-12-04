// Discover: search Civitai and Hugging Face, open a model, download everything it needs.
//   navigate("discover")                                  search
//   navigate("discover", {model: id, version: vid})       Civitai model detail
//   navigate("discover", {hf: "owner/repo", revision, path})  Hugging Face repo
import { html } from "../html.js";
import { DiscoverSearch } from "./discover/search.js";
import { CivitaiDetail } from "./discover/detail.js";
import { HfDetail } from "./discover/hf.js";

function Discover({ params = {}, active }) {
  // Search stays mounted under the detail so its results and scroll survive going back.
  const detail = params.model
    ? html`<${CivitaiDetail} key=${`m${params.model}`} modelId=${params.model} versionId=${params.version} active=${active} />`
    : params.hf ? html`<${HfDetail} key=${`h${params.hf}@${params.revision || "main"}`} repo=${params.hf} revision=${params.revision || "main"} path=${params.folder ? null : params.path} folder=${params.folder} />`
      : null;
  return html`
    <div class="cv-view" style=${detail ? "display:none" : ""}><${DiscoverSearch} active=${active && !detail}
      seed=${params.q !== undefined ? { q: params.q, source: params.source, nonce: params.nonce } : null} /></div>
    ${detail}`;
}

export default { id: "discover", label: "Discover", icon: "discover", order: 0, component: Discover };
