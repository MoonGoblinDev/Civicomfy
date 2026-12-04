// ComfyUI websocket events (PromptServer.send_sync on the server).
//   const off = onComfyEvent("civicomfy.download", (data) => …);   off() to stop.
//   useComfyEvent("civicomfy.create", (job) => …);                  inside a component.
import { api } from "./comfy.js";
import { useEffect, useRef } from "./html.js";

export function onComfyEvent(type, fn) {
  const handler = (event) => {
    try {
      fn(event?.detail, event);
    } catch (e) {
      console.error(`[Civicomfy] Handler for ${type} failed:`, e);
    }
  };
  api.addEventListener(type, handler);
  return () => api.removeEventListener(type, handler);
}

/** Subscribe for the component's lifetime; the latest `fn` is always called. */
export function useComfyEvent(type, fn) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => onComfyEvent(type, (d, e) => ref.current?.(d, e)), [type]);
}

/** Fires on websocket (re)connects, so views can refetch state they may have missed. */
export function onReconnect(fn) {
  return onComfyEvent("reconnected", () => fn());
}
