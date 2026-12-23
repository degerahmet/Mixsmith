/** Browser features jsdom does not have, reduced to what the app needs to run. */
import "@testing-library/jest-dom/vitest";

import { cleanup, configure } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// The first render also loads the studio, which can take seconds on a busy machine.
configure({ asyncUtilTimeout: 5000 });

vi.mock("wavesurfer.js", () => ({
  default: { create: () => ({ destroy: () => undefined, setOptions: () => undefined }) },
}));

class FakeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords() {
    return [];
  }
}

/** Counts contexts and sources, so tests can prove playback was not restarted. */
export const audio = { contexts: 0, sources: 0, stops: 0, time: 0 };

const param = () => ({
  value: 1,
  setTargetAtTime() {},
  setValueAtTime() {},
  linearRampToValueAtTime() {},
  exponentialRampToValueAtTime() {},
  cancelScheduledValues() {},
});
const node = () => ({ connect() {}, disconnect() {}, gain: param(), pan: param() });

class FakeAudioContext {
  state = "running";
  destination = node();
  constructor() {
    audio.contexts += 1;
  }
  get currentTime() {
    return audio.time;
  }
  createGain = node;
  createStereoPanner = node;
  createChannelSplitter = node;
  createAnalyser = () => ({ ...node(), fftSize: 2048, getFloatTimeDomainData() {} });
  createBufferSource = () => ({
    ...node(),
    start() {
      audio.sources += 1;
    },
    stop() {
      audio.stops += 1;
    },
  });
  decodeAudioData = () => Promise.resolve({ duration: 60 });
  resume = () => Promise.resolve();
  close = () => Promise.resolve();
}

vi.stubGlobal("ResizeObserver", FakeObserver);
vi.stubGlobal("IntersectionObserver", FakeObserver);
vi.stubGlobal("AudioContext", FakeAudioContext);
vi.stubGlobal("matchMedia", (query: string) => ({
  matches: false,
  media: query,
  addEventListener() {},
  removeEventListener() {},
}));
// Without layout every element sits at 0,0, where clicks would all grab a panel's resize
// handle. Give the panels a place, away from the pointer.
Element.prototype.getBoundingClientRect = function () {
  const inWorkspace = this.matches("[data-separator], [data-panel], [data-group]");
  return inWorkspace ? new DOMRect(5000, 5000, 100, 100) : new DOMRect(0, 0, 0, 0);
};
window.scrollTo = () => undefined;
Element.prototype.scrollIntoView = () => undefined;
Element.prototype.hasPointerCapture = () => false;
Element.prototype.releasePointerCapture = () => undefined;

afterEach(() => {
  cleanup();
  localStorage.clear();
  Object.assign(audio, { contexts: 0, sources: 0, stops: 0, time: 0 });
});
