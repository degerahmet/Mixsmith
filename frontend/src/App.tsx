import { lazy, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router";

import { Layout } from "./components/Layout";
import { Loading } from "./components/Status";
import { NotFoundPage } from "./pages/NotFoundPage";
import { ProjectsPage } from "./pages/ProjectsPage";
import { SettingsPage } from "./pages/SettingsPage";

// The studio (WaveSurfer, Web Audio, effects) loads on demand to keep the first page light.
const StudioPage = lazy(() =>
  import("./pages/StudioPage").then((m) => ({ default: m.StudioPage })),
);

// Mastering (A/B, measurements, master bus) also loads on demand.
const MasteringPage = lazy(() =>
  import("./pages/MasteringPage").then((m) => ({ default: m.MasteringPage })),
);

// The design system playground exists only in development builds.
const DesignSystemPage = import.meta.env.DEV
  ? lazy(() => import("./pages/DesignSystemPage").then((m) => ({ default: m.DesignSystemPage })))
  : null;

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Navigate to="/projects" replace />} />
        <Route path="projects" element={<ProjectsPage />} />
        {/* The studio always works on one project; without one, pick it from the list. */}
        <Route path="studio" element={<Navigate to="/projects" replace />} />
        <Route
          path="studio/:projectId"
          element={
            <Suspense fallback={<Loading label="Opening the studio" />}>
              <StudioPage />
            </Suspense>
          }
        />
        <Route
          path="studio/:projectId/master"
          element={
            <Suspense fallback={<Loading label="Opening mastering" />}>
              <MasteringPage />
            </Suspense>
          }
        />
        <Route path="settings" element={<SettingsPage />} />
        {DesignSystemPage && (
          <Route
            path="design"
            element={
              <Suspense fallback={<Loading label="Loading the design system" />}>
                <DesignSystemPage />
              </Suspense>
            }
          />
        )}
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
