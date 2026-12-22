import { useAnswerPreference, usePreferences } from "../../hooks/useAssistant";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";

/** Asks before the assistant remembers something the user said about their taste. */
export function PreferencePrompt({ projectId }: { projectId: string }) {
  const preferences = usePreferences(projectId);
  const answer = useAnswerPreference(projectId);
  const proposal = preferences.data?.find((item) => item.status === "proposed");
  if (!proposal) return null;
  const reply = (choice: "project" | "global" | "no") =>
    answer.mutate({ id: proposal.id, answer: choice });
  return (
    <section className="ai-banner ai-preference" aria-label="Remember a preference">
      <Icon name="heart" size={16} />
      <div>
        <p>Remember this for later messages? &ldquo;{proposal.text}&rdquo;</p>
        <div className="ai-preview-actions">
          <Button size="sm" disabled={answer.isPending} onClick={() => reply("project")}>
            In this project
          </Button>
          <Button size="sm" disabled={answer.isPending} onClick={() => reply("global")}>
            In all projects
          </Button>
          <Button size="sm" variant="ghost" disabled={answer.isPending} onClick={() => reply("no")}>
            Don&apos;t remember
          </Button>
        </div>
      </div>
    </section>
  );
}
