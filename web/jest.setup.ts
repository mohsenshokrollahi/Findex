import "@testing-library/jest-dom";
import { ReadableStream } from "stream/web";
import { TextDecoder, TextEncoder } from "util";

Object.assign(globalThis, { TextDecoder, TextEncoder, ReadableStream });
// jsdom has no modal dialogs
HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
window.matchMedia = (() => ({ matches: false })) as never;
