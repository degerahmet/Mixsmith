/**
 * Custom cover images, stored on this device only (localStorage). The backend has no
 * artwork field, so the image never leaves this browser and is not part of the project.
 */
import { useSyncExternalStore } from "react";

const PREFIX = "mixsmith.artwork.";
const MAX_SIDE = 480;
const listeners = new Set<() => void>();
const cache = new Map<string, string | null>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function emit() {
  for (const listener of listeners) listener();
}

function read(id: string): string | null {
  if (!cache.has(id)) {
    let value: string | null;
    try {
      value = localStorage.getItem(PREFIX + id);
    } catch {
      value = null;
    }
    cache.set(id, value);
  }
  return cache.get(id) ?? null;
}

export function useCustomArtwork(id: string): string | null {
  return useSyncExternalStore(subscribe, () => read(id));
}

export function hasCustomArtwork(id: string): boolean {
  return read(id) !== null;
}

/** Scale the image down to a small JPEG so it fits comfortably in local storage. */
async function shrink(file: File): Promise<string> {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("This browser cannot read images.");
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  return canvas.toDataURL("image/jpeg", 0.85);
}

export async function setCustomArtwork(id: string, file: File) {
  if (!file.type.startsWith("image/")) throw new Error("Choose an image file.");
  const url = await shrink(file);
  try {
    localStorage.setItem(PREFIX + id, url);
  } catch {
    throw new Error("There is no room left in this browser's storage for the image.");
  }
  cache.set(id, url);
  emit();
}

export function removeCustomArtwork(id: string) {
  try {
    localStorage.removeItem(PREFIX + id);
  } catch {
    // Nothing stored.
  }
  cache.set(id, null);
  emit();
}
