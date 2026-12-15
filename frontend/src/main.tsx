import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import dayjs from "dayjs";
import "dayjs/locale/zh-cn";
import App from "./app/App";
import { l1Api, type UserProfile } from "./shared/api/l1";
import "./styles/theme.css";

// antd 5 默认 en_US：日历星期、分页、空态都会出英文，统一改成中文
dayjs.locale("zh-cn");

const container = document.getElementById("root")!;
const session = container.dataset.session;
delete container.dataset.session;

function render(initialUser: UserProfile | null) {
  createRoot(container).render(
    <StrictMode>
      <ConfigProvider locale={zhCN} theme={{ token: { fontFamily: "var(--wos-font)" } }}>
        <App initialUser={initialUser} />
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
