import { type FormEvent, useEffect, useState } from "react";
import { Button, Card, Field, Input } from "@/components/ui";
import { LogIn, ShieldCheck } from "lucide-react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";

import { useOperationFeedback } from "../../components/operationFeedback";
import { useAuth } from "./AuthContext";
import { ThemeToggle } from "../shell/ThemeToggle";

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
      <ThemeToggle className="sentry-login-theme" />
      <Card className="sentry-login-card">
          <header className="sentry-login-heading">
            <span className="workspace-brand-icon"><ShieldCheck aria-hidden="true" size={22} /></span>
            <h1>EVE Sentry</h1>
          </header>
          <form className="sentry-login-form" aria-label="登录" onSubmit={submit}>
            <Field label="用户名">
              <Input name="username" autoComplete="username" required value={username} onChange={setUsername} />
            </Field>
            <Field label="密码">
              <Input.Password name="password" autoComplete="current-password" required value={password} onChange={setPassword} />
            </Field>
            <Button type="submit" icon={<LogIn size={16} />} loading={submitting} long variant="default" disabled={loading}>
              {submitting ? "正在登录" : "登录"}
            </Button>
          </form>
      </Card>
    </main>
  );
}
