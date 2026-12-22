import { useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import { type CSSProperties, type DragEvent, useId, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { AUDIO_ACCEPT, importTracks, isAudioFileName } from "../../api/audio";
import { errorMessage } from "../../api/client";
import { createProject } from "../../api/projects";
import type { ProjectDetail, TrackImportResult } from "../../api/types";
import { fadeUp } from "../../design/motion";
import { trackStyle, type TrackColor } from "../../design/trackColors";
import { Button } from "../ui/Button";
import { Dialog } from "../ui/Dialog";
import { AudioLines, Progress } from "../ui/Feedback";
import { Icon, type IconName } from "../ui/Icon";
import { markOpened } from "./recent";

type Kind = "mix" | "stems";
type Step =
  | { name: "choose" }
  | { name: "files"; kind: Kind }
  | { name: "importing"; kind: Kind }
  | { name: "done"; project: ProjectDetail; result: TrackImportResult }
  | { name: "failed"; kind: Kind; message: string; project?: ProjectDetail };

interface Option {
  kind: Kind | "daw";
  title: string;
  text: string;
  icon: IconName;
  color: TrackColor;
}

const OPTIONS: Option[] = [
  {
    kind: "mix",
    title: "Stereo mix",
    text: "One finished mix to analyze and master.",
    icon: "disc",
    color: "lavender",
  },
  {
    kind: "stems",
    title: "Multitrack stems",
    text: "Separate tracks (vocals, drums, bass...) to mix.",
    icon: "layers",
    color: "mint",
  },
  {
    kind: "daw",
    title: "Existing DAW project",
    text: "Not supported yet. Export stems from your DAW and import them instead.",
    icon: "folder",
    color: "peach",
  },
];

const FORMATS = "WAV, FLAC, MP3, or AIFF";

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function nameFromFile(file: File | undefined): string {
  if (!file) return "";
  return file.name
    .replace(/\.[^.]+$/, "")
    .replace(/[_-]+/g, " ")
    .trim()
    .slice(0, 200);
}

/**
 * New project from audio: create the project, then import the files into its first
 * session ("Main mix"). Originals on disk are copied, never changed.
 */
export function ImportDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const nameId = useId();
  const input = useRef<HTMLInputElement | null>(null);
  const [step, setStep] = useState<Step>({ name: "choose" });
  const [files, setFiles] = useState<File[]>([]);
  const [rejected, setRejected] = useState<string[]>([]);
  const [name, setName] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);

  function reset() {
    setStep({ name: "choose" });
    setFiles([]);
    setRejected([]);
    setName("");
    setNameTouched(false);
    setDragging(false);
    dragDepth.current = 0;
  }

  function close(next: boolean) {
    if (!next && step.name === "importing") return;
    onOpenChange(next);
    if (!next) reset();
  }

  function addFiles(kind: Kind, incoming: File[]) {
    const audio = incoming.filter((file) => isAudioFileName(file.name));
    setRejected(incoming.filter((file) => !isAudioFileName(file.name)).map((file) => file.name));
    const next = kind === "mix" ? audio.slice(0, 1) : [...files, ...audio];
    setFiles(next);
    if (!nameTouched) setName(nameFromFile(next[0]));
  }

  async function runImport(kind: Kind) {
    const trimmed = name.trim();
    if (!trimmed || files.length === 0) return;
    setStep({ name: "importing", kind });
    let project: ProjectDetail | undefined;
    try {
      project = await createProject({ name: trimmed, description: null });
      const session = project.sessions[0];
      if (!session) throw new Error("The new project has no session to import into.");
      const result = await importTracks(project.id, session.id, files);
      setStep({ name: "done", project, result });
    } catch (error) {
      setStep({ name: "failed", kind, message: errorMessage(error), project });
    } finally {
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    }
  }

  const dropHandlers = (kind: Kind) => ({
    onDragEnter: (event: DragEvent) => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      dragDepth.current += 1;
      setDragging(true);
    },
    onDragOver: (event: DragEvent) => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    },
    onDragLeave: () => {
      dragDepth.current = Math.max(0, dragDepth.current - 1);
      if (dragDepth.current === 0) setDragging(false);
    },
    onDrop: (event: DragEvent) => {
      event.preventDefault();
      dragDepth.current = 0;
      setDragging(false);
      addFiles(kind, Array.from(event.dataTransfer.files));
    },
  });

  const title =
    step.name === "done"
      ? "Imported"
      : step.name === "choose"
        ? "Import audio"
        : step.name === "files" || step.name === "importing" || step.name === "failed"
          ? step.kind === "mix"
            ? "Import a stereo mix"
            : "Import multitrack stems"
          : "Import audio";

  return (
    <Dialog
      open={open}
      onOpenChange={close}
      title={title}
      description={
        step.name === "choose"
          ? `Start a new project from audio files. Files are copied into the project; your originals are never changed.`
          : undefined
      }
      size="lg"
    >
      <AnimatePresence mode="wait" initial={false}>
        {step.name === "choose" && (
          <motion.div
            key="choose"
            className="import-options"
            variants={fadeUp}
            initial="hidden"
            animate="visible"
            exit="exit"
          >
            {OPTIONS.map((option) => {
              const disabled = option.kind === "daw";
              return (
                <button
                  key={option.kind}
                  type="button"
                  className="import-option"
                  style={trackStyle(option.color) as CSSProperties}
                  disabled={disabled}
                  aria-describedby={`import-${option.kind}-text`}
                  onClick={() => {
                    if (option.kind !== "daw") setStep({ name: "files", kind: option.kind });
                  }}
                >
                  <span className="import-option-icon">
                    <Icon name={option.icon} size={26} />
                  </span>
                  <span className="import-option-title">{option.title}</span>
                  <span id={`import-${option.kind}-text`} className="import-option-text">
                    {option.text}
                  </span>
                  {disabled && <span className="tag tag-neutral">Not supported yet</span>}
                </button>
              );
            })}
          </motion.div>
        )}

        {(step.name === "files" || step.name === "importing") && (
          <motion.div
            key="files"
            className="stack"
            variants={fadeUp}
            initial="hidden"
            animate="visible"
            exit="exit"
          >
            <div
              className="dropzone"
              data-dragging={dragging || undefined}
              data-lenis-prevent
              style={trackStyle(step.kind === "mix" ? "lavender" : "mint") as CSSProperties}
              {...(step.name === "files" ? dropHandlers(step.kind) : {})}
            >
              <span className="dropzone-icon">
                <Icon name="upload" size={26} active={dragging} />
              </span>
              <p className="dropzone-title">
                {dragging
                  ? "Drop to add"
                  : step.kind === "mix"
                    ? "Drop your mix here"
                    : "Drop your stems here"}
              </p>
              <p className="muted small">{FORMATS}</p>
              <input
                ref={input}
                type="file"
                accept={AUDIO_ACCEPT}
                multiple={step.kind === "stems"}
                hidden
                onChange={(event) => {
                  const chosen = Array.from(event.target.files ?? []);
                  event.target.value = "";
                  if (chosen.length > 0) addFiles(step.kind, chosen);
                }}
              />
              <Button
                size="sm"
                icon="folder-open"
                disabled={step.name === "importing"}
                onClick={() => input.current?.click()}
              >
                Choose {step.kind === "mix" ? "a file" : "files"}
              </Button>
            </div>

            {rejected.length > 0 && (
              <p className="form-error" role="alert">
                Skipped {rejected.join(", ")}: Mixsmith imports {FORMATS}.
              </p>
            )}

            {files.length > 0 && (
              <ul className="file-list" aria-label="Selected files">
                {files.map((file, index) => (
                  <li key={`${file.name}-${index}`} className="file-item">
                    <Icon name="file-audio" size={16} />
                    <span className="file-name">{file.name}</span>
                    <span className="muted small tech">{formatSize(file.size)}</span>
                    {step.name === "files" && (
                      <button
                        type="button"
                        className="file-remove"
                        aria-label={`Remove ${file.name}`}
                        onClick={() => setFiles(files.filter((_, i) => i !== index))}
                      >
                        <Icon name="x" size={14} />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}

            <div className="field">
              <label htmlFor={nameId}>Project name</label>
              <input
                id={nameId}
                value={name}
                maxLength={200}
                disabled={step.name === "importing"}
                placeholder="Song or record title"
                onChange={(event) => {
                  setName(event.target.value);
                  setNameTouched(true);
                }}
              />
            </div>

            {step.name === "importing" ? (
              <div className="import-progress" role="status">
                <AudioLines size={18} />
                <span className="small">
                  Copying and checking {files.length} {files.length === 1 ? "file" : "files"}...
                </span>
                <Progress label="Importing audio" size="sm" />
              </div>
            ) : (
              <div className="row row-between">
                <Button icon="chevron-left" variant="ghost" onClick={reset}>
                  Back
                </Button>
                <Button
                  variant="primary"
                  icon="upload"
                  disabled={files.length === 0 || !name.trim()}
                  onClick={() => void runImport(step.kind)}
                >
                  Create project and import
                </Button>
              </div>
            )}
          </motion.div>
        )}

        {step.name === "failed" && (
          <motion.div
            key="failed"
            className="stack"
            variants={fadeUp}
            initial="hidden"
            animate="visible"
            exit="exit"
          >
            <p className="form-error" role="alert">
              Import failed: {step.message}
            </p>
            {step.project && (
              <p className="muted small">
                The project “{step.project.name}” was created; you can import files into it from the
                studio.
              </p>
            )}
            <div className="row row-between">
              <Button
                variant="ghost"
                icon="chevron-left"
                onClick={() => setStep({ name: "files", kind: step.kind })}
              >
                Back
              </Button>
              {step.project && (
                <Button
                  variant="primary"
                  icon="play"
                  onClick={() => {
                    markOpened(step.project!.id);
                    navigate(`/studio/${step.project!.id}`);
                  }}
                >
                  Open project
                </Button>
              )}
            </div>
          </motion.div>
        )}

        {step.name === "done" && (
          <motion.div
            key="done"
            className="import-done"
            variants={fadeUp}
            initial="hidden"
            animate="visible"
            exit="exit"
          >
            <span className="import-done-icon">
              <Icon name="check-circle" size={30} />
            </span>
            <p className="type-section">
              {step.result.tracks.length} {step.result.tracks.length === 1 ? "track" : "tracks"}{" "}
              imported into “{step.project.name}”
            </p>
            {step.result.warnings.length > 0 && (
              <ul className="import-warnings" aria-label="Import notes">
                {step.result.warnings.map((warning) => (
                  <li key={warning}>
                    <Icon name="alert" size={15} />
                    {warning}
                  </li>
                ))}
              </ul>
            )}
            <Button
              variant="primary"
              size="lg"
              icon="play"
              onClick={() => {
                markOpened(step.project.id);
                navigate(`/studio/${step.project.id}`);
              }}
            >
              Open in studio
            </Button>
          </motion.div>
        )}
      </AnimatePresence>
    </Dialog>
  );
}
