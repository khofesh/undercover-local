import { ClaimView } from "./ClaimView";
import { useRoute } from "./hooks";
import { Instructions } from "./Instructions";
import { Queue } from "./Queue";

function page(route: string) {
  const claim = /^#\/claims\/([\w-]+)$/.exec(route);
  if (claim?.[1]) return <ClaimView claimId={claim[1]} />;
  if (route === "#/instructions") return <Instructions />;
  return <Queue />;
}

export function App() {
  const route = useRoute();
  const onInstructions = route === "#/instructions";

  return (
    <div className="app">
      <header className="masthead">
        <a className="brand" href="#/">
          UnderCover
        </a>
        <span className="tagline">Claims desk</span>
        <nav>
          <a href="#/" aria-current={onInstructions ? undefined : "page"}>
            Queue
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
