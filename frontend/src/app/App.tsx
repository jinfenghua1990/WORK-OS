import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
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
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          borderRadius: 6,
          fontSize: 13,
        },
      }}
    >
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
                        layer={item.layer}
                        stageLabel={item.stageLabel}
                        title={item.title}
                        description={item.description}
                        boundaries={item.boundaries}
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
    </ConfigProvider>
  );
}
