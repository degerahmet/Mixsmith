import { type QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  decideSuggestion,
  deleteFeedback,
  deletePreference,
  getSoundProfile,
  listFeedback,
  resetSoundProfile,
  saveFeedback,
  savePreference,
} from "../api/feedback";
import type {
  FeedbackInput,
  FeedbackTarget,
  PreferenceInput,
  PreferenceSuggestion,
  SoundProfile,
} from "../api/types";

const feedbackKey = (projectId: string) => ["feedback", projectId] as const;
const PROFILE_KEY = ["sound-profile"] as const;

/** Feedback on one reply, render, or version. Saved by the local backend. */
export function useFeedback(projectId: string, target: FeedbackTarget, targetId: string) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: feedbackKey(projectId),
    queryFn: ({ signal }) => listFeedback(projectId, signal),
    staleTime: 60_000,
  });
  const mutation = useMutation({
    mutationFn: async (input: FeedbackInput | null) => {
      if (input) await saveFeedback(projectId, target, targetId, input);
      else await deleteFeedback(projectId, target, targetId);
    },
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: feedbackKey(projectId) }),
        // Explicit wishes can add or withdraw a suggestion.
        queryClient.invalidateQueries({ queryKey: PROFILE_KEY }),
      ]),
  });
  return {
    loaded: query.isSuccess,
    feedback: query.data?.find((f) => f.target_type === target && f.target_id === targetId),
    save: mutation.mutate,
    saving: mutation.isPending,
    error: mutation.error,
  };
}

export function useSoundProfile() {
  return useQuery({
    queryKey: PROFILE_KEY,
    queryFn: ({ signal }) => getSoundProfile(signal),
  });
}

function storeProfile(queryClient: QueryClient) {
  return (profile: SoundProfile) => queryClient.setQueryData(PROFILE_KEY, profile);
}

export function useSoundProfileActions() {
  const queryClient = useQueryClient();
  const onSuccess = storeProfile(queryClient);
  const save = useMutation({
    mutationFn: (input: PreferenceInput) => savePreference(input),
    onSuccess,
  });
  const remove = useMutation({ mutationFn: (id: number) => deletePreference(id), onSuccess });
  const reset = useMutation({ mutationFn: resetSoundProfile, onSuccess });
  const decide = useMutation({
    mutationFn: ({ suggestion, confirm }: { suggestion: PreferenceSuggestion; confirm: boolean }) =>
      decideSuggestion(suggestion, confirm),
    onSuccess,
  });
  return { save, remove, reset, decide };
}
