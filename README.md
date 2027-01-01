![Local Tasks, a local task tracker for AI agents. An agent connects through MCP or the CLI to one SQLite database per project.](docs/images/cover.svg)

**Local Tasks gives Codex and other AI agents a shared task list that lasts beyond a chat.** Keep one copy of the tracker on your machine and connect it to as many projects as you need. Each project has its own SQLite database for tasks, dependencies, file revisions, and history.

A new agent session can see where the last one stopped, claim work that is ready, and read the exact files another agent used. Agents work through the **Model Context Protocol (MCP)** or the **CLI**. The browser board is optional.

[Quick start](#quick-start) · [MCP tools](#mcp-tools) · [CLI example](#try-it-from-the-cli) · [Presentation (PDF)](docs/presentation.pdf) · [Guide](docs/guide.md)

## Quick start

Run these commands from the Local Tasks directory with **Python 3.9+** and its standard SQLite module. On Windows, use `python tasks` in place of `./tasks`. No package installation or hosted service is required.

Choose a project key and replace `../my-project` with the directory where your agent works.

```sh
./tasks init APP "My project" --dir ../my-project
./tasks config APP --actor builder --format codex
```

The first command creates `.data/projects/APP/tasks.sqlite3` and records the directory binding. It leaves your project files alone. The second prints settings without changing your client.

- **Codex** — Copy the printed TOML into the [trusted project’s `.codex/config.toml`](https://developers.openai.com/codex/mcp/).
- **Other MCP clients** — Run `./tasks config APP --actor builder` for JSON. To start a server over stdio yourself, run `./tasks mcp APP --actor builder`.
- **Scripts** — Run `./tasks workspace APP --actor builder` to get JSON directly. The CLI works with the MCP server stopped.

Give each agent a distinct name and reuse it across sessions. Each MCP process stays bound to one project and agent. For a second project, repeat the setup with a new key and folder.

Once connected, try this prompt.

> Use Local Tasks to show what I can resume, which tasks I can claim, and what is blocking the rest.

## MCP tools

| What the agent needs | How to get it |
| --- | --- |
| Resume work | Call `workspace`, then `get_context` for an active task. Check `allowed_actions` for required fields and `unavailable_actions` for reasons. |
| Create a task safely | Supply a stable `request_id` to `create_task`. Retry with the same details and agent name to get the same task back. |
| Organize work | Use `set_dependency` for prerequisites. Use `set_relation` for a parent or a two-way reference. Only dependencies block work. |
| Start work | Call `claim_task`. The engine checks prerequisites and assigns one owner in the same transaction. |
| Share a result | Save revisions with `publish_artifact` and pin their IDs in `report_task`. The next agent can read them with `get_artifact`. |
| Catch up | Poll `list_notifications` for handoffs, reviews, returns, and newly unblocked tasks. Use `list_events` for the full history. |

[Agent instructions](plugins/local-tasks/skills/tasks/SKILL.md) · [Workflow guarantees](docs/agent-workflow.md) · [Recovery](docs/guide.md#recover-interrupted-work)

## Try it from the CLI

Start with the empty `APP` project above. The planner creates two tasks. The second waits for the first and belongs to the reviewer.

```sh
./tasks add APP "Check the project binding" --actor planner --request-id check-binding
./tasks add APP "Review the setup" --actor planner --request-id review-setup \
  --depends-on APP-1 --assignee reviewer
```

Run those two commands again. Each response includes `"replayed": true` and the original task key. Reusing an ID with different details returns `conflict`. Without an ID, each call creates a new task.

```sh
./tasks next APP --actor builder
./tasks workspace APP --actor builder
./tasks publish APP-1 --actor builder --version 2 \
  --name checks.txt --text "workspace returned APP for builder"
./tasks done APP-1 --actor builder --version 2 \
  --summary "Confirmed the project binding" --verification "workspace returned APP for builder"

./tasks inbox APP --actor reviewer --after 0 --kind ready
./tasks next APP --actor reviewer --pretty
```

The reviewer gets a readiness notice, then claims `APP-2`. The result includes the builder’s report at `inputs[0].report`. Pass its `artifacts[0].id` to `./tasks read <ID> --project APP` to read `checks.txt`.

The claim brought `APP-1` to task version 2. Publishing a file has its own revision counter and leaves the task version unchanged. In scripts, use the returned `version`. If another agent changed the task, refresh its context before retrying.

## Optional local board

```sh
./tasks board --project APP
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/) to inspect the queue, dependency graph, artifacts, and history. The example below shows a project with five tasks. Stop the board at any time without interrupting agents.

![The Local Tasks queue shows who owns each task and which prerequisites are still open.](docs/images/board.png)

Omit `--project APP` for the project catalog and a temporary demo. Any local process with access to the port can read the projects served by that board. The tracker rejects cross-project links and file references. Use OS permissions to restrict untrusted processes with CLI or filesystem access.

## Test and package

```sh
python3 -B -m unittest -q
python3 -B scripts/package_plugin.py
```

The archive at `dist/local-tasks.zip` contains the engine, board, plugin manifest, and agent instructions. It excludes project data and client settings.

For [AI Office](https://github.com/MrPaperMoon/ai-office), run `./tasks office APP --markdown` to export a `team-dashboard` snapshot. See the [guide](docs/guide.md) for project bindings, inbox cursors, file limits, and [backups](docs/guide.md#migration-and-backups).
