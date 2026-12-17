# Plan: Week 3 infrastructure with Terraform and AWS Emulator

This plan replaces Supabase in Week 3 with Postgres on Amazon RDS. Terraform describes the infrastructure in a new `infra/` folder, we rehearse on AWS Emulator, and the Week 3 notebooks connect to whichever of the two we choose: the emulator or real AWS.

The product stays on SQLite through Week 2. The work is in two parts:

- **Part A, phases 1 to 3, can be built now.** It adds `infra/` and the notebooks' connection helper. It doesn't touch `backend/`, `agent/`, `dashboard/` or the Week 2 labs.
- **Part B, phases 4 to 8, starts after the Week 2 Day 5 build.** It moves the product to Postgres, runs the Lambda packages locally in AWS's own Lambda image, and updates the Week 3 briefs and notebooks.

## The approach

### Terraform owns the database, the notebooks own the rest

| Created by | What |
|---|---|
| Terraform | The RDS Postgres instance, its security group and its parameter group |
| The notebooks, as now | Lambda functions, Function URLs, roles, logs, the Gateway, Policy and Memory |
| The AgentCore CLI, as now | AgentCore Runtime |
| `infra/lambda/`, on the emulator only | A local run of each Lambda package in AWS's Lambda image, standing in for the function's Function URL |

The notebooks teach by creating their resources step by step, and they have their own teardown. Moving those resources into Terraform would remove the lesson and give them two owners.

### Two targets, one set of Terraform files

`UNDERCOVER_TARGET` is `emulator` (the default) or `aws`. Each target has its own variables file and its own state file, so an emulator run can never change or delete something on real AWS.

Every command checks the account before it does anything. The emulator's account is always `000000000000`. The `emulator` target stops on any other account, and the `aws` target stops on that one.

### What the emulator can and can't do

We tried 1.0.1285, 1.0.1295 and 1.0.1296 with small throwaway functions:

| Part | On the emulator |
|---|---|
| Creating Lambda functions, public Function URLs, roles, logs | Works |
| Running a function that needs C extensions, TLS or sockets: the app, the context layer, psycopg | **Doesn't work.** See phase 1's results |
| The same package in AWS's Lambda base image under Compose | Works, on real CPython, but called as an invoke, not through a Function URL |
| Memory, with both of the lab's strategies | Works, but records hold the raw messages because no model runs |
| Lambda Function URL with IAM sign-in | Refuses unsigned requests; signed requests not tried |
| Gateway with OpenAPI or MCP server targets | **Doesn't work.** It reports `READY` but lists no tools |
| Gateway with a Lambda target and an inline tool schema | Works on 1.0.1296, for a function the emulator's Lambda can run: it lists the tool and calls the function |
| Policy in `ENFORCE` mode | **Doesn't work.** A $4,800 payment went through, on 1.0.1296 too |
| RDS, and Terraform itself | Terraform works. The database behind the instance answers as PostgreSQL 17.9 but isn't Postgres: see phase 5 |
| AgentCore Runtime with `agentcore deploy` | Deploys, but **no UnderCover agent runs.** A zip of about 36 MB can't be read, and the code runs on RustPython, which loads no C extensions: see phase 8 |
| IAM policies | **Can't be tested, by design.** The emulator never refuses a request signed with its own keys |

The emulator loses everything when it stops. Starting it again means applying Terraform and seeding the database again, so one command does all of that.

### The database

- **On AWS:** one small single-AZ Postgres instance, `db.t4g.micro`, with a public endpoint, because Lambda and AgentCore Runtime have no fixed addresses outside a VPC. Its port is open to the internet. A long random password and verified TLS protect it, and it holds only fictional data. A real insurer would use a private network.
- **On the emulator:** Terraform still creates the RDS instance on the emulator to rehearse it, but a local `postgres:17` container on `127.0.0.1` holds the data, on every system, since the emulator's database isn't Postgres (found in phase 5). The helper hides the difference from the notebooks.

### The functions on the emulator

The emulator's Lambda can't run our code, so on the emulator a notebook does two things. It still creates the function, its role, its log group and its Function URL on the emulator, so those calls are rehearsed. Then it runs the same package in AWS's Lambda base image, under Compose on the laptop, and calls that in place of the Function URL. The cell's output says so, so nobody mistakes it for the emulator's Lambda.

The base image runs our zip on real CPython 3.12 with the Lambda runtime, so the package, its handler and its Linux wheels are tested before AWS. It takes Lambda invokes, not HTTP, so a small adapter in front of it turns each HTTP request into a Function URL event and the reply back into HTTP, as a Function URL does. For a function with `AWS_IAM` auth, the adapter refuses a request without a valid signature from the emulator's credentials.

## The files

```
infra/
  README.md                     how to install, start, switch target and tear down
  versions.tf                   Terraform and AWS provider versions
  main.tf                       the database and its security and parameter groups
  variables.tf
  outputs.tf                    host, port, database name and username
  emulator.tfvars
  aws.tfvars
  undercover-infra-policy.json  the RDS and security group permissions the undercover user lacks
  manage.py                     up, down, status
  lambda/                       Part B: AWS's Lambda image under Compose, and the Function URL adapter
labs/
  week3_infra.py                the notebooks' connection helper
```

`infra/.terraform.lock.hcl` is committed. `.gitignore` gains `.terraform/`, `*.tfstate*` and `*.tfplan`, since state files hold the password.

`DB_PASSWORD` goes in `.env`, like the other secrets, and reaches Terraform as `TF_VAR_db_password`.

### The commands

| Command | What it does |
|---|---|
| `uv run infra/manage.py up` | Checks the account, starts the emulator if it's the target, and applies Terraform |
| `uv run infra/manage.py status` | Shows the target, account and database, and whether the database answers |
| `uv run infra/manage.py down` | Destroys what Terraform made, and stops the emulator if `up` started it |

`up` and `down` on `aws` show Terraform's plan and wait for a typed yes. The emulator runs with telemetry off.

### The connection helper

After `load_dotenv(override=True)`, a notebook calls:

```python
import week3_infra as infra

session = infra.connect()
database_url = infra.database_url()
```

- `connect()` points boto3 at the target, checks the account, prints which target is in use and returns the session. It runs after `load_dotenv` so that AWS settings in `.env` can't send an emulator run to real AWS.
- `database_url()` builds the address from Terraform's outputs and `DB_PASSWORD`. The notebook never prints it.
- `needs_aws(reason)` stops a cell on the emulator with a clear message. The Gateway and Policy cells use it, so the emulator never shows a success that isn't real.

On the emulator, `requests` and `httpx` must trust its certificate and still reach OpenRouter, so `connect()` writes one bundle with both the public certificates and the emulator's. TLS checks are never turned off.

# Part A: now

## Phase 1: Prove the risky parts

Small trials in a temporary folder, before we build on them. Nothing from this phase is kept except the results.

- [x] Terraform is installed, and its version is recorded here
- [x] Terraform's AWS provider reaches the emulator with normal TLS checks, and `terraform apply` creates a security group
- [x] `terraform apply` creates an `aws_db_instance` with Postgres on the emulator
- [x] psycopg connects to it, creates a table, writes a row and reads it back. If not, the same check passes on the local Postgres container
- [ ] A Lambda function on the emulator, with psycopg in its package, reads that row. **Fails: see the results**
- [x] `terraform destroy` removes everything, and a second `terraform apply` works after the emulator restarts
- [x] The results are written into this plan, with the choice between RDS on the emulator and the container

If Terraform can't work with the emulator at all, stop and review the plan.

### Results

Tried on 2026-12-17 with Terraform 1.17.3, the AWS provider 6.75.0 and AWS Emulator 1.0.1285 (1.0.1294 is out), natively on Linux.

- **Terraform works.** The provider reaches the emulator through `AWS_ENDPOINT_URL` and the emulator's `ca_bundle`, with TLS checks on. A security group, a parameter group and an `aws_db_instance` are created, changed and destroyed. Creating the instance takes about 80 seconds.
- **RDS on the emulator is a real PostgreSQL 17.9,** served by the emulator's own process on `127.0.0.1`. psycopg wrote a row and read it back with `sslmode=verify-full` against the emulator's `ca.pem`. The emulator honors `rds.force_ssl`: with `1` a connection without TLS is refused, with `0` it is allowed. **Phase 5 found this wrong:** the emulator's database is a translation layer that answers as PostgreSQL 17.9, with SQLite underneath. It has no schemas or `search_path`, no `FOR UPDATE`, no advisory locks, no `to_char` or `AT TIME ZONE`, answers a second `CREATE TABLE` with a syntax error, and reports errors in SQLite's words ("no such function"). This trial's simple write and read didn't show it.
- **The database's port is random,** new for each instance, and the instance's `port` setting is ignored: Terraform's `port` attribute reports the setting, while `endpoint` has the port that answers. The outputs read the port from `endpoint`.
- **After a restart the emulator is empty,** so the emulator's state file is out of date. `up` deletes it when it starts the emulator itself, and a fresh `apply` works.
- **A Lambda function on the emulator can't reach the database.** Its Python is the emulator's own interpreter, not CPython's: it loads no C extensions (no `psycopg_binary`, no `pydantic_core`), and it has no `_ssl` or `_ctypes`, and a partial `socket`. psycopg fails to import on both the 3.12 and 3.13 runtimes, and so does the pure-Python pg8000 (`socket.inet_ntop`). The same limits mean a FastAPI app, or a function calling any HTTPS address, won't run in a Lambda on the emulator. Part B now runs the functions locally in AWS's Lambda image on the emulator: see "The functions on the emulator" and phase 6.
- **Tried again on 1.0.1295: no change.** Its Lambda Python still has no `_ssl`, `_ctypes` or `_socket` and loads no C extensions. Container-image functions don't get around it: the emulator's ECR accepts the image only through the API (its registry refuses layers over a size limit with 413 and refuses manifests), the function is created, and invoking it says "The runtime an image package is not supported by this emulator, which runs the Python and node runtimes". Running the emulator in a container changes nothing, since it's the same interpreter.
- **What does work: AWS's Lambda base image under Compose.** `public.ecr.aws/lambda/python:3.13` includes the Lambda Runtime Interface Emulator. Built with psycopg and run by `podman compose` (Podman 5.8.11 with the Docker Compose 5.8.1 plugin) beside a `postgres:17` service, a handler invoked at `http://127.0.0.1:9000/2015-03-31/functions/function/invocations` ran on CPython 3.13.18 with OpenSSL, wrote and read a row, and reached a public HTTPS site. It takes a Lambda invoke, not a Function URL request.
- **The choice: RDS on the emulator when it runs natively on Linux.** In Docker, on a Mac or Windows, the database's random port inside the container can't be published to the host, so there a local `postgres:17` container on `127.0.0.1` serves the data, and Terraform still creates the RDS instance on the emulator to rehearse it. `database_url()` hides the difference. Phase 5 replaced this choice: the local container holds the data on every system.

## Phase 2: The `infra/` folder

- [x] `terraform fmt -check` and `terraform validate` pass in `infra/`
- [x] `manage.py up` takes a stopped emulator to a database that answers, and running it again changes nothing
- [x] `manage.py status` shows the emulator's account and never the password
- [x] `manage.py down` leaves no Terraform resources and no emulator process that `up` started
- [x] Tests show that each target refuses the other's account before Terraform runs
- [x] `git status` shows no state file, plan file or password after a full run
- [x] `terraform plan` for `aws` has TLS forced on, encrypted storage, the `project = undercover` tag, and no final snapshot or backups left behind to pay for
- [x] `infra/README.md` covers Linux, Mac and Windows; on a Mac or Windows the emulator runs in Docker

Nothing is created on AWS in this phase.

Notes: the AWS plan is checked by `terraform -chdir=infra test`, with a stand-in provider, so no account is needed. The Docker route was run end to end with Podman standing in for Docker; on Linux it adds `:Z` to the mount and runs as the user (`--userns=keep-id` under Podman). `undercover-infra-policy.json` can't be checked on the emulator, which never refuses a request: phase 8 is its first real test.

## Phase 3: The notebooks' connection

- [x] `connect()` on the emulator returns a session for account `000000000000`, even with real AWS settings in the environment
- [x] `database_url()` gives an address that psycopg can connect to
- [x] After `connect()`, `requests` reaches both an emulator Function URL and a public HTTPS site
- [x] `needs_aws()` stops a cell on the emulator and does nothing on `aws`
- [x] With nothing running, `connect()` says to run `uv run infra/manage.py up`
- [x] The tests for the helper use stand-ins, so `npm run check` needs no emulator, Terraform or AWS
- [x] `npm run check` is green, and the product still runs on SQLite

Checked live on the emulator from `labs/`, as a notebook runs: with made-up AWS keys, a profile and `eu-west-2` in the environment, `connect()` returned a session for `000000000000` in `us-east-1`; psycopg connected to `database_url()` over verified TLS; `requests` and `httpx` reached a Function URL on the emulator (`https://127.0.0.1:<port>/_aws/lambda-url/...`) and public HTTPS sites. A public Function URL needs both `lambda:InvokeFunctionUrl` and `lambda:InvokeFunction` with `InvokedViaFunctionUrl`, as on AWS. The helper's tests also pass with no Terraform, emulator, Docker or AWS CLI on `PATH`.

Then stop. Week 2's builds go ahead on SQLite.

# Part B: at the start of Week 3

The Week 2 Day 5 build is finished, so Part B can start. It was checked against the code on 2026-12-17, which gave these findings:

- **The backend uses `sqlite3` directly.** About 130 queries in `backend/db.py`, `main.py`, `rounds.py`, `improvement.py`, `settings.py`, `versions.py` and `auth.py` use `?` placeholders, and a few use SQLite-only SQL: `BEGIN IMMEDIATE` to claim work, `INSERT OR REPLACE` for judgments, `AUTOINCREMENT` with `lastrowid`, and `PRAGMA table_info` for added columns.
- **Money and costs are `REAL` columns.** On SQLite these are 8-byte floats, but on Postgres `REAL` is a 4-byte float, which would round payouts and costs. They become `DOUBLE PRECISION`.
- **Times are text** written by `CURRENT_TIMESTAMP` in SQLite's format. Postgres writes the same default in another format, so the app sets every time itself, in one format, on both databases.
- **The agent's progress** uses `SqliteSaver` in `agent/checkpoints.py` for the claim graph and in `agent/improver.py` for the improver. `langgraph-checkpoint-postgres` isn't a dependency yet.
- **The `server` group** already has SQLAlchemy, psycopg and Mangum. The Week 3 briefs expect a SQLAlchemy `backend/database.py` and a `Database` dependency in `backend/dependencies.py` that commits when the request ends.
- **The Lambda handler** (`backend.main.handler`) doesn't exist yet. The Week 3 Day 2 build adds it, so the local Lambda run is built and tested on its own in phase 6, and tried with the app only once that build exists.

Phases 4 to 6 come before the Week 3 Day 2 build. Phase 7 changes the briefs and notebooks before each one is used, and its checks for each lab are ticked off once that day's build exists. Phase 8 is the move to AWS.

## Phase 4: The backend on SQLAlchemy, still on SQLite

First the backend changes how it talks to the database, with nothing else changing, so the existing tests show nothing broke.

- `backend/database.py` makes the engine: SQLite at `UNDERCOVER_DB` as now, or Postgres when `DATABASE_URL` is set. The schema becomes SQLAlchemy `MetaData` in `backend/db.py`, so one definition creates the tables on both. Older SQLite files are still upgraded, now through SQLAlchemy's inspector in place of `PRAGMA table_info`.
- `backend/dependencies.py` has the `Database` dependency, a connection for each request, closed when the request ends.
- Queries stay as SQL with their `?` placeholders. The connection passes them to the driver, changing `?` to psycopg's `%s` on Postgres, and returns rows read by name or position, as `sqlite3.Row` does. An ORM rewrite would change every operation for no gain the briefs need.
- Writes run in `conn.write()`, one transaction with one writer at a time: `BEGIN IMMEDIATE` on SQLite, and on Postgres a transaction-level advisory lock, which keeps the reasoning that made `BEGIN IMMEDIATE` safe. Statements outside it commit on their own. Anything the agent must see is committed before the operation returns, as the Day 4 brief asks.
- The SQLite-only SQL goes. Judgments use `INSERT ... ON CONFLICT DO UPDATE`, and new usage rows come back with `RETURNING *`. Runs and rounds are listed in insertion order with `ORDER BY rowid`, so on Postgres they get an identity column named `rowid`.
- Money and costs become 8-byte floats on both. Times stay text in SQLite's format: defaults use a time expression that writes that format on both databases, and updates pass the time from the app.

Success criteria:

- [x] No module outside `backend/database.py` imports `sqlite3`, shown by a search
- [x] Every existing backend test passes without changing what it checks
- [x] Two workers starting the same claim at once on SQLite: one succeeds and one is refused
- [x] The Playwright tests pass
- [x] `npm run check` is green

Notes: `backend/tests/test_database.py` covers the two workers, rows, rollback, and money and time formats. Tests that set up a database from an earlier build still use `sqlite3` directly, as only SQLite files come from earlier builds.

## Phase 5: The product on Postgres

- **The backend** uses Postgres when `DATABASE_URL` is set and SQLite when it isn't. SQLite stays for `npm run check`, which needs no network.
- **The agent's progress** uses `PostgresSaver` from `langgraph-checkpoint-postgres` when `DATABASE_URL` is set and `SqliteSaver` when it isn't, for both the claim graph and the improver. Each claim run still opens its own connection and closes it when it ends.
- **Sign-in** stays the backend's own from Week 2 Day 5. RDS replaces only Supabase's database, so the `VITE_SUPABASE_*` settings aren't needed.
- **`DATABASE_URL` in `.env`:** on the emulator the database gets a new port each time `up` creates it, so `manage.py up` writes `DATABASE_URL` into `.env` and `down` takes it out. It never prints it.
- **The data** starts fresh with `npm run seed`. Nothing is copied from `undercover.db`.
- **A Postgres test run:** `uv run pytest` runs the backend and agent tests on Postgres when `UNDERCOVER_TEST_DATABASE_URL` names a database, each test in its own schema. Without it they run on SQLite, as in `npm run check`.

Success criteria:

- [x] The backend's and agent's tests pass on SQLite, and again on the emulator's Postgres
- [x] Two workers starting the same claim at once on Postgres: one succeeds and one is refused
- [x] No claim can be paid twice on Postgres, and a payout over $1,000 still waits for sign-off
- [x] A payout of $1,234.56 reads back as exactly $1,234.56 on Postgres
- [x] After `manage.py up`, `npm run seed` fills the Postgres database and the dashboard shows the queue to a signed-in handler
- [x] A claim paused for sign-off resumes after the agent's service restarts, with its progress in Postgres
- [x] A dispatch with N=25 finishes, and `pg_stat_activity` shows the most connections in use stayed under half the instance's `max_connections`, leaving room for the Lambda copies. The live run uses `MODEL_NAME=openrouter/free` and is run once
- [x] `manage.py down` leaves no `DATABASE_URL` in `.env`, and `git status` shows no password
- [x] `docs/TECH_STACK.md` and `docs/STATUS.md` describe both databases
- [x] `npm run check` is green

Notes: on the emulator's database the backend's and agent's tests gave 253 passed and 3 skipped (the SQLite-only ones), with `UNDERCOVER_TEST_DATABASE_URL` naming the local container. After `npm run seed` the database held 25 claims, 50 policies and 3 handlers, and Dana saw the queue on the dashboard. The N=25 dispatch on `openrouter/free` ran once: it finished in 17 minutes with 16 approved, 6 declined and 3 referred, 4 of the approvals waiting for sign-off, and at most 31 connections in use of `max_connections` 100. With the agent's service stopped and started again, Dana signed off CLM-1021 and the agent resumed from its 26 checkpoints in Postgres and paid $1,053. `manage.py down` took `DATABASE_URL` out of `.env`, and the password is in no tracked or untracked file.

## Phase 6: The functions on the emulator

`infra/local_lambda/` runs a Lambda package locally in AWS's Lambda image, for the emulator target only. (The folder isn't `infra/lambda/`, since `lambda` can't be a Python package name and the tests import the adapter.)

- Each function runs as one container from `public.ecr.aws/lambda/python:3.12`, the same Python as the functions on AWS, started with `docker run` rather than a Compose file, since its handler, settings and port are known only when the notebook runs. The package's folder is mounted read-only at `/var/task`, with the function's handler and environment. Packages are built for x86-64, so it runs as `linux/amd64`.
- The adapter, `infra/local_lambda/adapter.py`, runs in the same container in front of the Lambda runtime. It turns each HTTP request into a Function URL event (payload version 2.0) and the function's reply into an HTTP response, one request at a time like one copy of a function. It's published on `127.0.0.1` only, on a port Docker chooses.
- **Reaching the database:** the functions and the local Postgres container share a network, `undercover`, so a function reaches it as `undercover-postgres:5432`. This is the same with Docker Desktop, Docker on Linux and Podman, so no route needs the host's network.
- **The database's address for the function:** `infra.lambda_database_url(package)` gives the address the function uses. On AWS it has `sslmode=verify-full` with `sslrootcert` pointing at AWS's RDS bundle, which it copies into the package. On the emulator it's the local container without TLS, the one part the emulator run can't rehearse; phase 8 checks it on AWS.
- The helper gains two calls:
  - `infra.function_address(name, url, package, settings, auth="NONE")` returns the Function URL unchanged on AWS. On the emulator it starts or restarts the local run of that package with those settings and returns the adapter's address, saying that it's a local run in AWS's Lambda image.
  - `infra.stop_functions()` removes the local runs. `manage.py down` removes them too.

Success criteria:

- [x] A small test package with psycopg, run through `function_address()` on the emulator, writes a row to the database, reads it back and reaches a public HTTPS site
- [x] Through the adapter, a request's method, path, query, headers, cookies and body reach the handler as a Function URL would send them, and its status, headers, `Set-Cookie` and body come back, shown by tests and by one live request
- [x] A function with `AWS_IAM` auth gives 403 to an unsigned request and to a badly signed one, and answers a request signed with the emulator's credentials
- [x] The Docker route passes the first criterion under Podman, or the plan records what doesn't work and the table in phase 7 says so
- [x] On AWS, `function_address()` returns the Function URL and starts nothing
- [x] After `stop_functions()` and after `manage.py down`, no container from `infra/local_lambda/` is running
- [x] The helper's tests use stand-ins, so `npm run check` needs no Docker, emulator or AWS
- [x] `infra/README.md` explains the local runs, and `npm run check` is green

Notes: the live trial used a small package with psycopg on Python 3.12.16: it wrote a row to Postgres and read it back, reached a public HTTPS site, and got back the method, path, query, headers, both cookies and a base64 body as sent, with its status, header and both `Set-Cookie` values. The `AWS_IAM` run gave 403 unsigned and badly signed, and 201 signed. This machine runs Podman, so Docker Desktop and Docker on Linux are untested; all three use the same `undercover` network, so no route depends on the host's network. `infra/tests/test_adapter.py` covers the adapter with 14 tests.

## Phase 7: The Week 3 briefs and notebooks

Every AWS lab gets the helper in its Connect to AWS cell, and these Supabase parts go:

- The `.replace(":5432/", ":6543/")` on Days 2 to 5. Port 6543 is Supabase's connection pooler, so this would break RDS. RDS takes the connections directly on its own port; with a connection for each request on Lambda, as the Day 2 brief asks, it needs no pooler.
- The checks for `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`, and both settings in the Lambda environment. `DATABASE_URL` in the function's environment comes from `infra.lambda_database_url()`, and the package gains the database's certificate.
- Supabase in the text of the briefs, the labs and the Week 3 guide: the briefs' notes on the transaction pooler, `prepare_threshold` and Supabase Auth are rewritten for RDS and the backend's own sign-in. `AGENTS.md` gets its note on Week 3 updated.

Where a cell calls the app's or the context layer's Function URL, its address comes from `infra.function_address()`. The Gateway and Policy cells start with `infra.needs_aws()`.

| Lab | On the emulator | On AWS |
|---|---|---|
| Day 1 | Skipped: its plan, budget and credit checks need a real account | All |
| Day 2 Lab 1 | Needs no AWS | Needs no AWS |
| Day 2 Lab 2 | Part 1: the app's function created on the emulator and run locally in AWS's Lambda image, with its API key. Parts 2 and 3 stop: they need AWS | All, with the Gateway and Policy |
| Day 3 | Parts 1 and 2: the app and the context layer, run the same way, with the IAM-signed requests. Part 4 creates the Memory. Parts 3 and 5 stop, since the agent's tools go through the Gateway | All |
| Day 4 Lab 1 | Part 3, `agentcore dev` on the laptop with the local database. The CLI's commands in a terminal go to the AWS account, so the notebook says to skip them, and the cells in Parts 5 and 6 stop: they call Runtime | All |
| Day 4 Lab 2 | Part 1: the app and the context layer run locally, and the Memory is created. The Gateway and every cell that needs Runtime stop. The teardown runs | All |
| Day 5 Lab 1 | Parts 1 to 3: the app and the context layer run locally, and both Memories are created. The Gateway and every cell that needs Runtime stop | All |
| Day 5 Lab 2 | Teardown of what the emulator ran and of the local runs, then `manage.py down`. Every call it makes answers on the emulator | All, with `manage.py down` and a check that no database is left |

The `free` notebooks use Render, which can't reach the emulator. They need a hosted Postgres address in `DATABASE_URL`, so their text says so and they don't use `infra/`.

Success criteria:

- [x] No Supabase setting or port 6543 is left in the Week 3 AWS labs, briefs or guide, shown by a search
- [ ] Once the Week 3 Day 2 build exists, Day 2 Lab 2 runs on the emulator from the top to the Gateway: `/api/health` gives 200, a claim gives 401 without the key and 200 with it, the claim comes from Postgres, and a handler signs in on the dashboard at the local address
- [ ] Its Gateway and Policy cells stop on the emulator and say they need AWS
- [ ] Once the Week 3 Day 3 build exists, Day 3's context layer lists its tools to a signed request and refuses an unsigned one on the emulator, and its Memory is created and deleted there
- [ ] Each lab's teardown leaves nothing it created on the emulator, and no local run

Notes:

- Beyond the list above: `labs/week3day4_aws.py`, which Day 4 Lab 2 and Day 5 Lab 1 use, connects through the helper. Its `deploy_app` and `deploy_context` return `function_address()`, and `deploy_app` adds `DATABASE_URL` from `lambda_database_url()` to the environment it's given, so the notebooks' later updates to the function keep it. Its `create_gateway` stops on the emulator, and `delete_functions` also stops the local runs. On AWS, the agent on Runtime checks RDS's certificate too: `infra.runtime_database_url(code)` puts the bundle in the agent's code (`*.pem` is ignored by git) with a relative path, since Runtime starts `main.py` from the code's folder, and on the emulator it gives the local database for `agentcore dev`.
- Day 4 Lab 2's count of claims read `undercover.claims`, Supabase's schema; it now reads `claims`. Day 5 Lab 2 gained the database step and a line for RDS instances in its check of what's left.
- The free notebooks, `AGENT_GUIDE_FREE.md`, `AGENT_GUIDE_WEEK3.md` and `AGENTS.md` say where the data is now. The Week 3 guide has a section on this repo's database and targets. Its only mentions of Supabase say what the videos show and how to read it.
- 66 code cells start with `infra.needs_aws()`. A check of each found nothing at the top level before the guard apart from definitions, and `needs_aws` has its own test. The live runs above wait for each day's build, since the backend has no Lambda handler until Week 3 Day 2.
- [x] The notebooks are committed without outputs that hold an address, key or password

## Phase 8: Runtime, and the move to AWS

First, a short trial of Day 4 Lab 1's `agentcore deploy` against the emulator. If it doesn't work, Days 4 and 5 are AWS only, and the table above says so.

Then the student creates the database on AWS. Claude Code creates and deletes nothing there unless asked.

1. An administrator attaches `infra/undercover-infra-policy.json` to the `undercover` user, whose course policy has no RDS permissions.
2. Check the account's free tier and the price of the instance, its storage and its public address. `db.t4g.micro` is listed at about $12 a month before storage. It charges while it runs, whether or not a lab is open.
3. Set `UNDERCOVER_TARGET=aws`, run `manage.py up`, then `npm run seed`.
4. Run the labs. After the last one, run `manage.py down`.

Success criteria:

- [x] The trial's result is recorded in this plan and in the table in phase 7
- [ ] On AWS, `undercover-infra-policy.json` is enough for `up`, `status` and `down`, with no other permission added
- [ ] On AWS, a connection without TLS is refused, and the app verifies the server's certificate from its Lambda package
- [ ] On AWS, Day 2 Lab 2 runs to the end, and `ENFORCE` refuses the $4,800 payment
- [ ] After `down`, no RDS instance or snapshot tagged `undercover` is left
- [ ] `npm run check` is green

Notes: the trial on emulator build 1.0.1295, with the CLI at 1.0.0-rc.5 through `npx` and the emulator's settings: `agentcore create` made the hello world, and `agentcore deploy` ran to the end. It created the bootstrap, enabled Transaction Search and deployed `AgentCore-hellolab-default`, with the runtime `READY` and its 37 MB zip in the bootstrap's bucket. `agentcore invoke` then failed: "the agent runtime's code object at s3://cdk-hnb659fds-assets-000000000000-us-east-1/... could not be read". So no agent runs on the emulator, and on Days 4 and 5 every cell that calls Runtime stops there, as the table in phase 7 says. `agentcore remove all` and a deploy removed the stack, and `delete_bootstrap()` from `week3day4_aws.py` removed the bootstrap and its bucket from the emulator.

Tried again on 1.0.1296, on 2026-12-17:

- `agentcore deploy` still works, and `agentcore invoke --runtime agent` still fails with the same "code object could not be read". The zip is in the bucket, 36.7 MB.
- **It's the zip's size.** A runtime made with `create_agent_runtime` from a few-KB zip, a pure-Python server on port 8080, is `READY` and answers an invoke. The same zip padded to 36 MB, uploaded in parts, fails with "could not be read". A single `PutObject` of that size gets 413.
- **And the code runs on RustPython 0.6.0,** not CPython. `ssl` imports, `_ctypes` doesn't, and `pydantic_core` fails on its compiled `_pydantic_core`. So even a small enough zip can't run the claim agent, which needs pydantic, LangChain and psycopg. The result stands: on Days 4 and 5 every cell that calls Runtime stops on the emulator, and `agentcore dev` runs the agent on the laptop instead.
- **Gateway and Policy:** an OpenAPI target still lists no tools. A Lambda target with an inline tool schema does: the Gateway listed `app___pay_claim` and called a pure-Python function. With a policy engine in `ENFORCE` mode on the Gateway, a `permit` for the target and the lab's `forbid` over $1,000, both `ACTIVE`, a $4,800 payment still went through. So Policy can only be tested on AWS. The labs' targets are the app's OpenAPI document and the context layer's MCP server, so the Gateway cells keep stopping on the emulator.
- The phase's other open criteria are AWS only. The emulator doesn't test IAM, so whether `undercover-infra-policy.json` is enough can only be shown on AWS, and on the emulator the data is in the local container without TLS.

## Choices to review

1. **Terraform manages only the database.** The notebooks keep creating the rest, as the course teaches it.
2. **RDS is open to the internet on AWS,** with a strong password and verified TLS. The private alternative needs a VPC and usually a NAT gateway, which costs more and adds setup to every lab.
3. **SQLite stays after the switch,** for the tests and for running without a database server. Dropping it would leave one database to maintain, but `npm run check` would then need Postgres.
4. **The emulator is the default target,** so reaching real AWS always takes a deliberate step.
5. **On the emulator, functions run in AWS's Lambda image, not on the emulator's Lambda,** which can't run them. This needs Docker or Podman on Linux too, and the adapter is our own stand-in for a Function URL, so a Function URL's own behavior, such as its limits and its error pages, is only tested on AWS.
6. **SQL stays as SQL** through SQLAlchemy Core, rather than an ORM rewrite, so the move to Postgres changes how queries run, not what they say.
7. **`manage.py up` writes `DATABASE_URL` into `.env`,** so the product uses whichever target's database is up, with nothing copied by hand. A hosted Postgres address someone put there by hand is replaced by `up` and taken out by `down`.
8. **On the emulator, a local `postgres:17` container holds the data on every system,** because the emulator's database only imitates Postgres. Terraform still creates the RDS instance there. TLS to the database is tested only on AWS.
