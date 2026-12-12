import { useEffect, useState } from "react";
import { Activity, FileText, FlaskConical, LogOut, Search } from "lucide-react";
import { NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { api } from "./api/client";
import { clearBrowserComputeClient } from "./compute";
import { StatusBadge } from "./components/Common";
import { ThemeToggle } from "./components/ThemeToggle";
import { AskPage } from "./pages/AskPage";
import { DebugPage } from "./pages/DebugPage";
import { DocumentsPage } from "./pages/DocumentsPage";
import { EvaluationPage } from "./pages/EvaluationPage";
import { LoginPage } from "./pages/LoginPage";
import { PublicLegalPage } from "./pages/PublicLegalPage";
import type { AuthUser } from "./types";
import { applyTheme, initialTheme, type Theme } from "./theme";

const NAVIGATION = [
  { to: "/ask", label: "Ask", icon: Search, admin: false },
  { to: "/documents", label: "Documents", icon: FileText, admin: false },
  { to: "/debug", label: "Debug", icon: Activity, admin: true },
  { to: "/evaluation", label: "Evaluation", icon: FlaskConical, admin: true },
];

export function App() {
  const location = useLocation();

  const [user, setUser] = useState<AuthUser | null>(null);
  const [authLoading, setAuthLoading] = useState(true);

  const [status, setStatus] = useState({
    api: "checking",
    provider: "checking",
    model_id: "Resolving model…",
  });

  const [internalTools, setInternalTools] = useState<boolean | null>(null);
  const [theme, setTheme] = useState<Theme>(initialTheme);

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  const toggleTheme = () => {
    setTheme((value) => (value === "light" ? "dark" : "light"));
  };

  useEffect(() => {
    let active = true;

    api
      .me()
      .then((value) => {
        if (active) {
          setUser(value);
        }
      })
      .catch(() => {
        if (active) {
          setUser(null);
        }
      })
      .finally(() => {
        if (active) {
          setAuthLoading(false);
        }
      });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const unauthorized = () => {
      setUser(null);
    };

    window.addEventListener("legal-rag:unauthorized", unauthorized);

    return () => {
      window.removeEventListener("legal-rag:unauthorized", unauthorized);
    };
  }, []);

  useEffect(() => {
    if (!user) return;

    if (user.role === "ADMIN") {
      setInternalTools(null);
    }

    let active = true;

    const check = async () => {
      const health = await api
        .health()
        .catch(() => ({
          status: "unavailable",
          service: "api",
        }));

      if (!active) return;

      if (user.role !== "ADMIN") {
        setInternalTools(false);

        setStatus({
          api: health.status === "ok" ? "available" : "unavailable",
          provider: "restricted",
          model_id: "Production Legal RAG",
        });

        return;
      }

      try {
        const value = await api.status();

        if (active) {
          setInternalTools(true);
          setStatus(value);
        }
      } catch {
        if (active) {
          setInternalTools(false);

          setStatus({
            api: health.status === "ok" ? "available" : "unavailable",
            provider: "unknown",
            model_id: "Internal diagnostics disabled",
          });
        }
      }
    };

    void check();

    const timer = window.setInterval(check, 30_000);

    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [user]);

  const normalizedPublicPath = location.pathname.replace(/\/+$/, "") || "/";
  const isPublicLegalRoute = normalizedPublicPath === "/privacy" || normalizedPublicPath === "/terms";

  if (isPublicLegalRoute) {
    return (
      <Routes>
        <Route path="/privacy" element={<PublicLegalPage kind="privacy" />} />
        <Route path="/terms" element={<PublicLegalPage kind="terms" />} />
      </Routes>
    );
  }

  if (authLoading) {
    return (
      <main className="auth-loading" aria-live="polite">
        Loading secure workspace…
      </main>
    );
  }

  if (!user) {
    return (
      <Routes>
        <Route
          path="*"
          element={
            <LoginPage
              onAuthenticated={setUser}
              theme={theme}
              onThemeToggle={toggleTheme}
            />
          }
        />
      </Routes>
    );
  }

  const logout = async () => {
    try {
      await api.logout();
    } finally {
      clearBrowserComputeClient();
      setUser(null);
    }
  };

  const normalizedPath = location.pathname.replace(/\/+$/, "") || "/";

  /*
   * Đây là điểm quan trọng.
   *
   * /ask
   * /ask/:sessionId
   * /documents
   *
   * đều dùng product UI riêng, nên App-level sidebar cũ không được render.
   */
  const isProductRoute =
    normalizedPath === "/ask" ||
    normalizedPath.startsWith("/ask/") ||
    normalizedPath === "/documents";

  return (
    <div className={`app-shell ${isProductRoute ? "product-route-shell" : ""}`}>
      {!isProductRoute ? (
        <aside className="sidebar">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">
              §
            </span>

            <div className="brand-copy">
              <strong>Legal RAG</strong>
              <small>Research workstation</small>
            </div>
          </div>

          <nav aria-label="Primary navigation">
            {NAVIGATION.filter(
              (item) =>
                !item.admin ||
                (user.role === "ADMIN" && internalTools === true),
            ).map(({ to, label, icon: Icon }) => (
              <NavLink key={to} to={to} title={label}>
                <Icon size={17} aria-hidden="true" />
                <span>{label}</span>
              </NavLink>
            ))}
          </nav>

          <div className="sidebar-footer">
            <div className="signed-in-user">
              <strong>{user.email}</strong>
              <small>{user.role}</small>
            </div>

            <button
              className="theme-toggle"
              type="button"
              onClick={() => void logout()}
            >
              <LogOut size={16} />
              <span>Sign out</span>
            </button>

            <ThemeToggle
              className="theme-toggle"
              theme={theme}
              onToggle={toggleTheme}
              showLabel
            />

            <div className="runtime-status">
              <div>
                <span>API</span>
                <StatusBadge value={status.api} />
              </div>

              <div>
                <span>LLM</span>
                <StatusBadge value={status.provider} />
              </div>

              <small title={status.model_id}>
                {status.model_id}
              </small>
            </div>
          </div>
        </aside>
      ) : null}

      <main>
        <Routes>
          <Route
            path="/documents"
            element={
              <DocumentsPage
                user={user}
                onLogout={() => void logout()}
                theme={theme}
                onThemeToggle={toggleTheme}
              />
            }
          />

          <Route
            path="/ask"
            element={
              <AskPage
                user={user}
                onLogout={() => void logout()}
                theme={theme}
                onThemeToggle={toggleTheme}
              />
            }
          />

          <Route
            path="/ask/:sessionId"
            element={
              <AskPage
                user={user}
                onLogout={() => void logout()}
                theme={theme}
                onThemeToggle={toggleTheme}
              />
            }
          />

          {user.role === "ADMIN" && internalTools !== false ? (
            <Route
              path="/debug"
              element={
                internalTools ? (
                  <DebugPage />
                ) : (
                  <div className="auth-loading">
                    Checking internal tool access…
                  </div>
                )
              }
            />
          ) : null}

          {user.role === "ADMIN" && internalTools !== false ? (
            <Route
              path="/evaluation"
              element={
                internalTools ? (
                  <EvaluationPage />
                ) : (
                  <div className="auth-loading">
                    Checking internal tool access…
                  </div>
                )
              }
            />
          ) : null}

          <Route
            path="*"
            element={<Navigate to="/ask" replace />}
          />
        </Routes>
      </main>
    </div>
  );
}
