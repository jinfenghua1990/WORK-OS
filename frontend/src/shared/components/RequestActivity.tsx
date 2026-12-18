import { useEffect, useState } from "react";
import { Spin } from "antd";
import "./request-activity.css";

export function PageLoading({ label = "正在加载数据…" }: { label?: string }) {
  return <div className="wos-page-loading" role="status" aria-live="polite"><Spin size="large"/><span>{label}</span></div>;
}

export function RequestActivity() {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    let pending = 0;
    let timer: number | undefined;
    const start = () => {
      pending++;
      if (pending === 1) timer = window.setTimeout(() => setVisible(true), 250);
    };
    const end = () => {
      pending = Math.max(0, pending - 1);
      if (!pending) {
        window.clearTimeout(timer);
        setVisible(false);
      }
    };
    window.addEventListener("workos:request-start", start);
    window.addEventListener("workos:request-end", end);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("workos:request-start", start);
      window.removeEventListener("workos:request-end", end);
    };
  }, []);
  return visible ? <div className="wos-request-activity" role="status" aria-label="正在加载"><i/></div> : null;
}
