import { useCallback, useEffect, useState } from "react";
import { api, type SignedInHandler } from "./api";
import { ClaimView } from "./ClaimView";
import { Configuration } from "./Configuration";
import { EvaluationView } from "./EvaluationView";
import { useRoute } from "./hooks";
import { Improvement } from "./Improvement";
import { Queue } from "./Queue";
import { Scoreboard } from "./Scoreboard";
import { SessionProvider } from "./SessionProvider";
import { Settings } from "./Settings";
import { SignIn } from "./SignIn";

function page(route: string) {
  const claim = /^#\/claims\/([\w-]+)$/.exec(route);
  if (claim?.[1]) return <ClaimView claimId={claim[1]} />;
  const evaluation = /^#\/scoreboard\/([\w-]+)$/.exec(route);
  if (evaluation?.[1]) return <EvaluationView evaluationId={evaluation[1]} />;
  if (route === "#/scoreboard") return <Scoreboard />;
  if (route === "#/configuration") return <Configuration />;
  if (route === "#/improvement") return <Improvement />;
  if (route === "#/settings") return <Settings />;
  return <Queue />;
}

export function App() {
  const route = useRoute();
  const [handler, setHandler] = useState<SignedInHandler | null>();
  const [error, setError] = useState<string>();

  const loadSession = useCallback(() => {
    api
      .getSession()
      .then((current) => {
        setHandler(current);
        setError(undefined);
      })
      .catch((reason: unknown) => {
        setError(String(reason));
      });
  }, []);

  useEffect(() => {
    loadSession();
  }, [loadSession]);

  const signOut = () => {
    api
      .signOut()
      .then(() => {
        setHandler(null);
      })
      .catch((reason: unknown) => {
        setError(String(reason));
      });
  };

  if (error) {
    return (
      <main className="signin-shell">
        <section className="panel">
          <p className="alert">{error}</p>
          <button type="button" onClick={loadSession}>
            Try again
          </button>
        </section>
      </main>
    );
  }
  if (handler === undefined) {
    return (
      <main className="signin-shell">
        <p className="muted">Checking sign-in</p>
      </main>
    );
  }
  if (handler === null) {
    return <SignIn onSignedIn={setHandler} />;
  }

  const onScoreboard = route.startsWith("#/scoreboard");
  const onConfiguration = route === "#/configuration";
  const onImprovement = route === "#/improvement";
  const onSettings = route === "#/settings";

  return (
    <SessionProvider handler={handler}>
      <div className="app">
        <header className="masthead">
          <a className="brand" href="#/">
            UnderCover
          </a>
          <span className="tagline">Claims desk</span>
          <nav>
            <a
              href="#/"
              aria-current={
                !onScoreboard &&
                !onConfiguration &&
                !onImprovement &&
                !onSettings
                  ? "page"
                  : undefined
              }
            >
              Queue
            </a>
            <a
              href="#/scoreboard"
              aria-current={onScoreboard ? "page" : undefined}
            >
              Scoreboard
            </a>
            <a
              href="#/configuration"
              aria-current={onConfiguration ? "page" : undefined}
            >
              Configuration
            </a>
            <a
              href="#/improvement"
              aria-current={onImprovement ? "page" : undefined}
            >
              Improvement
            </a>
            <a href="#/settings" aria-current={onSettings ? "page" : undefined}>
              Settings
            </a>
          </nav>
          <div className="who">
            <span>
              <strong>{handler.name}</strong>
              <span className="muted"> {handler.role}</span>
            </span>
            <button type="button" className="secondary" onClick={signOut}>
              Sign out
            </button>
          </div>
        </header>
        <main>{page(route)}</main>
      </div>
    </SessionProvider>
  );
}
