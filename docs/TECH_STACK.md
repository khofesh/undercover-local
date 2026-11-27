# Tech stack

- `backend/`: FastAPI and SQLite. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount.
- `agent/`: two agents built with LangChain's `create_agent` on OpenRouter, with no other agent framework.
  - The queue agent plans a run, keeps its to-do list through the backend and hands each claim to a fresh claim agent.
  - The claim agent works one claim from a clean start, looking up the sections of the wording and manual it needs.
  - Both reach claims, documents and instructions only through the backend's API. They use `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, or the model in the environment variable `MODEL_NAME` if set, such as `openrouter/free`.
  - Model retries, the claim agent's call limit and the queue agent's check for missed claims are LangChain middleware. Problems that need the backend's state, such as a second failed attempt, are enforced there.
- `dashboard/`: React, Vite and TypeScript. It shows the current run and its to-do list, each claim's steps and the sections the agent read, and both sets of instructions.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`.
