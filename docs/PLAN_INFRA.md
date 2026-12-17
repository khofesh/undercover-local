# Plan: Week 3 infrastructure with Terraform and AWS Emulator

This plan replaces Supabase in Week 3 with Postgres on Amazon RDS. Terraform describes the infrastructure in a new `infra/` folder, we rehearse on AWS Emulator, and the Week 3 notebooks connect to whichever of the two we choose: the emulator or real AWS.

The product stays on SQLite through Week 2. The work is in two parts:

- **Part A, phases 1 to 3, can be built now.** It adds `infra/` and the notebooks' connection helper. It doesn't touch `backend/`, `agent/`, `dashboard/` or the Week 2 labs.
- **Part B, phases 4 to 6, starts after the Week 2 Day 5 build.** It moves the product to Postgres and updates the Week 3 briefs and notebooks.

## The approach

### Terraform owns the database, the notebooks own the rest

| Created by | What |
|---|---|
| Terraform | The RDS Postgres instance, its security group and its parameter group |
| The notebooks, as now | Lambda functions, Function URLs, roles, logs, the Gateway, Policy and Memory |
| The AgentCore CLI, as now | AgentCore Runtime |

The notebooks teach by creating their resources step by step, and they have their own teardown. Moving those resources into Terraform would remove the lesson and give them two owners.

### Two targets, one set of Terraform files

`UNDERCOVER_TARGET` is `emulator` (the default) or `aws`. Each target has its own variables file and its own state file, so an emulator run can never change or delete something on real AWS.

Every command checks the account before it does anything. The emulator's account is always `000000000000`. The `emulator` target stops on any other account, and the `aws` target stops on that one.

### What the emulator can and can't do

We tried 1.0.1285 with small throwaway functions:

| Part | On the emulator |
|---|---|
| Lambda, public Function URL, roles, logs | Works |
| Memory, with both of the lab's strategies | Works, but records hold the raw messages because no model runs |
| Lambda Function URL with IAM sign-in | Refuses unsigned requests; signed requests not tried |
| Gateway with OpenAPI or MCP server targets | **Doesn't work.** It reports `READY` but lists no tools |
| Policy in `ENFORCE` mode | **Doesn't work.** A $4,800 payment went through |
| RDS, and Terraform itself | **Not tried yet.** Phase 1 finds out |
| AgentCore Runtime with `agentcore deploy` | Not tried yet. Phase 6 finds out |

The emulator loses everything when it stops. Starting it again means applying Terraform and seeding the database again, so one command does all of that.

### The database

- **On AWS:** one small single-AZ Postgres instance, `db.t4g.micro`, with a public endpoint, because Lambda and AgentCore Runtime have no fixed addresses outside a VPC. Its port is open to the internet. A long random password and verified TLS protect it, and it holds only fictional data. A real insurer would use a private network.
- **On the emulator:** the same Terraform resource, if phase 1 shows that it gives us a Postgres we can connect to. If it doesn't, a local Postgres container serves the data, on `127.0.0.1` only, and Terraform still creates the RDS instance on the emulator to rehearse it. The helper hides the difference from the notebooks.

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
- **RDS on the emulator is a real PostgreSQL 17.9,** served by the emulator's own process on `127.0.0.1`. psycopg wrote a row and read it back with `sslmode=verify-full` against the emulator's `ca.pem`. The emulator honors `rds.force_ssl`: with `1` a connection without TLS is refused, with `0` it is allowed.
- **The database's port is random,** new for each instance, and the instance's `port` setting is ignored: Terraform's `port` attribute reports the setting, while `endpoint` has the port that answers. The outputs read the port from `endpoint`.
- **After a restart the emulator is empty,** so the emulator's state file is out of date. `up` deletes it when it starts the emulator itself, and a fresh `apply` works.
- **A Lambda function on the emulator can't reach the database.** Its Python is the emulator's own interpreter, not CPython's: it loads no C extensions (no `psycopg_binary`, no `pydantic_core`), and it has no `_ssl` or `_ctypes`, and a partial `socket`. psycopg fails to import on both the 3.12 and 3.13 runtimes, and so does the pure-Python pg8000 (`socket.inet_ntop`). The same limits mean a FastAPI app, or a function calling any HTTPS address, won't run in a Lambda on the emulator. **Part B must be reviewed against this before phase 5:** the Day 2 Lab 2 row of its table, "App on Lambda", doesn't hold on this build.
- **Tried again on 1.0.1295: no change.** Its Lambda Python still has no `_ssl`, `_ctypes` or `_socket` and loads no C extensions. Container-image functions don't get around it: the emulator's ECR accepts the image only through the API (its registry refuses layers over a size limit with 413 and refuses manifests), the function is created, and invoking it says "The runtime an image package is not supported by this emulator, which runs the Python and node runtimes". Running the emulator in a container changes nothing, since it's the same interpreter.
- **What does work: AWS's Lambda base image under Compose.** `public.ecr.aws/lambda/python:3.13` includes the Lambda Runtime Interface Emulator. Built with psycopg and run by `podman compose` (Podman 5.8.11 with the Docker Compose 5.8.1 plugin) beside a `postgres:17` service, a handler invoked at `http://127.0.0.1:9000/2015-03-31/functions/function/invocations` ran on CPython 3.13.18 with OpenSSL, wrote and read a row, and reached a public HTTPS site. It takes a Lambda invoke, not a Function URL request.
- **The choice: RDS on the emulator when it runs natively on Linux.** In Docker, on a Mac or Windows, the database's random port inside the container can't be published to the host, so there a local `postgres:17` container on `127.0.0.1` serves the data, and Terraform still creates the RDS instance on the emulator to rehearse it. `database_url()` hides the difference.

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

Notes: the AWS plan is checked by `terraform -chdir=infra test`, with a stand-in provider, so no account is needed. The Docker route was run end to end with Podman standing in for Docker; on Linux it adds `:Z` to the mount and runs as the user (`--userns=keep-id` under Podman). `undercover-infra-policy.json` can't be checked on the emulator, which never refuses a request: phase 6 is its first real test.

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

Start this once the Week 2 Day 5 build is finished and committed. Check this part against the code first, since three builds will have changed it.

## Phase 4: The product on Postgres

- **The backend** uses Postgres when `DATABASE_URL` is set and SQLite when it isn't. SQLite stays for the tests, which need no network. It moves to SQLAlchemy, which the Week 3 briefs expect and the `server` dependency group already has.
- **The agent's progress** uses `PostgresSaver` when `DATABASE_URL` is set and `SqliteSaver` when it isn't.
- **Sign-in** stays the backend's own from Week 2 Day 5. RDS replaces only Supabase's database, so the `VITE_SUPABASE_*` settings aren't needed.
- **The data** starts fresh with `npm run seed`. Nothing is copied from `undercover.db`.

Success criteria:

- [ ] The backend's tests pass on SQLite, and again on Postgres
- [ ] Two workers starting the same claim at once on Postgres: one succeeds and one is refused
- [ ] No claim can be paid twice on Postgres, and a payout over $1,000 still waits for sign-off
- [ ] `npm run seed` fills the Postgres database, and the dashboard shows the queue to a signed-in handler
- [ ] A claim paused for sign-off resumes after the agent restarts, with its progress in Postgres
- [ ] A run with 25 claim agents finishes without running out of database connections
- [ ] `docs/TECH_STACK.md` and `docs/STATUS.md` describe both databases
- [ ] `npm run check` is green

## Phase 5: The Week 3 briefs and notebooks

Every lab gets the helper, and these Supabase parts go:

- The `.replace(":5432/", ":6543/")` on Days 2 to 5. Port 6543 is Supabase's connection pooler, so this would break RDS.
- The checks for `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`, and both settings in the Lambda environment.
- Supabase in the text of the briefs, the labs and the Week 3 guide. `AGENTS.md` gets its note on Week 3 updated.

| Lab | On the emulator | On AWS |
|---|---|---|
| Day 1 | Skipped: its plan, budget and credit checks need a real account | All |
| Day 2 Lab 1 | Needs no AWS | Needs no AWS |
| Day 2 Lab 2 | App on Lambda, Function URL, API key | All, with the Gateway and Policy |
| Day 3 | Context layer on Lambda, Memory | All, with the Gateway |
| Day 4 Labs 1 and 2 | Decided in phase 6 | All |
| Day 5 Lab 1 | Decided in phase 6 | All |
| Day 5 Lab 2 | Teardown of what the emulator ran | All, and a check that no database is left |

The `free` notebooks use Render, which can't reach the emulator. They need a hosted Postgres address in `DATABASE_URL`, so their text says so and they don't use `infra/`.

- [ ] No Supabase setting or port 6543 is left in the Week 3 AWS labs, shown by a search
- [ ] Day 2 Lab 2 runs on the emulator from the top to the Gateway: `/api/health` gives 200, a claim gives 401 without the key and 200 with it, and the claim comes from Postgres
- [ ] Its Gateway and Policy cells stop on the emulator and say they need AWS
- [ ] Day 3's Memory cells run on the emulator, and a search finds the records of the right customer only
- [ ] Each lab's teardown leaves nothing it created on the emulator
- [ ] The notebooks are committed without outputs that hold an address, key or password

## Phase 6: Runtime, and the move to AWS

First, a short trial of Day 4 Lab 1's `agentcore deploy` against the emulator. If it doesn't work, Days 4 and 5 are AWS only, and the table above says so.

Then the student creates the database on AWS. Claude Code creates and deletes nothing there unless asked.

1. An administrator attaches `infra/undercover-infra-policy.json` to the `undercover` user, whose course policy has no RDS permissions.
2. Check the account's free tier and the price of the instance, its storage and its public address. `db.t4g.micro` is listed at about $12 a month before storage. It charges while it runs, whether or not a lab is open.
3. Set `UNDERCOVER_TARGET=aws`, run `manage.py up`, then `npm run seed`.
4. Run the labs. After the last one, run `manage.py down`.

- [ ] The trial's result is recorded in this plan and in the table in phase 5
- [ ] On AWS, a connection without TLS is refused, and the app verifies the server's certificate from its Lambda package
- [ ] On AWS, Day 2 Lab 2 runs to the end, and `ENFORCE` refuses the $4,800 payment
- [ ] After `down`, no RDS instance or snapshot tagged `undercover` is left
- [ ] `npm run check` is green

## Choices to review

1. **Terraform manages only the database.** The notebooks keep creating the rest, as the course teaches it.
2. **RDS is open to the internet on AWS,** with a strong password and verified TLS. The private alternative needs a VPC and usually a NAT gateway, which costs more and adds setup to every lab.
3. **SQLite stays after the switch,** for the tests and for running without a database server. Dropping it would leave one database to maintain, but `npm run check` would then need Postgres.
4. **The emulator is the default target,** so reaching real AWS always takes a deliberate step.
