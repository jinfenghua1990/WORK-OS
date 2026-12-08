import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { LayoutShell } from "@/app/LayoutShell";
import { ALL_NAV_ITEMS } from "@/app/navigation";
import { StagePlaceholderPage } from "@/modules/system/StagePlaceholderPage";
import { SystemStatusPage } from "@/modules/system/SystemStatusPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route element={<LayoutShell />}>
            {ALL_NAV_ITEMS.map((item) => (
              <Route
                key={item.path}
                path={item.path}
                element={
                  item.isSystemHome ? (
                    <SystemStatusPage />
                  ) : (
                    <StagePlaceholderPage
                      label={item.label}
                      layer={item.layer}
                      stageCode={item.stageCode}
                      columns={item.columns}
                    />
                  )
                }
              />
            ))}
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
