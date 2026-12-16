import { ClaimView } from "./ClaimView";
import { EvaluationView } from "./EvaluationView";
import { useRoute } from "./hooks";
import { Instructions } from "./Instructions";
import { Queue } from "./Queue";
import { Scoreboard } from "./Scoreboard";

function page(route: string) {
  const claim = /^#\/claims\/([\w-]+)$/.exec(route);
  if (claim?.[1]) return <ClaimView claimId={claim[1]} />;
  const evaluation = /^#\/scoreboard\/([\w-]+)$/.exec(route);
  if (evaluation?.[1]) return <EvaluationView evaluationId={evaluation[1]} />;
  if (route === "#/scoreboard") return <Scoreboard />;
  if (route === "#/instructions") return <Instructions />;
  return <Queue />;
}

export function App() {
  const route = useRoute();
  const onInstructions = route === "#/instructions";
  const onScoreboard = route.startsWith("#/scoreboard");

  return (
    <div className="app">
      <header className="masthead">
        <a className="brand" href="#/">
          UnderCover
        </a>
        <span className="tagline">Claims desk</span>
        <nav>
          <a
            href="#/"
            aria-current={!onInstructions && !onScoreboard ? "page" : undefined}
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
            href="#/instructions"
            aria-current={onInstructions ? "page" : undefined}
          >
            Instructions
          </a>
        </nav>
      </header>
      <main>{page(route)}</main>
    </div>
  );
}
