/**
 * Lenis smooth scrolling for content pages (projects, settings, docs, playground).
 *
 * Never use it on precision surfaces. It is only turned on by the content layout, and any
 * element with `data-lenis-prevent` (timelines, waveform containers, mixers, chat
 * history, drop zones, dialogs) keeps native scrolling. Off when motion is reduced.
 */
import Lenis from "lenis";
import { useEffect } from "react";

export function useSmoothScroll(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    const lenis = new Lenis({
      autoRaf: true,
      duration: 0.9,
      smoothWheel: true,
      // Touch keeps the platform's own momentum.
      syncTouch: false,
      prevent: (node) =>
        node instanceof HTMLElement &&
        node.closest("[data-lenis-prevent], [role='dialog'], dialog") !== null,
    });
    document.documentElement.classList.add("smooth-scroll");
    return () => {
      lenis.destroy();
      document.documentElement.classList.remove("smooth-scroll");
    };
  }, [enabled]);
}
