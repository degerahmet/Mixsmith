import { request } from "./client";
import type { SystemInfo } from "./types";

export function getSystemInfo(signal?: AbortSignal): Promise<SystemInfo> {
  return request<SystemInfo>("/api/system", { signal });
}
