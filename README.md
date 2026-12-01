![Orchestrator Hero](/Orchestrator.png)

**Run AI agents 24/7 while you sleep** - The Tmux Orchestrator enables Claude agents to work autonomously, schedule their own check-ins, and coordinate across multiple projects without human intervention.

## 🤖 Key Capabilities & Autonomous Features

- **Self-trigger** - Agents schedule their own check-ins and continue work autonomously
- **Coordinate** - Project managers assign tasks to engineers across multiple codebases  
- **Persist** - Schedules and audit state survive restarts; recovery processes missed check-ins later
- **Scale** - Run multiple teams working on different projects simultaneously

## 🏗️ Architecture

The Tmux Orchestrator uses a three-tier hierarchy to overcome context window limitations:

```
┌─────────────┐
│ Orchestrator│ ← You interact here
└──────┬──────┘
       │ Monitors & coordinates
       ▼
┌─────────────┐     ┌─────────────┐
│  Project    │     │  Project    │
│  Manager 1  │     │  Manager 2  │ ← Assign tasks, enforce specs
└──────┬──────┘     └──────┬──────┘
       │                   │
       ▼                   ▼
┌─────────────┐     ┌─────────────┐
│ Engineer 1  │     │ Engineer 2  │ ← Write code, fix bugs
└─────────────┘     └─────────────┘
```

### Why Separate Agents?
- **Limited context windows** - Each agent stays focused on its role
- **Specialized expertise** - PMs manage, engineers code
- **Parallel work** - Multiple engineers can work simultaneously
- **Better memory** - Smaller contexts mean better recall

## 📸 Examples in Action

### Project Manager Coordination
![Initiate Project Manager](Examples/Initiate%20Project%20Manager.png)
*The orchestrator creating and briefing a new project manager agent*

### Status Reports & Monitoring
![Status Reports](Examples/Status%20reports.png)
*Real-time status updates from multiple agents working in parallel*

### Tmux Communication
![Reading TMUX Windows and Sending Messages](Examples/Reading%20TMUX%20Windows%20and%20Sending%20Messages.png)
*How agents communicate across tmux windows and sessions*

### Project Completion
![Project Completed](Examples/Project%20Completed.png)
*Successful project completion with all tasks verified and committed*

## ✅ Prerequisites

- Python 3.9 or newer
- Bash
- tmux
- Claude CLI when running real agents

The orchestrator and its tests use only the Python standard library; no Python packages need to be installed.

## 🎯 Quick Start

### Option 1: Basic Setup (Single Project)

```bash
# 1. Create a project spec
cat > project_spec.md << 'EOF'
PROJECT: My Web App
GOAL: Add user authentication system
CONSTRAINTS:
- Use existing database schema
- Follow current code patterns  
- Commit every 30 minutes
- Write tests for new features

DELIVERABLES:
1. Login/logout endpoints
2. User session management
3. Protected route middleware
EOF

# 2. Start tmux session
tmux new-session -s my-project

# 3. Start project manager in window 0
claude

# 4. Give PM the spec and let it create an engineer
"You are a Project Manager. Read project_spec.md and create an engineer 
in window 1 to implement it. Schedule check-ins every 30 minutes."

# 5. Schedule orchestrator check-in
./schedule_with_note.sh 30 "Check PM progress on auth system"
```

### Option 2: Full Orchestrator Setup

```bash
# Start the orchestrator
tmux new-session -s orchestrator
claude

# Give it your projects
"You are the Orchestrator. Set up project managers for:
1. Frontend (React app) - Add dashboard charts
2. Backend (FastAPI) - Optimize database queries
Schedule yourself to check in every hour."
```

## ✨ Key Features

### 🔄 Self-Scheduling Agents
Agents can schedule their own check-ins using:
```bash
./schedule_with_note.sh 30 "Continue dashboard implementation"
```

### 👥 Multi-Agent Coordination
- Project managers communicate with engineers
- Orchestrator monitors all project managers
- Cross-project knowledge sharing

### 💾 Automatic Git Backups
- Commits every 30 minutes of work
- Tags stable versions
- Creates feature branches for experiments

### 📊 Real-Time Monitoring
- See what every agent is doing
- Intervene when needed
- Review progress across all projects

## 📋 Best Practices

### Writing Effective Specifications

```markdown
PROJECT: E-commerce Checkout
GOAL: Implement multi-step checkout process

CONSTRAINTS:
- Use existing cart state management
- Follow current design system
- Maximum 3 API endpoints
- Commit after each step completion

DELIVERABLES:
1. Shipping address form with validation
2. Payment method selection (Stripe integration)
3. Order review and confirmation page
4. Success/failure handling

SUCCESS CRITERIA:
- All forms validate properly
- Payment processes without errors  
- Order data persists to database
- Emails send on completion
```

### Git Safety Rules

1. **Before Starting Any Task**
   ```bash
   git checkout -b feature/[task-name]
   git status  # Ensure clean state
   ```

2. **Every 30 Minutes**
   ```bash
   git add -A
   git commit -m "Progress: [what was accomplished]"
   ```

3. **When Task Completes**
   ```bash
   git tag stable-[feature]-[date]
   git checkout main
   git merge feature/[task-name]
   ```

## 🚨 Common Pitfalls & Solutions

| Pitfall | Consequence | Solution |
|---------|-------------|----------|
| Vague instructions | Agent drift, wasted compute | Write clear, specific specs |
| No git commits | Lost work, frustrated devs | Enforce 30-minute commit rule |
| Too many tasks | Context overload, confusion | One task per agent at a time |
| No specifications | Unpredictable results | Always start with written spec |
| Missing checkpoints | Agents stop working | Schedule regular check-ins |

## 🛠️ How It Works

### The Magic of Tmux
Tmux (terminal multiplexer) is the key enabler because:
- It persists terminal sessions even when disconnected
- Allows multiple windows/panes in one session
- Claude runs in the terminal, so it can control other Claude instances
- Commands can be sent programmatically to any window

### 💬 Simplified Agent Communication

We now use the `send-claude-message.sh` script for all agent communication:

```bash
# Send message to any Claude agent
./send-claude-message.sh session:window "Your message here"

# Examples:
./send-claude-message.sh frontend:0 "What's your progress on the login form?"
./send-claude-message.sh backend:1 "The API endpoint /api/users is returning 404"
./send-claude-message.sh project-manager:0 "Please coordinate with the QA team"
```

The script handles timing, literal input, and delivery verification automatically. Every message carries a short, visible, unique verification marker. A `verified` audit outcome means that marker was observed in the pane—not that Claude sent an ACK or completed the task. Audit outcomes are `verified`, `failed`, and `unverified`. Automatic retry is limited to failures before tmux accepts input; after `Enter`, an uncertain result is not resubmitted because the instruction may already be executing.

### Persistent Agents and Tasks

Register each agent once, then use its generated `agent_id` instead of a window name for messaging, scheduling, and assignments:

```bash
python3 orchestrator.py register-agent frontend:0 \
  --name frontend-dev --role developer --project web
python3 orchestrator.py list-agents

# Replace this with the agent-... ID printed by register-agent/list-agents.
AGENT_ID=agent-0123456789ab
./send-claude-message.sh "$AGENT_ID" "Please review the current task."
./schedule_with_note.sh 30 "Review task progress" "$AGENT_ID"
```

The registry stores stable tmux `pane_id` and `window_id` values. `sync-agents` follows session/window renames and refreshes the current textual target. If a pane was recreated, it can adopt the stable window's replacement only when that window has one pane and the pane is not registered to another agent. Ambiguous or missing stable IDs mark the agent `missing` and fail delivery; the registry never guesses from a window or session name.

Create and deliver a task, then synchronize the agent to observe its acknowledgement:

```bash
python3 orchestrator.py create-task "Add login form" \
  --spec "Add email/password login using the existing session API." \
  --accept "Valid users can log in; invalid credentials show an error; tests pass." \
  --project web --agent "$AGENT_ID" --send

# After the agent prints exactly ACK task-1 on its own line:
python3 orchestrator.py sync-agents "$AGENT_ID"
python3 orchestrator.py set-task-status task-1 in-progress --branch feature/login
python3 orchestrator.py set-task-status task-1 review --note "Ready for QA"
python3 orchestrator.py set-task-status task-1 done --result "Login merged and tested"
python3 orchestrator.py show-task task-1
```

Task IDs may be written as `1` or `task-1`. The normal flow is `new -> assigned -> ack -> in-progress -> review -> done`; `failed` is allowed from `ack`, `in-progress`, or `review`, and `review` can return to `in-progress`. A new task becomes `assigned` through `create-task --agent` or `assign-task`. Only a new, standalone `ACK task-N` from the assigned agent advances `assigned` to `ack`; quoted instructions, prose such as `ACK: task-1`, and another agent's ACK do not count. A verified `--send` delivery means only that the assignment input marker was observed.

Add dependencies with repeatable `--depends-on task-N` options. Every dependency must exist and be `done` before the dependent task can be assigned; completion does not automatically dispatch waiting work. Reassigning to a different agent requires a non-empty `--handoff` summary. Use `list-tasks` for active work, `list-tasks --all --agent "$AGENT_ID"` for history, and `show-task task-N` for acceptance criteria, dependencies, assignment deliveries, and chronological events.

`list-agents` distinguishes three timestamps: `last_outbound` is recorded outbound delivery activity (including a manual heartbeat), `last_output` is a change in captured pane output found by sync, and `last_ack` is a valid task ACK. Delivery rebaselines the observed pane so the orchestrator's own echoed input does not count as agent output. For registered `kind=agent` entries, only observed output and ACKs count as agent liveness evidence in health checks; a recent outbound message does not prove the agent is alive or working. See the [agent and task playbook](docs/playbook.md#agent-and-task-registry) for the full command reference and handoff examples.

### Scheduling Check-ins
```bash
# Inside tmux, an omitted target resolves to the current window via TMUX_PANE
./schedule_with_note.sh 30 "Review auth implementation, assign next task"
./schedule_with_note.sh 60 "Check test coverage, merge if passing"

# Outside tmux, always provide an explicit target
./schedule_with_note.sh 120 "Full system check, rotate tasks if needed" orchestrator:0

# Inspect active schedules or full delivery history
python3 orchestrator.py list
python3 orchestrator.py list --all
```

Statuses are `pending`, `firing`, `fired`, `failed`, and `cancelled`. Delivery retries for up to three fire rounds, with 30-second then 2-minute backoff only when tmux rejected input before submission. An unverified result after `Enter` becomes `failed` for diagnosis instead of being resent. `list --all` includes attempts and errors, and `python3 orchestrator.py health` reports failed schedules. Use `python3 orchestrator.py cancel <id>` to acknowledge a failed schedule and clear its health alert. Failed delivery does not record a heartbeat; heartbeats represent outbound delivery activity, not agent liveness.

**Important**: The orchestrator needs to know which tmux window it's running in to schedule its own check-ins correctly. If scheduling isn't working, verify the orchestrator knows its current window with:
```bash
echo "Current window: $(tmux display-message -p "#{session_name}:#{window_index}")"
```

### Startup and Recovery

On every orchestrator start or restart, run these checks in order:
```bash
python3 orchestrator.py doctor
python3 orchestrator.py install-hooks
python3 orchestrator.py recover
CURRENT_WINDOW=$(tmux display-message -p "#{session_name}:#{window_index}")
echo "Current window: $CURRENT_WINDOW"
python3 orchestrator.py list
```

Never create a real schedule just to test startup. Hook installation appends idempotently and preserves existing user hooks. Recovery fires overdue schedules and re-arms future ones.

### Persistence Limits and Test Isolation

Schedules, registered agents, tasks, deliveries/events, and audit history are stored in the local SQLite database at `registry/orchestrator.db`. A sleeping or powered-off host cannot run jobs; missed work is handled by `recover` after restart. Detaching from tmux leaves the tmux server and its processes running, unlike host shutdown.

For isolated tests, set `TMUX_ORCHESTRATOR_DB` to a temporary database path and `TMUX_ORCHESTRATOR_TMUX_SOCKET` to an isolated tmux socket.

## 🎓 Advanced Usage

### Multi-Project Orchestration
```bash
# Start orchestrator
tmux new-session -s orchestrator

# Create project managers for each project
tmux new-window -n frontend-pm
tmux new-window -n backend-pm  
tmux new-window -n mobile-pm

# Each PM manages their own engineers
# Orchestrator coordinates between PMs
```

### Cross-Project Intelligence
The orchestrator can share insights between projects:
- "Frontend is using /api/v2/users, update backend accordingly"
- "Authentication is working in Project A, use same pattern in Project B"
- "Performance issue found in shared library, fix across all projects"

## 📚 Core Files

- `send-claude-message.sh` - Agent messaging with delivery verification
- `schedule_with_note.sh` - Self-scheduling functionality
- `orchestrator.py` - Reliability layer: persistent schedules, agent/task registry, message audit, heartbeats, health checks (stdlib-only, SQLite)
- `tmux_utils.py` - Tmux inspection utilities
- `CLAUDE.md` - Agent behavior instructions (core protocol)
- `docs/playbook.md` - Detailed recipes, loaded on demand
- `LEARNINGS.md` - Accumulated knowledge base

## 🤝 Contributing & Optimization

The orchestrator evolves through community discoveries and optimizations. When contributing:

1. Document new tmux commands and patterns in CLAUDE.md
2. Share novel use cases and agent coordination strategies
3. Submit optimizations for claudes synchronization
4. Keep command reference up-to-date with latest findings
5. Test improvements across multiple sessions and scenarios

Key areas for enhancement:
- Agent communication patterns
- Cross-project coordination
- Novel automation workflows

## 📄 License

MIT License - Use freely but wisely. Remember: with great automation comes great responsibility.

---

*"The tools we build today will program themselves tomorrow"* - Alan Kay, 1971