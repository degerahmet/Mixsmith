import { Link } from "react-router";

export function NotFoundPage() {
  return (
    <section className="card narrow-card">
      <title>Page not found | Mixsmith</title>
      <h1>Page not found</h1>
      <p className="muted">The page you are looking for does not exist or has moved.</p>
      <Link to="/projects" className="btn btn-primary">
        Go to projects
      </Link>
    </section>
  );
}
