![Local Tasks. One SQLite file per project. An analyst on APP-1 passes api.json to a developer on APP-2.](docs/images/cover.svg)

**AI agents share tasks and files locally through MCP or the CLI.** An analyst approves `api.json` and ends the session. A developer starts a fresh session, claims the next task, and gets the analyst’s report, verification results, and the exact file revision the analyst approved.

[Quick start](#quick-start) · [Agents and MCP](#agents-and-mcp) · [Demo project](#demo-project) · [Presentation (PDF)](docs/presentation.pdf) · [Guide](docs/guide.md)

## Quick start

Run the commands from the repository root with **Python 3.9+** and its standard SQLite module. The CLI works on its own. The plugin and browser board are optional.

Start with a fresh `APP` project. The developer’s task, `APP-2`, waits for the analyst to finish `APP-1`.

```sh
./tasks init APP "Order API client"
./tasks add APP "Agree on the order endpoint"
./tasks add APP "Build the client" --depends-on APP-1

./tasks next APP --actor analyst
./tasks publish APP-1 --actor analyst --version 2 \
  --name api.json --text '{"method":"POST","path":"/orders"}'
./tasks done APP-1 --actor analyst --version 2 \
  --summary "Agreed on POST /orders" --verification "Checked method and path"

./tasks next APP --actor developer --pretty
```

The last command claims `APP-2`. Its JSON response includes the analyst’s report in `inputs[0].report`. Copy the ID from `inputs[0].report.artifacts[0].id` and run `./tasks read <ID> --project APP` to read the contract.

Here `--version 2` is the **task version** after the claim. **File revisions** start at 1 and advance independently. In scripts, use the `version` returned by the engine.

<details>
<summary><strong>What if a newer draft exists when the analyst signs off?</strong></summary>

Continue in the same project. Save the ID of the approved file, publish a second draft, then pin the first revision in the report.

```sh
./tasks add APP "Approve an API version"
./tasks claim APP-3 --actor analyst

approved=$(./tasks publish APP-3 --actor analyst --version 2 \
  --name api.json --text '{"path":"/v1/orders"}' |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])')

./tasks publish APP-3 --actor analyst --version 2 --expected-revision 1 \
  --name api.json --text '{"path":"/v2/orders"}'
./tasks done APP-3 --actor analyst --version 2 --artifact "$approved" \
  --summary "Keep v1" --verification "Approved the v1 endpoint"
./tasks context APP-3 --pretty
```

The report in `last_report.artifacts` points to revision 1. The top-level `artifacts` list shows revision 2. Run `./tasks read "$approved" --project APP` to retrieve `/v1/orders`.

</details>

## Agents and MCP

```sh
./tasks config APP --actor developer
```

This prints launch settings for an MCP client and leaves its configuration untouched. To run the server directly over stdio, use `./tasks mcp APP --actor developer`. Give each agent a stable name so it can resume work across sessions.

| Goal | MCP call |
| --- | --- |
| Resume work | Call `workspace`, then `get_context` for a task in `active`. |
| Start a task | Call `claim_task`. The engine checks prerequisites and assigns one owner in a single transaction. |
| Read an input | Pass an ID from `inputs[].report.artifacts` to `get_artifact`. |
| Hand off a result | Save files with `publish_artifact`. Call `report_task` with `key`, `version`, `outcome="handoff"`, `to_agent`, `next_step`, `summary`, `verification`, and the pinned `artifact_ids`. |
| Catch up | Call `list_events` with `after` set to the last event ID processed in this project. |

**One project per MCP session.** Each server process works as one agent in one project. The queue, dependencies, file contents, and event log live together in `.data/projects/APP/tasks.sqlite3`. The engine rejects cross-project links. A local operator with CLI and file access can choose another database. Use OS permissions to isolate untrusted processes.

If a write returns `conflict`, call `get_context` again and check the owner and `version`. After an interruption, resume with the same agent name or [return the task to the queue](docs/guide.md#recover-interrupted-work).

[Agent instructions](plugins/local-tasks/skills/tasks/SKILL.md) · [Workflow guarantees](docs/agent-workflow.md) · [Backups](docs/guide.md#migration-and-backups)

## Demo project

```sh
./tasks board
```

Open the [checkout graph](http://127.0.0.1:8765/demo/#graph). The temporary `WEB` project lasts until you stop the server. Open the [project catalog](http://127.0.0.1:8765/) to inspect your own `APP` project.

### Why are the checkout tests waiting?

`WEB-5` needs both the order API and the checkout form. The API is in review on `WEB-3`, and another agent is building the form on `WEB-4`. In the meantime, an agent can claim independent work such as `WEB-9`.

![The WEB dependency graph. Dashed arrows from WEB-3 and WEB-4 show the unfinished prerequisites of WEB-5.](docs/images/dependencies.png)

### What does the reviewer see?

Open [WEB-3](http://127.0.0.1:8765/demo/#queue/WEB-3). The developer `api-dev` sent `qa-runner` three test results, a sample response, and a request to check the shipping fee. Open `response.json`. Why does a 3,000 RUB total include shipping? The 2,750 RUB subtotal falls below the free shipping threshold, so the API adds 250 RUB.

![The WEB-3 report pins checks.txt and response.json. The reviewer can also read the reports from WEB-1 and WEB-2.](docs/images/review.png)

To show only one project, stop the server and run `./tasks board --project APP`. Other local processes can read the board on `127.0.0.1`.

## Test and package

```sh
python3 -B -m unittest -q
python3 -B scripts/package_plugin.py
```

The archive at `dist/local-tasks.zip` contains the engine, local board, plugin manifest, and agent instructions. Project databases and client settings stay on your machine.

For [AI Office](https://github.com/MrPaperMoon/ai-office), run `./tasks office APP --markdown` to export a `team-dashboard` snapshot. The [guide](docs/guide.md) covers directory bindings, migration, and file size limits.
