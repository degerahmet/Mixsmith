import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  analyzeStructure,
  createBus,
  createRender,
  deleteBus,
  deleteTrack,
  getMasking,
  getMaster,
  getStructure,
  getTrackAnalysis,
  getWaveform,
  importTracks,
  listBuses,
  listRenders,
  listTracks,
  saveSections,
  updateBus,
  updateMaster,
  updateTrack,
} from "../api/audio";
import type {
  Bus,
  BusUpdate,
  MasterBus,
  MasterBusInput,
  NamedSection,
  RenderInput,
  StructureRead,
  Track,
  TrackUpdate,
} from "../api/types";

// Session data lives under ["projects"], so the usual "invalidate projects" refreshes it.
const sessionKey = (projectId: string, sessionId: number) =>
  ["projects", "detail", projectId, "session", sessionId] as const;
const tracksKey = (projectId: string, sessionId: number) =>
  [...sessionKey(projectId, sessionId), "tracks"] as const;
const masterKey = (projectId: string, sessionId: number) =>
  [...sessionKey(projectId, sessionId), "master"] as const;
const busesKey = (projectId: string, sessionId: number) =>
  [...sessionKey(projectId, sessionId), "buses"] as const;
const structureKey = (projectId: string, sessionId: number) =>
  [...sessionKey(projectId, sessionId), "structure"] as const;
const rendersKey = (projectId: string, sessionId: number) =>
  [...sessionKey(projectId, sessionId), "renders"] as const;

// Waveforms and analyses of originals never change (originals are never modified), so they
// sit outside ["projects"] and are not refetched every time a fader moves.
const audioKey = (projectId: string) => ["audio", projectId] as const;

function useInvalidateProjects() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["projects"] });
}

export function useTracks(projectId: string, sessionId: number) {
  return useQuery({
    queryKey: tracksKey(projectId, sessionId),
    queryFn: ({ signal }) => listTracks(projectId, sessionId, signal),
  });
}

export function useImportTracks(projectId: string, sessionId: number) {
  const invalidate = useInvalidateProjects();
  return useMutation({
    mutationFn: (files: File[]) => importTracks(projectId, sessionId, files),
    onSuccess: invalidate,
  });
}

/**
 * Track mixer changes. `preview` updates the cached track at once (for dragging a fader
 * while playback follows), and `commit` saves to the backend.
 */
export function useUpdateTrack(projectId: string, sessionId: number) {
  const queryClient = useQueryClient();
  const invalidate = useInvalidateProjects();
  const key = tracksKey(projectId, sessionId);

  function preview(trackId: number, changes: TrackUpdate) {
    void queryClient.cancelQueries({ queryKey: key });
    queryClient.setQueryData<Track[]>(key, (tracks) =>
      tracks?.map((track) => (track.id === trackId ? ({ ...track, ...changes } as Track) : track)),
    );
  }

  const mutation = useMutation({
    mutationFn: ({ trackId, changes }: { trackId: number; changes: TrackUpdate }) =>
      updateTrack(projectId, trackId, changes),
    onMutate: ({ trackId, changes }) => preview(trackId, changes),
    // On failure the refetch puts back what the server has, so the UI never lies.
    onSettled: invalidate,
  });

  return {
    preview,
    commit: (trackId: number, changes: TrackUpdate) => mutation.mutate({ trackId, changes }),
    commitAsync: (trackId: number, changes: TrackUpdate) =>
      mutation.mutateAsync({ trackId, changes }),
    error: mutation.error,
    reset: mutation.reset,
  };
}

export function useDeleteTrack(projectId: string) {
  const invalidate = useInvalidateProjects();
  return useMutation({
    mutationFn: (trackId: number) => deleteTrack(projectId, trackId),
    onSuccess: invalidate,
  });
}

export function useWaveform(projectId: string, trackId: number, buckets: number) {
  return useQuery({
    queryKey: [...audioKey(projectId), "waveform", trackId, buckets],
    queryFn: ({ signal }) => getWaveform(projectId, trackId, buckets, signal),
    staleTime: Infinity,
  });
}

/** Analysis of a track's original file, or (processed) after its chain, gain, and pan. */
export function useTrackAnalysis(projectId: string, track: Track | undefined, processed: boolean) {
  return useQuery({
    queryKey: [
      ...audioKey(projectId),
      "analysis",
      track?.id,
      // Processed results depend on the settings, so key them by the last change.
      processed ? track?.updated_at : "original",
    ],
    queryFn: ({ signal }) => getTrackAnalysis(projectId, track!.id, processed, signal),
    enabled: track !== undefined,
    staleTime: Infinity,
  });
}

export function useMaster(projectId: string, sessionId: number) {
  return useQuery({
    queryKey: masterKey(projectId, sessionId),
    queryFn: ({ signal }) => getMaster(projectId, sessionId, signal),
  });
}

export function useUpdateMaster(projectId: string, sessionId: number) {
  const queryClient = useQueryClient();
  const invalidate = useInvalidateProjects();
  const key = masterKey(projectId, sessionId);

  function preview(changes: Partial<MasterBus>) {
    void queryClient.cancelQueries({ queryKey: key });
    queryClient.setQueryData<MasterBus>(key, (master) => master && { ...master, ...changes });
  }

  const mutation = useMutation({
    mutationFn: (input: MasterBusInput) => updateMaster(projectId, sessionId, input),
    onMutate: (input) => preview({ gain_db: input.gain_db }),
    onSettled: invalidate,
  });
  return {
    preview,
    commit: mutation.mutate,
    commitAsync: mutation.mutateAsync,
    error: mutation.error,
    isPending: mutation.isPending,
  };
}

/** Tempo, key, and sections. Reading them never starts an analysis. */
export function useStructure(projectId: string, sessionId: number) {
  return useQuery({
    queryKey: structureKey(projectId, sessionId),
    queryFn: ({ signal }) => getStructure(projectId, sessionId, signal),
  });
}

export function useAnalyzeStructure(projectId: string, sessionId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => analyzeStructure(projectId, sessionId),
    onSuccess: (data) => queryClient.setQueryData(structureKey(projectId, sessionId), data),
  });
}

/** Save the user's sections. They show at once; an empty list goes back to the estimate. */
export function useSaveSections(projectId: string, sessionId: number) {
  const queryClient = useQueryClient();
  const key = structureKey(projectId, sessionId);
  return useMutation({
    mutationFn: (sections: NamedSection[]) => saveSections(projectId, sessionId, sections),
    onMutate: async (sections) => {
      await queryClient.cancelQueries({ queryKey: key });
      if (sections.length === 0) return;
      queryClient.setQueryData<StructureRead>(
        key,
        (data) => data && { ...data, sections, edited: true },
      );
    },
    onSuccess: (data) => queryClient.setQueryData(key, data),
    onError: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}

export function useBuses(projectId: string, sessionId: number) {
  return useQuery({
    queryKey: busesKey(projectId, sessionId),
    queryFn: ({ signal }) => listBuses(projectId, sessionId, signal),
  });
}

export function useCreateBus(projectId: string, sessionId: number) {
  const invalidate = useInvalidateProjects();
  return useMutation({
    mutationFn: (name: string) => createBus(projectId, sessionId, name),
    onSuccess: invalidate,
  });
}

/** Bus changes, with a `preview` for dragging the fader like `useUpdateTrack`. */
export function useUpdateBus(projectId: string, sessionId: number) {
  const queryClient = useQueryClient();
  const invalidate = useInvalidateProjects();
  const key = busesKey(projectId, sessionId);

  function preview(busId: string, changes: BusUpdate) {
    void queryClient.cancelQueries({ queryKey: key });
    queryClient.setQueryData<Bus[]>(key, (buses) =>
      buses?.map((bus) => (bus.id === busId ? ({ ...bus, ...changes } as Bus) : bus)),
    );
  }

  const mutation = useMutation({
    mutationFn: ({ busId, changes }: { busId: string; changes: BusUpdate }) =>
      updateBus(projectId, sessionId, busId, changes),
    onMutate: ({ busId, changes }) => preview(busId, changes),
    onSettled: invalidate,
  });
  return {
    preview,
    commit: (busId: string, changes: BusUpdate) => mutation.mutate({ busId, changes }),
    error: mutation.error,
  };
}

export function useDeleteBus(projectId: string, sessionId: number) {
  const invalidate = useInvalidateProjects();
  return useMutation({
    mutationFn: (busId: string) => deleteBus(projectId, sessionId, busId),
    onSuccess: invalidate,
  });
}

export function useMasking(projectId: string, sessionId: number) {
  // Masking decodes every track, so it runs only when asked for.
  return useQuery({
    queryKey: [...sessionKey(projectId, sessionId), "masking"],
    queryFn: ({ signal }) => getMasking(projectId, sessionId, signal),
    enabled: false,
  });
}

export function useRenders(projectId: string, sessionId: number) {
  return useQuery({
    queryKey: rendersKey(projectId, sessionId),
    queryFn: ({ signal }) => listRenders(projectId, sessionId, signal),
    // Poll while anything is queued or rendering, then stop.
    refetchInterval: (query) =>
      query.state.data?.some((r) => r.status === "queued" || r.status === "running") ? 1000 : false,
  });
}

export function useCreateRender(projectId: string, sessionId: number) {
  const invalidate = useInvalidateProjects();
  return useMutation({
    mutationFn: (input: RenderInput) => createRender(projectId, sessionId, input),
    onSuccess: invalidate,
  });
}
