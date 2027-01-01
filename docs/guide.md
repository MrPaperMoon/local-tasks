# Local Tasks guide

[Overview and quick start](../README.md) · [Workflow guarantees](agent-workflow.md) · [MCP instructions](../plugins/local-tasks/skills/tasks/SKILL.md)

Each project keeps its queue, dependency graph, file revisions, and history in one SQLite database. Agents use `claim_task` to start work or `get_context` to resume it. Both return the reports and file IDs needed for the next step. The local board reads the same data.

Run the examples from the repository root with Python 3.9+ and SQLite. All runtime dependencies are in the Python standard library. On Windows, replace `./tasks` with `python tasks`.

## Two agents, one result

The examples in this guide build on each other and assume a fresh `APP` project. If you already ran the README example, open a new Bash or Zsh session in the repository root and run `export LOCAL_TASKS_HOME="$(mktemp -d)"`. Commands in that shell will use a separate temporary directory.

```sh
./tasks init APP "Example"
./tasks add APP "Define the API contract"
./tasks add APP "Build the client" --depends-on APP-1
./tasks workspace APP --actor analyst
./tasks next APP --actor analyst
./tasks publish APP-1 --version 2 --actor analyst --name api.json --text '{"v":1}'
./tasks done APP-1 --version 2 --actor analyst --summary "Contract ready" --verification "Parsed the JSON"
./tasks next APP --actor developer --pretty
```

At first, `APP-1` blocks `APP-2`. Once the analyst finishes, the last command claims `APP-2` for the developer. The response includes the analyst’s report and a revision ID at `inputs[0].report.artifacts[0].id`. Pass that ID to `./tasks read <ID> --project APP`.

Use the returned `key` and `version` in scripts. Run `./tasks --help` to list the commands. Data commands print UTF-8 JSON to stdout. Failures write to stderr and return a nonzero exit code. Read both streams as UTF-8, including redirected output and Markdown exports.

## Run MCP from the local directory

```sh
./tasks config APP --actor developer
./tasks mcp APP --actor developer
```

The first command prints launch settings for your MCP client. It leaves the client’s configuration intact. The second runs the server over stdio and waits for JSON-RPC input. If you run the server by hand, press Ctrl+C before continuing with the examples.

For **Codex**, run `./tasks config APP --actor developer --format codex`. Copy the printed `[mcp_servers.local-tasks]` table into the [trusted project’s `.codex/config.toml`](https://developers.openai.com/codex/mcp/). Replace an existing table of the same name instead of adding a second one. The output contains machine-specific paths. Keep it local and regenerate it if you move the tracker or restore a backup.

Give each agent a distinct, stable name. Without one, the server generates a name for the session. Start with `workspace`. Use `get_context` for work you already own and `claim_task` to start a new task. See the [agent instructions](../plugins/local-tasks/skills/tasks/SKILL.md) for the full sequence and the [workflow guarantees](agent-workflow.md) for the behavior under contention.

## Select a project

In a checkout, the default database is `.data/projects/<KEY>/tasks.sqlite3`. In an unpacked plugin, the default is `~/.local-tasks/projects/<KEY>/tasks.sqlite3`. A project key starts with an ASCII letter and contains up to 12 ASCII letters and digits in total. Task keys include the project key, as in `APP-1`.

| Operation | Command |
| --- | --- |
| Create a project and bind it to the current directory | `./tasks init DEV "Development" --dir .` |
| List projects and find the closest binding | `./tasks projects` |
| Bind another directory | `./tasks project DEV --version 1 --dir /absolute/path` |
| Use a different storage root | `./tasks --root /absolute/storage projects` |
| Serve a single project | `./tasks board --project DEV` |
| Find tasks with unfinished prerequisites | `./tasks list DEV --blocked` |
| Read history in insertion order | `./tasks log DEV --after 0 --limit 50` |
| See an agent’s assignments and queue | `./tasks workspace DEV --actor builder` |
| Get the context of a task | `./tasks context DEV-1` |

Set `LOCAL_TASKS_PROJECT` or bind a directory to omit the project argument. For nested bindings, the closest active directory wins. A command with a task key can infer the project from the key. If you explicitly select a project, the engine rejects keys that belong elsewhere. A directory binding leaves the files in that directory alone.

- `LOCAL_TASKS_HOME` sets the storage root. `LOCAL_TASKS_ACTOR` sets the agent name.
- Use `--db` or `LOCAL_TASKS_DB` to open an existing single-project database. The output of `config` pins the absolute path, project key, and internal workspace ID. Commands copied from the board use the same checks. Replacing the database with another workspace that uses the same key invalidates the binding. Without a project or a binding, `mcp` returns `unbound`.
- To use `plugins/local-tasks/mcp.json` directly, supply `LOCAL_TASKS_PROJECT` and, if needed, `LOCAL_TASKS_HOME` in the process environment. If the client cannot set environment variables, use the output of `./tasks config KEY --actor NAME`. No installation is required.
- The local operator manages the catalog, project creation, migration, backups, and forced recovery. MCP tools offer no project switch, actor override, or local path for file imports.
- The engine assumes trusted local processes. A user with file or CLI access can choose a database and an agent name. Use OS permissions to restrict untrusted processes. A task can mention another project in plain text, but that mention creates no link.

## Agent workflow

### Retry task creation

Generate a `request_id` for each logical task **before** sending `create_task`. Keep that ID and the original arguments until you have the result. Use `--request-id` with `./tasks add`. The ID is a nonempty string of up to 128 characters after trimming. The project database and agent name define its scope.

| Request | Result |
| --- | --- |
| First use of an ID | The engine commits the task, its links, history, and the ID together. The response has `replayed: false`. |
| Same ID and normalized inputs, even after a restart | The response has `replayed: true` and the current state of the original task. The task may have changed or been archived. No new task or event is written. |
| Same ID with different inputs | The engine returns `conflict`. Check the original request before choosing a new ID. |
| No ID | Each successful call creates a separate task, even if the titles match. |

The comparison uses the original creation fields with defaults applied. Order does not matter for `depends_on` or `related_to`. Tag order matters because the board displays it. A failed transaction leaves the ID available for a corrected request. Use a stable `--actor` to retry across processes or switch between CLI and MCP.

### Choose a task

`workspace` returns three lists in a single snapshot.

| Field | Meaning |
| --- | --- |
| `active` | Your work in progress or in review. Resume it with `get_context`. |
| `ready` | Work available to you. A successful `claim_task` gives you ownership. |
| `blocked` | Waiting tasks. Each `blocked_by` list identifies the unfinished prerequisites. |

Each list defaults to 15 items. Use `list_tasks` with pagination for longer lists. Its `ready` filter includes tasks reserved for other agents. Use `workspace.ready` for your own queue.

Without a key, `claim_task` first looks for work reserved for the caller, then for unassigned work. Within each group it sorts by priority, due date, and task number. The eligibility check and assignment share a transaction, so two agents cannot both claim the same task.

Tasks move from `todo` to `in_progress` to `done`, with an optional `review` step. A task stays blocked until every prerequisite is done.

### Choose the right link

All links stay inside the project. These examples use a separate project key, `DEV`, and assume `DEV-3` is at version 1. Choose one row for the relationship you need.

| Intent | CLI | MCP | Effect |
| --- | --- | --- | --- |
| Wait for a prerequisite | `./tasks link DEV-3 DEV-1 --version 1` | `set_dependency` with `requires="DEV-1"` | DEV-3 waits for DEV-1 to finish. |
| Group a subtask | `./tasks link DEV-3 DEV-1 --type parent --version 1` | `set_relation` with `target="DEV-1"` and `relation="parent"` | DEV-3 has one parent. DEV-1 lists it in `children`. |
| Connect related work | `./tasks link DEV-3 DEV-1 --type related_to --version 1` | `set_relation` with `target="DEV-1"` and `relation="related_to"` | Both tasks show each other under `related_to`. |

For each MCP call include `key="DEV-3"` and `version=1`. To remove a link, use `unlink` or pass `action="remove"` with the latest version. Only the source task’s version changes. Both histories record the link. To change a parent, remove the old parent first. The engine rejects self-links and cycles in either the dependency graph or the parent hierarchy. Only dependencies affect eligibility.

You can also pass `depends_on` and `related_to` as lists and `parent` as a single task key to `create_task`. On the CLI repeat `--depends-on` and `--related-to` for each target and supply at most one `--parent`.

### Check available actions

Call `get_context` or run `./tasks context APP-2 --actor developer` before deciding what to do. `allowed_actions` maps each available transition to its tool, required arguments, and report outcome where relevant. `unavailable_actions` gives the error code, message, and any details such as `blocked_by` or `dependents`. For example, a task waiting for APP-1 identifies APP-1 under `unavailable_actions.claim.blocked_by`.

The preview covers `claim`, `done`, `review`, `handoff`, `release`, and `reopen` for the current agent. It reflects one snapshot. A write checks the rules again in a transaction. Refresh the context on a conflict because another agent may have claimed the task or changed the prerequisites.

### Hand off work or request a review

Continue from [Two agents, one result](#two-agents-one-result). The developer claimed `APP-2`, bringing it to version 2.

```sh
./tasks handoff APP-2 --actor developer --version 2 \
  --to tester --summary "Built the client" --verification "Imported the client successfully" \
  --next-step "Check how the client handles an empty response"
./tasks next APP --actor tester --pretty
./tasks done APP-2 --actor tester --version 4 \
  --summary "Handled an empty response" --verification "The regression test passed"
./tasks log APP-2 --after 0
```

In MCP, set `outcome="handoff"` or `outcome="review"` on `report_task`. If you omit `outcome`, the engine defaults to `done`.

A `handoff` reserves the task for the recipient, who must claim it. While `awaiting_handoff` is true, the engine protects the task’s dependencies and prevents anyone from reopening the inputs it used. An initial reservation on an unclaimed task does not yet lock its inputs. A `review` with `--to` puts the task directly in the reviewer’s `active` list.

### Recover interrupted work

Reconnect with the same agent name and call `workspace`, then `get_context`. The context includes the three most recent notes and the last report, even if many comments have pushed the report off the first page of history. The report’s revision IDs still work after someone publishes a newer draft.

- An agent can use `release` to give up its assignment.
- If `tester` stops after `next` and before `done`, the operator can run `./tasks recover APP-2 --version 4 --reason "Process stopped"`. This is an alternative ending to the example. After `done` succeeds, the task is already at version 5.
- The return event records the reason and previous assignment. The context keeps `last_return` separate from the work report in `last_report`.

### Versions and events

Supply the current task `version` for `edit`, `link`, `unlink`, `publish`, reports, and returns. Creation, `claim`, `next`, and comments do not require a version. On `conflict`, read the context again. Comments and artifact publications create events and leave the task version unchanged.

`list_events(after=…)` returns events in ascending ID order. Use `before` for older entries in reverse order. Keep a cursor per workspace and advance it after processing each event. Migrated event IDs can have gaps.

### Poll the agent inbox

Run `./tasks inbox APP --actor tester --after 0` or call `list_notifications`. The inbox reads committed events on demand. Use `--kind` or `kind` to select one category.

| Kind | Recipient |
| --- | --- |
| `ready` | The agent holding the reservation when the last blocker finished or was removed. An empty recipient means the task entered the shared queue. |
| `handoff` | The named recipient, who must claim the task. |
| `review` | The reviewer, or the reporting agent for a self-review. The task is already active. |
| `returned` | The previous assignee after a release, forced recovery, or reopening. |

`actor` on a notice identifies who caused the event. `recipient` records who could act at the time. Later assignments do not redirect old notices. A new unblocked task appears directly in `workspace.ready`. A `ready` notification only describes a transition from blocked to ready.

1. Start with `after=0` for history, or use the `cursor` from `workspace` to watch future changes. Resume from your saved cursor when one exists.
2. Process the page and save `next_after` even when `notifications` is empty. The limit counts **project events scanned** (default 50, maximum 200). Continue while `has_more` is true.
3. Keep separate cursors for each database, agent, and filter. Recheck `workspace` or `get_context` before acting. A notification can become stale and never grants ownership.

### When can a result be reopened?

After the tester finishes, try `./tasks reopen APP-1 --version 3 --reason "A new field is required"`. The engine returns `dependency_in_use` with `APP-2` in `dependents` because the client already used the contract. Both tasks stay complete. You can create a separate task for the new requirement.

Any agent in the project can reopen a completed task with its current version and a reason, provided no dependent is active, awaiting handoff, in review, or done. After a successful return, the next agent sees the reason in `last_return` and the previous report in `last_report`.

For an archived project, `workspace` returns `archived: true` and empty work lists. Each task’s context includes `project_archived: true`. Agents cannot start work in an archived project.

## Artifacts

SQLite stores the file contents alongside the name, revision, author, timestamp, media type, size, and SHA-256 digest. Once an import succeeds, the project has its own copy.

```sh
./tasks add APP "Prepare the data"
./tasks claim APP-3 --actor data
./tasks publish APP-3 --actor data --version 2 --name result.txt --text "First revision"
./tasks publish APP-3 --actor data --version 2 --name result.txt --text "Second revision" --expected-revision 1
./tasks artifacts APP-3 --pretty
```

- To import a local file, run `./tasks publish APP-3 ./result.bin --actor data --version 2`. Each revision can hold up to 16 MiB. The same name in another task has its own history. Publish to an unassigned task or one you own before completion.
- `./tasks read <ID> --project APP --out ./copy.bin` writes the verified bytes to a new file. MCP accepts text or base64. Each incoming stdio message has a 1 MiB limit, including JSON overhead. Use the CLI for larger uploads.
- `get_artifact` returns complete UTF-8 text or base64 chunks of up to 128 KiB of original bytes. Decode each chunk separately and follow `next_offset` until it is null.
- Pin a specific revision in a report with `--artifact <ID>`. Repeat the flag for multiple revisions. By default the report pins the latest revision of each name on the task. Use `--no-artifacts` to pin none. For approved inputs, read `last_report.artifacts` and `inputs[].report.artifacts`.

## The board and AI Office

Run `./tasks board` from the repository root and open the [board](http://127.0.0.1:8765/). On macOS, you can also launch `Open Board.command`. The [demo project](http://127.0.0.1:8765/demo/) lives in a temporary directory until the server stops.

![The dependency graph for the WEB checkout project](images/dependencies.png)

In the [demo graph](http://127.0.0.1:8765/demo/#graph), `WEB-5` waits for `WEB-3` and `WEB-4`. Select `WEB-3` to see the developer’s report.

![The queue and the report from api-dev with inputs for qa-runner](images/review.png)

Open `response.json` under **Pinned revisions**. The revision has its own ID and checksum.

Call `get_artifact` using a file revision ID from a report in **the same project** as the agent. For example, in `APP`, use the `api.json` revision ID from the `APP-1` report. An ID from the temporary demo returns `not_found` in `APP`.

### Data access

The catalog lets you create a project. The queue, graph, files, and history are read-only on the board. Running with `--project` disables the catalog and demo. Any local process with access to the port can read the projects served by that board. MCP and CLI clients work with the board switched off.

If a different storage root appears on the same port, the board clears stale commands and loaded data. It skips any automatic retry of a pending write. When you create a project in the UI or use a copied command, the engine checks the catalog first.

If a storage directory has been replaced, or a previously missing `projects/` directory appeared after you copied the command, the CLI returns `scope_changed`. Reopen the catalog and copy a fresh command.

### AI Office snapshots

Run `./tasks office APP --markdown` to print a snapshot in the [AI Office team-dashboard format](https://github.com/MrPaperMoon/ai-office/blob/fbcc282146d1cb4e2eeff1ed427b64dce9d8726d/skills/implement-android-code/references/team-dashboard.md). Use `./tasks office --demo --markdown` for a separate temporary example with the same tasks as the demo board. The command `./tasks office WEB` always targets the regular `WEB` workspace. Omit `--markdown` for JSON.

The snapshot contains tasks, current assignments, dependencies, and up to 20 recent events per task. Review appears as a stage of active work. Only dependencies go into `links`, using the type required by the AI Office validator. Parent and related-task changes appear in history. The snapshot excludes file contents. Older events without saved state remain in the main event log. Markdown output has a 2 MiB limit. The command writes to stdout and leaves working documents untouched.

## Migration and backups

Existing v2 projects can use the new tools immediately. The first write that uses a request ID or a nonblocking link adds the relevant table inside the transaction. Backups preserve both. Older events without a recorded readiness recipient stay in history. The inbox never guesses their intended audience.

- To split a shared v1 database, stop the old writers. Run `./tasks migrate` or `./tasks migrate --source /path/to/tasks.sqlite3`. Each project gets a separate file with its original keys, versions, archives, and event IDs. Migration reads a single snapshot and leaves the source in place. Later writes to the old database stay there.
- A colliding key or path stops the migration. If the process stopped while publishing several projects, inspect `./tasks projects --all` and retry with `--root` pointing to a new empty directory. Existing files stay intact.
- Run `./tasks backup ./APP-copy.sqlite3 --project APP` for a self-contained copy with files and history. Check it with `./tasks --db ./APP-copy.sqlite3 --project APP workspace`. Always use the backup command for a live database because pending writes can be in its WAL file.
- A backup has a distinct workspace ID. After a restore, regenerate launch commands or `config` and restart agents. This ID helps detect accidental database replacement. Anyone with access to the file can read it.
- To use the copy in another directory, pass `--db` or place it at `projects/APP/tasks.sqlite3` while all processes are stopped. Keep only one copy of a given project key in a catalog.

## Test and package

`python3 -B -m unittest -v` runs the tests on temporary data, including multiple MCP processes and an HTTP server on a random loopback port. `python3 -B scripts/package_plugin.py` builds `dist/local-tasks.zip` with the engine and agent instructions. It excludes project data, client settings, and internal development files. After unpacking, run `python3 -B local-tasks/run.py --help` for the same CLI.
