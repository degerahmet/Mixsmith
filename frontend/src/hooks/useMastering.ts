import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  cancelCandidate,
  cancelMasterExport,
  createAlternatives,
  createCandidate,
  createMastering,
  createMasterExport,
  deleteCandidate,
  deleteMastering,
  deleteProfile,
  editMastering,
  finalizeCandidate,
  getMastering,
  getMasterWaveform,
  getReferenceAnalysis,
  getReferenceComparison,
  importReference,
  listMasterings,
  listProfiles,
  listReferences,
  saveProfile,
} from "../api/mastering";
import type {
  JobStatus,
  Mastering,
  MasteringCreateInput,
  MasteringEdit,
  MasterExportInput,
} from "../api/masteringTypes";

// Under ["projects"], so an assistant run or a mix change refreshes masters too.
const masteringKey = (projectId: string) => ["projects", "detail", projectId, "mastering"] as const;
const itemKey = (projectId: string, id: string) => [...masteringKey(projectId), id] as const;
const referencesKey = (projectId: string) =>
  ["projects", "detail", projectId, "references"] as const;
const profilesKey = ["mastering-profiles"] as const;
// Files behind these never change, so they are fetched once.
const audioKey = (projectId: string) => ["audio", projectId, "mastering"] as const;

export const isActiveJob = (status: JobStatus) => status === "queued" || status === "running";

/** True while the backend is still working on anything in this mastering session. */
export function isBusy(item: Mastering): boolean {
  return (
    item.status === "preparing" ||
    item.candidates.some(
      (c) => isActiveJob(c.status) || c.exports.some((e) => isActiveJob(e.status)),
    )
  );
}

export function useProfiles() {
  return useQuery({ queryKey: profilesKey, queryFn: ({ signal }) => listProfiles(signal) });
}

export function useSaveProfile(projectId: string, id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { name: string; description: string }) => saveProfile(projectId, id, input),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: profilesKey }),
  });
}

export function useDeleteProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: deleteProfile,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: profilesKey }),
  });
}

export function useMasterings(projectId: string) {
  return useQuery({
    queryKey: [...masteringKey(projectId), "list"],
    queryFn: ({ signal }) => listMasterings(projectId, signal),
  });
}

export function useMastering(projectId: string, id: string) {
  return useQuery({
    queryKey: itemKey(projectId, id),
    queryFn: ({ signal }) => getMastering(projectId, id, signal),
    refetchInterval: (query) => (query.state.data && isBusy(query.state.data) ? 1000 : false),
  });
}

function useInvalidateMastering(projectId: string) {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: masteringKey(projectId) });
}

export function useCreateMastering(projectId: string) {
  const invalidate = useInvalidateMastering(projectId);
  return useMutation({
    mutationFn: (input: MasteringCreateInput) => createMastering(projectId, input),
    onSuccess: invalidate,
  });
}

export function useDeleteMastering(projectId: string) {
  const invalidate = useInvalidateMastering(projectId);
  return useMutation({
    mutationFn: (id: string) => deleteMastering(projectId, id),
    onSuccess: invalidate,
  });
}

/**
 * Settings changes, one at a time and in order. Each is sent with the revision the last
 * answer carried, so quick edits do not conflict with each other, while a change made
 * elsewhere (another tab, the assistant) is refused by the server instead of overwritten.
 */
export function useEditMastering(projectId: string, id: string) {
  const queryClient = useQueryClient();
  const key = itemKey(projectId, id);
  return useMutation({
    scope: { id: `mastering-${id}` },
    mutationFn: async (edit: MasteringEdit) => {
      // A poll that started before this edit must not put the old settings back.
      await queryClient.cancelQueries({ queryKey: key });
      const current =
        queryClient.getQueryData<Mastering>(key) ?? (await getMastering(projectId, id));
      return editMastering(projectId, id, edit, current.revision);
    },
    onSuccess: (item) => queryClient.setQueryData(key, item),
    onError: () => queryClient.invalidateQueries({ queryKey: key }),
  });
}

export type MasteringJob =
  | { kind: "render" }
  | { kind: "region"; start: number; duration: number }
  | { kind: "alternatives" }
  | { kind: "cancel"; candidateId: string }
  | { kind: "delete"; candidateId: string }
  | { kind: "finalize"; candidateId: string; acceptStale: boolean }
  | { kind: "export"; candidateId: string; input: MasterExportInput }
  | { kind: "cancel-export"; exportId: string };

/** Work on masters: rendering, cancelling, accepting, and exporting. */
export function useMasteringJob(projectId: string, id: string) {
  const invalidate = useInvalidateMastering(projectId);
  return useMutation({
    mutationFn: async (job: MasteringJob): Promise<unknown> => {
      switch (job.kind) {
        case "render":
          return createCandidate(projectId, id);
        case "region":
          return createCandidate(projectId, id, {
            start_seconds: job.start,
            duration_seconds: job.duration,
          });
        case "alternatives":
          return createAlternatives(projectId, id);
        case "cancel":
          return cancelCandidate(projectId, job.candidateId);
        case "delete":
          return deleteCandidate(projectId, job.candidateId);
        case "finalize":
          return finalizeCandidate(projectId, job.candidateId, job.acceptStale);
        case "export":
          return createMasterExport(projectId, job.candidateId, job.input);
        case "cancel-export":
          return cancelMasterExport(projectId, job.exportId);
      }
    },
    onSettled: invalidate,
  });
}

export function useReferences(projectId: string) {
  return useQuery({
    queryKey: referencesKey(projectId),
    queryFn: ({ signal }) => listReferences(projectId, signal),
  });
}

export function useImportReference(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (file: File) => importReference(projectId, file),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: referencesKey(projectId) }),
  });
}

export function useReferenceAnalysis(projectId: string, name: string | null) {
  return useQuery({
    queryKey: [...audioKey(projectId), "reference", name],
    queryFn: ({ signal }) => getReferenceAnalysis(projectId, name!, signal),
    enabled: name !== null,
    staleTime: Infinity,
  });
}

export function useReferenceComparison(projectId: string, item: Mastering) {
  return useQuery({
    queryKey: [...audioKey(projectId), "comparison", item.id, item.reference_file],
    queryFn: ({ signal }) => getReferenceComparison(projectId, item.id, signal),
    enabled: item.reference_file !== null && item.source_analysis !== null,
    staleTime: Infinity,
  });
}

/** Peaks of a finished file; `path` comes from `waveformPath`, null while there is none. */
export function useMasterWaveform(projectId: string, path: string | null) {
  return useQuery({
    queryKey: [...audioKey(projectId), "waveform", path],
    queryFn: ({ signal }) => getMasterWaveform(`${path}?buckets=1024`, signal),
    enabled: path !== null,
    staleTime: Infinity,
  });
}
