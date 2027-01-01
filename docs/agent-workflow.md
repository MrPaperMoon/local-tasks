# How agents share a project

An agent needs to claim work, reproduce its inputs, and leave a result that another process can use. The MCP server and CLI expose the same engine. A browser board is optional.

[Quick start](../README.md) · [Operator guide](guide.md) · [Agent instructions](../plugins/local-tasks/skills/tasks/SKILL.md)

## Workflow guarantees

| ID | Given | Action | Expected result |
| --- | --- | --- | --- |
| C1 | APP and DOC have files with identical names. | An APP client requests DOC-1, its history, a file, or a dependency on it. | The request fails without disclosing DOC data. The APP overview, search, and history cover APP alone. |
| C2 | APP-3 requires APP-1 and APP-2. APP-1 is done and APP-2 is in review. | An agent tries to start or finish APP-3. | APP-2 still blocks APP-3. An agent can claim independent work such as APP-4. |
| C3 | Both prerequisites of APP-3 are done. | Two agents try to claim APP-3 by key at the same time. | One gets the work and its inputs. The other gets a conflict. The engine protects those inputs during work, including the interval between handoff and acceptance. |
| C4 | An agent has saved two revisions of a file. | A second process reads the revision pinned in the report from a restored backup. | The bytes, author, size, and SHA-256 digest match. The original directory can be offline. |
| C5 | An owner hands off a result with a next step. The team adds 35 comments. | The recipient starts a new session without the chat history. | The task still includes the assignment, report, and exact revision IDs. Reopening or releasing a task preserves a separate reason. A stale write from the previous owner fails. |
| C6 | An operation changes ownership, a dependency, or an artifact. | Recording the event fails. | The engine rolls back the whole operation. After a successful write, `after` lets other processes read events in ascending ID order. |
| C7 | A planner loses a response to `create_task`. | It retries with the original `request_id`, agent name, and inputs. | The original task key returns with its current state and `replayed: true`. Different details under that ID conflict. No second task or event appears. |
| C8 | A task has a parent, a related task, and a prerequisite. | An agent inspects all three links. | Both ends show each link. Only the prerequisite gates the claim. The engine rejects a second parent and cycles in the hierarchy. |
| C9 | A task is ready when an agent asks for context. | Someone else claims it before that agent writes. | The first preview explains the available action. The stale claim fails. A new preview explains why the claim is unavailable. |
| C10 | A reserved task has two blockers. | Both finish and the reservation changes later. | Only the last completion emits a readiness notice. The original recipient still sees it. Filtered pages advance even when they contain no notices. |

## How the engine enforces these guarantees

The following pseudocode describes the transaction boundaries and checks. For the actual tool names and fields, see the [MCP definitions](../plugins/local-tasks/local_tasks/actions.py).

```text
Open a project                                                     C1
  Select the file bound to this project.
  Check the schema, single project key, and workspace ID.
  Reject a mismatched binding before reading tasks.
  Repeat the check inside every transaction, even on open sessions.
  Expose a session with a fixed project.

Create a task with a request ID                                    C6, C7
  Normalize inputs, including task links, and start a write transaction.
  Look up the ID for this project and agent.
  If found, compare the original inputs and reject changes.
  Return the current task on a match, even if someone edited it.
  Otherwise save the task, ID, links, and events in the same transaction.

Claim a task by key or from the queue                              C2, C3
  Begin a write transaction.
  Exclude archived work, other agents' reservations, and blocked tasks.
  For a specific blocked key, return its unfinished prerequisites.
  For the queue, prefer the agent's reservations over shared work.
  Record the owner, state, new version, and event.
  Read inputs from prerequisite reports in the same snapshot.
  Commit and return the context.

Link a task to a prerequisite                                      C1, C2
  Check both keys and the dependent task's version.
  Reject self-links and paths from the prerequisite back to the task.
  Reject changes while the recipient has yet to accept a handoff.
  Reject a new unfinished prerequisite once work has started.
  Record the edge and its event atomically.

Group or reference tasks                                          C1, C8
  Check the two keys, source version, assignment, and handoff state.
  For a parent, enforce a single parent and check its ancestors.
  For a symmetric reference, store the pair in a consistent order.
  Update the source version and index the change in both histories.
  Leave the dependency graph and eligibility unchanged.

Explain a transition                                               C9
  Run the transition checks for the caller in the current read snapshot.
  Return the required arguments or the reason the action cannot proceed.
  Recheck the conditions inside the subsequent write transaction.

Reopen a completed task                                            C3
  Check the version and completed state.
  Refuse if a dependent is active, awaiting handoff, in review, or done.
  Return the task to the queue and record the reason.
  Mark waiting dependents as blocked again and record their events.

Publish a file revision                                            C4
  Check the task version, owner, and expected file revision.
  Add the next revision with a digest, timestamp, and author.
  Record the event without duplicating the file contents in history.

Report a result                                                    C5, C6
  Check ownership, the version, and all prerequisites.
  Verify that the selected revisions belong to this task.
  For a handoff, record the recipient and the next step.
  On completion, notify dependents of their remaining blockers.
  Commit the transition and report together or roll back all changes.

Resume work                                                        C5, C6
  Find the last report independently of the number of newer comments.
  Keep a return reason separate from the report and its pinned files.
  Return the task, inputs, output references, and recent events.
  Read events after the saved cursor and advance it after processing.

Poll for changes                                                   C10
  Store the readiness recipient when the last blocker clears.
  Scan the next page of committed events after the caller's cursor.
  Include shared readiness and notices addressed to the caller.
  Apply the optional kind filter and return the last ID scanned.
  Refresh context before acting on any historical notice.
```

## Checking two competing claims

Put `APP-2` in review and try to claim `APP-3` both by key and through the queue. The explicit claim names `APP-2` as a blocker. The queue skips `APP-3` and can return independent work. Finish `APP-2`, then send two simultaneous claims for `APP-3`. Each claim checks eligibility inside a SQLite write transaction. Only one can change the owner.

Run `python3 -B -m unittest -v` from the repository root to exercise the [test suite](../tests/).
