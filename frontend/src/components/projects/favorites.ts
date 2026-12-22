/** Favorite projects, kept on this machine. */
import { createIdListStore, useIdList } from "./store";

const favoritesStore = createIdListStore("mixsmith.favorites");

export function toggleFavorite(projectId: string) {
  const ids = favoritesStore.get();
  favoritesStore.set(
    ids.includes(projectId) ? ids.filter((id) => id !== projectId) : [projectId, ...ids],
  );
}

export function useFavorites(): string[] {
  return useIdList(favoritesStore);
}
