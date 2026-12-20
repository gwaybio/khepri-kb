# If you dispatch with Hermes `message_agent`

Other runtimes: apply the same verify-in-the-repo rules to your dispatch/handoff tool.

- Loop guard (`gateway.bot_loop_guard.max_hops`, default 4): a turn started from an agent's completion notification inherits a hop count, so `message_agent` can return "already reached its limit of 4 messages" and send nothing. Do not retry in that turn. Verify the agent's work, report to the user, draft the message, say it is unsent, and send it at the start of the next turn the user starts.
- When one turn must reach more than four agents, put the dispatches that unblock others first and the FYI/retraction messages last; each send spends one hop whether or not a reply is expected.
- A "process completed (exit 0)" notification with empty output only means the delivery ran. Check git/GitHub (branch SHAs, newest issue comments) to see what the agent did. The reply text, when present, is in the notification JSON.
- Delivery processes can be killed (exit code -15) when the session drops; the repo then shows no new commits. Verify with `git fetch` before resending, and mark resends "RESEND, continue from where you are".
- A message to an agent whose last message was "no reply needed" can bounce; re-send next turn.
- Check what the user has already dispatched before adding to an agent's queue; the PI dispatches agents directly too. Look at the PR/issue first, and do not propose a task for an agent already working that item.
- When the user changes their mind after you sent: call `message_agent` with `cancel=<delivery_id>` and the same `target`. Status `stopping` means the agent's turn was running and is told to stop (confirm later in the repo that nothing was pushed: `git rev-list --count <base>..origin/<branch>`, `git worktree list`). Status `settled` means it was already delivered and cannot be cancelled: send a short notify-only retraction (`expects_reply=false`) saying to disregard it and restoring any rule the first message changed (e.g. permission to push to a branch). A cancelled delivery later exits 1 with `cancelled`: that is not a failure.
- A message that grants one agent permission to push to another agent's branch should name the owner as a second recipient only when you intend to; if it is later cancelled, the owner needs the retraction too.
- Every dispatch should say what the reply must contain and which output is NOT wanted (e.g. "no PR", "scoping only"); agents otherwise open PRs or start adjacent issues.
- "Do not dispatch" / "pause" means recommend only; queued earlier messages still deliver. Hold any follow-on dispatch to a paused agent until the PI releases it.
