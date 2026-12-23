import { useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import { type CSSProperties, type DragEvent, useId, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { AUDIO_ACCEPT, isAudioFileName } from "../../api/audio";
import { errorMessage } from "../../api/client";
import {
  addImportFiles,
  type ChosenFile,
  commitImport,
  discardImport,
  inspectImport,
  isImportable,
  isProjectFile,
  PROJECT_ACCEPT,
  relinkImport,
} from "../../api/imports";
import type { ImportInspection, ImportResult } from "../../api/types";
import { fadeUp } from "../../design/motion";
import { trackStyle, type TrackColor } from "../../design/trackColors";
import { prefillAssistant } from "../../hooks/useAssistant";
import { Button } from "../ui/Button";
import { Dialog } from "../ui/Dialog";
import { AudioLines, Progress } from "../ui/Feedback";
import { Icon, type IconName } from "../ui/Icon";
import { fromDrop, fromPicker } from "./chosenFiles";
import { ImportReportView } from "./ImportReportView";
import { ImportReview } from "./ImportReview";
import { markOpened } from "./recent";

type Mode = "mix" | "stems" | "project";
type Step =
  | { name: "choose" }
  | { name: "files"; error?: string }
  | { name: "working"; text: string }
  | { name: "review"; inspection: ImportInspection; error?: string }
  | { name: "done"; projectName: string; result: ImportResult };

interface ModeInfo {
  mode: Mode;
  title: string;
  text: string;
  icon: IconName;
  color: TrackColor;
  dialogTitle: string;
  drop: string;
  formats: string;
  accept: string;
}

const FORMATS = "WAV, FLAC, MP3, or AIFF";

const MODES: ModeInfo[] = [
  {
    mode: "mix",
    title: "Stereo mix",
    text: "One finished mix to analyze and master.",
    icon: "disc",
    color: "lavender",
    dialogTitle: "Import a stereo mix",
    drop: "Drop your mix here",
    formats: FORMATS,
    accept: AUDIO_ACCEPT,
  },
  {
    mode: "stems",
    title: "Multitrack stems",
    text: "Separate tracks (vocals, drums, bass...) to mix.",
    icon: "layers",
    color: "mint",
    dialogTitle: "Import multitrack stems",
    drop: "Drop your stems, a folder, or a ZIP here",
    formats: `${FORMATS}, or a ZIP of them`,
    accept: `${AUDIO_ACCEPT},.zip`,
  },
  {
    mode: "project",
    title: "Existing DAW project",
    text: "REAPER, DAWproject, or Ableton Live, with its audio files.",
    icon: "folder",
    color: "peach",
    dialogTitle: "Import a DAW project",
    drop: "Drop the project folder or a ZIP here",
    formats: "REAPER (.rpp), DAWproject (.dawproject), or Ableton Live (.als)",
    accept: `${PROJECT_ACCEPT},.zip,${AUDIO_ACCEPT}`,
  },
];

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/** What the assistant is asked after an import. The user reads it and sends it, or not. */
const REVIEW_PROMPT =
  "Review this session before I change anything: measure it and tell me what stands out in " +
  "balance, spectrum, dynamics, and stereo image. Do not change any settings yet.";

/**
 * New project from audio files or a DAW project, in three steps: choose, look at what will
 * be imported, confirm. Files are copied first, so originals on disk are never opened for
 * writing, and nothing is created before the user confirms.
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
  const fileInput = useRef<HTMLInputElement | null>(null);
  const folderInput = useRef<HTMLInputElement | null>(null);
  const missingInput = useRef<HTMLInputElement | null>(null);
  const [step, setStep] = useState<Step>({ name: "choose" });
  const [mode, setMode] = useState<Mode>("mix");
  const [files, setFiles] = useState<ChosenFile[]>([]);
  const [skipped, setSkipped] = useState<string[]>([]);
  const [relink, setRelink] = useState<Record<string, string>>({});
  const [name, setName] = useState("");
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);
  const info = MODES.find((item) => item.mode === mode)!;
  const busy = step.name === "working";

  function reset() {
    if (step.name === "review") void discardImport(step.inspection.id).catch(() => undefined);
    setStep({ name: "choose" });
    setFiles([]);
    setSkipped([]);
    setRelink({});
    setName("");
    setDragging(false);
    dragDepth.current = 0;
  }

  function close(next: boolean) {
    if (!next && busy) return;
    onOpenChange(next);
    if (!next) reset();
  }

  function addFiles(incoming: ChosenFile[]) {
    const usable = (path: string) =>
      mode === "mix" ? isAudioFileName(path) : isImportable(path) && allowed(path);
    const allowed = (path: string) => mode === "project" || !isProjectFile(path);
    const good = incoming.filter((item) => usable(item.path));
    setSkipped(incoming.filter((item) => !usable(item.path)).map((item) => item.path));
    const known = new Map((mode === "mix" ? [] : files).map((item) => [item.path, item]));
    for (const item of good) known.set(item.path, item);
    setFiles(mode === "mix" ? good.slice(0, 1) : [...known.values()]);
    setStep({ name: "files" });
  }

  async function inspect() {
    setStep({ name: "working", text: "Copying and checking the files..." });
    try {
      const inspection = await inspectImport(files);
      setName(inspection.suggested_name);
      setRelink({});
      setStep({ name: "review", inspection });
    } catch (error) {
      setStep({ name: "files", error: errorMessage(error) });
    }
  }

  async function lookAgain(
    inspection: ImportInspection,
    text: string,
    run: () => Promise<ImportInspection>,
  ) {
    setStep({ name: "working", text });
    try {
      setStep({ name: "review", inspection: await run() });
    } catch (error) {
      setStep({ name: "review", inspection, error: errorMessage(error) });
    }
  }

  function addMissing(inspection: ImportInspection, chosen: ChosenFile[]) {
    const audio = chosen.filter((item) => isAudioFileName(item.path));
    if (audio.length === 0) return;
    void lookAgain(inspection, "Looking for the missing audio...", async () => {
      const next = await addImportFiles(inspection.id, audio);
      return Object.keys(relink).length > 0 ? relinkImport(inspection.id, relink) : next;
    });
  }

  function choose(inspection: ImportInspection, reference: string, path: string) {
    const next = { ...relink };
    if (path) next[reference] = path;
    else delete next[reference];
    setRelink(next);
    void lookAgain(inspection, "Checking your choice...", () => relinkImport(inspection.id, next));
  }

  async function confirm(inspection: ImportInspection) {
    const projectName = name.trim();
    setStep({ name: "working", text: "Creating the project..." });
    try {
      const result = await commitImport(inspection.id, {
        name: projectName,
        relink,
        allow_missing: inspection.missing.length > 0,
      });
      setStep({ name: "done", projectName, result });
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    } catch (error) {
      setStep({ name: "review", inspection, error: errorMessage(error) });
    }
  }

  function openProject(projectId: string, page: "studio" | "master" | "review") {
    markOpened(projectId);
    if (page === "review") prefillAssistant(projectId, REVIEW_PROMPT);
    navigate(`/studio/${projectId}${page === "master" ? "/master" : ""}`);
  }

  const dropHandlers = {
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
      fromDrop(event.dataTransfer).then(addFiles, () =>
        setStep({ name: "files", error: "The dropped files could not be read." }),
      );
    },
  };

  const screen = { variants: fadeUp, initial: "hidden", animate: "visible", exit: "exit" } as const;
  const title =
    step.name === "choose" ? "Import audio" : step.name === "done" ? "Imported" : info.dialogTitle;
  const size = files.reduce((sum, item) => sum + item.file.size, 0);

  return (
    <Dialog
      open={open}
      onOpenChange={close}
      title={title}
      description={
        step.name === "choose"
          ? "Start a new project from audio files. Files are copied into the project; your originals are never changed."
          : step.name === "review"
            ? "This is what the new project will hold. Nothing is created until you confirm."
            : undefined
      }
      size="lg"
    >
      <AnimatePresence mode="wait" initial={false}>
        {step.name === "choose" && (
          <motion.div key="choose" className="import-options" {...screen}>
            {MODES.map((option) => (
              <button
                key={option.mode}
                type="button"
                className="import-option"
                style={trackStyle(option.color) as CSSProperties}
                aria-describedby={`import-${option.mode}-text`}
                onClick={() => {
                  setMode(option.mode);
                  setStep({ name: "files" });
                }}
              >
                <span className="import-option-icon">
                  <Icon name={option.icon} size={26} />
                </span>
                <span className="import-option-title">{option.title}</span>
                <span id={`import-${option.mode}-text`} className="import-option-text">
                  {option.text}
                </span>
              </button>
            ))}
          </motion.div>
        )}

        {step.name === "files" && (
          <motion.div key="files" className="stack" {...screen}>
            <div
              className="dropzone"
              data-dragging={dragging || undefined}
              style={trackStyle(info.color) as CSSProperties}
              {...dropHandlers}
            >
              <span className="dropzone-icon">
                <Icon name="upload" size={26} active={dragging} />
              </span>
              <p className="dropzone-title">{dragging ? "Drop to add" : info.drop}</p>
              <p className="muted small">{info.formats}</p>
              <input
                ref={fileInput}
                type="file"
                aria-label="Files to import"
                accept={info.accept}
                multiple={mode !== "mix"}
                hidden
                onChange={(event) => {
                  const chosen = fromPicker(event.target.files);
                  event.target.value = "";
                  if (chosen.length > 0) addFiles(chosen);
                }}
              />
              <input
                ref={folderInput}
                type="file"
                aria-label="Folder to import"
                webkitdirectory=""
                hidden
                onChange={(event) => {
                  const chosen = fromPicker(event.target.files);
                  event.target.value = "";
                  if (chosen.length > 0) addFiles(chosen);
                }}
              />
              <div className="row">
                <Button size="sm" icon="file-audio" onClick={() => fileInput.current?.click()}>
                  Choose {mode === "mix" ? "a file" : "files"}
                </Button>
                {mode !== "mix" && (
                  <Button size="sm" icon="folder-open" onClick={() => folderInput.current?.click()}>
                    Choose a folder
                  </Button>
                )}
              </div>
            </div>

            {mode === "project" && (
              <p className="muted small">
                Choose the whole project folder, so that its audio comes along. Clips, levels, pan,
                mute, solo, and groups are read. Plugins, automation, and MIDI are not: you see a
                list of them before you import. For any other program, export stems.
              </p>
            )}

            {skipped.length > 0 && (
              <p className={files.length > 0 ? "muted small" : "form-error"} role="status">
                {skipped.length <= 3
                  ? `Skipped ${skipped.join(", ")}.`
                  : `Skipped ${skipped.length} files that are not needed.`}
                {files.length === 0 && ` This import reads ${info.formats}.`}
              </p>
            )}

            {files.length > 0 && (
              <>
                <ul className="file-list" aria-label="Selected files">
                  {files.map(({ path, file }) => (
                    <li key={path} className="file-item">
                      <Icon name={isProjectFile(path) ? "folder" : "file-audio"} size={16} />
                      <span className="file-name" title={path}>
                        {path}
                      </span>
                      <span className="muted small tech">{formatSize(file.size)}</span>
                      <button
                        type="button"
                        className="file-remove"
                        aria-label={`Remove ${path}`}
                        onClick={() => setFiles(files.filter((item) => item.path !== path))}
                      >
                        <Icon name="x" size={14} />
                      </button>
                    </li>
                  ))}
                </ul>
                {files.length > 1 && (
                  <p className="muted small">
                    {files.length} files, {formatSize(size)}
                  </p>
                )}
              </>
            )}

            {step.error && (
              <p className="form-error" role="alert">
                {step.error}
              </p>
            )}

            <div className="row row-between">
              <Button icon="chevron-left" variant="ghost" onClick={reset}>
                Back
              </Button>
              <Button
                variant="primary"
                icon="search"
                disabled={files.length === 0}
                onClick={() => void inspect()}
              >
                Check {files.length > 1 ? "the files" : "the file"}
              </Button>
            </div>
          </motion.div>
        )}

        {step.name === "working" && (
          <motion.div key="working" className="import-progress" role="status" {...screen}>
            <AudioLines size={18} />
            <span className="small">{step.text}</span>
            <Progress label={step.text} size="sm" />
          </motion.div>
        )}

        {step.name === "review" && (
          <motion.div key="review" className="stack" {...screen}>
            <ImportReview
              inspection={step.inspection}
              relink={relink}
              onRelink={(reference, path) => choose(step.inspection, reference, path)}
            />
            {step.inspection.missing.length > 0 && (
              <>
                <input
                  ref={missingInput}
                  type="file"
                  aria-label="Missing audio files"
                  accept={AUDIO_ACCEPT}
                  multiple
                  hidden
                  onChange={(event) => {
                    const chosen = fromPicker(event.target.files);
                    event.target.value = "";
                    addMissing(step.inspection, chosen);
                  }}
                />
                <Button size="sm" icon="plus" onClick={() => missingInput.current?.click()}>
                  Add missing audio
                </Button>
              </>
            )}
            {!step.inspection.ready && (
              <p className="form-error" role="alert">
                No track has audio yet. Add the missing files, or export stems from your program and
                import those.
              </p>
            )}
            <div className="field">
              <label htmlFor={nameId}>Project name</label>
              <input
                id={nameId}
                value={name}
                maxLength={200}
                placeholder="Song or record title"
                onChange={(event) => setName(event.target.value)}
              />
            </div>
            {step.error && (
              <p className="form-error" role="alert">
                {step.error}
              </p>
            )}
            <div className="row row-between">
              <Button
                icon="chevron-left"
                variant="ghost"
                onClick={() => {
                  void discardImport(step.inspection.id).catch(() => undefined);
                  setStep({ name: "files" });
                }}
              >
                Back
              </Button>
              <Button
                variant="primary"
                icon="upload"
                disabled={!step.inspection.ready || !name.trim()}
                onClick={() => void confirm(step.inspection)}
              >
                {step.inspection.missing.length > 0
                  ? "Import without missing audio"
                  : "Create project"}
              </Button>
            </div>
          </motion.div>
        )}

        {step.name === "done" && (
          <motion.div key="done" className="import-done" {...screen}>
            <span className="import-done-icon">
              <Icon name="check-circle" size={30} />
            </span>
            <p className="type-section">
              {step.result.track_count} {step.result.track_count === 1 ? "track" : "tracks"}{" "}
              imported into “{step.projectName}”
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
            {step.result.report.kind === "project" && (
              <ImportReportView findings={step.result.report.findings} />
            )}
            <Button
              variant="primary"
              size="lg"
              icon="play"
              onClick={() => openProject(step.result.project_id, "studio")}
            >
              Open in studio
            </Button>
            <div className="row">
              <Button
                size="sm"
                icon="sparkles"
                onClick={() => openProject(step.result.project_id, "review")}
              >
                Ask the assistant to review it
              </Button>
              <Button
                size="sm"
                icon="disc"
                onClick={() => openProject(step.result.project_id, "master")}
              >
                Master it as it is
              </Button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </Dialog>
  );
}
