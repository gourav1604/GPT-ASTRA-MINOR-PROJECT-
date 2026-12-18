import { useState, type FormEvent } from "react";
import { Eye, EyeOff, LockKeyhole } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { Wordmark } from "../components/Layout";
import { ErrorState } from "../components/StateViews";

export function LoginPage() {
  const { login } = useAuth();
  const [passwordVisible, setPasswordVisible] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const signIn = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("");
    setSubmitting(true);
    try {
      await login(String(form.get("username")).trim(), String(form.get("password")));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="center-screen">
      <section className="plate login">
        <div className="login-heading"><Wordmark /></div>
        <form onSubmit={signIn} className="column">
          <h1>Guard room sign in</h1>
          {error && <ErrorState message={error} />}
          <label className="field">Username
            <input name="username" autoComplete="username" autoCapitalize="none" required />
          </label>
          <label className="field">Password
            <span className="password">
              <input name="password" type={passwordVisible ? "text" : "password"} autoComplete="current-password" required />
              <button type="button" className="icon-btn" onClick={() => setPasswordVisible(!passwordVisible)}
                aria-label={passwordVisible ? "Hide password" : "Show password"}>
                {passwordVisible ? <EyeOff size={17} /> : <Eye size={17} />}
              </button>
            </span>
          </label>
          <button type="submit" disabled={submitting} className="solid">
            <LockKeyhole size={16} />{submitting ? "Signing in…" : "Sign in"}
          </button>
        </form>
      </section>
    </main>
  );
}
