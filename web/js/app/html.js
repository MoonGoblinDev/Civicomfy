// The one place that imports the vendored Preact + htm. Views and components import from here:
//   import { html, useState, useEffect } from "../html.js";
import {
  h, render, Fragment, Component, createContext, createRef, cloneElement, createPortal, toChildArray,
} from "../vendor/preact.mjs";
import {
  useState, useEffect, useLayoutEffect, useMemo, useCallback, useRef, useReducer, useContext, useId,
  useImperativeHandle, useErrorBoundary,
} from "../vendor/hooks.mjs";
import htm from "../vendor/htm.mjs";

export const html = htm.bind(h);

export {
  h, render, Fragment, Component, createContext, createRef, cloneElement, createPortal, toChildArray,
  useState, useEffect, useLayoutEffect, useMemo, useCallback, useRef, useReducer, useContext, useId,
  useImperativeHandle, useErrorBoundary,
};

/** Join class names, skipping falsy ones: cx("a", on && "b") */
export function cx(...parts) {
  return parts.flat().filter(Boolean).join(" ");
}
