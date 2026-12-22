import { Link, NavLink, Outlet, useMatch } from "react-router";

export function Layout() {
  // The studio fills the window and brings its own toolbar and <main>.
  const inStudio = useMatch("/studio/:projectId") !== null;

  return (
    <>
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      {inStudio ? (
        <Outlet />
      ) : (
        <>
          <header className="header">
            <div className="container header-inner">
              <Link to="/projects" className="brand">
                Mixsmith
              </Link>
              <nav className="nav" aria-label="Main">
                <NavLink to="/projects" className="nav-link">
                  Projects
                </NavLink>
                <NavLink to="/settings" className="nav-link">
                  Settings
                </NavLink>
              </nav>
            </div>
          </header>
          <main id="main" className="container main" tabIndex={-1}>
            <Outlet />
          </main>
        </>
      )}
    </>
  );
}
