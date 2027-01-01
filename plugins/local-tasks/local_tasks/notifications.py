"""Turn committed project events into an agent's inbox without storing a second log."""

NOTIFICATION_KINDS = ("ready", "handoff", "review", "returned")


def notification(event, actor):
    data, source = event["data"], event["kind"]
    if source in ("prerequisite_changed", "dependency_removed") and "ready_for" in data:
        # An empty recipient means the task became available to the shared queue.
        kind, recipient = "ready", data["ready_for"]
    elif source == "task_handed_off":
        kind, recipient = "handoff", data.get("to_agent")
    elif source == "task_reviewed":
        kind, recipient = "review", data.get("to_agent") or event["actor"]
    elif source in ("task_reopened", "task_released", "task_recovered"):
        kind = "returned"
        # Imported history can predate structured assignment changes.
        changes = data.get("changes")
        previous = changes.get("assignee") if isinstance(changes, dict) else None
        recipient = previous[0] if isinstance(previous, list) and previous else None
    else:
        return None
    if recipient != actor and not (kind == "ready" and recipient == ""):
        return None
    notice = {"id": event["id"], "kind": kind, "event": source, "key": event["task"],
              "title": event["task_title"], "actor": event["actor"], "recipient": recipient,
              "created_at": event["created_at"]}
    for field in ("version", "requires", "reason", "next_step"):
        if field in data:
            notice[field] = data[field]
    return notice
