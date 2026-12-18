import { RequestActivity } from "./shared/components/RequestActivity";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import dayjs from "dayjs";
import "dayjs/locale/zh-cn";
import App, { PageBoundary } from "./app/App";
import { l1Api, type UserProfile } from "./shared/api/l1";
import "./styles/generated-fonts/fonts.css";
import "./styles/design-tokens.css";
import "./styles/theme.css";
import "./styles/ui-standard.css";

// antd 5 默认 en_US：日历星期、分页、空态都会出英文，统一改成中文
dayjs.locale("zh-cn");

const container = document.getElementById("root")!;
const session = container.dataset.session;
delete container.dataset.session;

function render(initialUser: UserProfile | null) {
  createRoot(container).render(
    <StrictMode>
      <ConfigProvider locale={zhCN} theme={{
        token: { fontFamily: "var(--wos-font)", fontSize: 13, fontSizeSM: 12, fontSizeLG: 16, controlHeight: 32, borderRadius: 6, colorPrimary: "#2563eb", colorSuccess: "#047857", colorWarning: "#c2410c", colorError: "#dc2626", colorInfo: "#2563eb", colorText: "#0f172a" },
        components: { Table: { fontSize: 13, headerBg: "#e8eef7", headerColor: "#0f172a", headerBorderRadius: 0, cellPaddingBlock: 6, cellPaddingInline: 10, rowSelectedBg: "#dbeafe", rowHoverBg: "#eff6ff" }, Modal: { titleFontSize: 16 }, Tabs: { titleFontSize: 13 }, Button: { fontWeight: 500 } }
      }}>
        <PageBoundary>
          <RequestActivity />
          <App initialUser={initialUser} />
        </PageBoundary>
      </ConfigProvider>
    </StrictMode>,
  );
}

if (session === undefined) {
  // Only the standalone Vite dev server serves HTML without a session snapshot.
  void l1Api.me().then(render, () => render(null));
} else {
  try {
    render(JSON.parse(session));
  } catch {
    render(null);
  }
}
