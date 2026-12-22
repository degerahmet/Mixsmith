import { ButtonLink } from "../components/ui/Button";
import { Icon } from "../components/ui/Icon";

export function NotFoundPage() {
  return (
    <section className="not-found" aria-labelledby="not-found-heading">
      <title>Page not found | Mixsmith</title>
      <span className="not-found-icon" aria-hidden="true">
        <Icon name="headphones" size={32} />
      </span>
      <p className="eyebrow">404</p>
      <h1 id="not-found-heading" className="type-title">
        This page is off the record
      </h1>
      <p className="muted">The page you are looking for does not exist or has moved.</p>
      <ButtonLink to="/projects" variant="primary" icon="disc">
        Back to projects
      </ButtonLink>
    </section>
  );
}
