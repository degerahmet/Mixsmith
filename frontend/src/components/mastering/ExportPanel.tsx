import { useState } from "react";

import { masteringUrl } from "../../api/mastering";
import type {
  Mastering,
  MasteringCandidate,
  MasterExport,
  MasterExportInput,
  MasterFormat,
} from "../../api/masteringTypes";
import type { MasteringJob } from "../../hooks/useMastering";
import { isActiveJob } from "../../hooks/useMastering";
import { InputField, SelectField } from "../FormField";
import { EmptyState } from "../Status";
import { Button } from "../ui/Button";
import { Checkbox } from "../ui/Controls";
import { Progress } from "../ui/Feedback";
import { Icon } from "../ui/Icon";

const RATES = [44_100, 48_000, 88_200, 96_000];

function sizeLabel(bytes: number): string {
  return bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.ceil(bytes / 1e3)} kB`;
}

function formatLabel(row: MasterExport): string {
  const depth = row.bit_depth
    ? `, ${row.bit_depth}-bit${row.bit_depth === 32 ? " float" : ""}`
    : "";
  return `${row.format.toUpperCase()}, ${row.sample_rate / 1000} kHz${depth}`;
}

/** Write the shown master to a delivery file, and every file written so far. */
export function ExportPanel({
  projectId,
  item,
  candidate,
  pending,
  onJob,
}: {
  projectId: string;
  item: Mastering;
  candidate: MasteringCandidate | null;
  pending: boolean;
  onJob: (job: MasteringJob) => void;
}) {
  const [format, setFormat] = useState<MasterFormat>("wav");
  const [rate, setRate] = useState("");
  const [depth, setDepth] = useState("24");
  const [text, setText] = useState({ file_name: "", title: "", artist: "", album: "" });
  const [acceptStale, setAcceptStale] = useState(false);
  const usable = candidate?.status === "done" && candidate.duration_seconds === null;
  const history = item.candidates
    .flatMap((c) => c.exports.map((row) => ({ row, master: c.name })))
    .sort((a, b) => b.row.created_at.localeCompare(a.row.created_at));
  const depths = format === "wav" ? ["16", "24", "32"] : ["16", "24"];

  function submit() {
    if (!candidate) return;
    const input: MasterExportInput = { format, accept_stale: acceptStale };
    if (rate) input.sample_rate = Number(rate);
    if (format !== "mp3") input.bit_depth = Number(depth);
    for (const [key, value] of Object.entries(text)) {
      if (value.trim()) input[key as keyof typeof text] = value.trim();
    }
    onJob({ kind: "export", candidateId: candidate.id, input });
  }

  const field = (key: keyof typeof text, label: string) => (
    <InputField
      label={label}
      value={text[key]}
      maxLength={200}
      onChange={(event) => setText({ ...text, [key]: event.target.value })}
    />
  );

  return (
    <div className="mw-export">
      {!usable ? (
        <EmptyState title="Nothing to export yet" icon="download">
          <p className="muted small">
            {candidate?.status === "done"
              ? "This is a preview of one part. Render the full master first."
              : "Render a full master first."}
          </p>
        </EmptyState>
      ) : (
        <form
          className="mw-section"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <p>
            Exporting <strong>{candidate.name}</strong>
            {candidate.outdated && ", rendered with older settings than the chain shows"}.
          </p>
          <SelectField
            label="Format"
            value={format}
            options={[
              { value: "wav", label: "WAV" },
              { value: "flac", label: "FLAC (lossless, smaller)" },
              { value: "mp3", label: "MP3 (lossy)" },
            ]}
            hint={
              format === "mp3"
                ? "Lossy encoding can raise peaks. The finished file is measured, and you are warned if it goes over the ceiling."
                : undefined
            }
            onChange={(event) => {
              setFormat(event.target.value as MasterFormat);
              if (event.target.value !== "wav" && depth === "32") setDepth("24");
            }}
          />
          <SelectField
            label="Sample rate"
            value={rate}
            options={[
              {
                value: "",
                label: `Same as the source (${(item.source_info?.sample_rate ?? 0) / 1000} kHz)`,
              },
              ...RATES.filter((r) => format !== "mp3" || r <= 48_000).map((r) => ({
                value: String(r),
                label: `${r / 1000} kHz`,
              })),
            ]}
            onChange={(event) => setRate(event.target.value)}
          />
          {format !== "mp3" && (
            <SelectField
              label="Bit depth"
              value={depth}
              options={depths.map((d) => ({
                value: d,
                label: d === "32" ? "32-bit float" : `${d}-bit`,
              }))}
              hint={depth === "16" ? "Dither is added once, at this last step." : undefined}
              onChange={(event) => setDepth(event.target.value)}
            />
          )}
          {field("file_name", "File name (optional)")}
          {field("title", "Title (optional)")}
          {field("artist", "Artist (optional)")}
          {field("album", "Album (optional)")}
          {item.stale && (
            <Checkbox
              label="The mix changed since this master. Export the older version anyway."
              checked={acceptStale}
              onCheckedChange={setAcceptStale}
            />
          )}
          <Button
            type="submit"
            variant="primary"
            icon="download"
            loading={pending}
            disabled={item.stale !== null && !acceptStale}
          >
            Export master
          </Button>
        </form>
      )}
      {history.length > 0 && (
        <section className="mw-section">
          <h3 className="section-label">Exported files</h3>
          <ul className="mw-list">
            {history.map(({ row, master }) => (
              <li key={row.id} className="mw-master">
                <span className="mw-master-name">{row.file_name}</span>
                <span className="mw-master-meta">
                  {master} · {formatLabel(row)}
                </span>
                {isActiveJob(row.status) && (
                  <div className="mw-progress">
                    <Progress label={`Exporting ${row.file_name}`} size="sm" />
                    <span className="mw-master-meta">{row.stage ?? "Waiting"}</span>
                  </div>
                )}
                {row.verification && (
                  <span className="mw-check" data-status="passed">
                    <Icon name="check-circle" size={14} />
                    <span>
                      Read back and measured:{" "}
                      <span className="tech">
                        {row.verification.integrated_lufs?.toFixed(1) ?? "n/a"} LUFS,{" "}
                        {row.verification.true_peak_dbtp.toFixed(1)} dBTP,{" "}
                        {sizeLabel(row.verification.file_size)}
                      </span>
                    </span>
                  </span>
                )}
                {row.warnings.map((warning) => (
                  <span key={warning} className="mw-check" data-status="warning">
                    <Icon name="alert" size={14} />
                    <span>{warning}</span>
                  </span>
                ))}
                {row.error && (
                  <p className="ms-error small" role="alert">
                    {row.error}
                  </p>
                )}
                {row.status === "cancelled" && <span className="mw-master-meta">Cancelled</span>}
                <div className="mw-row">
                  {isActiveJob(row.status) && (
                    <Button
                      size="sm"
                      variant="ghost"
                      icon="x"
                      onClick={() => onJob({ kind: "cancel-export", exportId: row.id })}
                    >
                      Cancel
                    </Button>
                  )}
                  {row.status === "done" && (
                    <a
                      className="btn btn-soft btn-sm"
                      href={masteringUrl.export(projectId, row.id)}
                      download={row.file_name}
                    >
                      <Icon name="download" size={15} />
                      Download
                    </a>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
