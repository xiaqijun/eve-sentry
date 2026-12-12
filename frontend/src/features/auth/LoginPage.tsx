import { type FormEvent, useEffect, useState } from "react";
import { Button, Field, FieldGroup, Input } from "@/components/ui";
import { Radar } from "lucide-react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";

import { useOperationFeedback } from "../../components/operationFeedback";
import { useAuth } from "./AuthContext";
import { ThemeToggle } from "../shell/ThemeToggle";

import "./login.css";

export function LoginPage() {
  const feedback = useOperationFeedback();
  const { authEnabled, loading, login, user } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => { document.title = "登录 · EVE Sentry"; }, []);

  if (!loading && (!authEnabled || user)) {
    return <Navigate replace to="/" />;
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitting(true);
    try {
      await login(username, password);
      const from = (location.state as { from?: { pathname?: string } } | null)?.from?.pathname;
      navigate(from || "/", { replace: true });
    } catch (reason) {
      feedback.operationError(reason, "登录失败");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="sentry-login">
      <section className="sentry-login-card" aria-labelledby="sentry-login-title">
        <header className="sentry-login-heading">
          <div className="sentry-login-identity">
            <span className="workspace-brand-icon"><Radar aria-hidden="true" size={24} /></span>
            <h1 id="sentry-login-title">EVE Sentry</h1>
          </div>
          <ThemeToggle className="sentry-login-theme" />
        </header>
        <form className="sentry-login-form workspace-controls" aria-label="登录" onSubmit={submit}>
          <FieldGroup className="sentry-login-fields">
            <Field label="用户名">
              <Input name="username" autoComplete="username" required value={username} onChange={setUsername} />
            </Field>
            <Field label="密码">
              <Input.Password name="password" autoComplete="current-password" required value={password} onChange={setPassword} />
            </Field>
          </FieldGroup>
          <Button type="submit" loading={submitting} long variant="default" disabled={loading}>
            {submitting ? "正在登录" : "登录"}
          </Button>
        </form>
      </section>
    </main>
  );
}
