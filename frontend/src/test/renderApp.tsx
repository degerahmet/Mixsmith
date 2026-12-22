import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import { App } from "../App";
import { PlaybackContext, PlaybackController } from "../audio/playback";
import { ToastProvider } from "../components/ui/Toast";
import { TooltipProvider } from "../components/ui/Tooltip";
import { PreferencesProvider } from "../design/preferences";

/** The whole app, opened in the test project's studio. */
export function renderStudio(projectId: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const playback = new PlaybackController();
  const view = render(
    <QueryClientProvider client={queryClient}>
      <PreferencesProvider>
        <PlaybackContext value={playback}>
          <TooltipProvider>
            <ToastProvider>
              <MemoryRouter initialEntries={[`/studio/${projectId}`]}>
                <App />
              </MemoryRouter>
            </ToastProvider>
          </TooltipProvider>
        </PlaybackContext>
      </PreferencesProvider>
    </QueryClientProvider>,
  );
  return { ...view, playback };
}
