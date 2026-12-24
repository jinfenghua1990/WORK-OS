import { ConfigProvider } from "antd";
import { createContext, useCallback, useContext, useRef, type ReactNode } from "react";

const TabActivityContext = createContext(true);

export function useTabActive(): boolean {
  return useContext(TabActivityContext);
}

/** Keep a page mounted while hiding its inline overlays when the tab is inactive. */
export function TabActivity({ active, children }: { active: boolean; children: ReactNode }) {
  const panel = useRef<HTMLDivElement>(null);
  const getPopupContainer = useCallback((trigger?: HTMLElement) => {
    // Select/dropdown positioning keeps its usual body container. Modal and
    // Drawer supply no trigger (or document.body), so keep those in the tab.
    if (trigger && trigger !== document.body) return document.body;
    return panel.current ?? document.body;
  }, []);
  return (
    <TabActivityContext.Provider value={active}>
      <div ref={panel} hidden={!active} aria-hidden={!active} style={active ? undefined : { display: "none" }}>
        <ConfigProvider getPopupContainer={getPopupContainer}>{children}</ConfigProvider>
      </div>
    </TabActivityContext.Provider>
  );
}
