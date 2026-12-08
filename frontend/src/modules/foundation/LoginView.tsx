import { LockOutlined, SafetyCertificateOutlined, UserOutlined } from "@ant-design/icons";
import { useState, type FormEvent } from "react";
import { l1Api, type UserProfile } from "../../shared/api/l1";

const DEV_ACCOUNTS = [
  { username: "jinfenghua", label: "金丰华 · 所有者(owner)" },
  { username: "limin", label: "李敏 · 财务复核岗(finance_approver)" },
  { username: "chenhang", label: "陈航 · 财务制单岗(finance_clerk)" },
  { username: "linyue", label: "林悦 · 业务运营岗(ops_clerk)" },
  { username: "shenji", label: "审计只读 · 只读(viewer)" },
];

export function LoginView({ onLoggedIn }: { onLoggedIn: (user: UserProfile) => void }) {
  const [username, setUsername] = useState("jinfenghua");
  const [password, setPassword] = useState("WorkOS2026!");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const user = await l1Api.login(username, password);
      onLoggedIn(user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      style={{
        minHeight: "100vh",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        background: "linear-gradient(135deg, #0f172a 0%, #1e293b 50%, #0f172a 100%)",
        padding: 20,
      }}
    >
      <div className="card" style={{ width: 440, maxWidth: "100%", padding: 28, borderRadius: 16 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 20 }}>
          <div className="wos-logo-mark" style={{ width: 40, height: 40, fontSize: 18 }}>
            W
          </div>
          <div>
            <div style={{ fontSize: 18, fontWeight: 700, color: "var(--text-primary)" }}>
              Work-OS 2.0 · 具名认证登录
            </div>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
              阶段 1 真实数据库会话 · RBAC 权限隔离 · 只追加不可变审计
            </div>
          </div>
        </div>

        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div>
            <div className="kv-label" style={{ marginBottom: 5 }}>
              <UserOutlined style={{ marginRight: 5 }} />
              具名账号
            </div>
            <input
              className="wos-input"
              style={{ width: "100%", height: 38 }}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="输入用户名"
              required
            />
          </div>
          <div>
            <div className="kv-label" style={{ marginBottom: 5 }}>
              <LockOutlined style={{ marginRight: 5 }} />
              登录密码
            </div>
            <input
              className="wos-input"
              style={{ width: "100%", height: 38 }}
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="输入密码"
              required
            />
          </div>

          {error && (
            <div className="pill pill-danger" style={{ borderRadius: 8, padding: "8px 12px", whiteSpace: "normal" }}>
              {error}
            </div>
          )}

          <button className="btn btn-primary" style={{ height: 40, fontSize: 14 }} type="submit" disabled={loading}>
            <SafetyCertificateOutlined /> {loading ? "正在验证会话..." : "登录 Work-OS 2.0"}
          </button>
        </form>

        <div style={{ marginTop: 18, paddingTop: 14, borderTop: "1px solid var(--border-hairline)" }}>
          <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginBottom: 8 }}>
            本机开发初始化具名账号（默认密码 <code className="mono">WorkOS2026!</code>，点击快填测试不同 RBAC 权限）：
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            {DEV_ACCOUNTS.map((acc) => (
              <button
                key={acc.username}
                type="button"
                className="btn btn-sm"
                style={{ fontSize: 11.5 }}
                onClick={() => {
                  setUsername(acc.username);
                  setPassword("WorkOS2026!");
                }}
              >
                {acc.label}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
