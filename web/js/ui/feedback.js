// Toasts: ComfyUI's toast API when available, else the modal's own toast element.

import { comfyToast } from "../utils/comfy.js";

export class Feedback {
  constructor(toastElement) {
    this.toastElement = toastElement || null;
    this.toastTimeout = null;
  }

  show(message, type = "info", duration = 3000) {
    if (comfyToast(message, type, duration)) return;
    this.showInternal(message, type, duration);
  }

  showInternal(message, type = "info", duration = 3000) {
    if (!this.toastElement) return;
    if (this.toastTimeout) {
      clearTimeout(this.toastTimeout);
      this.toastTimeout = null;
    }
    const valid = ["info", "success", "error", "warning"];
    const toastType = valid.includes(type) ? type : "info";

    this.toastElement.textContent = String(message ?? "");
    this.toastElement.className = "civitai-toast";
    this.toastElement.classList.add(toastType);
    this.toastElement.setAttribute("role", toastType === "error" ? "alert" : "status");
    requestAnimationFrame(() => this.toastElement.classList.add("show"));
    this.toastTimeout = setTimeout(() => {
      this.toastElement.classList.remove("show");
      this.toastTimeout = null;
    }, duration);
  }
}
