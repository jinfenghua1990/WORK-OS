import { ArrowRightOutlined, LoadingOutlined, LockOutlined, UserOutlined } from "@ant-design/icons";
import { useState, type FormEvent } from "react";
import { l1Api, type UserProfile } from "../../shared/api/l1";
import "./login-studio.css";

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
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [slow, setSlow] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (loading) return;
    setError(null);
    setLoading(true);
    const timer = window.setTimeout(() => setSlow(true), 500);
    try {
      const user = await l1Api.login(username.trim(), password);
      onLoggedIn(user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败");
    } finally {
      window.clearTimeout(timer);
      setSlow(false);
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
          <h1>登录 Work-OS</h1>
          <p className="login-hint">用户名、姓名、手机号、邮箱均可登录。</p>

          <form onSubmit={handleSubmit} className="login-fields">
            <label htmlFor="studio-username">
              <UserOutlined />
              登录账号
            </label>
            <input
              id="studio-username"
              className="studio-input"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="用户名 / 姓名 / 手机号 / 邮箱"
              maxLength={128}
              autoComplete="username"
              autoFocus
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

            {error && <div role="alert" className="login-error">{error}</div>}

            <button className="enter-button" type="submit" disabled={loading} aria-busy={loading}>
              登录
              {slow ? <LoadingOutlined spin /> : <ArrowRightOutlined />}
            </button>
          </form>

        </div>
      </section>
    </main>
  );
}
