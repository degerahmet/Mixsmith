import { masteringUrl } from "../../api/mastering";
import type { Mastering, MasteringCandidate } from "../../api/masteringTypes";
import { formatDb } from "../../audio/format";
import { EmptyState } from "../Status";
import { Icon } from "../ui/Icon";
import { CHECK_ICONS, CHECK_LABELS } from "./compare";

/** The technical evaluation of one master: what was checked, measured, and done. */
export function ReportPanel({
  projectId,
  item,
  candidate,
}: {
  projectId: string;
  item: Mastering;
  candidate: MasteringCandidate | null;
}) {
  const warnings = item.source_analysis?.warnings ?? [];
  return (
    <div className="mw-report">
      {warnings.length > 0 && (
        <section className="mw-section">
          <h3 className="section-label">About the original</h3>
          <ul className="mw-notes">
            {warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </section>
      )}
      {!candidate?.evaluation ? (
        <EmptyState title="No report yet" icon="check-circle">
          <p className="muted small">Render a master to check it against its targets.</p>
        </EmptyState>
      ) : (
        <>
          <section className="mw-section">
            <h3 className="mw-check" data-status={candidate.evaluation.status}>
              <Icon name={CHECK_ICONS[candidate.evaluation.status]} size={16} />
              {candidate.name}: {CHECK_LABELS[candidate.evaluation.status].toLowerCase()}
            </h3>
            <p className="mw-explanation">{candidate.explanation}</p>
            <ul className="mw-findings">
              {candidate.evaluation.findings.map((finding) => (
                <li key={finding.check} className="mw-check" data-status={finding.status}>
                  <Icon name={CHECK_ICONS[finding.status]} size={14} />
                  <span>
                    <span className="visually-hidden">{finding.status}: </span>
                    {finding.message}
                  </span>
                </li>
              ))}
            </ul>
          </section>
          {candidate.loudness && (
            <section className="mw-section">
              <h3 className="section-label">Loudness control</h3>
              <p>{candidate.loudness.message}</p>
              {candidate.loudness.steps.length > 0 && (
                <table className="ms-table">
                  <thead>
                    <tr>
                      <th scope="col">Pass</th>
                      <th scope="col">Limiter drive</th>
                      <th scope="col">Loudness</th>
                      <th scope="col">True peak</th>
                      <th scope="col">Limiting</th>
                    </tr>
                  </thead>
                  <tbody>
                    {candidate.loudness.steps.map((step) => (
                      <tr key={step.iteration}>
                        <th scope="row">{step.iteration}</th>
                        <td className="tech">{formatDb(step.limiter_input_gain_db)}</td>
                        <td className="tech">
                          {step.integrated_lufs === null
                            ? "n/a"
                            : `${step.integrated_lufs.toFixed(1)} LUFS`}
                        </td>
                        <td className="tech">{formatDb(step.true_peak_dbtp, "dBTP")}</td>
                        <td className="tech">{step.limiter_reduction_db.toFixed(1)} dB</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>
          )}
          <a
            className="btn btn-secondary btn-sm"
            href={masteringUrl.report(projectId, candidate.id)}
            download={`mastering-report-${candidate.id.slice(0, 8)}.json`}
          >
            <Icon name="download" size={15} />
            Download report (JSON)
          </a>
          <p className="panel-hint">
            These checks cover technical problems only. Whether the master sounds good is for your
            ears to decide.
          </p>
        </>
      )}
    </div>
  );
}
