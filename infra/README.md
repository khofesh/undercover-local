# UnderCover's infrastructure

Terraform creates UnderCover's Postgres database on Amazon RDS: the instance, its security group and its parameter group. The Week 3 notebooks create everything else, as the course teaches.

There are two targets, chosen by `UNDERCOVER_TARGET` in `.env`:

- `emulator` (the default): AWS Emulator on your own machine. Free, and gone when it stops.
- `aws`: your real AWS account. It costs money while the database runs.

Each target has its own variables file (`emulator.tfvars`, `aws.tfvars`) and its own state in `terraform.tfstate.d/<target>/`. Every command checks the account first: the emulator is always account `000000000000`, so the `emulator` target refuses any other account and the `aws` target refuses that one.

## Install

1. **Terraform 1.10 or later**
   - Linux: the package from [HashiCorp's install page](https://developer.hashicorp.com/terraform/install)
   - Mac: `brew install hashicorp/tap/terraform`
   - Windows (PowerShell): `winget install Hashicorp.Terraform`, then open a new terminal
2. **AWS Emulator**
   - Linux: the package, as the [AWS Emulator user guide](https://docs.aws.amazon.com/emulator/latest/userguide/) shows. `aws-emulator -v` checks it.
   - Mac and Windows: [Docker Desktop](https://www.docker.com/products/docker-desktop/), running. The first `up` builds the emulator's image from `emulator/Dockerfile`.
3. **Docker or Podman, on every system,** for the local Postgres container that holds the data on the emulator. With Podman on Linux, start its socket (`systemctl --user start podman.socket`) and set `DOCKER_HOST=unix:///run/user/<your user id>/podman/podman.sock` --> `DOCKER_HOST=unix:///run/user/1000/podman/podman.sock`.
4. **A database password** in `.env`. Make one with:

   ```
   uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   and add the line `DB_PASSWORD=<that password>` to `.env`.

## Commands

Run these from the repo root, on any system:

| Command                         | What it does                                                                      |
| ------------------------------- | --------------------------------------------------------------------------------- |
| `uv run infra/manage.py up`     | Checks the account, starts the emulator if it's the target, and applies Terraform |
| `uv run infra/manage.py status` | Shows the target, account and database, and whether the database answers          |
| `uv run infra/manage.py down`   | Destroys what Terraform made, and stops the emulator if `up` started it           |

On `aws`, `up` and `down` show Terraform's plan and wait for you to type `yes`. The emulator runs with telemetry off.

On the emulator, `up` takes about 90 seconds and is safe to run again. Starting the emulator again after it stops means running `up` again, since the emulator keeps nothing.

## podman on linux

```shell
systemctl --user start podman.socket
export DOCKER_HOST=unix:///run/user/1000/podman/podman.sock
uv run infra/manage.py up
```

## The database

`up` writes the database's address into `.env` as `DATABASE_URL`, so `npm run dev` and `npm run seed` use it, and `down` takes it out. It never prints it.

- **On AWS:** one `db.t4g.micro` Postgres 17 instance in one zone, with encrypted storage, no backups and no final snapshot. Its endpoint is public, because Lambda and AgentCore Runtime have no fixed addresses outside a VPC; a long password and TLS, which the database forces, protect it. It holds only fictional data. Connections verify the server's certificate against the [RDS certificate bundle](https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem), which is downloaded to `infra/.run/` the first time.
- **On the emulator:** Terraform still creates the RDS instance on the emulator, but the emulator's database only imitates Postgres: it's a translation layer over SQLite, with no schemas, row locks or advisory locks. So a local `postgres:17` container on `127.0.0.1:55432` holds the data, on every system. `down` stops it, and its data goes with it.

The notebooks never need to know which: `week3_infra.database_url()` gives the address.

## In a notebook

After `load_dotenv(override=True)`:

```python
import week3_infra as infra

session = infra.connect()
database_url = infra.database_url()
```

`connect()` points boto3 at the target, checks the account and returns a session. On the emulator it also makes `requests` and `httpx` trust both the emulator and public sites. Don't print `database_url`: it holds the password. `infra.needs_aws("The Gateway")` stops a cell on the emulator, for the parts the emulator can't do.

## Going to AWS

1. An administrator attaches `undercover-infra-policy.json` to the `undercover` user, whose course policy has no RDS permissions.
2. Check the price: `db.t4g.micro` is about $12 a month before storage, and it charges while it runs.
3. Set `UNDERCOVER_TARGET=aws` in `.env` and run `uv run infra/manage.py up`.
4. When the labs are done, run `uv run infra/manage.py down`.

## Lambda functions on the emulator

The emulator's Lambda can't run our functions, so on the emulator `week3_infra.function_address()` runs a function's package locally in AWS's own Lambda image, `public.ecr.aws/lambda/python:3.12`, after the notebook has created the function on the emulator:

```python
app_url = infra.function_address(FUNCTION_NAME, url_config["FunctionUrl"], PACKAGE, settings)
```

On AWS it returns the Function URL unchanged. On the emulator it starts a container named `undercover-lambda-<name>` with the package mounted read-only at `/var/task`, the function's handler and environment, and `local_lambda/adapter.py` in front of the Lambda runtime. The adapter turns each HTTP request into a Function URL event and the reply back into HTTP, on `127.0.0.1` only. With `auth="AWS_IAM"` it refuses a request without a valid signature from the emulator's credentials. Each container handles one request at a time, like one copy of a function.

The functions reach the local Postgres as `undercover-postgres:5432` on the `undercover` network; `week3_infra.lambda_database_url(PACKAGE)` gives that address. On AWS it gives the RDS address with TLS verified, and copies RDS's certificates into the package. `infra.stop_functions()` removes the local runs, and `down` does too. Packages are built for x86-64, so on an Apple silicon Mac they run under emulation, more slowly.

What the local runs don't test: a Function URL's own limits and error pages, and TLS to the database.

## What the emulator can't do

On AWS Emulator 1.0.1285, a Lambda function runs on the emulator's own Python, which has no C extensions, no `ssl` and a partial `socket`. So a Lambda function on the emulator can't reach the database or an HTTPS address. Gateway targets and Policy in `ENFORCE` mode don't work either, and its RDS database only imitates Postgres.

## Checks

- `terraform -chdir=infra test` checks the AWS plan with a stand-in provider: TLS forced on, encrypted storage, the `project = undercover` tag, no backups or final snapshot, and the account checks. It needs no account.
- `npm run check` runs the Python tests for `manage.py` and the notebook helper. They use stand-ins and need no emulator, Terraform or AWS.

Settings: `UNDERCOVER_EMULATOR=docker` runs the emulator in Docker even where the Linux package is installed.
