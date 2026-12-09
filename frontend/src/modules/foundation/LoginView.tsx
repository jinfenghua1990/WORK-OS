import { ArrowRightOutlined, LockOutlined, UserOutlined } from "@ant-design/icons";
import { useState, type FormEvent } from "react";
import { l1Api, type UserProfile } from "../../shared/api/l1";
import "./login-studio.css";

const DEV_ACCOUNTS = [
  { username: "jinfenghua", label: "金丰华 · 所有者(owner)" },
  { username: "limin", label: "李敏 · 财务复核岗(finance_approver)" },
  { username: "chenhang", label: "陈航 · 财务制单岗(finance_clerk)" },
  { username: "linyue", label: "林悦 · 业务运营岗(ops_clerk)" },
  { username: "shenji", label: "审计只读 · 只读(viewer)" },
];

function PaperStack() {
  return (
    <div className="paper-stack" aria-hidden="true">
      <i className="file-back" />
      <i className="paper far" />
      <i className="paper near">
        <b />
        <b />
        <b />
      </i>
      <i className="file-front">
        <b />
        <b />
      </i>
      <i className="file-clip" />
    </div>
  );
}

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
    <main className="studio-login">
      <section className="login-brand" aria-label="Work-OS">
        <div className="login-brand-inner">
          <div className="login-wordmark">
            <span className="brand-mark" aria-hidden>
              W
            </span>
            Work-OS
          </div>
          <PaperStack />
          <div className="login-intro">
            <p>经营与财务工作台</p>
          </div>
        </div>
      </section>

      <section className="login-side">
        <div className="login-box">
          <h1>进入工作台</h1>
          <p className="login-hint">使用具名账号登录，权限按岗位隔离。</p>

          <form onSubmit={handleSubmit} className="login-fields">
            <label htmlFor="studio-username">
              <UserOutlined />
              具名账号
            </label>
            <input
              id="studio-username"
              className="studio-input"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="输入用户名"
              autoComplete="username"
              required
            />

            <label htmlFor="studio-password">
              <LockOutlined />
              登录密码
            </label>
            <input
              id="studio-password"
              className="studio-input"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="输入密码"
              autoComplete="current-password"
              required
            />

            {error && <div className="login-error">{error}</div>}

            <button className="enter-button" type="submit" disabled={loading}>
              {loading ? "正在验证会话..." : "进入工作台"}
              <ArrowRightOutlined />
            </button>
          </form>

          <div className="login-dev">
            <div className="login-dev-title">
              本机开发初始化具名账号（默认密码 <code>WorkOS2026!</code>，点击快填测试不同 RBAC 权限）：
            </div>
            <div className="login-dev-chips">
              {DEV_ACCOUNTS.map((acc) => (
                <button
                  key={acc.username}
                  type="button"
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
      </section>
    </main>
  );
}
