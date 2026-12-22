import { useCallback, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { errorMessage } from "../../api/client";
import { updateProjectSettings } from "../../api/projects";
import type { Project } from "../../api/types";
import { useEngineSnapshot, usePlaybackController, usePlaybackState } from "../../audio/playback";
import { useCreateProject, useDeleteProject, useUpdateProject } from "../../hooks/useProjects";
import { ProjectForm } from "../ProjectForm";
import { requestWorkspaceMode } from "../shell/workspaceMode";
import { Button } from "../ui/Button";
import { Dialog } from "../ui/Dialog";
import type { IconName } from "../ui/Icon";
import { useToast } from "../ui/useToast";
import { hasCustomArtwork, removeCustomArtwork, setCustomArtwork } from "./artwork";
import { toggleFavorite } from "./favorites";
import { forgetRecent, markOpened } from "./recent";

/** Quick playback from the dashboard through the shared player; errors become toasts. */
export function useQuickPlay(projectId: string) {
  const controller = usePlaybackController();
  const toast = useToast();
  const loaded = usePlaybackState().session?.projectId === projectId;
  const { playing } = useEngineSnapshot();
  const [starting, setStarting] = useState(false);
  const isPlaying = loaded && playing;

  const toggle = useCallback(async () => {
    if (isPlaying) {
      controller.engine.pause();
      return;
    }
    setStarting(true);
    try {
      await controller.playProject(projectId);
    } catch (error) {
      toast({ title: "Can't play this project", description: errorMessage(error), tone: "error" });
    } finally {
      setStarting(false);
    }
  }, [controller, isPlaying, projectId, toast]);

  return { toggle, isPlaying, loaded, starting };
}

export interface ProjectAction {
  key: string;
  icon: IconName;
  label: string;
  onSelect: () => void;
  danger?: boolean;
  separatorBefore?: boolean;
}

/**
 * Everything you can do to one project, shared by the "more" menu and the right-click
 * menu. Returns the actions plus the dialogs and file input they need (render them once).
 */
export function useProjectActions(project: Project, favorite: boolean) {
  const navigate = useNavigate();
  const toast = useToast();
  const [dialog, setDialog] = useState<"rename" | "delete" | null>(null);
  const update = useUpdateProject();
  const remove = useDeleteProject();
  const create = useCreateProject();
  const play = useQuickPlay(project.id);
  const fileInput = useRef<HTMLInputElement | null>(null);

  async function duplicateSettings() {
    try {
      const copy = await create.mutateAsync({
        name: `${project.name} copy`.slice(0, 200),
        description: project.description,
      });
      await updateProjectSettings(copy.id, project.settings);
      toast({
        title: `Created “${copy.name}”`,
        description: "Same settings and notes. Audio and mixes stay in the original project.",
        tone: "success",
      });
    } catch (error) {
      toast({
        title: "Could not create the project",
        description: errorMessage(error),
        tone: "error",
      });
    }
  }

  const items: ProjectAction[] = [
    {
      key: "open",
      icon: "sliders",
      label: "Open in studio",
      onSelect: () => {
        markOpened(project.id);
        navigate(`/studio/${project.id}`);
      },
    },
    {
      key: "play",
      icon: play.isPlaying ? "pause" : "play",
      label: play.isPlaying ? "Pause" : "Play main mix",
      onSelect: () => void play.toggle(),
    },
    {
      key: "agent",
      icon: "sparkles",
      label: "Talk to your engineer",
      onSelect: () => {
        requestWorkspaceMode("agent");
        markOpened(project.id);
        navigate(`/studio/${project.id}`);
      },
    },
    {
      key: "master",
      icon: "gauge",
      label: "Master",
      onSelect: () => {
        markOpened(project.id);
        navigate(`/studio/${project.id}/master`);
      },
    },
    {
      key: "favorite",
      icon: "star",
      label: favorite ? "Remove from favorites" : "Add to favorites",
      onSelect: () => toggleFavorite(project.id),
      separatorBefore: true,
    },
    {
      key: "rename",
      icon: "menu",
      label: "Rename or edit notes",
      onSelect: () => setDialog("rename"),
    },
    {
      key: "duplicate",
      icon: "copy",
      label: "New project with these settings",
      onSelect: () => void duplicateSettings(),
    },
    {
      key: "cover",
      icon: "image",
      label: "Cover image (this device)...",
      onSelect: () => fileInput.current?.click(),
    },
    ...(hasCustomArtwork(project.id)
      ? [
          {
            key: "cover-remove",
            icon: "reset",
            label: "Use generated cover",
            onSelect: () => removeCustomArtwork(project.id),
          } satisfies ProjectAction,
        ]
      : []),
    {
      key: "delete",
      icon: "trash",
      label: "Delete project",
      onSelect: () => setDialog("delete"),
      danger: true,
      separatorBefore: true,
    },
  ];

  const extras = (
    <>
      <input
        ref={fileInput}
        type="file"
        accept="image/*"
        hidden
        aria-label={`Cover image for ${project.name}, stored on this device`}
        onChange={async (event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (!file) return;
          try {
            await setCustomArtwork(project.id, file);
            toast({
              title: "Cover updated",
              description: "Stored in this browser only; it is not part of the project files.",
              tone: "success",
            });
          } catch (error) {
            toast({
              title: "Could not use that image",
              description: errorMessage(error),
              tone: "error",
            });
          }
        }}
      />
      <Dialog
        open={dialog === "rename"}
        onOpenChange={(open) => {
          if (!open) {
            update.reset();
            setDialog(null);
          }
        }}
        title="Edit project"
        size="sm"
      >
        <ProjectForm
          initial={{ name: project.name, description: project.description ?? "" }}
          submitLabel="Save"
          isSubmitting={update.isPending}
          serverError={update.error ? errorMessage(update.error) : undefined}
          onSubmit={async (input) => {
            try {
              await update.mutateAsync({ id: project.id, input });
              setDialog(null);
            } catch {
              // Shown from update.error.
            }
          }}
          onCancel={() => setDialog(null)}
        />
      </Dialog>
      <Dialog
        open={dialog === "delete"}
        onOpenChange={(open) => {
          if (!open) {
            remove.reset();
            setDialog(null);
          }
        }}
        title={`Delete “${project.name}”?`}
        description="The project leaves your library. Its workspace folder, with every imported file and render, moves to the trash folder in your data directory, so audio can still be recovered."
        size="sm"
        footer={
          <>
            <Button onClick={() => setDialog(null)}>Keep project</Button>
            <Button
              variant="danger"
              icon="trash"
              loading={remove.isPending}
              onClick={async () => {
                try {
                  await remove.mutateAsync(project.id);
                  forgetRecent(project.id);
                  removeCustomArtwork(project.id);
                  setDialog(null);
                } catch {
                  // Shown from remove.error.
                }
              }}
            >
              {remove.isPending ? "Deleting..." : "Delete"}
            </Button>
          </>
        }
      >
        {remove.error ? (
          <p className="form-error" role="alert">
            {errorMessage(remove.error)}
          </p>
        ) : (
          <p className="muted small">
            Originals on your computer outside Mixsmith are not touched.
          </p>
        )}
      </Dialog>
    </>
  );

  return { items, extras, play };
}

export type ProjectActionsApi = ReturnType<typeof useProjectActions>;
