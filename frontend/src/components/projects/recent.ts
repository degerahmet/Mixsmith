/** Recently opened projects, newest first. Call `markOpened` whenever a project opens. */
import { createIdListStore, useIdList } from "./store";

const recentStore = createIdListStore("mixsmith.recent", 12);

export function markOpened(projectId: string) {
  recentStore.set([projectId, ...recentStore.get().filter((id) => id !== projectId)]);
}

export function forgetRecent(projectId: string) {
  recentStore.set(recentStore.get().filter((id) => id !== projectId));
}

export function useRecentProjects(): string[] {
  return useIdList(recentStore);
}
