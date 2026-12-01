---
name: agy-sidebar-session
description: Start, message, hand off, inspect, fork, wait on, stop, and export top-level Antigravity 2.0 sidebar sessions across local or SSH-reachable machines using agentapi and LanguageServerService ConnectRPC endpoints. Use when asked to open or manage a sidebar session, hand off work to another Antigravity host, compare quota across subscriptions, message another conversation, or call LanguageServerService RPCs.
---

# Antigravity Sidebar Session & Cross-Host Handoff (`agy-sidebar-session`)

Use the bundled [`scripts/agy-session.py`](scripts/agy-session.py) helper (or direct `agentapi` commands) to create and orchestrate top-level Antigravity 2.0 sidebar conversations locally or across SSH-reachable machines (`--host`) and call any of the 365 `LanguageServerService` ConnectRPC methods natively—without driving the GUI via computer use.

## Why this exists

- Antigravity's built-in `invoke_subagent` tool creates a nested child drawer (`nesting_depth > 0`) rather than a top-level sidebar session.
- Antigravity ships [`~/.gemini/antigravity/bin/agentapi`](references/language-server-rpcs.md) (wrapping `language_server agentapi`) and a local ConnectRPC server (`ANTIGRAVITY_LS_ADDRESS` + `ANTIGRAVITY_CSRF_TOKEN`, auto-discovered from live `~/.gemini/antigravity/daemon/hub_*.json` files when running outside an agent shell).
- Calling `agentapi new-conversation` (with `ANTIGRAVITY_PROJECT_ID` set to the target project UUID) creates a real top-level sidebar conversation (`nesting_depth: 0`, `hideFromConversationList: false`) under any registered project.
- With `--host <ssh-alias>`, `agy-session.py` streams itself over SSH (`python3 - ...`) so cross-machine handoff works with **zero files pre-installed on the remote host**, **zero GUI clicks**, and **zero CSRF tokens leaving the remote host**.

## Quick Commands (`scripts/agy-session.py`)

Run the helper via `python3 <skill-dir>/scripts/agy-session.py <subcommand>` (pass `--host <ssh-alias>` before or after any subcommand to target a remote machine):

```bash
# 1. Start a new top-level sidebar session (uses configured default_project unless --project is passed)
python3 scripts/agy-session.py new \
  --project my-repo \
  --title "New Session" \
  --prompt "Stand by for instructions in this session."

# 2. One-call cross-host handoff: launch on a remote Mac/Linux host, wait until idle, return reply
python3 scripts/agy-session.py --host devbox new \
  --model opus \
  --title "Cross-Host Review" \
  --prompt "Review the latest branch diff and return findings." \
  --wait --timeout-seconds 180

# Long handoff prompts can be read from a local file (forwarded cleanly over --host)
python3 scripts/agy-session.py --host devbox new \
  --title "Handoff Context" \
  --prompt-file /tmp/handoff.md \
  --wait

# 3. Send a message to an existing sidebar conversation (optionally --wait for the reply in 1 call)
python3 scripts/agy-session.py --host devbox send \
  --conversation <conversation-uuid> \
  --message "Follow up with the test results." \
  --wait

# 4. Probe all configured hosts in parallel (online status, projects, and Gemini/Claude quota)
python3 scripts/agy-session.py fleet
python3 scripts/agy-session.py quota --fleet
python3 scripts/agy-session.py quota --hosts local,workstation-a,workstation-b

# 5. Set per-user defaults (~/.config/agy-session/config.json)
python3 scripts/agy-session.py config \
  --set-default-project my-repo \
  --set-hosts local,workstation-a,workstation-b

# 6. List projects, recent sessions, metadata, export, fork, wait, stop
python3 scripts/agy-session.py --host devbox projects
python3 scripts/agy-session.py --host devbox list --limit 10
python3 scripts/agy-session.py metadata <conversation-uuid>
python3 scripts/agy-session.py export-md <conversation-uuid>
python3 scripts/agy-session.py fork <conversation-uuid>
python3 scripts/agy-session.py wait <conversation-uuid> --timeout-seconds 120
python3 scripts/agy-session.py stop <conversation-uuid>

# 7. Check advertised models, single-host quota, or call any LanguageServerService RPC
python3 scripts/agy-session.py models
python3 scripts/agy-session.py quota --summary
python3 scripts/agy-session.py rpc ListBackgroundTasks '{}'
```

## Per-User Defaults (`config.json` & Env Overrides)

`scripts/agy-session.py` reads optional per-user defaults from `~/.config/agy-session/config.json` (override path with `--config` or `AGY_SESSION_CONFIG`):

| Setting | Env Override | Purpose |
| --- | --- | --- |
| `default_project` | `AGY_DEFAULT_PROJECT` | Default project name/UUID for `new` (propagated automatically across `--host` unless `--project` is passed; pass `--project auto` to use the host's own default). |
| `hosts` | `AGY_FLEET_HOSTS` (CSV) | Default host list for `fleet` and `quota --fleet` (defaults to `["local"]`). |
| `ssh_timeout` | `AGY_SSH_TIMEOUT` | SSH `ConnectTimeout` in seconds (default `10`). |

## Model Aliases & Separate Non-Gemini Quota

Antigravity tracks **Claude / GPT** models in a separate quota bucket (`3p-weekly`, `3p-5h`) from **Gemini** (`gemini-weekly`, `gemini-5h`). Use `fleet` or `quota --fleet` to compare headroom across hosts before dispatching, and pass short aliases via `--model`:

| Human Label | Exact `--model` ID | Short Alias |
| --- | --- | --- |
| **Claude Opus 5.5 (High/Med/Low)** | `claude-opus-5-5-{high,medium,low}` | `opus`, `opus-5.5`, `opus-high`, `opus-medium`, `opus-low` |
| **Claude Sonnet 5.5 (High/Med/Low)** | `claude-sonnet-5-5-{high,medium,low}` | `sonnet`, `sonnet-5.5`, `sonnet-high`, `sonnet-medium`, `sonnet-low` |
| **Gemini 4 Argon (High/Med/Low)** | `gemini-4-argon-{high,medium,low}` | `argon`, `argon-high`, `argon-medium`, `argon-low` |
| **Tier Aliases** | `flash_lite`, `flash`, `pro` | Passed directly to `agentapi` |

## Direct `agentapi` CLI Reference

When you only need the 3 built-in CLI commands locally inside the current project, you can invoke `agentapi` directly:

```bash
# Start a conversation in the current project (or prefix ANTIGRAVITY_PROJECT_ID=<uuid>)
~/.gemini/antigravity/bin/agentapi new-conversation \
  --title="Session Title" \
  --model=pro \
  "Initial prompt for the new session"

# Send a message to any conversation ID
~/.gemini/antigravity/bin/agentapi send-message \
  --title="Optional Title" \
  <conversation_id> \
  "Message content"

# Get live conversation metadata
~/.gemini/antigravity/bin/agentapi get-conversation-metadata <conversation_id>
```

> [!IMPORTANT]
> Always place `--title`, `--model`, and `--profile` **after** the subcommand (`agentapi new-conversation --title="..." "<prompt>"`), never before `new-conversation`.

## Safety & Privacy Boundaries

- **Never print or log `ANTIGRAVITY_CSRF_TOKEN`** or raw daemon discovery files containing tokens. `scripts/agy-session.py` reads the token in-memory on the target host and never echoes it across stdout, stderr, or SSH.
- **Strict SSH transport**: `--host` validates host aliases against option injection (rejects leading `-` and shell metacharacters) and runs SSH with `BatchMode=yes` and `StrictHostKeyChecking=yes`.
- **Destructive RPCs require explicit user confirmation (`WAITING_FOR_HUMAN`)**: never invoke `DeleteAllUserData`, `DeleteProject`, `DeleteCascadeTrajectory`, `DeleteWorktree`, `GitPush`, or `AuthLogout` unless the user explicitly asks for that exact destructive action.

## Complete 365 RPC Catalog

Read [`references/language-server-rpcs.md`](references/language-server-rpcs.md) for the complete categorized catalog of all 365 `LanguageServerService` RPC endpoints + 3 `agentapi` CLI commands + daemon environment variables.
