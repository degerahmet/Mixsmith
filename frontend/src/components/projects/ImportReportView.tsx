import type { ImportFinding } from "../../api/types";
import { Icon, type IconName } from "../ui/Icon";

const GROUPS: { level: ImportFinding["level"]; title: string; icon: IconName }[] = [
  { level: "lost", title: "Not carried over", icon: "alert" },
  { level: "changed", title: "Works differently", icon: "info" },
  { level: "kept", title: "Carried over", icon: "check-circle" },
];

/** What an import keeps, changes, and leaves behind. */
export function ImportReportView({ findings }: { findings: ImportFinding[] }) {
  const groups = GROUPS.map((group) => ({
    ...group,
    items: findings.filter((finding) => finding.level === group.level),
  })).filter((group) => group.items.length > 0);
  if (groups.length === 0) return null;
  return (
    <div className="import-report">
      {groups.map(({ level, title, icon, items }) => (
        <details key={level} data-level={level} open={level === "lost" && items.length <= 8}>
          <summary>
            <Icon name={icon} size={15} />
            {title}
            <span className="muted tech">{items.length}</span>
          </summary>
          <ul>
            {items.map((finding) => (
              <li key={`${finding.track}:${finding.message}`}>
                {finding.track && <strong>{finding.track}: </strong>}
                {finding.message}
              </li>
            ))}
          </ul>
        </details>
      ))}
    </div>
  );
}
