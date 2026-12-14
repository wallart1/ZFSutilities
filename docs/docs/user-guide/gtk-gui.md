# GTK GUI Reference

The `zfsutilities_gui.py` application graphical frontend for the ZFSutilities scripts. It must be run as root:

```bash
sudo zfsutilities-gui
```

The installer creates a symbolic link named **ZFSutilities GUI** in the
installing user's home directory. You can also launch the script directly or
add `/usr/local/lib/zfsutilities/current/bin/zfsutilities-gui` to a panel or
start-menu launcher.

All settings are persisted to `/var/lib/zfsutilities/config.json`, the same
shared config read by the bash scripts. See
[Architecture — JSON config](../developer-guide/architecture.md) for details.

## Single-Instance Behavior

Only one primary GUI instance is allowed. If the GUI is already running, a
second launch automatically terminates the existing instance and starts a fresh
primary instance. A transient wait dialog is shown while the previous window is
closing:

```
Please wait: closing the previous ZFS Utilities window...
```

If a previous launch crashed or hung without showing a usable window, it is
detected as stuck and terminated automatically without prompting.

The `--replace` command-line flag is accepted for backward compatibility; replacement is the default behavior.

For the underlying mechanism (PID file, D-Bus, window detection), see
[Architecture — GUI ↔ Bash Integration](../developer-guide/architecture.md#gui-bash-integration-architecture).

## Closing the GUI

If a GUI-started task is still running when you close the main window or choose
**File → Quit**, a confirmation dialog lists the tasks that would be aborted
and asks whether you really want to quit. Scrubs are not listed because they
continue independently of the GUI; scheduled or profile tasks started outside
this GUI process are also excluded.

After you answer **Yes**, the GUI stops every listed task through its usual
cancel. A **Please wait: stopping running tasks...** dialog covers the window
and dims the other windows of the application until the tasks have ended.
The wait lasts 15 seconds at most. A step still running then is killed, and
its session log gets no ending line. The window closes after the last task
has stopped.

The same dialog also warns about unsaved changes: if any tab with a **Save**
button has edits that have not been saved yet (Backup, Offsite, Restore,
Schedule, Pools, Checkagainst, or Retention), the dialog lists those tabs so
the changes are not silently discarded. Deleting rows without clicking
**Save** counts as an unsaved change. Whenever one of those red-button
states is active, the page's tab label in the sidebar is **red** too, so
pending work is visible without switching tabs.

Scrub profiles started from this GUI with **Run Now** are not listed either:
their scrubs continue in the ZFS kernel without the runner, and the persisted
scrub queue resumes when the GUI is opened again. Disk surface tests are not
listed because they run in the drive firmware and keep going with the GUI
closed; their progress is recovered from the surface-test state file on the
next start.

Choosing **No** keeps the window open so the tasks can finish normally.

Automatic UI-state saves (window size and position, divider positions, table
column widths, font sizes, and view selections) update only the `ui_state`
section of the JSON configuration.

## The Main Window

When you open the ZFS Utilities GUI, the main window is titled **ZFS Utilities**.
It is vertically divided into three areas: the menu bar at the top, the working area in the
middle, and the log panel at the bottom.

### Menu bar

The menu bar runs across the top of the window and contains four menus:

- **File**
  - **Quit** — closes the application.
- **View**
  - **Minimize Width...** — resets every resizable table column to its narrowest
    width and shrinks the window as small as possible.
  - **GUI Log Font** — enlarges, shrinks, or restores the default size of the
    bottom log panel's text.
  - **Log Viewer Font** — enlarges, shrinks, or restores the default size of
    the Logs tab log viewer's text.
- **Settings**
  - **Notifications...** — opens the [Notifications dialog](#notifications-dialog),
    where you configure desktop and email notifications for finished runs.
  - **Documentation Editor...** — chooses the external editor used when you
    click the pencil icon in the documentation viewer.
  - **Backup Settings...** — copies the settings files to every online pool
    now (see [Settings backup and restore](#settings-backup-and-restore)).
  - **Restore Settings...** — brings a pool-resident settings backup back
    onto this host.
- **Help**
  - **Documentation** — opens the built-in documentation viewer.
  - **Help with this page** — opens the viewer at the section for the currently
    selected tab.
  - **About** — shows the version, license, and credits.

### Settings backup and restore

**Settings → Backup Settings...** and **Settings → Restore Settings...**
manage copies of the settings on the pools themselves. The settings — the
main config, the backup profiles, and the administrator files under
`/etc/zfsutilities` — normally live on the OS disk. If that disk is lost,
the pools survive but the settings do not. These menu items put dated
copies where a pool loss cannot take them.

**Backup Settings...** asks for confirmation, then runs
[`backup-settings`](../commands-and-modules/commands.md#backup-settings):
one dated copy into `<pool>/zfsutilities/settings-backups/` on every
online pool. Copies are kept for a configurable number of days (35 by
default), and older ones are pruned automatically. The same backup also
runs once a night by itself — the scheduler's cron drop-in carries a
daily line for it — so the copies stay fresh without you. The set includes
the mail credentials file; its root-only permissions are kept on the pool.

A pool does not have to be mounted to receive its copy. If the pool's
`zfsutilities` dataset is not mounted, the backup mounts it for the moment
and unmounts it afterwards. A dataset that is already mounted is left as it
is. **Restore Settings...** works the same way, so a backup on an unmounted
pool still appears in its list.

One thing does not travel: an extra permission entry on a settings file (a
POSIX ACL). The copy keeps the file's ordinary permissions only, and a
restore does not recreate the entry.

The retention and the nightly time are not set in the GUI. They are the
`retention_days`, `daily`, `daily_hour`, and `daily_minute` keys of the
`settings_backup` section in the main config file (see the developer guide's
[settings_backup object](../developer-guide/data-structures.md#settings_backup-object)).
The nightly run defaults to 00:17.

**Restore Settings...** lists the available backups (timestamp, pool, and
file count), asks you to choose one, and warns before overwriting
anything. The restore first stages your current settings aside — nothing
is lost silently — then copies the chosen backup's files back. Profiles
merge: a profile that exists only on disk is kept, and one that exists in
both places takes the backup's copy. After a successful restore the GUI
reloads its configuration; restart it to refresh every page for certain.

### Notifications dialog

**Settings → Notifications...** configures what you hear about when runs finish.
A *run* is any operation that lands in the run history — backups, offsite
copies, restores, retention prunes, scrubs started by a scheduled profile,
and dataset actions — whether it was started by the scheduler, the
Schedule tab's **Run Now**, or a tab's run button.

Each channel is configured independently:

- **Desktop notifications** — a bubble on this host's logged-in desktop
  session (the session you are sitting at; on hosts without a logged-in
  desktop session they are skipped).
- **Email notifications** — sent through an SMTP server you configure; no
  local mail agent is needed.

For each channel you choose:

- **Mode** — *Off* (the default until configured), *Failures only*
  (failed runs), or *All runs* (successes, failures, and cancellations).
- **Run-type toggles** — a checkbox per run type (Backup, Offsite backup,
  Restore, Retention prune, Scrub, Dataset action). A notification fires
  only when the mode matches the result **and** that run type's checkbox is
  on, so you can, for example, email only backup and scrub results while
  the desktop shows every failure of every type. A toggled-off type never
  notifies on that channel — not even failures.

The email section also holds the SMTP connection: server, port, security
(STARTTLS, SSL/TLS, or none), username, password, From address, and
comma-separated recipients. A blank username skips SMTP login. The password
is stored in a root-only file (`/etc/zfsutilities/smtp-credentials.json`,
mode `0600`), separate from the main config.

**Show test notification** and **Send test email** exercise the delivery
path with the values currently in the dialog (including unsaved edits), and
report success or failure next to the button — configure, test, then press
OK to save.

Runs that are skipped as no-ops (a schedule firing while the same profile
is already running, or a weekday that does not match the schedule's ordinal)
never notify. Notifications fire on the host where the run executes; desktop
bubbles appear on that host's desktop.

### Working area

The middle of the window is split into three parts:

- **Left sidebar** — the vertical list of tabs. Click a tab name to open that
  page.
- **Central pane** — the large area that shows the contents of the currently
  selected tab. This is where you review status, fill in settings, and view lists
  or tables.
- **Actions panel** — the vertical panel on the right, labeled **Actions**. The
  buttons change depending on which tab is open. Common buttons include
  **Run Backup**, **Run Offsite**, **Save Config**, **Revert Config**,
  **Add Profile to Schedule**, and **Refresh**. While a job is running, the run
  button changes to **Cancel**.

The sidebar tabs are:

| Tab                               | What it is for                                             |
| --------------------------------- | ---------------------------------------------------------- |
| [Dashboard](#dashboard-tab)       | At-a-glance system health, recent operations, and warnings |
| [Backup](#backup-tab)             | Configure and run the daily backup                         |
| [Offsite](#offsite-tab)           | Configure and run offsite backups                          |
| [Restore](#restore-tab)           | Restore datasets from backups                              |
| [Schedule](#schedule-tab)         | Manage scheduled profiles                                  |
| [Retention](#retention-tab)       | Per-pool retention policies and pruning                    |
| [Checkagainst](#checkagainst-tab) | Edit snapshot safety checks                                |
| [Logs](#logs-tab)                 | Browse, search, and delete session log files               |
| [Disks](#disks-tab)               | Physical disk inventory, pool topology, and pool growth    |
| [Pools](#pools-tab)               | Register pools and manage scrubs                           |
| [Datasets](#datasets-tab)         | Browse datasets and manage snapshots/holds                 |
| [Performance](#performance-tab)   | Real-time ARC / L2ARC / SLOG monitors and live enclosure rates with rolling charts |

### Bottom panel

The bottom panel shows a scrollable log of live messages from the application
and from any running job. Every line is prefixed with a `YYYY-MM-DD HH:MM:SS`
timestamp in the system's local time. Numbered input prompts
(`INFO: [Input N][label] …` questions the GUI is waiting on you to answer) are
tinted bright blue so they stand out while reviewing the log. The divider
between the main content area and the log panel can be dragged to resize the
log. The text size can be changed with **View → GUI Log Font**
(see [View Menu](#view-menu)) and is remembered across GUI restarts.

- **Log/output area** — the large read-only text area where progress messages,
  warnings, and errors appear while a job runs.
- **Search bar** — above the log area. Type text and use the buttons to find and
  highlight messages.
- **Held input requests** — when a job asks a question, the question appears in
  a strip between the log area and the **Input** box and stays there until it
  is answered; it never scrolls away with the log. Each held message starts
  with a stable action number and the asking task's name, for example
  `3  [Restore]  Roll back and transfer? (y=proceed, n=skip this dataset)`.
  The strip grows with the questions it holds, up to about four rows;
  further questions scroll inside it. A profile started with **Run Now**
  asks under its profile name.
- **Input** box and **Send** button — type the number of the held message, a
  space, and your answer (for example `3 y`) and click **Send** (or press
  Enter); the answer goes to exactly the task that asked, and the held message
  is released. When exactly one question is held, the number may be omitted and
  the bare answer sent. A number alone (for example `3`) sends an empty line,
  which answers "press enter" prompts. Input without a number is only accepted
  when it is unambiguous — one held question, or exactly one running job —
  otherwise it is rejected with a hint. Input is never routed to a task by a
  fixed priority order.
- **A hold that has not completed** — a job that protects snapshots with holds
  can meet one hold that waits a long time, usually behind another transfer or
  a scrub on the same pool. After a minute the job asks `Choice [W/S/A]:`. The
  held message names the snapshot and what is loading the pool. Answer `W` to
  keep waiting and be asked again, `S` to leave that snapshot unheld and go on,
  or `A` to end the run.
- **Log** dropdown — chooses which message levels are shown in the bottom panel:
  `DEBUG`, `VERB`, `INFO`, `WARN`, or `FATAL`. The default is `INFO`. This only
  filters the on-screen view; everything is still written to the session log
  files.
- **Short prefix** toggle — when on, each log line shows only the time; when
  off, it shows the date, the host that wrote the line, and the full
  source-location prefix.
- **Clear** button — empties the visible log text. Held input requests are not
  part of the log, so **Clear** never dismisses a question that still needs an
  answer.
- **Pop-out button** — the window-icon button at the far right, next to the
  **Log** level dropdown, detaches the bottom panel into its own separate
  window. Click it again, or close the pop-out window, to put the panel back.
  The pop-out window's size and position are remembered across GUI restarts.

### Search and Clear

Above the text view, a search bar provides:

- **Search entry** — type some search text and press Enter (or click **Search**)
- **Search** button — finds and highlights every match. The current match is
  highlighted in **orange**; all other matches are highlighted in **yellow**.
- **Reset** button — clears highlights and empties the search entry field
- **Previous / Next** arrow buttons — cycle through matches, wrapping around at
  the first/last match. A counter shows the current position (e.g. `3 / 12`).
  The viewer scrolls so the current match is visible.
- Search text is **case-insensitive**.
- Navigation keeps working while new log lines arrive: matches in newly added lines are folded into
  the highlight set and counter automatically.
- Toggling **Short prefix** or changing the **Log** level rebuilds every line;
  the search re-marks all matches at their new positions.

A **Clear** button next to the **Input** entry empties the log buffer, clears
search highlights, and resets the warning/error indicator.

A
status area below the log view displays the current job step and progress text,
including progress lines for interactive runs and for profiles started
with **Run Now** from the Schedule tab.

In the [Logs tab](#logs-tab), the log viewer also has its own status label.
When you select a **Running** log, the viewer shows the latest progress
line for that specific task.

### Warning and error indicator

Next to the **Log** level dropdown, a colored indicator appears when the log
contains a `WARN:` or `FATAL:` message:

| Indicator              | Meaning                                       |
| ---------------------- | --------------------------------------------- |
| **Orange** `⚠ Warning` | At least one `WARN:` message has been logged  |
| **Red** `✗ Error`      | At least one `FATAL:` message has been logged |

The indicator remains until you initiate a new action (e.g., clicking **Run
Backup** or **Run Offsite**), so you can notice warnings even if they scrolled
out of view. `FATAL:` takes precedence over `WARN:`. Clearing the log buffer
with the **Clear** button also resets the indicator.

`WARN:` and `FATAL:` lines are also shown in color inside the log panel
itself (orange and red, respectively).

!!! tip "Jump to the latest warning/error"
    Click the indicator to search the log for the most recent message of the
    same level. The search box opens (if it is hidden) and the view jumps to
    the latest `WARN:` or `FATAL:` entry.

!!! tip
    The live log panel is useful for the current operation. For reviewing
    historical runs, open the [Logs tab](#logs-tab).

---

## First Run

On a fresh install the JSON config starts empty — no pools, no backup steps,
no offsite steps, and no checkagainst entries. The log panel will show
warnings for each missing section. Configure them through the relevant tabs:

1. **[Dashboard](#dashboard-tab)** — review system health at a glance
2. **[Pools](#pools-tab)** — online pools appear in red; select the pool, click **Add** then **Save**
   to register them. Check the **Offsite** box for any registered pool that will spend time offline. Use the Scrub Manager below the registry to queue, start, pause, resume, and stop scrubs.
3. **[Backup](#backup-tab)** — add rsync pull steps and send/receive steps
4. **[Offsite](#offsite-tab)** — review the automatically detected offsite pool and add offsite backup steps
5. **[Retention](#retention-tab)** — a `default` policy is auto-created. Add per-pool policies with **Add Policy** when needed.
6. **[Checkagainst](#checkagainst-tab)** — add dataset-counterpart mappings

## Startup Version Check (Two-Node)

When the GUI starts on a host configured for two-node operation, it
checks the peer node's ZFSutilities version by reading
`/usr/local/lib/zfsutilities/current/VERSION`. The result is
logged in the GUI's log panel:

- **INFO** — the peer is running the same version as this node.
- **WARN** — the peer is running a different version, or the peer could not be
  reached.

The check is non-blocking; the GUI starts normally even if the peer is offline
or the connection fails. Keeping both nodes on the same version is
important, especially before running backup, restore, or iSCSI operations.

## Tabs

The sidebar exposes these pages, with the storage-infrastructure tabs
(Disks/Pools/Datasets) grouped at the bottom and Performance last:

| Tab                               | Purpose                                                                                         |
| --------------------------------- | ----------------------------------------------------------------------------------------------- |
| [Dashboard](#dashboard-tab)       | At-a-glance system health, task tracking, and warnings                                          |
| [Backup](#backup-tab)             | Configure and run [`zfsdailybackup`](../commands-and-modules/commands.md#zfsdailybackup)        |
| [Offsite](#offsite-tab)           | Configure and run [`zfssendoffsite`](../commands-and-modules/commands.md#zfssendoffsite)        |
| [Restore](#restore-tab)           | Configure and run [`zfsrestore`](../commands-and-modules/commands.md#zfsrestore)                |
| [Schedule](#schedule-tab)         | Manage scheduled jobs                                                                           |
| [Retention](#retention-tab)       | Per-pool retention policies + prune runner                                                      |
| [Checkagainst](#checkagainst-tab) | Edit the [`zfscheckagainst`](../commands-and-modules/modules.md#zfscheckagainst) table          |
| [Logs](#logs-tab)                 | Browse, search, and prune session log files                                                     |
| [Disks](#disks-tab)               | Physical disk inventory, pool topology, and pool growth                                         |
| [Pools](#pools-tab)               | Pool registry + live `zpool list` status + scrub manager                                        |
| [Datasets](#datasets-tab)         | Collapsible dataset tree with inline snapshot/hold management (pool root datasets at top level) |
| [Performance](#performance-tab)   | Real-time ARC / L2ARC / SLOG monitors and live enclosure rates with rolling charts             |

### Pool scope

Everywhere in the GUI except the Pool Registry table on the Pools tab, the
GUI lists and acts on **managed pools** only — pools that are both
**registered** (in the pool registry) and **online** (imported, whatever
their health). An unregistered pool appears only in the Pool Registry, as a
red row, and nothing outside that table ever names, lists, or touches it.
A registered pool that is not imported right now (shown as IMPORTABLE or
OFFLINE in the registry) is not listed outside the Pools tab either. To make
a pool visible and manageable, register it on the Pools tab and save.

## Tooltips

Nearly everything in the GUI explains itself when you hover the mouse
pointer over it. Every column heading, entry field, and clickable widget on
the tab pages carries a tooltip describing what it does, and so does every
dialog opened from them — including the Logs tab's main table. The Logs
tab's Miscellaneous section is the one exception: neither the collapsed
section's title bar nor its column headings carries a tooltip — though its
clipped cells still show their full text on hover, like every other table.
Hovering a disabled action button shows the reason it is
unavailable, and dialogs that ask you to type a pool or disk name to
confirm a destructive operation explain that rule on the entry itself.
Sortable column headings note that clicking them sorts the table. Table
cells whose text does not fit the column are clipped with an ellipsis
(`…`); hovering such a cell shows its full text.

## Modal Dialog Dimming

While a modal dialog is open, the GUI dims every other window it is
showing: a translucent black sheet is laid over each window's contents,
so the window looks darkened rather than faded. The window's title bar is
drawn by the desktop and keeps its normal appearance. The dimmed windows
are disabled: they cannot take input until the dialog closes. Each window
returns to its normal appearance when the dialog finishes, including when
a dialog opens on top of another dialog.

The sheet is a layer inside the window itself, so the desktop never has
to place it: it cannot cover the dialog, follow you to another workspace,
or remain after the GUI closes. The sheet is drawn by the GUI's own
toolkit inside the window and uses no desktop-specific mechanism. Without
desktop compositing the sheet shows as a flat dark tint instead of a
see-through one; the dialog still blocks input normally.

## Dashboard Tab

The Dashboard provides an at-a-glance overview of ZFS health and active locks.
It refreshes automatically every 30 seconds while visible, or manually via the
**Refresh** action button. On two-node systems the per-host facts for the
Configuration card (deployed version, ZFS version, OS detection, and the
periodic iSCSI fence check) are collected in a single SSH round-trip per
remote host per refresh, over a reused SSH connection — so the automatic
refresh does not flood the other node's system journal with login noise.
Like every table in the GUI, the Tasks and Active
Locks tables size to their content: the window grows with the rows up to 20
rows and scrolls inside beyond that, while a short or empty list keeps a
compact window (a horizontal scrollbar appears in either table whenever the
columns overflow the window).

!!! tip "Dashboard data during heavy load"
    Pool and iSCSI information comes from live `zpool`/`targetcli` commands with
    a short timeout. If a refresh happens while the pools are very busy (for
    example, during a large backup), the command may time out. Instead of
    showing empty cards, the Dashboard keeps the last successful data and
    displays an italic *"data may be stale"* note until the next refresh
    succeeds.

### Warnings

Live compilation of issues that need attention:

- Degraded or offline pools
- Pools above the low-space threshold
- Pools with ZFS errors (vdev or permanent data errors)
- Pools with an active ZFS checkpoint
- SSD/NVMe disks at or above 80% wear (e.g. `SSD "/dev/sda" (Samsung SSD 870 QVO 1TB) wear at 85%`); probed in the background and cached for a few minutes
- Missing backup/offsite/checkagainst configuration
- Unregistered pools (reported as a count that points at the Pools tab —
  the pool names themselves appear only in the Pool Registry)
- Pool-identity mismatches (two-node systems only): a pool configured in
  node.conf that is not imported — pools marked as offsite candidates in the
  Pools tab are exempt, since they are routinely disconnected by design, and
  an attached one is not flagged as unexpected either — an imported pool
  outside the node config, or a known pool name whose GUID changed (renamed
  or replaced). Registered pools are named; pools missing from the registry
  are summarized by count, never by name
- Stale lock files in `/run/lock/zfsutilities/.locks/`
- Mount-order problems: a mounted dataset whose mountpoint path cannot be
  reached (a shadowed or orphaned mount), or a dataset that is not mounted
  while its children are mounted beneath it. Each dataset is named; for
  the second kind the children are named too

### Pool Health

A live table from `zpool list` showing:

| Column         | Meaning                                                                                                        |
| -------------- | -------------------------------------------------------------------------------------------------------------- |
| **Pool**       | Pool name, prefixed with a green ● (online), red ● (degraded), or orange ● (other)                             |
| **Capacity**   | Progress bar showing used percentage; turns **red** at the low-space warning threshold or above                |
| **Last Scrub** | Date of the most recent scrub (including the date a scrub was canceled), or *"In progress"* if one is running. |
| **Scrub**      | Current scrub status: progress bar while **scrubbing**, or `paused` / `—` / `finished`                         |
| **Errors**     | `No errors` (green) or a short summary of vdev/data errors from `zpool status` (red)                           |

A **Low-space warning threshold** spin button sits above the pool table. It
sets the capacity percentage at which the Dashboard warns about low space.
The default is **80 %** (range 50–95 %).

The table lists managed pools only — pools that are both registered and
online. Unregistered pools appear solely in the Pool Registry on the Pools
tab. Pools are listed alphabetically by name, ignoring case.

### Tasks

One merged table of everything zfsutilities is doing — tasks **waiting** for a
lock, tasks **running** right now, and the most recent **completed**
operations. Waiting and running rows always sit at the top, sorted ascending
by start time: the task that has been running longest comes first. Completed
rows follow, newest first. Rows whose start time cannot be determined sort to
the top of the waiting/running block. Scrub and ZFS-operation rows appear
only for managed pools (registered and online); an operation on an
unregistered pool is not shown.

| Column        | Meaning                                                                                                                                                    |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Date/Time** | When the task started (waiting/running rows) or when the operation finished (completed rows), `YYYY-MM-DDTHH:MM±TZ`                                         |
| **Type**      | Row source: `GUI`, `Scrub`, `ZFS`, `Profile`, `Scheduled`, `Surface Test` for live rows; `backup`, `offsite`, `restore`, `prune`, or `dataset` for completed rows |
| **Name**      | GUI label, task name, or scheduled profile name. A completed dataset action keeps the operation name its running row showed (for example, *Rewrite Data: tank/data*). |
| **Status**    | Row state and when it began (see below)                                                                                                                     |

The **Status** column shows the row's state plus the time it entered it:

- Waiting rows: `Waiting since <time>` — the moment the task began waiting
  for a lock (a GUI runner blocked on a dataset lock, or a scheduled profile
  blocked on the profile lock).
- Running rows: `Running since <start time>`, with the current progress in
  parentheses where one exists (`Step N/M`, scrub `% complete (ETA …)`,
  ZFS-native `% done`, surface-test `%`).
- Completed rows: the highest message level issued during the operation, from
  its session log: green `✓` INFO/VERB/DEBUG, amber `⚠` WARN, red `✗` FATAL.
  A WARN message does **not** mean the operation failed — many scripts warn
  and continue. When a session log is unavailable or contains no levelled
  messages, the cell falls back to the exit-code result
  (`✓ success`, `✗ failed`).
- Cancelled rows: amber `⏸ cancelled`, whatever message levels the log
  reached before the cancel.

The list shows the ten most recent completed operations plus every live task.
A running task never loses its row mid-run. If a refresh fails to see it, the
row stays at its last-known state. It returns to normal as soon as a later
refresh sees the task again, and its completed row takes over when the task
finishes. A cancelled task stays in the list as a completed row, and
**View Log** opens its session log. The list refreshes automatically with the
rest of the Dashboard.

#### Cancelling tasks

Select one or more waiting or running rows and click **Cancel Selected
Tasks** to stop them. The button is enabled only when the selection contains
at least one real task; selecting the *"No tasks"* placeholder row keeps it
disabled. Waiting rows cancel like running ones: a GUI runner's lock wait is
interrupted (SIGINT), and a waiting profile process is stopped (SIGTERM).

| Task type                | Source                                                                                                                                                                                                                                   | Cancel behaviour                                                                                                      |
| ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| **GUI**                  | Backup, Offsite, Restore, or Prune started from their respective tabs                                                                                                                                                                    | Cancel: the step and every process it started are stopped; the run is recorded as cancelled                                     |
| **Dataset action**       | Disks-page pool operations — Migrate Pool, Create Pool, vdev growth (Add Data Vdev, Attach, Replace, Detach, Add Infra Vdev), Enroll iSCSI — and Datasets-page profile actions (Apply Profile, Rewrite Data), started from their dialogs | Cancel: the step and every process it started are stopped; the run is recorded as cancelled. Shown with its operation name and Step N/M status. |
| **Scrub**                | Pool scrubs started from the Pools tab or detected as externally running                                                                                                                                                                 | `zpool scrub -s <pool>`. While running, the progress text includes an ETA when `zpool status` reports remaining time. |
| **ZFS-native operation** | In-progress resilver, RAIDZ expansion, or vdev removal on any pool, discovered from live `zpool status` on every refresh                                                                                                                 | Cannot be cancelled from the GUI; ZFS offers no cancel for these. The status shows percent done.                      |
| **Profile**              | `profile_runner.py` jobs launched by **Run Now** in the Schedule tab (running, waiting on the profile lock, or waiting for your answer to a held question)                                                                                                                             | Cancel: SIGTERM the profile-runner process — the step and every process it started are stopped (SIGKILL after 10 seconds), no further steps run, and the run is recorded as cancelled (rc=125) |
| **Scheduled**            | `profile_runner.py` jobs launched by cron                                                                                                                                                                                                | SIGTERM the profile-runner process                                                                                    |

##### What a cancel stops

A GUI or Dataset action cancel stops the whole step, not only its shell. A
step runs as one process group: the shell and every process the shell
started. A transfer pipeline (`zfs send`, the pacer, `zfs receive`) belongs
to that group, so all three end with the cancel. Earlier releases signalled
only the shell, and a cancelled transfer could keep writing to its pool for
hours with no dataset lock held.

The stop takes a fraction of a second in the normal case. The GUI stays
responsive throughout, and the session log records the ending:

- The log gains `INFO: Stopping <run>...` when the cancel begins.
- A process still alive after 10 seconds receives SIGKILL. The log then
  shows `WARN: Step processes did not stop on <host> after 10s; sending
  SIGKILL`.
- The run ends after 15 seconds at the most. Each process still alive is
  named in a WARN with its state and its kernel wait, and is left to exit
  on its own.
- The log ends with `INFO: <run> cancelled` and the trailer
  `# END: cancelled`. The Tasks list shows the run as *cancelled*.

A cancelled transfer keeps its resume point, and a rerun of the same job
resumes from there instead of starting over. This holds for a resumed
transfer too: cancelling it again keeps the progress it had made.

A new run on the same tab waits for the old step to end before it starts.

The operation name shown on a **Dataset action** row (for example,
*Migrate Pool: fivebays*) is set by the dialog that started the action before
the runner begins, so the row always names the operation you launched.

Cron launches each scheduled profile through a compound shell command
(`mkdir -p ... && python3 .../profile_runner.py run <name> ...`), so the
cron shell stays alive as a parent process while the runner executes. The
Dashboard resolves the profile name from that wrapper's command line and
folds it into the **Profile** row reported by the profile lock file, so a
scheduled run appears only once. A runner process that cannot be matched to
a profile name (for example, an invocation without a profile argument) is
listed as **Scheduled: profile_runner.py (PID N)** so the row still
identifies the process.

The scrub list is reconciled against live `zpool status` on every refresh, so
scrubs that finish or are paused externally — for example, by a headless
profile that uses the **Pause scrubs during each step** option — do not keep
showing as running after the actual scrub state changes. Scrubs paused outside
zfsutilities (for example, with `zpool scrub -p <pool>`) are treated as
user-paused and remain paused until you explicitly resume them from the
[Pools tab](#pools-tab).

#### Removing completed rows

Only completed rows can be removed. Selecting at least one completed row
enables **Remove Selected**; the rows disappear from the list and stay hidden
across refreshes. Removal only dismisses the rows from the Dashboard — the
history entry itself is kept, so the Logs tab's success-rate metrics are
unaffected. Dismissals are pruned automatically once their entries fall out
of the ten-entry window.

Each row also stores its session-log path in a hidden column. The
[**View Log**](#actions) action uses this path to jump to the log in the
[Logs tab](#logs-tab).

### Active Locks

Lists every currently held (non-stale) ZFS dataset lock. Each row shows:

| Column          | Meaning                                                                         |
| --------------- | ------------------------------------------------------------------------------- |
| **Dataset**     | Locked dataset path                                                             |
| **Type**        | Lock type: `r` (shared read), `w` (exclusive write), or `x` (exclusive destroy) |
| **PID**         | Process ID holding the lock                                                     |
| **Held by**     | The profile, GUI job, or script that holds the lock                             |
| **Host**        | Host the lock holder runs on (this host, or the storage node in two-node mode)  |
| **Acquired**    | ISO timestamp when the lock was acquired                                        |
| **Description** | Optional description written when the lock was acquired                         |

The list refreshes automatically with the rest of the Dashboard. Stale locks
(whose owning process has exited) are not shown here; they are reported in the
**Warnings** section and can be removed with the **Fix Locks** action button.

### iSCSI Issues *(two-node only)*

Compares the expected LUN list against `targetcli` backstores. If any LUN is
missing, an orange warning row appears with a **Fix this** button that runs
[`repair-iscsi-luns`](../commands-and-modules/two-node.md#repair-iscsi-luns-storage-node)
on the storage host. The button output is displayed in the GUI log so you can
see which backstores and LUN mappings were added or verified.

This section is hidden entirely on single-node systems.

### Configuration

Shows the current node mode (`single-node` or `two-node`), hostnames, the
ZFSutilities version(s), the operating system(s) in use, and the **ZFS
version(s)**. In two-node mode the
versions of the storage host and compute host are fetched remotely; if both
roles resolve to the same host it is shown once with both role labels. If a
remote host cannot be reached, its version is shown as *unknown*.

### Actions

| Button                    | Behaviour                                                                                                                                                                                                                                                                                        |
| ------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Refresh**               | Re-gather all dashboard data immediately                                                                                                                                                                                                                                                          |
| **Fix Locks**             | Removes stale locks and refreshes the view                                                                                                                                                                                                                                                        |
| **Repair Mount Order**    | Enabled only when a mount-order finding exists: a mounted dataset that cannot be reached, or a dataset that is not mounted while its children are. Runs the approval-gated mount-order repair for every finding: unmount the affected set with covers lifted as needed, remount parents-first, and set `canmount=on` on a `noauto` dataset so boot preserves the order. Findings also appear in **Warnings**. The confirmation dialog warns that the affected filesystems are unmounted and remounted — briefly inaccessible — and anything using them must be closed; No is the default, so Enter cancels. |
| **Cancel Selected Tasks** | Cancels the selected waiting or running rows in the **Tasks** list                                                                                                                                                                                                                                 |
| **Remove Selected**       | Removes the selected completed rows from the **Tasks** list. The rows stay hidden across refreshes; the history entries themselves are kept. Enabled only when at least one completed row is selected                                                                                              |
| **View Log**              | Switches to the Logs tab and selects the session log for the selected **Tasks** row. The log path is cached when the button becomes sensitive, so the action still opens the intended log even if a background refresh changes the selection before you click.                                    |

---

## Backup Tab

This tab configures and runs the daily backup job ([`zfsdailybackup`](../commands-and-modules/commands.md#zfsdailybackup)).
**Save Config** and **Run Backup** are refused while any send/receive step
names a pool that is unregistered or offline — the warning names each pool;
register it on the Pools tab first.

### Layout

- **Pre-Backup** — One checkbox and a command entry:
  **Run pre-backup command** — Enable a custom command that runs before all backup steps. If it fails, the backup aborts.

- **Pull Steps** — Editable list of rsync pull operations. The frame header has
  an **Active** checkbox; unchecking it bypasses every pull step while still
  running the other backup steps. Each row has three columns:
  
  - **Source** — the remote hostname or IP and file path to pull from. Examples:
    `proxmox1:/etc`, `192.168.1.50:/root`, `backup-server.local:/home`.
    ZFSutilities connects as `root`: a leading `root@` is accepted and no other
    user can be used. See
    [Daily Backup — Writing an Endpoint](daily-backup.md#writing-an-endpoint).
  - **Destination path** — the local directory where pulled files are placed.
    Example: `/backups/proxmox1`
  - **Excludes** — optional rsync exclude patterns as a space-separated list.
    Patterns are passed directly to rsync as `--exclude=PATTERN`; use shell-style
    quoting for patterns that contain spaces. See
    [Daily Backup — Rsync Exclude Patterns](daily-backup.md#rsync-exclude-patterns)
    for details and examples.
  
  Add or remove rows with the buttons; reorder by dragging rows.

  The list sizes to its rows like the tables on the other tabs: it grows
  with the steps up to 20 rows (longer lists scroll inside the table), and
  when the window is shorter than the page, the page itself scrolls rather
  than squeezing the table.
  
  A pull-step failure is **non-fatal**: it is logged as a warning, the backup
  continues with the remaining steps, and the job returns the failing pull's
  return code at the end. When an rsync step fails, a short human-readable
  diagnosis (for example, "SSH connection refused" or "No space left on
  destination") is appended to the session log after the exit code to make
  common network, permission, and disk-space failures easier to identify.

  Each pull step obeys `transfer_rate_limit` (under **Advanced**) and the
  **Max I/O Rate** caps of the enclosures that hold its destination pool; the
  lower rate wins. See
  [Daily Backup — Rate Limiting Pull Steps](daily-backup.md#rate-limiting-pull-steps).

- **Snapshot** — Enter a snapshot name (or click **Generate** to build one
  from the current time). The `@` prefix is added automatically if omitted. This name will be used for every snapshot that is created during the job run.
  This section sits just above the **Send/Receive Steps** so you can review the
  snapshot name immediately before running the backup.

- **Send/Receive Steps** — Editable list of ZFS send/receive operations
  (Source pool, Destination pool). Reorder by dragging rows.

- **Advanced** — Collapsible expander, placed after the send/receive steps, with
  [dataset-selection criteria](#dataset-selection-criteria)
  (`includes`, `excludes`, `depth`, `startwith`, `endwith`), [advanced options](#advanced-options),
  and:
  
  - **ZFS Keys Backup** — Two entries:
    - **ZFS keys source** — rsync endpoint where the key files currently live
      (e.g. `/mnt/ZFSkeys/` or `storage-host:/backups/zfs-keys/`)
    - **ZFS keys destination** — rsync endpoint where the copied keys should be placed.
      Must resolve to an **encrypted ZFS dataset**; the step is skipped with a
      warning if it does not. See [Daily Backup — ZFS Keys Backup](daily-backup.md#zfs-keys-backup)
      for the security implications.

    Hovering either the label or the entry shows the field's explanation.

- **Post-Backup Steps** — Three checkboxes and a command entry:
  
  - **Clear snapshot name memory** after sending
  - **Prune snapshots** when the backup finishes — prunes only the datasets
    the active send/receive steps back up, on both the source and destination
    sides (the backup's dataset list is re-derived at prune time; each source
    dataset is pruned together with its mapped destination name); skipped when
    no send/receive steps are active, since no new snapshots were created. See
    [Daily Backup — Step Failure Handling](daily-backup.md#step-failure-handling).
  - **Run post-backup command** — Enable a custom command that runs after all
    backup steps finish. It executes even if a fatal error aborts the backup early.

### Actions

| Button                      | Behavior                                                                                                                                                                                                   |
| --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Run Backup**              | Shows a confirmation dialog with the new snapshot name.<br>Click **OK** to proceed, **Cancel** to abort, or **Generate** to build a new snapshot name and review again.<br>Then launches `zfsdailybackup`. |
| **Cancel**                  | Appears while a backup is running; stops the backup job                                                                                                                                                    |
| **Select All**              | Marks every step as active                                                                                                                                                                                 |
| **Select None**             | Marks every step as inactive                                                                                                                                                                               |
| **Save Config**             | Persists the current tab state to JSON. Turns **red** while there are unsaved changes.                                                                                                                     |
| **Revert Config**           | Discards edits and reloads from JSON                                                                                                                                                                       |
| **Add Profile to Schedule** | Saves a snapshot of current backup settings as a scheduled profile (see [Schedule tab](#schedule-tab)). Label turns **red** alongside Save Config while there are unsaved changes. The dialog lists existing profiles of this tab for click-to-overwrite.                          |
| **Recall Profile**          | Loads a previously-saved profile into this tab so you can edit it and/or run on demand (see [Recalling profiles](#recalling-and-editing-profiles))                                                         |

While a backup runs, messages stream to the log panel and any interactive
prompts from the job are held as numbered input requests above the **Input**
entry; answer them as `N response` (see [Bottom panel](#bottom-panel)).

!!! note "Concurrent GUI runners"
    The Backup, Offsite, and Restore tabs are not globally serialized.
    You can start a backup while an offsite or restore job is running, provided
    they operate on disjoint datasets. Per-dataset locks still prevent two jobs
    from modifying the same dataset at the same time.

---

## Offsite Tab

This tab configures offsite backups ([`zfssendoffsite`](../commands-and-modules/commands.md#zfssendoffsite)).
**Save Config** and **Run Offsite** are refused while any step names a pool
that is unregistered or offline. Reference the rotation pool with the
`<offsite>` placeholder rather than by name — a detached rotation pool is
offline most of the time.

### Layout

- **Offsite Pool** — A read-only **Detected pool** label. Candidates are
  selected in the [Pools tab](#pools-tab) entries using the **Offsite** checkbox; the
  first online candidate becomes the active offsite target at run time. Updates automatically.

- **Snapshot** — Enter a snapshot name (or click **Generate** to build one
  from the current time). The `@` prefix is added automatically if omitted.

- **Send/Receive Steps** — Editable list with columns: Active, Source,
  Destination, Includes, Excludes. Reorder rows by dragging. The `<offsite>`
  token in the Destination column is replaced at runtime with the detected
  offsite pool name. A step whose Source is another step's (or the Backup
  tab's) Destination is an **onward leg**: it copies backup copies, so the
  run disables property-manifest capture for it and automatically adds the
  `zfsutilities-manifests` datasets that exist under its source to its
  includes, letting the manifests travel to the offsite pool as ordinary
  datasets (the run log names what travels).

- **Advanced** — Collapsible expander, placed after the send/receive steps, with
  [dataset-selection criteria](#dataset-selection-criteria)
  (`includes`, `excludes`, `depth`, `startwith`, `endwith`) and advanced send/receive options.

### Actions

| Button                       | Behavior                                                                                                                                                                                                                                                         |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Run Offsite**              | Detects the offsite pool, then shows a confirmation dialog with the new snapshot name and detected pool.<br>Click **OK** to proceed, **Cancel** to abort, or **Generate** to build a new snapshot name and review again.<br>Then launches the send/receive steps |
| **Cancel**                   | Appears while a job is running. Click to immediately terminate the job.                                                                                                                                                                                          |
| **Select All / Select None** | Mark every step active or inactive                                                                                                                                                                                                                               |
| **Save Config**              | Persists the tab state; turns **red** when there are unsaved changes.                                                                                                                                                                                            |
| **Revert Config**            | Reloads from JSON and refreshes the detected pool label                                                                                                                                                                                                          |
| **Add Profile to Schedule**  | Saves a copy of the current offsite settings as a profile in the Schedule tab. Label turns **red** alongside Save Config while there are unsaved changes. The dialog lists existing profiles of this tab for click-to-overwrite.                                                                                                        |
| **Recall Profile**           | Loads a previously-saved offsite profile into this tab for editing or on-demand execution                                                                                                                                                                        |
| **Audit Holds**              | Runs [`zfsauditholds`](../commands-and-modules/commands.md#zfsauditholds) across online pools to detect missing or stale `offsite-*` holds while skipping offline pools. Respects the **Dry Run** toggle: Dry Run reports findings without making changes; live mode runs `--fix` and asks confirmation in the log panel before applying or releasing holds. |

!!! note "Concurrent GUI runners"
    The Offsite tab can run at the same time as the Backup or Restore tabs when
    the operations touch disjoint datasets. Per-dataset locks prevent collisions
    on the same datasets.

---

## Restore Tab

This tab restores a backup dataset ([`zfsrestore`](../commands-and-modules/commands.md#zfsrestore)).
When the window is shorter than the page, the page itself scrolls.
**Run Restore** is refused while the source or destination names a pool that
is unregistered or offline, and auto-destination only proposes managed
pools — register the pool on the Pools tab first (for a bare-metal restore,
register the freshly created pool before restoring into it).

### Layout

- **Source and Destination** — Two text entries for the source dataset and
  the destination pool/dataset. The source dataset is the one created by the
  Backup tab. The destination is typically the dataset that was originally
  backed up, but any destination is accepted (see the naming rules below and
  [Where a Restore Lands](restore.md#where-a-restore-lands)). Any pre-existing
  dataset with the same name as the destination will be
  destroyed before being restored from the source.
  
  Enable **Auto-determine destination** to have the GUI compute the destination
  from the source. When
  the checkbox is active, the destination entry is disabled and populated with
  the computed destination. When you uncheck it, the previously entered manual
  destination is restored and the entry becomes editable again. The computed
  destination is also refreshed when the Restore tab is opened or when the
  source entry changes while auto-destination is enabled.
  
  A manually entered destination does not have to mirror the source path.
  When the destination ends with a suffix of the source path, the restore
  keeps the source's relative path under the destination (the conventional
  mapping). Any other destination is a rename: the source is received
  directly as the typed name, and with **Restore entire subtree
  (recursive)** enabled, its descendants restore beneath the new name.
  
  Enable **Restore entire subtree (recursive)** to restore the named dataset
  and all of its descendants. When unchecked (the default), only the named
  dataset is restored. The Advanced **depth** field overrides this checkbox if
  set.

- **Advanced** — Collapsible expander with
  [dataset-selection criteria](#dataset-selection-criteria)
  (`depth`, `includes`, `excludes`, `startwith`, `endwith`), the snapshot
  **label**, and:
  
  | Option                            | Purpose                                                                                          |
  | --------------------------------- | ------------------------------------------------------------------------------------------------ |
  | **label**                         | Snapshot label for matching. Only snapshots with this label are considered as source candidates. |
  | **Replay properties**             | Y/N combo (default Y). Replay each restored dataset's captured property manifest after the transfer, so the source's local settings come back instead of the destination's inherited defaults; missing manifests only warn. |
  | **Pause scrubs during each step** | Pause ZFS scrubs on the source and destination pools while the restore step is running.          |
  | **Receive as encrypted**          | Checkbox (default off) + **receive_keylocation** entry. Receive the restore's initial full-copy streams as encrypted with a 32-byte raw key file (`file:///path`); every restored dataset becomes its own encryption root. The entry is only editable while the checkbox is checked — see [Receiving a Restore as Encrypted](restore.md#receiving-a-restore-as-encrypted). |

- **Restore phases** — Every restore runs in two phases: a full copy from
  the oldest source snapshot, then an incremental copy of the remaining
  snapshots. There are no per-part checkboxes anymore. With
  **Replay properties** on, a property-replay step follows the incremental
  phase: each restored dataset's captured local properties are re-applied
  with `zfs set` before the iSCSI LUN helper runs (best-effort — see
  [What a Restore Preserves](restore.md#what-a-restore-preserves)). With
  **Receive as encrypted** on, only the first phase's initial receives
  carry the encryption options; the incremental phase stays plain.

- **Interrupted restores** — A restore that is cancelled or interrupted can
  simply be run again. Before doing anything destructive, the restore
  inspects each destination dataset: one that already holds a
  GUID-verified snapshot lineage with the source is caught up
  incrementally (no destruction), an interrupted resumable receive
  continues from its resume token, and only a destination without a
  verified lineage is destroyed and fully re-copied. The destructive
  phase asks once to confirm the dataset list (held as a numbered input
  request) and then proceeds automatically; the incremental phase runs
  without prompting.

### Actions

| Button                      | Behavior                                                                                                                                                                  |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Run Restore**             | Validates entries, warns that datasets without a verified lineage are destroyed, then launches the state-aware restore (see [Interrupted restores](#restore-tab))                                         |
| **Cancel**                  | Stops a running restore                                                                                                                                                   |
| **Save Config**             | Saves settings; turns **red** when there are unsaved changes                                                                                                              |
| **Revert Config**           | Reloads from saved settings                                                                                                                                               |
| **Add Profile to Schedule** | Saves the current restore settings as a profile in the Schedule tab. Label turns **red** alongside Save Config while there are unsaved changes. The dialog lists existing profiles of this tab for click-to-overwrite.                           |
| **Recall Profile**          | Loads a previously-saved Schedule tab profile into this tab for editing or on-demand execution. Click the Add Profile to Schedule button to save changes to the schedule. |

!!! note "Concurrent GUI runners"
    The Restore tab can run at the same time as the Backup or Offsite tabs when
    the operations touch disjoint datasets. Per-dataset locks prevent collisions
    on the same datasets.

### Scrub profiles

The **Pools** tab can also save scrub settings as a scheduled profile.
Click **Add Profile to Schedule** to snapshot the currently **selected**
pools in the scrub table along with all settings (simultaneous count,
refresh interval, and system scrub toggles). The profile runner starts
the scrubs and polls until they finish.

While polling, the runner may find every remaining scrub **paused**.
Every pause the queue records has an owner: another profile (backup steps
pause scrubs on the pools they copy and resume them when the step
finishes) or you — the Pools tab **Pause** button and an external
`zpool scrub -p` both count. The scrub profile waits out either one
without limit; its Dashboard task stays until the queue drains. Resume
the pools from the Pools tab whenever you are ready, and the profile
carries on from there. (A paused entry the queue cannot attribute to
anyone still stops the wait after about ten minutes and ends the run as
failed — defensive only, because the queue marks every pause it records.)

---

## Schedule Tab

This tab manages scheduled profiles. Profiles are created by clicking "Add Profile to Schedule" from the
**Backup**, **Offsite**, **Restore**, **Retention** and **Pools (Scrub Manager)** tabs. They appear here as disabled entries where they may be scheduled and activated.

### Profile list

The top pane lists every saved profile with columns:

| Column           | Meaning                                                       |
| ---------------- | ------------------------------------------------------------- |
| **Active**       | Checkbox — toggles whether the profile is active              |
| **Profile Name** | Full name: `<user>-<tab>-<custom>` (e.g. `root-backup-daily`) |
| **Type**         | `backup`, `offsite`, `restore`, `retention`, or `scrub`       |
| **Schedule**     | Current cron expression (`min hour day month weekday`)        |
| **Comment**      | Optional free-form note for the profile                       |
| **Next Run**     | Next scheduled execution time, plus UTC-edge notes (below)   |

Click any column header to sort by **Profile Name**, **Type**, **Comment**, or **Next Run**.
Click any row to select it; use **Ctrl**/**Shift**-click to select multiple rows.
Ctrl-click a selected row to deselect it — one click is enough, even when the
list did not have keyboard focus.
The detail pane below populates with the first selected profile's cron settings
(the first row in tree order when multiple rows are selected).

The profile list refreshes automatically every **60 seconds** while the Schedule
tab is visible, and immediately when you switch to the tab or click
**Refresh**. If the set of profiles has not changed, the **Next Run** values are
updated in place and the current selection is preserved. If profiles were added
or removed outside the Schedule tab (for example, by another GUI instance or by
editing the profile files directly), the list is rebuilt and any pending
unsaved changes for deleted profiles are discarded.

**Next Run** is computed from the cron expression only. If a profile has an
optional **Condition**, the condition is evaluated at runtime by `/bin/sh`; a
matching cron time does not guarantee the profile will run if the condition
exits non-zero.

For profiles that create snapshots (backup and offsite types), when the
run falls within the offset hours around local midnight, so that the UTC
calendar day differs from yours, **Next Run** gets a short translation
appended, for example `23:30 Sat = 03:30 Sun UTC — names dated Sun`: the
snapshot name carries the UTC date and retention bucket, which can differ
from the local date (cron times themselves stay local; see
[Snapshot Naming Convention](concepts.md#snapshot-naming-convention)).
Runs at ordinary daytime hours show no UTC text at all, and profile types
that do not create snapshots (restore, retention, scrub) show a plain
timestamp.

Every cell in the list is always a single line, so every row in the list has
the same height. When any cell's text — the UTC decoration, a long profile
name, a comment — is too long to fit its column, the text is ellipsized
(`…`) and hovering the cell shows the complete string in a tooltip.

### Run Now

Select one or more profiles and click **Run Now** in the Actions panel to execute
them immediately. **Run Now ignores the Active checkbox** — even disabled
profiles run — **and bypasses schedule criteria**: the profile runs right away
even when today does not match its cron day-of-week ordinal (for example `6#2`,
second Saturday). That ordinal check gates scheduled runs only. Each profile is
launched via `profile_runner.py`, so it produces
its own session log and history entry exactly like a scheduled cron run. Output
streams to the info panel with a `[profile-name]` prefix so you can tell which
log line came from which running profile.

A **Run Now** run can ask you questions. When one of its steps needs an answer
— a dataset lock held by another job, with its wait/resolve menu, or a
confirmation from a user script — the question appears in the strip above the
**Input** box as a numbered message carrying the profile's name, and the
**Input** box takes focus. Answer it there as `N answer` (see
[Bottom panel](#bottom-panel)); the question and your answer are recorded in
the info panel under the profile's prefix. A scheduled run has no one to
answer, so it never asks: a dataset lock conflict waits a bounded time and
then aborts, and a yes/no question takes its default answer.

A question you leave unanswered is not held forever. After ten minutes the
question is released, a `WARN` line says so, and the run carries on unattended
— the way a scheduled run would — for the rest of that run. To change the
wait, set `ZFSUTILITIES_INPUT_HOLD_TIMEOUT` (seconds) in the environment the
GUI is started from; `0` waits without limit.

If the GUI is killed or crashes while a question is waiting, nobody can
answer it. The step is hung up with its terminal; the run says so in its
session log (`The GUI that launched this run is gone`, then `Step ended on
hangup`) and is recorded as failed (rc 9). The step's cleanup has run by
then: nothing is left running or locked.

### Creating a profile

Profiles are **not** created from the Schedule tab. Go to the relevant
tab, configure the settings you want, and click **Add Profile to Schedule** in
the Actions panel. A dialog asks for a custom name and prepends the
`<user>-<tab>-` prefix automatically. When profiles of that tab type already
exist, the dialog also lists them below the name field — click a row to copy
its name into the field and confirm the overwrite when asked. The current
tab settings — including the **Dry Run** toggle state — are placed into the
profile file. A profile cannot be created or updated while its captured
settings reference a pool that is unregistered or offline.

At run time, a scheduled profile skips any step or pool whose pool has
become unregistered or offline since the profile was saved: each is skipped
with a `WARN` naming the pool, and the rest of the profile runs.

!!! note
    Clicking **Add Profile to Schedule** does **not** save the tab's normal config
    settings. It only creates the profile in the Schedule tab. Use **Save Config**
    separately if you also want to save the settings as the default. Click **Revert** to bring back the original saved settings.

### Recalling and editing profiles

Every tab that supports **Add Profile to Schedule** also has a **Recall
Profile** button. Clicking it opens a dialog listing all saved profiles for
that tab. Selecting a profile loads its saved settings into the tab's
widgets, just as if you had typed them manually.

This is useful for two workflows:

1. **Edit and re-save** — Recall a profile, tweak the settings, then click
   **Add Profile to Schedule** again and pick the same profile from the
   dialog's list (or type the same name) to overwrite, or give it a new name
   to create a variant.
2. **Run on demand** — Either click **Run Now** on the Schedule tab to run the
   selected profile(s) immediately, or recall a profile and click the tab's
   **Run** button. The job executes using the saved profile settings without
   waiting for the scheduled cron time.

Recalling a profile does **not** modify the saved config file. If you want to
make the recalled settings the new default, click **Save Config**
after recalling.

### Detail pane (profile selected)

- **Profile / Type** — read-only name and tab type
- **Comment** — optional free-form note; editable inline in the treeview or in this entry
- **Cron Parameters** — six editable fields. The first five accept numbers, `*` (any value), comma-separated lists,
  ranges, and steps:
  - **Minute** — `0-59`, `*`, e.g. `1,15,30`, `9-17`, `*/5`
  - **Hour** — `0-23`, `*`, e.g. `0,6,12`, `9-17`, `*/2`
  - **Day of Month** — `1-31`, `*`, e.g. `1,15`, `10-20`
  - **Month** — `1-12`, `*`, e.g. `1,4,7,10`, `3-5`
  - **Day of Week** — `0-7` (`0` and `7` are Sunday), `*`, e.g. `1-5`, `*/2`,
    plus ordinal qualifiers `6#1` (first Saturday) through `6#5`, `6#L` (last
    Saturday), lists `6#1,3`, and ranges `6#1,3-5`
  - **Condition (optional)** — a shell command prepended to the profile command
    with `&&`. The profile runs only when this command exits 0. This allows
    runtime checks that cron expressions cannot express, such as
    `[ $(date +%d) -ge 28 ]` to run only during the last three days of the
    month. Enter the condition exactly as you would in a shell; the generator
    backslash-escapes any `%` (as `date +\%d`) in the written cron line,
    because cron terminates a job's command at an unescaped `%`.
- **Interpretation** — live prose explanation of the cron expression
  (e.g. *"At 02:00 every day"* or *"Every 15 minutes on weekdays"*). When a
  condition is set, the interpretation notes that the profile runs only when
  the shell condition exits 0.
- **Examples** — next three datetimes that match the expression
- **Crontab entry** — for active profiles, the exact cron line that was written
  to `/etc/cron.d/zfsutilities`. This is shown at the top of the detail pane so
  you can verify the command, arguments, and output redirect without opening the
  cron file manually. Percent signs appear backslash-escaped (`\%`) — that is
  the literal file content; cron strips the backslash before running the
  command.
- **Config Summary** — collapsible, scrollable JSON dump of the full profile
  config. The text is selectable; right-click for **Copy** and **Select All**.

### Cron syntax

The Schedule tab supports a subset of standard Vixie cron syntax in each
field:

| Pattern      | Example           | Meaning                                          |
| ------------ | ----------------- | ------------------------------------------------ |
| Single value | `15`              | At minute 15                                     |
| Any value    | `*`               | Every minute/hour/day/etc.                       |
| List         | `1,15,30`         | At minutes 1, 15, and 30                         |
| Range        | `9-17`            | From 9 through 17 (inclusive)                    |
| Step         | `*/5` or `9-17/2` | Every 5 units, or every 2 units inside the range |

These patterns can be combined within a field (e.g. `1,9-17/2,30`).

**Weekday ordinals:** The Day-of-Week field supports ordinal qualifiers using
`#` to schedule a specific occurrence of a weekday within the month. Standard
Vixie cron does not understand this syntax, so the GUI writes a plain weekday
to `/etc/cron.d/zfsutilities` and `profile_runner.py` applies the ordinal
check at runtime. The runtime check gates scheduled runs only; **Run Now** and
manual `profile_runner.py run <name> --ignore-schedule` invocations bypass it.

| Example   | Meaning                                     |
| --------- | ------------------------------------------- |
| `6#1`     | First Saturday of the month                 |
| `6#2`     | Second Saturday of the month                |
| `6#3`     | Third Saturday of the month                 |
| `6#4`     | Fourth Saturday of the month                |
| `6#5`     | Fifth Saturday of the month (may not occur) |
| `6#L`     | Last Saturday of the month                  |
| `6#1,3`   | First and third Saturdays                   |
| `6#1,3-5` | First, third, fourth, and fifth Saturdays   |
| `6#1,L`   | First and last Saturdays                    |

**Not supported:** textual weekday or month names (`MON`, `JAN`), cron
special strings (`@daily`, `@hourly`), `L`/`W` qualifiers for non-weekday
fields, `W`/`?` qualifiers, or question marks. For a full cron syntax
reference, see [crontab.guru](https://crontab.guru/).

### Actions

| Button     | Behavior                                                                                                                                                                                      |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Save**   | Saves all pending changes (active toggles, comments, and cron parameters) and regenerates `/etc/cron.d/zfsutilities`. Turns **red** when any row, comment, or cron field has unsaved changes. |
| **Revert** | Restores all pending changes to their last-saved values.                                                                                                                                      |
| **Delete** | Removes the selected profile file and its cron entry (with confirmation)                                                                                                                      |

Toggling the **Active** checkbox marks that profile as dirty. The change
is committed when you click **Save**.

### How cron works

Each active profile becomes one line in `/etc/cron.d/zfsutilities`, a
system drop-in file managed exclusively by the ZFS Utilities GUI. The file
sets `MAILTO=""` so cron does not send email; the GUI and runner write their
own session logs. The file also carries the nightly settings-backup line
while that is on (the default), so it exists even on a host with no active
profile.

Scheduled jobs automatically
track whatever active version is installed.

Scheduled jobs run in the background and execute the same commands the GUI would run:

- **backup** — generates snapshot name, runs the pre-backup command, rsync
  pulls, ZFS send/receive, and the post-backup snapshot prune
- **offsite** — generates offsite snapshot, detects online offsite pool,
  runs send/receive steps with optional holds
- **restore** — runs the two-part restore (full + incremental)
- **retention** — runs `zfscleanup` for each selected pool with the specified snapshot label
- **scrub** — queues pools for scrubbing and polls until all finish or time out

!!! notice
    To change the tab-related parameters of a profile
    (pull steps, send/receive steps, pool lists, etc.), go to the appropriate
    tab, recall the profile, make your changes and click **Add Profile to Schedule**.

    The **Save** button on the Schedule tab commits only the items whose **Active** checkbox is selected. Others are removed from cron.

---

## Retention Tab

This tab manages per-pool retention policies (see also
[Retention Policies](retention.md)).

### Pool selector and policy editor

The drop-down list at the top lists `default` plus every pool with an
explicit entry. Selecting a pool loads its bucket list into the editor
table; edits show **Unsaved changes** in orange until you click **Save**
or **Revert**. **Save** is refused while any pool it would write is
unregistered or offline — register the pool on the Pools tab first, or
remove its policy. **Add Policy** offers managed pool names only (plus
`<offsite>`).

The label above the editor table shows which pool is currently being edited
(e.g. *"Editing retention policy for pool: default"*).

### Editor table

The editor table has four columns:

- **Bucket** — the single-letter bucket key (`d`, `w`, `m`, `s`, or a custom
  letter). ZFSutilities groups snapshots by this letter during pruning. You can add
  or remove bucket rows with the **Add Bucket** / **Remove Bucket** buttons.
- **Type** — a read-only display name derived from the bucket letter (`d`→Daily,
  `w`→Weekly, `m`→Monthly, `s`→Offsite). Custom buckets show the uppercase letter.
  This column is gray to indicate it is not editable.
- **Retain Count** — how many snapshots in this bucket to keep. When a bucket
  exceeds this count, older snapshots become candidates for deletion.
- **Min Age** — minimum age in **days** before a snapshot in this bucket can be
  pruned. A snapshot younger than this is protected even if the bucket is over
  its Retain Count. The age applies when Retain Count is 0 as well: no snapshot
  of that bucket is kept by count, and each one is pruned only once it is this
  old.

The status line below the table turns **orange** when there are unsaved changes.

### Policy actions

| Action                      | Behavior                                                                                                                                                                                                          |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Add Policy**              | Creates a new pool-level retention entry seeded from `default`. A dialog offers a drop-down list of known and online pools that do not already have a policy, or a free-form entry if all candidates are covered. |
| **Remove Policy**           | Deletes the currently-selected pool's entry (after confirmation). Blocked for `default`. The pool is removed from the policy editor and falls back to the `default` policy.                                       |
| **Add Bucket**              | Adds a new bucket row to the editor table                                                                                                                                                                         |
| **Remove Bucket**           | Removes the selected bucket row                                                                                                                                                                                   |
| **Save**                    | Saves the policy for the currently-selected pool, any pending bucket edits made to other pools, the prune snapshot label, and the advanced prune options                                                          |
| **Revert**                  | Discards all pending edits (for every pool) and reloads the saved policy, prune label, and advanced prune options                                                                                                 |
| **Add Profile to Schedule** | Saves a snapshot of current prune settings (label + selected pools) as a scheduled profile. Label turns **red** alongside Save while there are unsaved changes. The dialog lists existing profiles of this tab for click-to-overwrite.                                                    |
| **Recall Profile**          | Loads a previously-saved retention profile into this tab for editing or on-demand execution                                                                                                                       |

### Prune runner

Below the editor, a multi-select list shows the managed pools (Ctrl-click a
selected pool to deselect it) — the pools
registered in the JSON config (`config.pools`) that are currently imported,
whatever their health (a **DEGRADED** pool still lists, with its live
health). Unregistered pools never appear, and an empty registry lists
nothing — unlike the `zfscleanup` command, which falls back to all online
pools when run without a pool argument. Drag rows to
reorder the pool list. Select one or more, set the snapshot label (default
`dailybackup`), and click **Prune** to run a prune job for each pool in
sequence. Pools without an explicit policy are pruned using the `default`
policy.

The **Prune** button becomes **Cancel** while a prune job is running;
output streams to the log panel at the bottom of the window, and any
interactive prompts are held as numbered input requests above the **Input**
entry; answer them as `N response` (see [Bottom panel](#bottom-panel)).

#### What happens during a prune

By default, for each selected pool, the GUI runs a prune job that applies the
pool's retention policy to all datasets. It prunes in three phases:

1. offsite
   same-month deduplication (only for `@offsite` snapshots), 

2. same-day
   deduplication within each bucket, and 

3. bucket-count enforcement. 
   The most
   recent snapshot in each bucket is protected as the incremental backup base.

Clone origin snapshots (`c` bucket) are skipped entirely.

Before any snapshot is destroyed, `zfscheckagainst` verifies it is not the
last common snapshot shared with a counterpart dataset (e.g. an offsite pool).

If **Dry Run** is active, deletions are simulated and the log panel shows what
would be deleted without actually destroying anything. The preview applies the
same minimum-age gate as a real run: a bucket-overflow snapshot younger than
the policy's minimum age is reported as **Would: Keep** (with its age), not as
a pending deletion.

For the full algorithm, see the
[`zfsretain` module reference](../commands-and-modules/modules.md#zfsretain).

#### Ignore retention policies

The **Advanced Prune Options** card lets you change what the **Prune** button
deletes. The **Ignore Retention Policies** toggle sits at the top of the card:
check it to run
[`zfsmassdelsnaps`](../commands-and-modules/commands.md#zfsmassdelsnaps) instead
of `zfscleanup`. In this mode, **Prune** lists every matching snapshot and
deletes them after confirmation, bypassing retention counts, minimum age, and
counterpart snapshot checking (Checkagainst).

Below the toggle, the red **Mass Delete Filters - Danger Zone** frame restricts
which snapshots a mass delete matches:

- **Includes / Excludes / Start With / End With** — dataset name filters passed
  to `zfsbuildfsarray`
- **Snapshot Has** — only snapshots whose full name contains this substring are
  considered
- **Release Holds** — release ZFS holds before deleting; this one applies in
  both normal and ignore-retention prune
- **Allow Offline Counterpart** — override the default refusal in
  ignore-retention mode when deleting a snapshot whose `offsite-*` hold points
  to an offline pool (`N` by default; normal prune relies on Checkagainst
  receipts and allows deletion). Run **Audit Holds** on the Offsite tab once
  that pool returns online.

The filter fields and **Allow Offline Counterpart** only apply when **Ignore
Retention Policies** is checked, so they are greyed out otherwise; **Release
Holds** stays editable in both modes.
An inline caption under the toggle restates this, so the card explains itself
without the manual.

Dry Run previews the affected snapshots without deleting anything. Before
confirming a real delete, the candidate list is followed by an estimated amount
of disk space that would be freed (the sum of each snapshot's `used` property).
When **Release Holds** is enabled, holds are released automatically without an
additional confirmation for each snapshot.

!!! warning
    Ignore mode can delete snapshots that are still needed for incremental
    backups. Use it only when you are certain the snapshots are no longer needed.

---

## Checkagainst Tab

This tab edits the [`zfscheckagainst`](../commands-and-modules/modules.md#zfscheckagainst)
table used for verification when deleting snapshots.
**Save** is refused while a user entry references a pool that is
unregistered or offline, and the Add Pair assistant's completion offers
managed pool names only (plus `<offsite>`); derived rows follow their
source tabs, which enforce the same rule at their own saves.

The table is split into four sections:

- **Backup-derived entries** — rows generated from active Backup tab
  send/receive steps.
- **Offsite-derived entries** — rows generated from active Offsite tab
  send/receive steps.
- **User entries** — manually maintained rows that always override
  derived rows for the same `(label, source_root)` pair.
- **Merged fss table** — read-only preview of the effective runtime table
  after the active derived sections and user entries are merged.

`zfscheckagainst` uses the merged table to map a snapshot to its
counterpart dataset(s). Before a snapshot is deleted, the script verifies
that the candidate snapshot is not the last common snapshot shared with any
counterpart. If the counterpart pool is offline and the snapshot label is
`offsite`, hold tags are used as receipts to decide whether deletion is
safe.

For the full algorithm and return codes, see the
[`zfscheckagainst` module reference](../commands-and-modules/modules.md#zfscheckagainst).

### Layout

The two derived sections are read-only tables. Each has an **Active**
checkbox at the top:

- When checked, the rows in that section are included in the merged
  runtime table.
- When unchecked, the section is ignored.

The **User entries** section is an editable, reorderable table.
Drag rows to reorder them; click a cell to edit it.

| Column               | Meaning                                                                                                                                                                                                                                                 |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Snapshot label**   | Snapshot label to match. This entry applies only to snapshots carrying this label (e.g. `dailybackup`, `offsite`).                                                                                                                                      |
| **Source root**      | The root of the Source dataset tree this row applies to. A snapshot's dataset must be this root or one of its descendants. `<offsite>` may appear anywhere. In effect, it creates a separate row for each offsite-designated pool.                      |
| **Destination root** | Destination dataset tree where the counterpart is expected. The counterpart is built by replacing the source-root prefix of the snapshot's dataset with this value. `<offsite>` may appear anywhere and expands per offsite-candidate pool at run-time. |
| **Comment**          | Optional note stored in the saved configuration and shown in this table. Use for documenting the entry's purpose.                                                                                                                                       |

Hover your mouse pointer over any column header to see a tooltip explaining the field.

### How the counterpart dataset is constructed

`zfscheckagainst` builds the counterpart dataset by replacing the snapshot's
source-root prefix with the destination-root prefix.

For example, with a snapshot dataset of `poolA/data/vm-101-disk-0`:

| Source root        | Destination root   | Counterpart dataset              |
| ------------------ | ------------------ | -------------------------------- |
| `poolA/data`       | `poolB/poolA/data` | `poolB/poolA/data/vm-101-disk-0` |
| `poolB/poolA/data` | `poolA/data`       | `poolA/data/vm-101-disk-0`       |

For the project's normal Backup/Restore pool names, a snapshot on
`threeamigos/proxmox/vm-101-disk-0@dailybackup-…-d` produces:

| Source root            | Destination root       | Counterpart dataset                          |
| ---------------------- | ---------------------- | -------------------------------------------- |
| `threeamigos`          | `fivebays/threeamigos` | `fivebays/threeamigos/proxmox/vm-101-disk-0` |
| `fivebays/threeamigos` | `threeamigos`          | `threeamigos/proxmox/vm-101-disk-0`          |

### Special value `<offsite>`

`<offsite>` may be used anywhere in the Source root or Destination root
column. Every occurrence is replaced at run time with every pool marked as
an offsite candidate in the [Pools tab](#pools-tab).

Examples using a snapshot dataset of `poolA/data/vm-101-disk-0`:

| Source root      | Destination root | Counterpart dataset(s)                                                |
| ---------------- | ---------------- | --------------------------------------------------------------------- |
| `poolA/data`     | `<offsite>`      | `z22tb/poolA/data/vm-101-disk-0`, `z40tb/poolA/data/vm-101-disk-0`, … |
| `<offsite>/temp` | `temp`           | `temp/vm-101-disk-0` (after replacing `z22tb/temp`, `z40tb/temp`, …)  |

### Merged fss table preview

The **Merged fss table** section at the bottom of the tab is a read-only,
live-updating preview of the table that `zfscheckagainst` will actually use.
It is built by merging the active derived sections and the user entries with
this precedence for the same `(label, source_root)` key:

1. **User entries** — highest precedence.
2. **Offsite-derived entries**.
3. **Backup-derived entries** — lowest precedence.

Rows that are missing a required field (Snapshot label, Source root, or
Destination root) are not shown in the preview, because they cannot be used
by `zfscheckagainst`.

`<offsite>` is displayed as a literal placeholder in the preview. Expansion
to the actual offsite-candidate pools happens at run time inside
`zfscheckagainst`.

### Derived entries

Derived rows are generated automatically from the Backup and Offsite tab
send/receive steps. When the Checkagainst tab is first opened, the
Backup-derived and Offsite-derived sections are populated immediately from
the current Backup/Offsite configurations, so the tables should never be
empty if steps are configured.

For each active step `source → dest` with label `dailybackup` (Backup) or
`offsite` (Offsite), two rows are produced:

- **Forward**: `source <actual_destination> <label>`
- **Reverse**: `<actual_destination> source <label>`

A Backup step can also produce a third row, for the step's
property-manifest store. This happens when the Destination column holds a
pool name or another prefix, because the reverse row then does not reach
the store. The store keeps a record of each dataset's properties for every
backup generation. It exists only at the destination, so its snapshots have
no counterpart to compare against. The store row lets a scheduled or GUI
prune delete the store's old snapshots instead of keeping them.
[Deriving entries from Backup/Offsite steps](../commands-and-modules/modules.md#deriving-entries-from-backupoffsite-steps)
explains the rule.

The actual destination root is the destination path that `zfs-send-receive`
will use. When the Offsite Destination column contains `<offsite>`, the
derived row keeps the placeholder as-is. `zfscheckagainst` expands it to
every pool marked as an offsite candidate in the [Pools tab](#pools-tab) at
run time, so one derived row can verify against all candidate pools.

If you edit the Backup or Offsite tab and return to Checkagainst while it is
still open, the **Get Entries** button turns **red** to show that the derived
rows no longer match the current Backup/Offsite configurations. Click **Get
Entries** to refresh the derived sections; the **Save** then turns red so you can
save the updated rows.

### Actions

| Button          | Behavior                                                                                                                                                                                                                           |
| --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Get Entries** | Refresh the Backup-derived and Offsite-derived sections from the current Backup/Offsite configs. The button label turns **red** when the displayed derived rows are stale (the Checkagainst tab label turns red with it); clicking it updates the tables and marks the tab dirty. |
| **Add pair...** | Open an assistant that asks for snapshot label, source root, destination root, and comment; it appends the forward row **and** the reverse row to the user table.                                                                  |
| **Add Row**     | Appends a new empty row to the user table.                                                                                                                                                                                         |
| **Remove Row**  | Deletes the selected row(s) from the user table.                                                                                                                                                                                   |
| **Save**        | Saves the whole `checkagainst` page after validation. Turns **red** while there are unsaved changes.                                                                                                                               |
| **Revert**      | Discards all changes and reloads from the last saved page.                                                                                                                                                                         |

A status label below the table shows **orange** "Unsaved changes" while
edits are pending, or a **red** validation error if a row is missing a
required field (Source root, Destination root, or Snapshot label).

### User entries

The **User entries** table is maintained manually: use **Add pair...** or
**Add row** to create rows, **Remove Row** to delete them, and **Save** to
persist.

---

## Logs Tab

Browse, view, search, and manage session log files produced by every GUI run,
scheduled cron job, and direct CLI script execution.

### Log list (top pane)

A sortable table with columns:

| Column        | Description                                                              |
| ------------- | ------------------------------------------------------------------------ |
| **Date/Time** | When the session started. Default sort is **descending** (newest first). |
| **Type**      | `backup`, `offsite`, `restore`, `prune`, `retention`, `scrub`, `dataset`, `gui` — the operation type; `cron` rows list the persistent cron log and its rotations (see below) |
| **Name**      | `gui` for GUI runs, or `profile-<name>` for scheduled/cron runs          |
| **Status**    | `Done`, `Failed`, `Cancelled`, `Running`, `Warn`, or `Fatal`.            |
| **Log Size**  | Size of the log file on disk                                             |
| **Duration**  | Total elapsed time in `HH:MM:SS`                                         |
| **Transfer**  | Total bytes transferred during ZFS send/receive steps                    |

Click any column heading to change the sort order.

Click any row to load that log into the viewer below. Hold Ctrl or Shift to
select multiple rows; Ctrl-click a selected row to deselect it. The
**Delete Selected** action and the right-click menu operate on the full
selection.

Right-click any row to open a context menu:

- **Copy path** — copy the full log file path to the clipboard
- **Delete selected log(s)** — remove every selected log file after confirmation

### Cron log rows

The persistent cron output log (`cron.log` in the log directory) and every
rotated copy of it (`cron.log.1`, `cron.log.1.gz`, …) are listed alongside
session logs with type **cron**. Their **Date/Time** is the file's last-write
time, **Status** is `—` (these logs have no run lifecycle), and **Log Size**
is the size on disk (compressed size for `.gz` copies). The log's path is
configured in the `paths` section of the main configuration file (see the
[developer guide](../developer-guide/data-structures.md)); the defaults
live in `/var/log/zfsutilities/`.

Every line written to the cron log carries a `YYYY-MM-DD HH:MM:SS` timestamp
and a `[hostname]` tag naming the host that wrote it,
so the viewer's level filter and short-prefix display work on these rows the
same way as on session logs. The cron log holds only messages from before a
scheduled run created its session log (launch-time and early failures), plus
two breadcrumb lines per cron firing — `Scheduled run started (cron)` and
`Scheduled run finished (cron) ... rc=N` — that audit the scheduler itself:
once
the session log exists, it — not the cron log — is the run's record. A
schedule that has stopped firing shows up here as missing breadcrumb lines.
The
scheduler drop-ins behind this behavior are converged automatically at GUI
startup and at each scheduled-run start, and a pre-fence cron line — one that
redirects into this log without the marker — is silenced by its redirect
target, so a stale drop-in cannot keep refilling the log. The log
is managed by logrotate — rotated
weekly, compressed, and bounded by an early-rotation size guard — so it never
grows without bound, and every generation is created readable by non-root
users (handy for tailing over ssh).

### Miscellaneous logs (collapsed section)

Below the main list sits a collapsed **Miscellaneous Logs** section whose
title shows the current row count. It holds the high-volume logs that are
not runner output:

- `cli` — one session log per directly-executed CLI script (written
  automatically by the shared bash initializer), with the script's name in
  the **Name** column. Any future writer type outside the core set lands
  here too.
- `scrub` — the persistent scrub-manager event log (`scrub-manager.log`)
  and its rotations.
- `rsync` — the persistent pull-step rsync output log (`rsync-pull.log`),
  which the offsite profile truncates once per day and appends to
  afterwards. Every line begins with the `[host]` that produced it, so
  pull steps from both nodes name their writer.
- `rewrite` — the persistent Rewrite Data file-list log
  (`rewrite-data.log`) and its rotations. Every Rewrite Data step appends a
  block: a header naming the dataset, its mountpoint, the time, and the
  session log, followed by one line per rewritten file. The session log
  holds only a pointer line naming this log, so a large rewrite cannot push
  the run's own summary lines out of the capped session log.

The section uses the same columns, sorting, right-click menu, and shared
log viewer as the main list: selecting a row here loads it into the viewer
and clears the main list's selection (and vice versa), and **Delete
Selected** acts on rows selected in either list. The retention setting
prunes `cli` session logs exactly like the main list's session logs; the
persistent logs are managed instead by logrotate (`scrub` and `rewrite`) or
daily self-truncation (`rsync`), like the cron log.

### Log viewer (bottom pane)

- **Text view** — The currently-selected log appears here. Its text size can
  be changed with **View → Log Viewer Font** (see [View Menu](#view-menu)) and
  is remembered across GUI restarts.

- **Path line** — a line above the text view shows the full path of the
  loaded log. Long paths are shortened from the left so the file name stays
  visible; hovering shows the full path, and the text is selectable for
  copying. While the viewer is popped out, the window title carries the
  file name as well.

- **Level filter** — a dropdown below the text view lets you show only messages
  at the selected priority or higher. It works the same way as the bottom-panel
  **Log** level filter and does not affect what is stored in the log file.

- **Live tail** — when a log with status **Running** is selected, the viewer
  automatically loads all existing content and shows new lines as they arrive.
  Auto-scroll to the bottom occurs only if the scroll position was already near
  the bottom; if you have scrolled up to read earlier output, your position is
  preserved.

- **Large logs** — log files larger than **1 MB** are opened tail-first. The
  viewer shows a header indicating that the beginning is skipped and displays a
  **Load Full Log** button. Clicking it prompts for confirmation, then reads the
  entire file from the start. This prevents the GUI from hanging if a session
  log grows very large.

- **Compressed logs** — gzip-compressed logrotate copies (`.gz` rows) are
  decompressed transparently when opened. Beyond the 1 MB threshold the viewer
  shows the decompressed tail with a note; gzip streams cannot be seeked, so
  the **Show More** / **Load Full Log** buttons are not offered for them.

- **Pop Out** — a button in the search bar detaches the entire viewer into an independent window. While popped out,
  the Log Viewer pane is removed from the Logs tab; it is restored when the
  pop-out window is closed or docked again. The pop-out window's size and
  position are remembered across GUI restarts.

- **Search bar** — below the text view:
  
  - **Search entry** — type some search text and press Enter (or click **Search**)
  - **Search** button — finds and highlights every occurrence. The current
    match is highlighted in **orange**; all other matches are highlighted in
    **yellow**.
  - **Reset** button — clears highlights and empties the search field
  - **Previous / Next** arrow buttons — cycle through matches, wrapping around
    at the first/last match. A counter shows the current position (e.g. `3 / 12`).
    The viewer scrolls so the current match is visible.
  - Searches are **case-insensitive**.
  - The search query is **retained** when you switch to a different log file;
    the search automatically reruns against the newly loaded log.
  - While you watch a **Running** log, the viewer shows the new output;
    **Previous / Next** keep working and matches in the newly arrived lines are
    added to the highlights and counter without disturbing your scroll
    position.
  - A very long running log forces the viewer to trim its oldest text; the
    search re-marks the remaining matches, so highlights and the counter stay
    correct.

### Retention control

A **success-rate summary** appears above the log list (e.g. *"Success rate (30 days): 95 % (19 / 20)"*). It is computed from the backup history file and updates automatically every time the log list refreshes.

A **Retention (days)** spin button above the log list sets how long logs are kept. The default is **30 days**. Old files are pruned automatically
when the GUI starts, whenever a scheduled run starts, and once a day when
any command-line tool runs as root (so a host that runs only the command-line
tools, such as a compute node, prunes too); they can also be
removed manually via the **Prune Old** action button.

!!! warning "Setting retention to 0"
    A value of **0** means **all** log files will be deleted. Use this with caution.

### Actions

| Button              | Behavior                                                                                                                                                                         |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Refresh**         | Rescan `/var/log/zfsutilities/sessions/` and refresh the list. The list also refreshes automatically whenever files are created, modified, or deleted in the sessions directory. |
| **Delete Selected** | Remove the selected log file(s) after confirmation                                                                                                                               |
| **Prune Old**       | Delete all logs older than the retention setting                                                                                                                                 |

---

## Performance Tab

The **Performance** tab monitors ZFS's memory tiers in real time: the **ARC**
(the adaptive replacement cache in RAM), the **L2ARC** (read-cache
devices), and the **SLOG** (intent-log devices). The Live Charts view
samples on a user-configurable interval for as long as the GUI is open —
sampling continues while other tabs are visible, so the rolling charts
keep an uninterrupted history — and every sample redraws the rolling
time-series charts. Charts render through
matplotlib when that package is installed and through the
built-in Cairo renderer otherwise, so the display updates dynamically
either way (see the developer note on
[GUI charting](../developer-guide/charting.md)). The Live Charts header
names the active renderer, so a Cairo fallback is visible at a glance;
`python3-matplotlib` is a standard prerequisite the installers offer to
install, but on hosts where it is still missing the usual cause is the
GUI running as root while matplotlib sits in a
user's pip `--user` site — install the system package
(`python3-matplotlib`) instead. Chart colours follow
the GTK theme — background, text, grid, and series colours resolve from
the active theme, with brighter series on dark themes.

The tab hosts two views behind a **Live Charts / Blocksize Alignment** radio
switcher below the refresh controls. **Live Charts** is the real-time monitor
described in this section; **Blocksize Alignment** analyses blocksize
alignment across the device, zpool, ZFS, and VM layers and offers tuning
advice (see [Alignment View](#alignment-view)). The selected view is remembered across
GUI restarts, and the tab's Refresh button and auto-refresh timer refresh
whichever view is visible.

### Data sources

| Source | Feeds |
| ------ | ----- |
| `/proc/spl/kstat/zfs/arcstats` | ARC size, target, and breakdown; ARC hits/misses; L2ARC sizes, hit rates, read/write byte totals, and feed count |
| `/proc/spl/kstat/zfs/zil` | SLOG write counters (writes, commits, bytes written via the log devices) |
| `zpool iostat -v -y 1 1` | Per-device capacity and traffic rates for `cache` and `logs` vdevs across all pools, plus the data section's leaf disks (the [live enclosure rates](#live-enclosure-rates)), measured over one 1-second window per refresh |

Summary rates (hits/s, misses/s, read/write B/s, commits/s) are computed
from the deltas of these cumulative kstat counters between refreshes —
arcstat-style — so the first refresh after opening the tab (or after a
counter reset, e.g. a reboot) shows "—" for those until a second sample
exists. The same is true after a sampling stall (a gap far beyond the
configured interval, e.g. a suspended host): the first sample afterwards
re-baselines instead of averaging a rate across the gap, and the rate
charts skip that point rather than draw a value that was never measured.
The per-device table rates come from the iostat report's own
1-second measurement window and are therefore live on the very first
refresh; that measurement runs in the background collection thread, so
the GUI never blocks waiting on it.

### Data-source availability

ZFS and OS releases vary in what they expose — Proxmox hosts, older
OpenZFS versions, and containers may offer less than a dedicated storage
node. Each source above is therefore probed on **every** refresh and
degrades on its own:

- **arcstats unreadable** (restricted `/proc`, container without the SPL
  kstats): the ARC section shows a notice instead of values.
- **zil kstats missing**: the SLOG counters are replaced by a note; the
  per-device table from `zpool iostat -v` stays live.
- **`zpool iostat` fails** (e.g. pools busy or the binary unavailable):
  the device tables show a note; the kstat-driven values stay live.
- **Individual fields missing** from a kstat file (field sets differ
  across OpenZFS releases) render as "—".
- **No cache/log vdevs configured**: the L2ARC and SLOG sections say so.

The ARC section header also shows the detected OpenZFS kernel-module
version (from the same capability layer the pool-growth dialogs use) for
context.

### Layout

- **ARC — Adaptive Replacement Cache**: a value grid (size with
  percentage of `c_max`, target, data/metadata/header breakdown,
  hits/s, misses/s, hit rate for the last interval and since boot,
  memory throttles) plus two charts — ARC size over time with a dashed
  `c_max` reference line, and hit rate over time.
- **L2ARC — Cache Devices**: a value grid (size, compressed size,
  read and feed rates, hit rates, feeds), a read/write traffic chart
  (two series), and a per-device table (pool, vdev, capacity
  alloc/free, read rate, write rate — each rate averaged over the
  iostat 1-second window).
- **SLOG — Log Devices (ZIL)**: a value grid (write rate, writes/s,
  commits/s), a write-rate chart, and a per-pool/device table with the
  same shape as the L2ARC table.
- **Enclosures — USB/eSATA Traffic**: live read/write rates per discovered
  enclosure against its configured cap — see
  [Live enclosure rates](#live-enclosure-rates).

The per-device tables and the Enclosures **Pools** column show managed pools
only — pools that are both registered and online. An enclosure whose disks
all belong to unregistered pools shows an empty Pools cell; its traffic
rates are still live, because the enclosure itself is hardware.

The device tables have user-resizable columns whose widths are
retained across GUI restarts, like the tables on the other tabs. Each
sits in its own scrolled window that sizes to its rows: the window grows
with the table up to 20 rows and stops there, the vertical scrollbar
sits at the table's right edge, a horizontal scrollbar appears whenever
the columns overflow the window, and a table with more rows scrolls
inside that cap instead of stretching the page — while a short or empty
table keeps a compact window close to its content. Spare width beyond the
columns' widths goes to the Vdev column (the Enclosure column in the
Enclosures table), so the right-most column always shows its true width
and shrinks honestly when resized.

Charts keep roughly 300 samples (about 25 minutes at the default 5 s
interval) and auto-scale their Y axes. The X axis carries tick marks
with age labels between the ends — more as the window widens — so a
long history reads at a glance; both renderers draw the same tick
positions. With matplotlib installed the
charts gain antialiased lines with translucent fills, styled axes, and
per-series legends that show each series' latest value; the dashed
`c_max` reference line and the fixed-height behaviour are the same in
both renderings. Each chart fills the available page
width but keeps a fixed height: making the window taller never stretches
the charts (the extra height goes to the page below them), and the page
itself scrolls once its content exceeds the window.

### Live enclosure rates

The **Enclosures** section of the Live Charts view shows live read/write
rates for every multi-bay USB/eSATA enclosure discovered on the system,
against the cap configured for it. Enclosure identity, membership, and
names are the same discovery the Disks tab's
[Enclosures](#enclosures) pane uses, so a name set there appears here
too:

| Column     | Meaning                                                                                        |
| ---------- | ---------------------------------------------------------------------------------------------- |
| Enclosure  | The name you assigned, or the self-describing fallback (`usb usb2/2-2`)                        |
| Pools      | Pool membership across the enclosure's disks                                                    |
| Read       | Read rate summed over the enclosure's member disks, averaged over the iostat 1-second window    |
| Write      | Write rate summed the same way                                                                 |
| Cap        | The configured max I/O rate, or `unlimited` when none is set                                    |
| % of cap   | The busier of the read/write rates against the cap — a paced transfer loads one direction at a time; `—` when no cap is set or no member disk reported |

Below the table, one rolling chart tracks a read and a write series per
enclosure. Its series are fixed when it is built, so the chart is
recreated — and its history restarts — whenever the discovered enclosure
set changes (an enclosure replugged, renamed, or newly named). Rates
come from the same `zpool iostat -v` measurement window as the tables
above, on the same refresh interval; an enclosure with no member disk in
the report shows `—` rather than a possibly-wrong zero.

This is also the monitoring story for I/O the caps cannot govern: the
rates shown are *all* enclosure I/O as ZFS reports it, including
kernel-driven scrub, resilver, and destroy traffic. Those operations run
in kernel I/O threads that no rate flag exists for (and `cgroup io.max`
cannot throttle), so they are monitored here rather than capped — see
[Transfer Rate Limits and Enclosure Caps](concepts.md#transfer-rate-limits-and-enclosure-caps)
for what is capped and what is not. When nothing kernel-driven is
running, the section doubles as a live view of how paced transfers are
behaving against their caps.

### Refresh control

The **Refresh every (s)** spinner sets the auto-refresh interval
(1–300 seconds, default 5). While any refresh is in flight, a small
**Refreshing** indicator appears next to the spinner; both the
auto-refresh timer and the toolbar Refresh button trigger it. The
indicator reflects every in-flight refresh at once, so with the
Alignment view visible it stays up for the whole (slower) alignment
gather even though the quick charts sample has already finished. While
that gather is in flight the indicator reads **Refreshing — Please be
patient.** — the alignment probes pools, devices, datasets, and guest
filesystems, so it can take a while; charts-only refreshes show the
plain **Refreshing**.
The value is persisted to the config file
(`memory.refresh_seconds`) and takes effect immediately — the timer is
restarted with the new interval. Unlike the other data tabs, the
Performance sampling timer runs for as long as the GUI is open: the
charts keep their history whatever page is visible, while the Alignment
view refreshes only while it is the visible view.

### Alignment View

The **Alignment** view examines the blocksize stack — physical disk →
zpool (`ashift`) → ZFS dataset (`recordsize` / `volblocksize`) → VM disk
options — and reports where neighbouring layers disagree, plus tuning
recommendations drawn from **two bases**. Every table in this view lists
managed pools only — pools that are both registered and online:

- **Observed workload**: since-boot request-size histograms
  (`zpool iostat -r`, per pool and IO class), per-dataset I/O counters
  from the OpenZFS objset kstats (`/proc/spl/kstat/zfs/<pool>/objset-*`,
  OpenZFS 2.2 and later — average read and write request sizes per
  dataset, delta-sampled between refreshes), ARC demand/prefetch
  hit-rate readouts, and the prefetcher's own vote on how sequential the
  workload is (the classification approach is inspired by Richard
  Elling's `kstat-analyzer` from zfs-linux-tools; the rules and thresholds
  here are this project's own).
- **Your survey**: the workload you *declare* for a dataset via the
  **Survey…** button (a workload-profile name per dataset), which sharpens
  advice when observed traffic is thin — for example on a freshly built
  pool.

Everything in this view is **advisory only**: it never changes pool or
dataset properties. A block size already written cannot be changed in
place — not `ashift`, not a volume's `volblocksize`, not the
`recordsize` of a filesystem's existing files (Workload profiles and
`zfs set` govern future writes only, and `zfs rewrite` keeps each block's
size). Changing one means rewriting the data into new blocks: **Migrate…**
does that for a pool or for selected datasets, and this view points at it
rather than replacing it.

The view is built from six sections, refreshed independently of the
charts view:

- **Memory-tier Observations (since boot)**: ARC demand-data /
  demand-metadata / prefetch-data hit rates, the prefetcher hit rate,
  ghost hits as a share of real hits, the share of evictions eligible for
  L2ARC, and the average L2 hit size (a blocksize-adjacent readout).
- **Blocksize scan**: one table row per layer — each pool's configured
  and effective `ashift` (the block-size cell leads with the byte size,
  e.g. `512 B (effective ashift 9)`; the detail cell states the
  configured-vs-auto status as data — `auto (ashift not configured)` or
  `configured ashift 12`, or `ashift property unavailable` when the
  property read failed), each member disk's logical/physical sector
  geometry (512e advanced-format disks are called out), each dataset's
  `recordsize` or `volblocksize` with its property source, and each
  `vm-<id>-disk-<n>` zvol's PVE disk-line options (`bus`, `discard`,
  `iothread`, `secs=…`) plus the guest filesystems probed on that volume
  (e.g. `ext4 4K on / · xfs 4K on /var`). Every column sorts (click a
  header; text order), long cells ellipsize with the full text on hover,
  and every table on this view sizes to its rows up to the shared 20-row
  cap — longer tables scroll inside it, shorter or empty ones keep a
  compact window.
  Like every
  table on this tab it scrolls on its own — vertical scrollbar at the
  table's right edge, horizontal scrollbar whenever the columns overflow
  the window — and spare width beyond the columns' widths goes to one
  wide text column per table (Object, Members, Finding, or Verdict), so
  the right-most column keeps its true width and shrinks honestly when
  resized.
- **Blocksize ladder**: the same chain drawn visually — a log₂-scale
  ladder, one row per rung per pool (each distinct device physical
  sector, the pool's ashift block, each distinct
  `recordsize`/`volblocksize` with the group count named when several
  datasets share it (e.g. `(3 datasets)`; likewise devices, volumes,
  and guest filesystems for their layers), the VM guest sector, and —
  when the guest agent answered — each distinct guest filesystem
  blocksize), with a dashed reference line at each
  pool's ashift block. Misalignment reads at a glance: a rung that ends
  left of its pool's dashed line sits below the ashift block (padding /
  partial-block cost), a device rung that passes right of it means the
  ashift block is below the physical sector (read-modify-write), and
  colour carries the verdict — blue aligned, orange mismatched, grey
  advisory or unresolved. Probed guest filesystem rungs judge against
  their zvol's `volblocksize`: a guest filesystem block below the
  volblock (the common 4K-under-16K shape) renders orange — every guest
  block write becomes a partial volblock write. The ladder renders through
  matplotlib when that optional package is installed and through the
  built-in Cairo renderer otherwise (the same renderer choice as the
  live charts), and its inputs degrade per source exactly like the scan
  table above — a failed source simply drops its rungs, a pool with an
  unresolved ashift keeps its other rungs in grey without a reference
  line, and a wholesale pool failure shows the chart's own note instead.
  The chart's text is sized one notch above the rolling charts' so the
  labels read at a glance — and, like every chart on the page, it scales
  with the GUI's base font size. It fills the available page width whenever
  the window is wide enough and never renders below its readable
  content-derived width — a narrower window gets the chart's own
  horizontal scrollbar over the full-size chart instead of a squeezed
  one.
- **Pool topology**: each pool's vdev layout, one row per vdev group —
  its class (`data`, `special`, `log`, `cache`, `spare`), the group
  (`mirror-0`, `raidz2-0`, or a bare disk), the group type (`mirror`,
  `raidz1/2/3`, `disk`), its member disks, and the pool's effective
  `ashift` block size on every row. A pool whose `zpool status` read
  failed keeps a single row carrying whatever `ashift` is known (the
  ashift probe runs independently of the status read) and is named in
  the availability note.
- **Findings & Recommendations**: severity-marked rows (✓ OK / • info /
  ⚠ WARN) from the analysis rules — for example an `ashift` block smaller
  than a member's physical sector (every device write becomes a
  read-modify-write), a `recordsize`/`volblocksize` below the `ashift`
  block (records padded up), a declared-survey profile whose recordsize
  disagrees with the effective one, a vdev group whose members mix
  physical sector geometries (named per group from the pool's topology —
  the unit a replacement disk is picked for; mixing across separate
  groups, say a 4K data mirror beside a 512-native cache SSD, is benign
  and stays silent), or a dataset whose observed request sizes disagree
  with its block sizes — writes far below the `recordsize`/`volblocksize`
  (read-modify-write amplification) or reads above the `recordsize`
  (every read spans several records). Observed sizes come from the
  per-dataset objset counters, preferring the interval between the last
  two refreshes and falling back to since-boot averages; where those
  counters are unavailable (OpenZFS older than 2.2, or a non-Linux
  port), observed-size advice falls back to the per-pool histogram —
  findings then name whole pools, not datasets — and both the
  availability note and a findings row say so. Probed guest filesystems
  add their own rule: a guest filesystem block below the zvol's
  `volblocksize` warns per volume, because every guest block write
  lands inside one volblock (read-modify-write on the zvol) and
  `volblocksize` is fixed at creation. A dataset's survey
  declaration, when one exists, is cited in the message so a stale
  answer is visible at a glance.
- **Workload (since boot)**: per pool, the classifier verdict
  (sequential / random-sync / mixed / insufficient traffic) with its
  confidence, the dominant sync and overall request sizes, total
  operations, and the prefetcher hit rate.

Like the charts view, each data source degrades on its own with a note
naming what is missing: request-size histograms, per-dataset I/O
counters, ARC/prefetcher kstats, zfs/zpool reads, and PVE VM configs.
The PVE configs are read from `/etc/pve/qemu-server` when the GUI host
runs PVE, and otherwise fetched from the compute node over ssh (the
same read-only channel the dashboard's version probes use), so
VM-layer options work on two-node installs too; the note appears only
when both reads fail — and never on single-node sites without PVE,
where no VM layer exists at all and the absence is by design, not a
failure. Guest filesystem probing needs the QEMU guest
agent inside each VM (installed, enabled with `agent: 1`, and the VM
running). Each volume's guest disk is identified by a deterministic
chain: a pinned `serial=` on the PVE disk line first; otherwise the
UUID/PARTUUID signatures of the zvol's own partitions (read on the
storage host — filesystem UUIDs, GPT partition GUIDs, and LVM physical
volume UUIDs all cross the VM boundary unchanged) intersected with the
guest device tree; size-plus-bus-position only as the last resort for
blank, signature-less zvols. Cloned volumes share signatures — when the
intersection is not unique the volume is reported as ambiguous rather
than guessed. LVM/RAID stacks inside the guest attribute through the
device tree. Volumes that cannot be probed — agent absent, VM stopped,
disk not matched, clone ambiguity, non-Linux guests — are counted per
reason in the availability note (for example `VM not running (2)`)
while the other volumes keep their probed rows and rungs; each volume's
own reason appears in its VM row, so the note stays a summary instead
of a volume-by-volume list. A stopped VM, or one whose guest agent is
not configured or not running, is only reported this way. It adds
nothing to the log, because whether a VM runs is your decision.

Refreshes keep the page steady: the tables update their rows in place
(a finding keeps its position even while the numbers inside it drift),
and the scroll position is held across every refresh — including the one
triggered by saving the survey dialog. A transient `zfs` failure on one
pool costs only that pool's dataset rows, and a failed `zpool status`
read for one pool costs only its topology rows: the pool and device rows
stay, and the note names the affected pools rather than declaring the
whole source down.

### Survey dialog

**Survey…** (always enabled on the Performance tab) opens a small dialog
for the survey half of the recommendation basis: pick a dataset (any
filesystem or volume from the last Alignment-view sample) and a declared
workload — a workload-profile name, or **(not surveyed)** to clear the
entry — then **OK** to save. When a Dataset or VM row is selected in the
Blocksize scan, the dialog opens with that dataset already loaded (and its
saved declaration shown); Pool and Device rows name no single dataset, so
with those selected — or nothing selected — the dialog opens on the first
dataset as before. The survey persists in the config file
(`alignment_survey`) and the view refreshes immediately so the findings
pick up the new declaration. Until the Alignment view has collected at
least one sample, the dialog explains that instead.

### Actions

| Button          | Behavior                                                              |
| --------------- | -------------------------------------------------------------------- |
| **Refresh**     | Collect a fresh sample immediately, outside the auto-refresh cadence |
| **Survey…**     | Open the workload survey dialog for the Alignment view, preloading the dataset selected in the Blocksize scan (see above) |

---

## Disks Tab

The **Disks** tab shows the physical storage layer underneath your ZFS pools in
three sections, top to bottom: Enclosures, Disk Inventory, and Pool Topology.
The pool drop-down inside the Pool Topology section marks the selected pool,
which the tab's pool actions and disk highlights follow. The tab content scrolls
vertically as a whole when the window is too short; it also keeps a minimum
height so it stays usable instead of being squashed.

The tab's tables and the tables in every dialog it opens follow the universal
table rule: a table grows with its rows up to 20 rows and then scrolls inside
its own window. Dialog windows scroll the same way — when a dialog's content is
taller than its window, the window scrolls instead of squashing its tables.

### Disk inventory

The Disk Inventory pane lists every physical block device detected on the system, plus
any partitions that belong to those devices. The system boot disk — the disk
hosting the root filesystem, however it is layered (plain partition, LVM,
BTRFS subvolume, or ZFS) — and all of its partitions are always hidden, so
they can never be offered by the create-pool wizard or any of the pool-growth
pickers:

| Column    | Meaning                                                                                                                                                                                                                                        |
| --------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Name      | Kernel device node (e.g. `/dev/sda` or `/dev/sda1`)                                                                                                                                                                                            |
| by-id     | Best `/dev/disk/by-id` symlink name for the device or partition                                                                                                                                                                                |
| Model     | Device model string from `lsblk` (blank for partitions)                                                                                                                                                                                        |
| Serial    | Device serial number (blank for partitions)                                                                                                                                                                                                    |
| Size      | Capacity in human-readable units                                                                                                                                                                                                               |
| Type      | `HDD`, `SSD`, `NVMe`, `part`, or `unknown`                                                                                                                                                                                                     |
| Log-sec   | Logical sector size                                                                                                                                                                                                                            |
| Phy-sec   | Physical sector size                                                                                                                                                                                                                           |
| Transport | Transport type (e.g. `sata`, `nvme`, `sas`)                                                                                                                                                                                                    |
| Enclosure | Display name of the multi-bay enclosure holding the disk (blank for internal disks; see [Enclosures](#enclosures))                                                                                                                              |
| Pools     | Pool membership determined from vdev topology. The name sits on the row that is the member: partition rows for pools built on partitions, and the disk row only when the disk itself is the member — a disk with partitions is never itself a member, even when its partitions belong to different pools. Managed pools only — membership in an unregistered pool still protects the disk from wiping, but its name shows solely in the Pool Registry |
| SMART     | Overall SMART health (`PASSED`, `FAILED`, or `n/a`). Physical devices only — partition rows are blank, since SMART data never pertains to a partition.                                                                                          |
| Wear/Test | For SSD/NVMe, the wear percentage from SMART data (`85%`). For HDDs, the surface self-test status (see [Surface Test](#surface-test)): `-`, `42% (1h 23m)` while running, or `Passed`/`Failed`/`Aborted`/`Canceled`. `-` when neither applies. Physical devices only — partition rows are blank. |

Device scans and SMART probes can be slow, so the inventory is loaded in a
background thread and cached for a few seconds. Only SSD/NVMe disks get the
extended SMART query that yields wear data — HDDs keep the quick health check —
so the sweep stays fast even with many spinning disks.

The tab's three tables share one selection. Selecting a row in any of them
clears the selected row in the other two, so exactly one row is selected at a
time. The panes correlate through teal text instead: selecting a disk or
partition that belongs to a pool tints every device that resides on it in the
Pool Topology pane, and selecting an enclosure tints its member disks here (see
[Enclosures](#enclosures)). A selection whose Pools cell is blank — including a
disk whose partitions carry the pool names — clears the topology pane's tints
and the pool selection instead. No pane ever selects a row in another pane —
the correlation is teal text only.

### Enclosures

The Enclosures pane lists every multi-bay external enclosure discovered on
the system — USB enclosures grouped by the hub they hang off, and eSATA
enclosures grouped by PCI controller (an HBA presenting disks over SATA shows
up as one enclosure). An enclosure's identity is derived from the WWNs of its
member disks, so it survives replugging and port moves even when the enclosure
hardware reports the same bridge serial as its siblings:

| Column        | Meaning                                                                                          |
| ------------- | ------------------------------------------------------------------------------------------------ |
| Name          | The name you assigned, or a self-describing fallback (`usb usb2/2-2`) until you name it          |
| Kind/Location | `usb` with root-hub/port group, or `esata` with the PCI controller                                |
| Disks         | Number of member disks                                                                            |
| Pools         | Pool membership across the members (an enclosure can hold disks of several pools); managed pools only — names of unregistered pools appear solely in the Pool Registry |
| Max I/O Rate  | The configured cap, or `unlimited` when none is set                                               |

Selecting an enclosure correlates it with the rest of the tab. The Disk
Inventory and Pool Topology drop their selected rows, the enclosure's member
disks turn teal in the inventory, and every topology device residing on those
disks turns teal in the Pool Topology. Each pool holding a tinted device
expands automatically, so every tinted row stays visible. The pool drop-down
does not move.

You can give an enclosure a name and a rate cap in the table itself or in
the **Set Max I/O Rate…** dialog.

The **Name** and **Max I/O Rate** cells edit in place:

- **Open the editor** — click the cell. A row that is not selected yet
  takes one click to select it and a second click to edit.
- **Read the editor** — it opens holding the saved value, selected. An
  unnamed or uncapped enclosure opens blank; grey placeholder text says
  what a blank entry means (the generated name, or `unlimited`).
- **Save** — press Enter or Tab, or click elsewhere in the table. Tab
  moves on to the next editable cell (the next row after Max I/O Rate)
  and Shift+Tab moves back.
- **Discard** — press Esc, or click anywhere outside the table.

A save is written at once and logged; an unchanged value saves nothing. A
refused rate leaves the setting as it was and explains the reason in an
error dialog.

Right-click a cell for **Copy** (that cell) or **Copy row** (the row's
visible cells, tab-separated). The copied text is plain text: formatting
shown in a cell, such as color or bold, is not part of it.

Select an enclosure and click **Set Max I/O Rate…** to give it a name and a
rate cap in one dialog. The rate field accepts the pacer grammar — digits
with an optional `k`/`m`/`g`/`t`/`p`/`e` suffix (`i` and `b` also accepted,
1024-based). Bare digits mean bytes per second (`100` = 100 bytes/s), and
the suffixes scale by 1024-based units (`100m` = 100 MiB/s ≈ 104.9 million
bytes/s, `64KiB` = 64 KiB/s). A rate of zero is refused — it cannot be
paced; leave the field blank for unlimited. The dialog shows this syntax
under the rate field, and the cell's editor carries it as a tooltip.
ZFSutilities does not have a way to control the absolute I/O rate to any
device; the cap controls only the rate at which ZFSutilities scripts issue
I/Os at the program level. The cap governs every paced transfer
that touches the enclosure's disks on the source *or* destination side, and
the lower of it and any activity-specific rate limit always wins — see
[Transfer Rate Limits and Enclosure Caps](concepts.md#transfer-rate-limits-and-enclosure-caps)
for the full semantics, including the fail-open behavior and what is monitored
rather than capped.

The enclosure rate is enforced by the transfer pipelines themselves, so a
change takes effect for transfers started after the save. On two-node systems
the setting is made on the storage host; the compute host's button is
disabled and its two cells are read-only. The cells and the dialog both
edit the name shown in the disk inventory's *Enclosure* column.
Live read/write rates for every enclosure — including
the kernel-driven scrub I/O a cap cannot limit — are shown on the
Performance tab (see [Live enclosure rates](#live-enclosure-rates)).

### Pool topology

The Pool Topology pane always shows the vdev topology of every managed pool
(registered and online), each pool as a top-level row of one tree. Unregistered
pools appear solely in the Pool Registry on the Pools tab. A pool with nothing to show you
stays collapsed; a pool expands automatically when it is the selected pool,
when it contains the topology selection, or when one of its devices is
tinted, and collapses again when none of that applies. Selecting a node
clears the selected rows in the Disk Inventory and Enclosures panes and
highlights the corresponding members in the inventory (their text is
drawn in teal): the pool node highlights every device in the pool, a vdev
node highlights every device in that vdev, and a device node highlights just
that device. Devices always correspond with devices and partitions with
partitions: a member that is a partition highlights that partition's row,
and a whole-disk member highlights the disk row — the tint lands on the row
that is the member, the same row that carries the pool name in the Pools
column. The pool drop-down follows the selection's pool. Clearing the
topology selection restores the pool-wide highlight. Selecting a disk or
partition in the inventory switches the pool selector to that disk's pool and
tints every topology device that resides on the selected disk (a whole disk
tints all of its partitions; a partition tints just that device) across every
pool. Selecting an enclosure tints every topology device that resides on its
member disks the same way (see [Enclosures](#enclosures)). Selecting a disk
or partition that belongs to no pool clears the
topology pane instead — tints, the pool selection, and expansion all reset,
so nothing from the previously shown state stays on screen:

| Column               | Meaning                                                                          |
| -------------------- | -------------------------------------------------------------------------------- |
| Name                 | Pool, vdev label, or full device path                                            |
| Type                 | `mirror`, `raidz1/2/3`, `stripe`, `disk`, `special`, `log`, `cache`, `spare`     |
| State                | ZFS state for the vdev or device                                                 |
| Read / Write / Cksum | Error counters from `zpool status`                                               |
| Blocksize            | Pool rows show the pool's ashift-based blocksize with its derivation, e.g. `4096 bytes (ashift 12)`. Device rows show that disk's physical sector size. Vdev-group rows show `-`, as does any unknown value — including a member whose disk never appears in the inventory above (the boot disk is always hidden from it) |

### Creating Pools

Click **Create Pool…** to open the create-pool wizard, which builds a new pool
from unused disks with the project's signature safety: you always see the
exact command and a live dry-run before anything runs, and execution requires
typed confirmation.

The wizard has four steps:

1. **Disks** — select the member disks. Only eligible disks can be selected:
   whole disks (`TYPE=disk`) with no partitions, or individual partitions of
   solid-state disks (partitions of rotating disks are not eligible). A disk
   that is a member of any imported or importable pool is ineligible, and a
   disk without a `/dev/disk/by-id` path cannot be used (the command is built
   from by-id paths so it survives device-name changes). Ineligible disks are
   listed greyed out with the reason. USB-attached disks produce a warning —
   USB storage can drop out under load, which is dangerous for redundancy
   groups. **SMR (Shingled Magnetic Recording)** disks write new tracks partly
   on top of previously written tracks, like roof shingles. That layout makes
   them slower and less predictable under the heavy, random rewrite workload
   that ZFS RAIDZ can create; parity writes and resilvers can perform poorly,
   so a pool built from SMR drives may be sluggish and rebuilds can take far
   longer than expected. The wizard cannot reliably detect SMR from the drive,
   so check the drive specs before building RAIDZ from rotational disks.
2. **Topology** — choose `stripe`, `mirror`, `raidz1`, `raidz2`, `raidz3`,
   or `raid10` (striped mirrors). Minimum disk counts are enforced (mirror ≥
   2, raidz1 ≥ 3, raidz2 ≥ 4, raidz3 ≥ 5). `raid10` requires an even count of
   at least 4 disks and builds `mirror d1 d2 mirror d3 d4 …` — pairs of
   mirrored disks striped together. Any single disk, plus one disk from each
   other mirror, may fail without data loss; capacity is 50% of raw at 2×2.
   A mixed-size selection warns that vdev capacity is limited by
   its smallest member. A live capacity estimate shows both raw and effective
   capacity for the pool profile's record size.
3. **Pool settings** — enter the pool name (validated against `zpool` naming
   rules and checked for collisions with imported, importable, and registered
   pools — a registered-but-offline name cannot be shadowed),
   pick a **pool profile**, and confirm or change the pool blocksize. A pool
   profile is the pool-scope counterpart of a workload profile: a named
   bundle of the settings that shape a pool at creation. It supplies the
   curated pool properties, written explicitly as `-o` options — never left
   to `zpool create` defaults, which drift between releases — and the pool
   root's filesystem properties, written as `-O` options so every dataset
   created below the root inherits them. Two profiles ship seeded
   (`general` and `archival`); use **Advanced: Manage Pool Profiles…** on the
   Disks page to review or edit them or add your own (see
   [Pool profiles](#pool-profiles)). The blocksize is pre-filled from the
   profile and stays editable: switching profiles re-applies the new
   profile's blocksize, except when you set the blocksize yourself.
   The pool blocksize is the GUI name for the ZFS `ashift` property: `512 bytes` =
   ashift 9, `4096 bytes` = ashift 12, and `8192 bytes` = ashift 13. A
   profile can store the special choice `recommended`, which adopts the
   wizard's computed recommendation for the selected disks, or `auto`, which
   leaves the decision to ZFS. The wizard computes a **recommended** pool
   blocksize for the selected disks
   and pre-selects it, so the review step shows `-o ashift=<value>` in the
   exact command. The recommendation starts at `4096 bytes` and only ever
   goes up: a blocksize above 4096 recorded in a previous pool's labels on
   the disks (read with `zdb -l`) or a disk reporting a physical sector size
   above 4096 (e.g. 8K-native NVMe) raises it to `8192 bytes`. It is never
   automatically lowered to `512 bytes`, because no available probe can tell
   an honest 512-byte-native drive apart from a 4K-native drive misreporting
   512 — and a too-small blocksize permanently hurts the modern drive while
   a slightly-too-large one is harmless to the old one. `512 bytes` remains
   in the list as a manual choice for experts who know their hardware.
   `auto (let ZFS decide)` also remains available, but ZFS trusts what the
   drive reports — that is exactly the misreporting weakness the wizard's
   recommendation avoids.
4. **Review** — the exact `zpool create` command plus the live output of
   `zpool create -n` (a dry run that validates the command without creating
   anything). The **Create** button stays insensitive until you type the pool
   name — stronger than the usual YES/NO dialog, because a mistaken create can
   destroy data on reused disks.

After execution, the Disks and Pools tabs refresh
automatically, and you are offered the chance to register the new pool in the
pool registry so backups and retention can include it. On a two-node
configuration you are also offered iSCSI enrollment: accepting it adds the pool
to the `POOL_TARGET` map in `node.conf` on both nodes (via
`enroll-iscsi-pool`), creates the pool's iSCSI target on the storage host, and
rescans the compute host — so VM disks created on the new pool work over iSCSI
immediately, with nothing to configure by hand.

You are then offered **Proxmox enrollment**, which registers the pool as a
Proxmox storage (Datacenter → Storage) so VM disks on it can be managed from
the Proxmox GUI. The offer is mode-aware and runs `enroll-proxmox-pool`:

- On a single node (with Proxmox VE installed), it adds a `ZFS` storage entry
  backed by the pool's `<pool>/proxmox` dataset, creating that dataset when it
  does not exist yet. A dialog shows the storage ID (the pool name by default)
  and lets you edit it before anything runs.
- On a two-node configuration, the offer appears on the storage host after the
  iSCSI enrollment offer — accepting iSCSI enrollment chains straight into it.
  It adds an `iSCSI` storage entry on the compute host (default ID
  `iscsi-<short name>`) pointing at the pool's iSCSI target. If you declined
  iSCSI enrollment, the Proxmox offer is skipped with a logged hint, because
  the iSCSI target it needs does not exist yet; run `enroll-iscsi-pool` and
  then `enroll-proxmox-pool` manually to complete both steps.

On hosts without Proxmox VE the offer does not appear at all. If the pool is
already registered with Proxmox, the offer is skipped with an INFO log line.
Pools migrated with **Migrate Pool** keep their name through the cutover, so
their existing Proxmox storage entry stays valid; the offer still appears after
a successful cutover and quietly skips when the entry already exists.

On a two-node configuration the wizard is available only on the storage host;
on the compute host the button is disabled with an explanatory tooltip.

### Growing and Maintaining Pools

Five actions grow or maintain an existing pool. The pool pickers offer managed
pools only — pools that are both registered and online. Every one of them
follows the
same safety pattern as the create-pool wizard: you pick the pool (it defaults to
the pool selected in the topology pane) and the disks or members involved, then
a review page shows the exact command that will run, warnings tailored to how
dangerous the operation is, and a confirmation step matched to that danger.
Disk eligibility uses the same rules as create-pool, and an operation is refused while
the pool's scrub is running or paused — stop the scrub (or wait for it to finish)
from the Pools tab Scrub Manager first. On two-node systems the buttons are available only on
the storage host. A growth or maintenance operation is also refused, at
confirmation time, when the pool is locked by another operation — the warning
names the dataset lock's holder — but operations on other pools are unaffected.

#### Add Data Vdev

A **vdev** (virtual device) is one top-level unit of a ZFS pool. A pool is made
of one or more vdevs, and each vdev provides its own redundancy. For example, a
mirror vdev can survive the loss of one member, while a stripe vdev cannot
survive any. If a vdev fails entirely, the whole pool can fail — ZFS cannot
recover data that was on a lost vdev using redundancy from a different vdev.
When you add a data vdev, you are extending the pool with another independent
redundancy group, so choose the topology carefully.

Pick the disks for a new data vdev from the eligible-disk picker (members of
imported or importable pools are greyed out, as in the create-pool wizard) and
choose the topology: `stripe`, `mirror`, `raidz1`, `raidz2`, or `raidz3`, with
the same minimum disk counts and mixed-size warning as pool creation. A
mixed-size selection warns that vdev capacity is limited by the smallest member.
Adding a **mirror** vdev to a pool of mirror vdevs extends a RAID10
(striped-mirror) layout — that is how a RAID10 pool grows. Because growing the
wrong pool is hard to undo, the action requires typed
confirmation of the pool name. The exact command is
`zpool add <pool> <topology> <by-id…>`.

#### Expand Vdev

Expand an existing vdev by attaching a new device: convert a stripe to a
mirror, grow a mirror by one member, or expand a raidz vdev. Pick the target
in the pool's topology tree, then one eligible disk:

- A **stripe member** — the attach converts the stripe vdev into a mirror. A
  YES/NO warning dialog explains that the new device becomes a redundant copy
  of the existing one. ZFS cannot attach a disk to an existing stripe vdev:
  if the goal is more capacity without mirroring, the warning points you at
  **Add Data Vdev** with the stripe topology, which adds a new top-level
  stripe vdev instead.
- A **mirror member** — the attach grows the mirror by one member, with a note
  showing the new member count.
- A **raidz group** — the attach offers a RAIDZ expansion
  (`zpool attach <pool> <raidzN> <new>`). This requires OpenZFS 2.3+; on older
  versions the target is disabled with an explanatory tooltip. The warnings
  explain that existing data keeps its old data:parity ratio until rewritten —
  afterwards use the **Rewrite Data** action per dataset to restripe existing
  data at the new ratio. RAIDZ expansion confirms with typed confirmation of
  the pool name.

#### Replace

Pick the pool member to replace in the topology tree — each row shows the
member or group size — then an eligible replacement disk (the source device
is excluded from the picker). If the
replacement is smaller than the source, a prominent warning says the replace
may fail or reduce available space; typed confirmation of the pool name is required. After the replace starts, the topology pane shows `resilvering` in the
pool state column — watch live progress in the Pools tab Watch window. The
exact command is `zpool replace <pool> <old-by-id> <new-by-id>`.

#### Detach

Detach removes a member from a **mirror** vdev — nothing else. In the
topology tree only disk members of a mirror vdev are selectable; raidz
members, stripe (single-disk) members, groups, and special/log/cache devices
are greyed out. When no imported pool has a mirror member at all, the action
explains that and does not open the dialog. The warnings state that detaching
reduces redundancy and is not undoable without re-attaching a device, and
that detaching one leg of a 2-member mirror leaves a single non-redundant
disk. Because the operation is irreversible, it confirms with typed
confirmation of the pool name. The exact command is `zpool detach <pool> <by-id>`.

The toolbar button follows the topology selection. Any node except a mirror
vdev or one of its members disables the button: raidz and stripe members,
special/log/cache/spare devices, non-mirror groups, and the pool row. The
tooltip explains that only mirror members can be detached. Like every pool
action, the button also needs a pool in context (see
[Actions](#actions)). With nothing selected, the drop-down keeps its default
pool, so the button stays enabled and the dialog guides the choice.

#### Add Infrastructure Vdev

Adds a `special`, `log`, or `cache` vdev from the kind selector. Two or more
selected disks form a mirror; one disk is a single device:

- **special** (metadata) — must be a mirror of at least 2 devices. The warning
  is blunt: losing the special vdev loses the entire pool, because metadata
  lives only there. Typed confirmation of the pool name is required.
- **log** (SLOG) — only accelerates synchronous writes; it holds no pool data.
  A single device is allowed, with a warning that losing it may lose a narrow
  window of already-acknowledged synchronous writes (application data, not
  metadata). Mirror the SLOG on separate physical
  devices if that cannot be tolerated. The warnings also note that an SLOG
  only needs to hold ~5 seconds of synchronous writes (max pool write speed
  × 5 s), so oversized devices gain nothing. An acknowledgment checkbox
  replaces the typed confirmation.
- **cache** (L2ARC) — a read cache that needs no
  redundancy. A YES/NO question confirms the addition.

The exact command is `zpool add <pool> <special|log|cache> [mirror] <by-id…>`.

#### Migrate

The **Migrate…** button opens one dialog with a scope choice at the top:

- **Whole pool** — Migrate Pool, described in this section: the pool is
  copied and swapped.
- **Selected datasets** — the datasets you tick are rewritten so a dataset
  profile applies to their data; see
  [Selected datasets](#selected-datasets) below. The Datasets tab's
  **Migrate…** button opens the dialog on this scope with the selection
  already ticked.

##### Migrate Pool

Migrate Pool makes changes ZFS cannot perform in place by copying the pool.
Use it to:

- convert a stripe or a mirror to raidz,
- change the vdev width, or
- change the pool blocksize (the `ashift` property).

Pick the source pool and one of two destination modes.

###### Destination modes

- **New disks** — select eligible disks and a topology for a new pool. The
  new pool is built under a temporary name like `<pool>_mig`.
- **Holding pool** — pick another imported pool with free space at least
  equal to the source pool's allocated data. The source pool is destroyed
  and rebuilt with the chosen topology, and then the data is copied back.

Any other imported non-root pool qualifies as a holding pool, even an empty
one. A pool only needs datasets to be a migration *source*, not a holding
pool.

The holding pool is a temporary waystation, not a destination:

- it keeps its own name and its own datasets;
- holding-mode copies land in a reserved namespace inside it
  (`<holding-pool>/migrate_<source-pool>/<dataset>`), so they can never
  collide with backup or offsite copies of the same datasets; and
- only that reserved namespace is removed afterwards.

A pool that also receives backups is therefore a valid holding pool.

In holding mode, the rebuilt pool's disks are your choice:

- the source pool's own data-vdev disks — pre-selected, because the cutover
  destroy frees them — plus
- any eligible unused disks.

The new topology can use the old disks, new disks, or any mix. Former
infrastructure-vdev disks of the source pool are also listed, freed by the
same destroy, but they start **unchecked** and each is labeled with the class
it served. Tick one only if you deliberately want it as a data vdev. Disks
you leave unselected simply stay free for later use.

The choice between the modes depends on your spare disks:

- **New disks** — you have unused disks to build the new pool on. The old
  disks are freed untouched and remain re-importable.
- **Holding pool** — the new topology should be built from the existing
  disks, alone or combined with additional unused disks — or you have no
  spare disks at all.

###### New pool settings

The **new pool settings** section decides what the rebuilt pool looks like.
It defaults to **Match origin pool** — a pseudo-profile derived from the
source pool itself. The origin's settings travel to the new pool as explicit
`-o`/`-O` options, so nothing silently reverts to `zpool create` defaults:

- the origin's blocksize;
- its curated pool properties — autotrim, autoexpand, autoreplace, failmode,
  multihost, listsnapshots, delegation; and
- its root dataset's live filesystem properties.

Every value stays editable:

- switch to a saved pool profile;
- change the topology radio, which defaults to the origin's data-vdev shape
  when the disk count permits; and, above all,
- change the **blocksize** — the reason this section exists at all: it
  cannot be changed on a live pool.

The disk recommendation for the selected disks is shown as a hint. A visible
warning asks you to confirm when the chosen blocksize is *smaller* than the
recommendation, because a too-small blocksize permanently hurts modern
drives.

Infrastructure vdevs (special, log, cache, spare) are never recreated by the
migration. When the source pool has them, the review page warns with each
class and its disks, and a reminder logged after a successful cutover says
to re-add them with **Add Infra Vdev**. Infrastructure vdevs can be added to
and removed from a live pool at any time, so nothing is foreclosed by doing
it after the cutover.

##### Non-default pool properties

Below the settings, a **Non-default pool properties** section appears when
the source pool has pool properties set away from their defaults beyond the
curated seven — a `comment`, `compatibility`, `dedup_table_quota`, and so
on. These properties cannot travel through the profile's `zpool create -o`
options. Each is listed with its origin value and a checkbox:

- a checked property is re-applied with one `zpool set`, right after the new
  pool is imported under the source pool's name;
- uncheck any property you do not want to carry over.

The values shown are the origin's and are not editable in the dialog.

The replay steps are part of the reviewed plan, and they are non-fatal. By
the time they run, the data is already migrated. A property the running zfs
build refuses is logged and skipped rather than failing the cutover.

The curated seven are never listed here: they belong to the pool profile.
A deliberately chosen saved profile is therefore never clobbered by origin
values.

##### The review page

The review page lists every step that will run:

- a recursive migration snapshot;
- one `zfs send -Rw` replication step per top-level dataset;
- a dataset-tree verification; and
- the cutover steps that follow the copy — a catch-up snapshot with
  incremental sends, the export/import swap, and in holding mode the pool
  rebuild and copy-back.

The create steps name the chosen shape — the new pool's topology and
blocksize — so the plan reflects the settings above.

Each replication step is received with `zfs receive -u -F -s -v`. Snapshots,
descendants, and properties are included. Encrypted datasets are sent raw.
The `-v` flag logs each dataset as it is received, so progress through the
tree is visible in the log.

The copy shape — one snapshot of the whole pool, then one **Replicate** step
per top-level dataset — is deliberate:

- The recursive migration snapshot stamps every dataset at a single
  consistent point in time, under one snapshot name. That snapshot is the
  common starting point for every copy and for the cutover incremental.
- A pool whose data lives under a single top-level dataset shows a single
  **Replicate** step, and that step — snapshots and descendants — carries
  the pool's entire data. A pool with several top-level datasets gets one
  **Replicate** step, and one cutover catch-up send, per dataset.
- The source pool's root dataset is never replicated. The destination
  already has a root of its own: created with the new pool in new-disk
  mode, or implied by the reserved migration namespace in holding mode. A
  pool root cannot be received over another pool's root, and a root holds
  no user data — only properties, which do not travel in send streams.
- Per-dataset sends keep resume tokens and the dataset-tree verification
  scoped to one dataset at a time.

An optional **Bandwidth limit** throttles the copy. Enter a rate such as
`100m` or `64KiB` — digits plus an optional `k`/`m`/`g`/`t`/`p`/`e`
multiplier — enforced by the pacer `lib/pace_stream.py`.

Every copy is resumable. An interrupted transfer leaves a receive resume
token on the destination. Re-running Migrate Pool resumes from that token
instead of starting over, with live `pv` progress shown in the status area.

Typed confirmation of the source pool name starts the copy phase. If the
pool's dataset layout changed after the review — a dataset renamed, added,
or removed while the wizard was open — the run is aborted before anything
starts, with an explanation. Re-open Migrate Pool and review the plan
again.

##### Cutover

When the copy finishes, the cutover starts with a catch-up. It takes a
recursive cutover snapshot — the migration snapshot's name with a `-cutover`
suffix. Then it sends one incremental `zfs send -Rw -I` per top-level
dataset, from the migration snapshot to the cutover snapshot. The catch-up
brings the destination up to date with writes made while the copy ran.

From the cutover snapshot onward, the pool must be quiesced: stop VMs,
unmount shares, and make no other writes. The wizard enforces this — it
does not take your word for it. After the catch-up it queries every
dataset's `written@<cutover snapshot>` value and refuses to continue while
any dataset reports bytes written since that snapshot. The refusal dialog
names each dataset and its written amount, with a **Re-check** button to
re-query after you stop the writers and a **Defer Cutover** button that
leaves the migration resumable. Writes made after the cutover snapshot
would be lost, but the window is only seconds.

Before the catch-up runs, two checks:

- The dataset layout is re-checked at cutover time, with the same structural
  check as at start. A change aborts the cutover with an explanation and
  leaves the copy in place for a re-run.
- A typed confirmation of the source pool name gates the catch-up itself.

After the catch-up completes and the quiesce check passes, the remaining
gates run in order:

- The pool's zvols are scanned for running Proxmox VMs with `qm status` —
  run locally in single-node mode, or on the compute host over SSH in
  two-node mode. VMs on non-Proxmox zvols are ignored. If any VM is
  running, a warning dialog lists the VM IDs and their disks and asks
  whether to continue. The dialog is a reminder, not an enforcement: the
  check cannot stop the VMs for you. Choose Continue only after shutting
  them down.
- A disruptive-steps confirmation lists every remaining step verbatim —
  the export, the destroy and rebuild, the copy-back, the swap — and
  states that downtime begins the moment you proceed. The pool is verified
  quiesced at this point; declining defers the cutover with everything
  left resumable.
- The export is prepared before it runs, never attempted bare: the wizard
  unmounts every mounted filesystem in the source pool that has no busy
  processes or active shares, then re-scans for blockers — busy processes,
  iSCSI LUN exports, NFS/SMB shares, active sends. Any survivor defers the
  cutover with a dialog naming each blocker, so `zpool export` never runs
  into a wall.

The source pool is the only pool exported. The holding pool is never
exported — it stays online for the whole cutover, because it may be a
production pool serving VMs and shares. The migrated pool is re-imported
under the source pool's name. That re-import is a permanent rename written
to the pool label, so every future import uses the normal pool name. Every
`pool/dataset` path, and everything that references it, survives the swap.

##### Stopping a migration

Aborting a migration is safe at every point before the destructive steps:

- **During the copy phase** — nothing is lost; the source pool is untouched.
- **After the export but before the destroy** — the source pool re-imports
  intact.
- **In holding mode, after the source pool is destroyed** — the complete
  verified copy remains on the holding pool. Re-running Migrate Pool resumes
  the copies and finishes the job.

Your regular backups are never touched by a migration. If the cutover is
deferred, the migration snapshot and the copies remain in place. In holding
mode, the cutover also removes the migration namespace from the holding
pool.

##### Snapshot holds

Snapshot holds survive the migration. ZFS send streams never carry holds, so
Migrate Pool captures every hold on the source pool — including its own,
such as offsite receipts — into a temporary file before the cutover. It
then reapplies the holds once the migrated pool has been imported under the
source pool's name, in both destination modes.

In holding mode, the holds are released after capture and before the source
pool is destroyed. A held snapshot cannot be destroyed, so the destroy would
fail otherwise. Holds are never placed on the holding-pool copy, so removing
the migration namespace cannot fail on a hold.

If the cutover fails or is cancelled after the holds were released, the
captured file is kept and its path is logged, together with the
`zfsreapplyholds --apply` command that restores the holds once the pool is
imported again. Holds placed on the source pool *while* a migration is
running — after the capture step — are not preserved.

##### After the cutover

After a successful cutover, if the migrated pool is enrolled in two-node
iSCSI (`POOL_TARGET`), a follow-up `repair-iscsi-luns` step rebuilds its
backstores and LUN mappings and rescans the compute host automatically. The
migrated pool keeps its name, so its existing Proxmox storage entry stays
valid. You are nonetheless offered Proxmox enrollment after the cutover —
and after the LUN repair step — which quietly skips when the pool is
already registered.

The cutover refuses to start while the pool's scrub is running or paused.

The pool hosting the root filesystem is never offered for migration.
Neither is a pool with no datasets — there is nothing to copy. If the
Disks-page pool selector points at such a pool when you start Migrate Pool,
the run refuses to open with an explanation instead of silently switching
to another pool.

##### Selected datasets

This scope rewrites datasets so a dataset profile applies to the data
itself. `zfs set` only governs future writes, so a profile's block size
never reaches data that is already written. A rewrite fixes that: for each
ticked dataset the tool builds a copy with the profile applied, verifies
it, and swaps it in under the original name. The result stays in the same
pool with the same name, so Proxmox and iSCSI references keep working.

Pick the datasets on the source pool, a dataset profile, and how to apply
it:

- **Dataset profile** — Match origin keeps everything and only repacks, or
  a saved workload profile whose block size is written into the data and
  whose other properties are set on the copy.
- **Method** — **Automatic** rewrites only the datasets whose block size
  the profile changes and sets properties on the rest. **Rewrite data**
  rewrites every ticked dataset, also at the same block size (a repack).
  **Properties only** runs plain `zfs set` and leaves the data untouched.
- **Where to build the copy** — **In this pool** builds the copy beside the
  original, so the pool needs room for both. **Via holding pool** builds
  the copy on another pool; once the copy is verified, the original is
  removed and the copy is sent back into the freed space. With **Keep**
  selected, the original is first replicated to the holding pool.
- **Pre-migrate copy** — after verification the original is discarded
  (default; frees its space) or kept. Kept, it is renamed
  `<dataset>-replaced` beside the rewritten dataset, or stays on the
  holding pool as a replica when one is used. Delete it on the Datasets
  tab when it is no longer needed.
- **Bandwidth limit** — optional, as for the pool scope.

The review lists what will happen to each dataset. A dataset with child
datasets cannot be migrated until its children are. Any dataset that will
be rewritten needs the pool name typed before **Migrate** is enabled.

Three limits follow from the way a rewrite works:

- **Snapshots do not travel.** They survive only on a kept pre-migrate
  copy.
- **The dataset must stay out of use** from its migration snapshot until
  the swap; a running VM is refused. The copy cannot pick up writes made
  after the snapshot, and the tool refuses to swap in a stale copy.
- **The rewritten dataset has no snapshot history**, so its next backup is
  a full copy.

Encrypted datasets are supported: the copy is created encrypted with the
source's key. A key that is not loaded, or that is located at a prompt,
is refused with the remedy.

The run sets the profile's properties first, then takes each rewritten
dataset in turn: the copy is built and verified, and a dialog asks what to
do with it — **Swap in**, **Later** (the copy stays; the next Migrate on
the dataset offers to finish or discard it), or **Discard the copy**. The
original is not touched until you choose **Swap in**.

If a migration is interrupted (a cancelled job, a lost connection), the
next **Migrate…** on that pool reports the unfinished migration — and the
state it stopped in — and offers what is possible from there:

- **Finish** puts the copy in place. It is offered once the copy is
  verified; a copy that was still being built cannot be finished.
- **Discard…** (optionally together with the kept copy) removes the copy
  and leaves the dataset as it was. It is offered only while the original
  dataset is intact. Once the original was removed, the copy is the data,
  and the ways on are **Finish** or **Roll back**.
- **Roll back** returns the kept pre-migrate copy under the original name.

A copy-back from a holding pool that was interrupted resumes where it
stopped. Until the migration is resolved, that dataset is not offered for
migration.

### Workload profiles

Dataset tuning lives on the [Datasets](#datasets-tab) tab: select a dataset
there and use **Apply Profile…** to change live properties
with `zfs set`, **Rewrite Data** to rewrite a filesystem's existing blocks
so its compression, checksum, and copies settings apply to them (a block
size never changes this way), **Migrate…** to put a profile's block size
into the data itself, and **Advanced: Manage Profiles…** to maintain the
profiles themselves. Profiles
hold dataset-scope properties (recordsize, compression, atime, logbias,
sync, primarycache, special_small_blocks, canmount — filesystem datasets
only, so ZFS never mounts a dataset whose profile sets it to `off` — and
the creation-only volblocksize). The pool's blocksize (ashift) is
pool-scope and cannot be changed on a live pool — the workload-profile
editor shows it for information only; pool-scope settings live in
[pool profiles](#pool-profiles), and Migrate Pool is the way to rewrite a
pool with a different blocksize.

Built-in (seeded) profiles can be opened for editing as a starting point,
but they cannot be overwritten: saving from a built-in requires a new
profile name, or an existing custom profile to overwrite (after the same
confirmation the Save Profile to Schedule actions use). Built-in profiles
cannot be deleted; Reset to Defaults restores them.

### Pool profiles

Pool-scope tuning lives on the [Disks](#disks-tab) tab: **Create Pool…**
applies a pool profile when building a new pool, **Migrate…** (Whole pool
scope) applies one (or the origin-derived "Match origin pool" defaults) when rebuilding a
pool, and **Advanced: Manage Pool Profiles…** maintains the profiles
themselves. A pool profile bundles the settings that shape a pool at
creation:

- the **blocksize** (`ashift`) — `recommended` (adopt the wizard's
  per-disk recommendation), `auto`, or an explicit `512`/`4096`/`8192`
  bytes;
- the curated **pool properties** (`autotrim`, `autoexpand`, `autoreplace`,
  `failmode`, `multihost`, `listsnapshots`, `delegation`), written
  explicitly as `-o` options so a new pool never depends on `zpool create`
  defaults, which drift between releases;
- the pool root's **filesystem properties**, written as `-O` options using
  the workload-profile vocabulary (recordsize, compression, …) so every
  dataset below the root inherits them.

Two profiles ship seeded — `general` (trim on, balanced root defaults) and
`archival` (trim off, 1M records, zstd) — and the manager follows the
workload-profile rules: built-ins can be opened as a template but not
overwritten or deleted, saving from a built-in requires a new name or an
existing custom profile, and Reset to Defaults restores the seeds. Pool
property values are picked from their allowed values, so an invalid value
cannot be entered.

The Add/Edit dialog scrolls — its window is capped to the screen and every
field beyond the visible area is reachable with the scrollbar (OK/Cancel
stay fixed at the bottom). Hovering any field or its label shows a tooltip
describing the property and what each value does, including each property's
ZFS default and what "(not set)" / an empty field means.

### Actions

The pool- and disk-scoped actions (Create Pool, Add Data Vdev, Expand Vdev,
Replace, Detach, Add Infra Vdev, Migrate…, Wipe Labels, SMART Details,
Surface Test) follow the same gating: on two-node systems they are restricted
to the storage host. Dataset locking is per dataset (and per pool root for
pool-wide operations), so these actions are not disabled by other running
actions — each one is refused, at confirmation time, only when the datasets or
pool it touches are locked by another operation, and the warning names the
lock's holder.

The action bar also follows the Disk Inventory selection. The pool actions
(Add Data Vdev, Expand Vdev, Replace, Detach, Add Infra Vdev, Migrate…, Enroll
in Proxmox) act on the selected pool, so they need a pool in context. A pool
is in context when a member row is selected, when a pool is picked in the
drop-down, or when nothing is selected — the drop-down then names the first
pool. Selecting a disk that belongs to no pool clears the drop-down and
disables the whole family; each button's tooltip names the selection that
brings it back. Create Pool refuses a selected row that already belongs to a
pool, and SMART Details requires a physical device — a partition never carries
SMART data.

- **Create Pool…** — open the create-pool wizard to build a new pool from
  unused disks (see [Creating Pools](#creating-pools)). Storage host only on
  two-node systems. The system
  boot disk and its partitions never appear in the disk picker. Disabled while
  the selected row belongs to a pool.
- **Add Data Vdev…** — add a new data vdev to an existing pool (see
  [Add Data Vdev](#add-data-vdev)). Storage host only on two-node systems;
  needs a pool in context;
  refused at confirmation while another operation holds the pool's lock.
- **Expand Vdev…** — expand a pool vdev by attaching a device: convert a
  stripe to a mirror, grow a mirror, or expand a raidz vdev (see
  [Expand Vdev](#expand-vdev)). Storage host only on two-node systems;
  needs a pool in context;
  refused at confirmation while another operation holds the pool's lock.
  Raidz expansion additionally
  requires OpenZFS 2.3+ in the running kernel module — without it, raidz
  rows are greyed and only the mirror-related tasks are available.
- **Replace…** — replace a pool member with an eligible disk and watch the
  resilver (see [Replace](#replace)). Storage host only on two-node systems;
  needs a pool in context;
  refused at confirmation while another operation holds the pool's lock.
- **Detach…** — detach a member from a mirror vdev (see [Detach](#detach)).
  Storage host only on two-node systems;
  needs a pool in context;
  refused at confirmation while another operation holds the pool's lock.
- **Add Infra Vdev…** — add a special, log (SLOG), or cache (L2ARC) vdev (see
  [Add Infrastructure Vdev](#add-infrastructure-vdev)). Storage host only on
  two-node systems;
  needs a pool in context;
  refused at confirmation while another operation holds the pool's lock.
- **Migrate…** — copy a pool to new disks (or via a holding pool) to
  change its topology or blocksize, then swap (see [Migrate Pool](#migrate-pool)),
  or rewrite selected datasets with a dataset profile (see
  [Selected datasets](#selected-datasets)).
  Storage host only on two-node systems;
  needs a pool in context;
  refused at confirmation while another operation holds the source pool's lock.
- **Enroll in Proxmox…** — register the pool selected in the pool drop-down as
  a Proxmox storage (see [Creating Pools](#creating-pools)). This is the same
  enrollment offered automatically after Create Pool, made available any time
  for pools created or imported earlier. Available in both views; storage host
  only on two-node systems; skipped with manual steps if another operation
  holds the pool's lock.
- **Advanced: Manage Pool Profiles…** — maintain the pool profiles that
  Create Pool and Migrate Pool apply (see [Pool profiles](#pool-profiles)).
  Always available — it edits saved profiles, not live pools.
- **Wipe Labels…** — clear leftover ZFS labels, partition tables, and other
  signatures from an inactive disk so it can be reused as a pool device (see
  [Wipe Labels](#wipe-labels)). Requires a single disk that belongs to no
  pool; storage host only on two-node systems.
- **SMART Details** — dumps `smartctl -a` output for the selected disk to the
  GUI log panel. Requires a single selected physical disk and an installed
  `smartctl`; a partition row never qualifies, since SMART data pertains to
  the device, not to a slice of it.
  The report prints even when smartctl flags problems — failing health,
  error-log entries, self-test errors. A WARN line before the dump names the
  flags. When smartctl prints nothing at all, the WARN names the smartctl
  exit reason instead.
- **Surface Test…** — run a SMART surface self-test on the selected HDD (see
  [Surface Test](#surface-test)). Storage host only on two-node systems.
- **Set Max I/O Rate…** — name the selected enclosure and set its transfer
  rate cap (see [Enclosures](#enclosures)). Storage host only on two-node
  systems; requires an enclosure row to be selected. Editing the rate only
  changes saved configuration, so it is never blocked by running operations.
  The table's Name and Max I/O Rate cells edit the same two settings in place.
- **Refresh** — reloads the disk inventory and topology from cache.

### Wipe Labels

Clears leftover signatures — ZFS labels from a destroyed or never-imported
pool, a stale partition table, filesystem superblocks — from a disk so that
Create Pool or Add Data Vdev accepts it. The button is enabled only for a
single selected disk (or partition) that belongs to **no** imported pool;
neither the device nor any sibling partition of its backing disk may be a
pool member, and nothing on the disk may be mounted. This is the GUI face of
the [`zfswipe`](../commands-and-modules/commands.md#zfswipe) script.

The confirmation dialog shows the disk's identity (path, by-id, model,
serial, size), everything it detected (e.g. labels of an importable pool,
existing partitions), the exact command that will run, and requires the
**device name to be typed exactly** (e.g. `sdb`) before the Wipe button
unlocks.

The wipe itself is a fallback ladder that stops as soon as the disk probes
clean:

1. `zpool labelclear -f` — removes ZFS labels (and persistent-L2ARC headers)
   only; leaves everything else untouched.
2. `wipefs -a` — removes every visible signature, including the partition
   table, and informs the kernel.
3. `dd` — the always-works fallback: zeroes the first and last 1 MiB of the
   device and of each partition.

After whichever step did the wiping, the script tells Linux the disk changed:
the partition table is re-read (`partprobe`, else `blockdev --rereadpt`) so
stale partition nodes drop, and udev settles so `/dev/disk/by-id` and the
GUI's refreshed inventory reflect the clean disk — no rescan or reboot
needed.

Things to know before wiping:

- **Destructive and one-way.** If labels of an *importable* pool live on the
  disk, wiping destroys that pool's on-disk configuration — it can never be
  imported. Wiping a whole disk destroys its partitions and all data on
  them.
- **`dd` is blind.** Unlike the first two steps it does not know what it is
  erasing: partition tables, foreign or corrupt labels that `labelclear`
  refuses, and any data in the wiped 1 MiB ranges are destroyed. The GPT
  backup table at the end of the disk is destroyed too, so the old layout is
  unrecoverable even with recovery tools.
- **Not a secure erase.** Data between the wiped ranges survives; this
  prepares a disk for reuse, it does not sanitize one.

### Surface Test

A surface test is a SMART self-test run by the drive's own firmware. The
Surface Test… dialog offers three types:

- **Fast** (`smartctl -t short`) reads a sample of the surface — minutes;
- **Slow** (`smartctl -t long`) reads the entire disk — typically hours;
- **Conveyance** (`smartctl -t conveyance`), offered only when the drive
  supports it, checks for damage incurred in transport — meant for newly
  received or moved drives.

Each option shows the **estimated run time the drive itself reports** (its
recommended self-test polling time). The test:

- runs **independently** — it continues on the disk even if the GUI closes or
  the machine reboots, and multiple disks can be tested at the same time;
- is **cancelable** — select the disk and click Surface Test… again (Cancel
  Test), or cancel it from the Dashboard's Tasks list;
- shows **live status and ETA** in the Disk Inventory's *Wear/Test* column
  (`42% (1h 23m)` while running, then `Passed`/`Failed`/`Aborted`/`Canceled`;
  SSDs and NVMe devices show their wear percentage in the same column);
- adds disk load, so I/O slows while it runs (safe on pooled disks).

### Feature requirements

| Feature                                                                        | Minimum OpenZFS                                                                                       |
| ------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------- |
| Read-only Disks views                                                          | 2.1+                                                                                                  |
| Apply Profile (live property changes)                                          | 2.1+                                                                                                  |
| Rewrite Data                                                                   | 2.3.4+/2.4+ (`zfs rewrite`), plus the pool's `physical_rewrite` feature; older systems copy with Migrate instead |
| Create Pool                                                                    | 2.1+ (standard `zpool create`; no separate feature gate)                                              |
| Add Data Vdev / Expand Vdev (mirror tasks) / Replace / Detach / Add Infra Vdev | 2.1+ (standard `zpool add`/`attach`/`replace`/`detach`; no separate feature gate)                     |
| RAIDZ expansion (Expand Vdev on a raidz group)                                 | 2.3+                                                                                                  |
| Migrate Pool                                                                   | 2.1+ (standard `zfs snapshot`/`send`/`receive` and `zpool export`/`import`; no separate feature gate) |

## Pools Tab

This tab shows every pool known to the system (from `zpool list`), pools
that are present but not yet imported (`zpool import`), and pools that you add manually. The tab also contains the **Scrub Manager** for
starting, pausing, resuming, and stopping pool scrubs.

### Pool table

Columns: **Pool**, **Offsite**, **Health**, **Errors**, **Size**, **Alloc**, **Free**, **Freeing**,
**Ckpoint**, **Frag**, **Cap**.

Multiple pools can be selected at once (Ctrl+click or Shift+click;
Ctrl-click a selected pool to deselect it). Most
actions operate on every selected row.

**Pool name column:**

| Style         | Meaning                                                                                                              |
| ------------- | -------------------------------------------------------------------------------------------------------------------- |
| **Red**       | Pool is online or importable but *not* in the registry. Select the pool, click **Add** then **Save** to register it. |
| Orange        | Pool is registered but currently offline.                                                                            |
| Default color | Pool is registered and online.                                                                                       |

The **Offsite** column shows a checkbox for every registered pool. Checking it
marks that pool as an offsite candidate; the Offsite tab detects an online candidate at run time. Unregistered pools cannot be marked as offsite candidates

**Health column:**

| Style          | Meaning                                                                               |
| -------------- | ------------------------------------------------------------------------------------- |
| Green          | `ONLINE`                                                                              |
| Blue, bold     | `IMPORTABLE` (the pool is present but is not imported)                                |
| Orange, bold   | `DEGRADED`(a device in the pool is not operational but the pool is still operational) |
| Orange, normal | `OFFLINE` (the pool is registered but not ONLINE or IMPORTABLE)                       |
| Red            | Any other state (`FAULTED`, `UNAVAIL`, `REMOVED`, …)                                  |

**Errors column:**

| Style             | Meaning                                                                |
| ----------------- | ---------------------------------------------------------------------- |
| Green             | `No errors` — `zpool status` reports no data or vdev errors            |
| Red, bold         | Error summary. Vdev READ/WRITE/CKSUM counters or permanent data errors |
| Default color `—` | Pool is offline or status could not be obtained                        |

### Actions — Pool Registry

| Button      | Behavior                                                                                                                                                    |
| ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Watch**   | Opens a [Pool Watch window](#pool-watch-windows) for the selected online registered pool. Multiple watch windows are supported.                             |
| **Details** | Writes `zpool status` output and `zpool get all` output for the single selected pool to the log panel                                                       |
| **Add**     | Adds the selected unregistered pool to the registry (or opens a dialog to type a name if none is selected)                                                  |
| **Remove**  | Removes all selected registered pools from the registry (not from ZFS) after confirmation                                                                   |
| **Import**  | Enabled only when at least one selected pool is `IMPORTABLE`. Imports those pools directly, or opens a dialog listing importable pools if none are selected |
| **Export**  | Confirms, then prepares each selected pool in the background so the window stays responsive. Safe filesystems are unmounted, and removable holders (running VMs verified against `qm config`, iSCSI LUNs matched by exact `/dev/zvol/<dataset>` device path, NFS/SMB shares, and busy processes) prompt for approval before `zpool export` runs. A pool still held is refused with a dialog naming each blocker or error; a pool already exported externally is skipped cleanly. Failed or kernel-stalled exports still enter the reactive diagnosis and holder-removal flow after a bounded wait |
| **Save**    | Saves registry changes; turns **red** while there are unsaved changes (the Pools tab label turns red with it)                                                  |
| **Revert**  | Reloads registry from the last saved settings                                                                                                               |
| **Refresh** | Re-runs `zpool list`, rescans importable pools, and refreshes the table                                                                                     |

Action buttons enable or disable automatically based on the current selection.
For example, **Watch** is only available when at least one selected pool is
registered and online, **Details** requires exactly one selected pool,
**Export** requires at least one selected online pool, and **Import** is
enabled only for `IMPORTABLE` pools.

The importable-pool scan runs in the background on a schedule. Click **Refresh** to force an immediate rescan.

While the Pools tab is visible, the registry table refreshes itself every 30
seconds (re-running `zpool list` and picking up background importable-scan
results), so Health transitions such as `ONLINE` → `OFFLINE` or `IMPORTABLE` →
`OFFLINE` appear on their own after pool state changes outside the GUI.
Switching to the Pools tab also refreshes the table immediately. Click
**Refresh** to refresh without waiting for the interval.

Right-click any cell to open a context menu with **Copy** actions (cell value
or full row, tab-separated) and **Send details to log**, which writes the raw
`zpool get all` output for the selected pool to the log panel. **Send details
to log** requires a single selected pool.

### Scrub Manager

Below the pool registry is the Scrub Manager, separated by a draggable
divider. It maintains a queue of pending, active, paused, and finished
scrubs. The queue is saved to disk automatically and survives GUI restarts.
The scrub table lists managed pools only — pools that are both registered
and online. A scrub running on an unregistered pool (started outside the
GUI) is not adopted into the queue, shown, or touched; the Pool Registry is
the only place that pool appears.

A scrub shows **paused** only when a person (or a backup step holding pools
during a transfer) paused it. When the number of running scrubs exceeds the
**Simultaneous scrubs** target — for example when a finished backup resumes
the scrubs it had paused — the manager pauses the live scrub of the
lowest-priority pool and requeues it as **pending**; it resumes from its
existing progress as soon as a scrub slot frees, and never shows as paused
while it waits.

Every Scrub Manager event — button actions, queue transitions, scrubs
started/paused/resumed/finished, backup-coordinated holds — is appended to
`/var/log/zfsutilities/scrub-manager.log` (timestamped plain text) no matter
which process produced it: the GUI, a scheduled scrub profile, or a backup.
The file is not listed in the Logs tab (which shows session logs); view it
with a text editor or `tail -f`.

#### Controls

| Control                  | Purpose                                                                    |
| ------------------------ | -------------------------------------------------------------------------- |
| **Simultaneous scrubs**  | Target number of scrubs running at the same time (1–10). Default: **1**.   |
| **Refresh every (s)**    | How often the scrub status table updates (1–300 seconds). Default: **10**. |
| **System weekly scrub**  | Enable the ZFS pre-installed weekly scrub timer for every registered pool  |
| **System monthly scrub** | Enable the ZFS pre-installed monthly scrub timer for every registered pool |

The system-scrub toggles are independent of the ZFS Utilities schedule.
They modify systemd timer units directly and persist across GUI restarts.

#### Scrub status table

Columns: **Pool**, **Status**, **Progress**, **As Of**, **Scan Line**.

`As Of` shows the timestamp ZFS attaches to the current scan status — when the
scrub started (running), was paused, finished (a completed resilver counts),
or was canceled. It is blank (`—`) when ZFS reports no timestamp (never
scrubbed, or pending). After a resume, ZFS reports the scrub's original start
time, not the resume moment.

`Scan Line` shows additional information provided by ZFS.

The queue table sizes to its rows like the tables on the other tabs: it
grows with the queue up to 20 rows (longer queues scroll inside the
table), and the pool registry table above follows the same rule. When the
window is shorter than the Pools page, the page itself scrolls rather
than squeezing either table.

Drag rows to reorder scrub priority — pools at the top of the list are
preferred over lower ones when the manager chooses the next scrub to start. The order is saved with the scrub queue and
survives GUI restarts.

Multi-select rows with Ctrl+click or Shift+click, then use the action
buttons to control them. 

#### Actions — Scrub Manager

| Button                      | Behavior                                                                                                                                                                           |
| --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Start Scrub**             | Adds selected pools to the pending queue. Selected pools that are currently paused are re-queued as pending. The manager automatically starts them when a scrub slot is available. |
| **Pause Scrub**             | Pauses selected active or pending scrubs (`zpool scrub -p`)                                                                                                                        |
| **Resume Scrub**            | Returns selected paused pools to the pending queue. They resume when a scrub slot is available and do not preempt scrubs that are already running.                                 |
| **Stop Scrub**              | Stops selected scrubs (`zpool scrub -s`) and removes them from the queue                                                                                                           |
| **Add Profile to Schedule** | Saves selected pools and all settings as a scheduled profile. When the profile runs, it is as if the **Start Scrub** button were clicked. The dialog lists existing profiles of this tab for click-to-overwrite.                                          |

After any scrub action, the status table refreshes in a short burst so state
changes appear quickly even when the normal refresh interval is long.

Scrub actions are independent and run simultaneously with backup, restore, prune, and dataset-deletion
jobs.  They use live `zpool status` to decide whether a requested transition is
valid, so pressing **Pause Scrub** does not fail just because a backup is
running on a dataset in the same pool. (Backups may temporarily pause some scrubs while the backup is running.)

#### How the queue works

1. **Pending** — pools waiting to be scrubbed. A pool is added here when
   you press **Start Scrub**, even if `zpool status` currently shows a prior
   finished or canceled scrub; the manager still starts a fresh scrub. The manager repeatedly starts pending scrubs until the simultaneous target is reached.
2. **Active** — pools currently **scrubbing**.
3. **Paused** — pools that were paused manually or by lowering the target.
   A manually paused pool stays paused until you press **Resume Scrub** or
   **Start Scrub**; either action returns it to the pending queue. It then
   waits for an available scrub slot and does not preempt running scrubs.
   Scrubs paused only because the target was lowered are resumed automatically
   when the target is raised again or a running scrub finishes.
4. **Finished** — pools whose scrubs were completed or were canceled. Finished
   entries are automatically replaced when a new scrub starts on the same pool.

If you lower the simultaneous target below the current active count, the
manager pauses the newest active scrubs. If you raise it, pending scrubs are started or paused scrubs are resumed.

Externally-started scrubs (e.g. from the command line or a systemd timer)
are detected automatically and incorporated into the active, paused, or
finished buckets. A 30-second grace period prevents freshly-started scrubs
from being mistakenly marked finished while ZFS is still initializing them.

---

### Pool Watch Windows

The **Watch** action on the Pools tab opens an **independent** window for
the selected managed pool (registered and imported — an IMPORTABLE or
OFFLINE registry row has nothing to watch). Each window:

- Has its own dataset tree, refreshed every 30 seconds
- Starts collapsed; use **Expand All** / **Collapse All**
- Can be opened for multiple pools simultaneously
- Clicking **Watch** again for a pool that already has a window brings that
  window to the front instead of creating a duplicate

The list inside a Pool Watch window follows the same conventions as the
[Datasets tab](#datasets-tab).

---

## Datasets Tab

This tab displays a hierarchical, collapsible tree of all datasets, snapshots,
and hold tags. The tree sizes to its rows up to 20 rows and scrolls inside
beyond that; when the window is shorter than the page, the page itself
scrolls rather than squeezing the tree. The top level lists managed pools
only — pools that are both registered and online; unregistered pools appear
solely in the Pool Registry on the Pools tab.

Two mount-order problems raise a warning above the tree: a mounted dataset
that cannot be reached through its mountpoint path, and a dataset that is not
mounted while its children are. The warning states how many datasets are
affected. It points at the [Dashboard](#dashboard-tab) instead of offering a
repair here: the Dashboard's **Warnings** list names each dataset, and its
**Repair Mount Order** action fixes them. The warning re-checks on every
refresh of this tab and disappears once the repair succeeds.

### Tree conventions

The dataset tree uses typography to indicate row kind:

| Style            | Meaning                                                   |
| ---------------- | --------------------------------------------------------- |
| **Bold**         | Pool root dataset (top-level row)                         |
| Normal           | Regular dataset                                           |
| Normal `[clone]` | Dataset that is a ZFS clone (origin shown in last column) |
| *Italic*         | Snapshot or hold tag                                      |

A top-level row on this page is the pool's **root filesystem dataset** — the
dataset whose name equals the pool name, which `zfs get all` reports like any
other dataset. It is not the pool object itself: the pool — its live status in
the `zpool list` table, its registry entry, and its scrub manager — lives on
the [Pools](#pools-tab) page. Actions and columns here that accept a "pool"
selection (for example **Show Big Stuff** or **Show Details in Log**) operate
on that root dataset.

Holds are shown as children of their snapshot. Expanding a snapshot
row reveals any hold tags attached to it.

The **Origin / Clones** column shows:

- For clone datasets: the origin snapshot the clone was created from
- For snapshots with dependent clones: a comma-separated list of clone
  dataset names
- Empty for all other rows

Unmounted filesystems and snapshots are shown in **teal** text so you can spot
at a glance which items are not currently browseable; a small legend at the
bottom of the page restates this. Volumes and volume snapshots are tinted the
same way while no loop
device is attached (see [Mounting ZFS volumes](#mounting-zfs-volumes-zvols)
below), so an untinted volume or volume-snapshot row always has **Unmount**
rather than **Mount**
available. Each snapshot has its own
mount indicator; the parent dataset's mount state is shown separately on the
parent row.

### Snapshot and hold actions

The list supports multi-select; Ctrl-click a selected row to deselect it.
Action buttons are enabled or disabled based on what is selected.

| Button                         | Enabled when                                                                                                                          | Behavior                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Snapshot**                   | One or more dataset or pool-root rows (filesystems or volumes) selected; snapshots, holds, and volume partitions disable it             | Creates a new snapshot on each selected dataset (prompts once for a name; suggests `manual-YYYY-mm-ddTHH:MM`). With multiple datasets selected, the dialog lists them and the snapshot is created on each in turn; per-dataset success and failure are logged, and a failure (e.g. the name already exists on that dataset) does not stop the remaining datasets.                                                                                                                                                     |
| **Delete**                     | Only datasets, snapshots, and/or holds selected                                                                                       | Destroys the selected datasets (`zfs destroy`, with their snapshots and holds listed in the confirmation dialog). Releases the selected hold tags, then destroys the selected snapshots. If a selected snapshot still has holds that were not selected, the operation is aborted and the unselected hold tags are listed so you can select them as well. A volume snapshot that is attached to a loop device is refused with a logged warning; unmount it on the Datasets page first. When releasing an `offsite-<pool>` hold alongside a snapshot deletion, the reciprocal `offsite-<local_pool>` hold on any online counterpart snapshot is listed in the confirmation dialog and released after local destruction succeeds; if a counterpart pool is offline, deletion is refused by default unless you explicitly choose **Delete Anyway (Override)** in the warning dialog. If a destroy is refused with "dataset is busy", the job log shows what holds it (an exported VM disk, a hold tag, a leftover transfer, a mounted snapshot folder, a loop device), and the job panel's answer box offers one plain-language remedy at a time — for an exported VM disk, for example: unplug it now while the VM keeps running, shut the VM down for me first, or do nothing. Scheduled (unattended) jobs print the findings only and keep today's skip-or-fail behavior. |
| **Add Hold**                   | At least one snapshot selected                                                                                                        | Prompts for a tag (default `keep`) and applies it to each selected snapshot                                                                                                                                                                                                                                                                                                                                                                      |
| **Rollback**                   | Exactly one snapshot selected                                                                                                         | Rolls the dataset back to that snapshot (destroys newer snapshots and data updates). A volume snapshot that is attached to a loop device is refused with a logged warning until it is unmounted                                                                                                                                                                                                                                                  |
| **Browse**                     | Exactly one mounted filesystem, snapshot, or volume partition selected                                                                | Opens the selected item in the default file manager. Filesystems (including pool root datasets) open at their ZFS mountpoint; snapshots open via `.zfs/snapshot/<name>`; volume partitions — of a volume or of one of its snapshots — open at their loop-mount directory. Nothing launches silently: a filesystem that is not mounted — or a snapshot whose parent dataset is not mounted — is refused with a logged warning, and so is a dataset whose mountpoint path does not exist even though it reports mounted (an orphaned or shadowed mount); that warning points at the Dashboard's **Repair Mount Order**. |
| **Mount**                      | One or more mountable filesystems, snapshots, or volumes selected                                                                     | Mounts each selected filesystem (`sudo zfs mount`) or triggers ZFS auto-mount for each selected snapshot. Unmounted ancestor datasets are mounted first so the target's mountpoint is not hidden. Ancestors with `canmount=off` are skipped — they cannot be mounted, and ZFS creates their mountpoint directory automatically when the target mounts. Filesystems with `canmount=off` (including pool roots) can never be mounted either: Mount is disabled for them with an explanatory tooltip, and when a mixed selection is mounted they are skipped with the same gated-skip message as ancestors. Mount is also disabled while a running operation (backup, offsite transfer, or send/receive) holds a conflicting dataset lock on every mountable selected filesystem — the tooltip says so — and any selected item that still cannot be mounted (a lock conflict with a running operation, a failed mount command, or a `canmount=off` filesystem in a mixed selection) is reported in one warning dialog naming the blocking lock holder, never silently dropped. If a selected snapshot's parent dataset is unmounted, a dialog first lists the unmounted parent datasets and the snapshots they block and offers to mount them all: confirming mounts the parents root-first and then the snapshots; cancelling skips the mounts, and the snapshots report the parent-not-mounted warning. A selected volume is attached to a read-only loop device and its partitions are listed under the volume's entry (see below). Partitions labeled `No filesystem` cannot be mounted, and neither can partitions that hold something other than a filesystem (a swap area, an LVM physical volume, an encrypted container). A selected volume snapshot is attached through a read-only snapshot device, a point-in-time copy (see below). A selected volume whose VM is running is not attached: a dialog explains that a live disk changes while it is read and offers to mount the volume's newest snapshot instead, or to take a snapshot when the volume has none. A refused partition mount shows the kernel's reason and the next step in its dialog (see below). A dataset that is not mounted while its children are mounted beneath it is refused the same way: mounting it would cover them. The reason names the children and points at the Dashboard's **Repair Mount Order**. Disabled for holds. |
| **Unmount**                    | One or more mounted filesystems, snapshots, volume partitions, or loop-attached volumes selected                                      | Unmounts each selected filesystem (`sudo zfs unmount`) or snapshot (`sudo umount` on its `.zfs/snapshot/<name>` path). Pool root datasets can be unmounted. Unmounting a filesystem also unmounts its mounted children (see the note below). Unmounting a volume — or a volume snapshot — detaches its loop device after unmounting its mounted partitions; kernel errors logged during the attach are reported with their meaning (see below). If processes are still using an item, a warning dialog lists them and asks you to close them before retrying. Unreachable (orphaned or shadowed) mounts are recovered automatically (see the note below). |
| **Apply Profile…**             | Exactly one pool/dataset row (filesystem or volume) selected; snapshots, holds, volume partitions, and multi-selections disable it | Shows the workload-profile picker for the selected dataset; the list contains only the profiles whose *applies to* includes the dataset's type (filesystem or volume). A preview lists the exact `zfs set` commands; profiles that may be unsafe (e.g. `sync=disabled`) require explicit confirmation. Applying to a pool root sets pool-wide inheritance defaults. See [Workload profiles](#workload-profiles).          |
| **Rewrite Data**               | Every selected item is a pool or dataset row. `zfs rewrite` itself needs filesystems, OpenZFS 2.3.4+/2.4+, and the pool's `physical_rewrite` feature; without them the action copies the datasets with Migrate (see below) | Runs `zfs rewrite -P -r -x -v <mountpoint>` on each selected dataset in turn, physically rewriting existing blocks so they match the current compression, checksum, and copies properties (see [Workload profiles](#workload-profiles)). A block size is never changed this way — `zfs rewrite` gives each new block the size of the one it replaces, so use [Migrate…](#selected-datasets) to put existing data into a new block size. Unmounted datasets are mounted temporarily and returned to their prior state. This may take a long time and cannot be undone. The completion summary states what was actually rewritten — the per-dataset file counts captured from `zfs rewrite -v` — and says "rewrote nothing" when the command finished rc=0 without rewriting any file, never a bare "complete". The list of rewritten files goes to the Rewrite Data log (`/var/log/zfsutilities/rewrite-data.log`, in the Logs tab's Miscellaneous list), not to the Messages panel or the session log; the session log names that log for each dataset. Error lines from `zfs rewrite` stay in the session log and are not counted as rewritten files. A dataset that is not mounted while its children are mounted beneath it refuses the run: the script would have to mount it over them. The warning names the children and points at the Dashboard's **Repair Mount Order**. **When `zfs rewrite` cannot run** — the selection holds a volume, the OpenZFS is older than 2.3.4, or the pool lacks `physical_rewrite` — Rewrite Data offers the same job through the Migrate copy-and-swap instead of refusing. A dialog first says why `zfs rewrite` cannot be used and what happens instead (a migration snapshot, a verified copy with the dataset's current settings, a swap under the original name, the old data discarded with its snapshots, the next backup a full copy) and its **Cancel** button, the default, changes nothing. Every Migrate option is preset (no profile, method Rewrite data, pre-migrate copy discarded, no bandwidth limit); the only question is where the copy is built, asked only when both the dataset's own pool and a holding pool have room — the dialog then lists them. The pool name must be typed to enable **Copy with Migrate**. The run is then the one Migrate… performs, with the same swap prompt, in-use refusals, and recovery. The selection must lie in one pool, and a parent dataset needs its children copied first. A selection mixing datasets `zfs rewrite` can handle with ones it cannot is refused, naming the latter; run them separately. |
| **Sever Clone**                | At least one selected row is a clone dataset — a volume whose Origin column names a snapshot                                            | Runs `sever-vm-clone` on the selected clone dataset(s) only — never on the unselected disks of the same VM. A typed-confirmation dialog names the selected dataset(s), their origin snapshot(s), and the owning VM(s) (derived from the `vm-<id>-disk-<n>` name), and states that severance is a full copy and that the VM(s) must be stopped for the cutover phase. The script's remaining questions (transfer mode, tight-space holding pool, origin-snapshot destruction) appear as prompts in the log panel, and the tree refreshes when the step finishes. See [Severing a Clone](../user-guide/concepts.md#severing-a-clone) for what severance does and why `zfs promote` is not it.                                  |
| **Migrate…** | At least one selected row is a dataset, and the selected datasets all belong to one pool (a pool root alone is not enough) | Opens the Migrate dialog on its Datasets scope with the selected datasets ticked on their pool (see [Selected datasets](#selected-datasets)). A selection that spans pools is refused with a log line that names the pools. Storage host only in two-node configurations. |
| **Advanced: Manage Profiles…** | Always                                                                                                                                | Opens the workload profile manager: add, edit, delete, or reset profiles. Built-in profiles can be opened for editing as a starting point but cannot be overwritten — saving requires a new profile name or an existing custom profile (with an overwrite confirmation); they also cannot be deleted. See [Workload profiles](#workload-profiles).                                                                                                        |
| **Refresh**                    | Always                                                                                                                                | Re-reads all datasets, snapshots, and holds while preserving the tree's vertical scroll position and current selection whenever possible.                                                                                                                                                                                                                                                                                                        |
| **Expand Selected**            | One or more pool/dataset/snapshot rows selected                                                                                       | Recursively expands each selected row and its descendants.                                                                                                                                                                                                                                                                                                                                                                                       |
| **Collapse All**               | Always                                                                                                                                | Collapses the entire tree                                                                                                                                                                                                                                                                                                                                                                                                                        |
| **Show Big Stuff**             | Exactly one pool root dataset selected                                                                                                | Runs [`zfsshowbigstuff`](../commands-and-modules/commands.md#zfsshowbigstuff) on the selected pool and streams the output to the log panel. Useful for quickly finding the largest datasets in a pool.                                                                                                                                                                                                                                           |
| **Show Details in Log**        | Exactly one pool, dataset, snapshot, or hold selected                                                                                  | Logs all ZFS properties of the selected item to the bottom log panel — the same output as the context-menu **Send details to log**. Holds log their tag, snapshot, and dataset instead of fetching properties. Useful for checking property values that are not shown in the tree columns.                                                                                                                                                      |

Right-click any cell for a context menu:

- **Copy** — copies the clicked cell value
- **Copy row** — copies the full row (tab-separated)
- **Copy full name** — copies the fully-qualified dataset or snapshot name
  (e.g. `pool/data/dataset-a@offsite-…`). For hold tags,
  this copies the parent snapshot name.
- **Send details to log** — logs all ZFS properties of the selected dataset
  or snapshot to the bottom panel (holds log their tag, snapshot, and dataset
  instead of fetching properties). This is useful for diagnostics and for
  checking property values that are not shown in the tree columns. The
  **Show Details in Log** button runs the same action on the current
  selection.

!!! note "Unmounting a parent dataset cascades to its children"
    Unmounting a filesystem also unmounts any of its mounted children, deepest
    first. For example, unmounting `zfstest3/zfstest2` also unmounts
    `zfstest3/zfstest2/zfstest1`. This is inherent ZFS/Linux behavior, not a
    GUI limitation: a child's mount always lives underneath its parent's
    mountpoint, so a parent cannot be unmounted while a child is still mounted
    beneath it. The plain `zfs unmount` command behaves the same way. If you
    want only one dataset unmounted, unmount the child (leaf) dataset and
    leave its parents mounted.

!!! note "Unreachable mounts (dataset shows mounted but its path is missing)"
    If a dataset is listed as mounted but its mountpoint directory cannot be
    reached, `zfs unmount` fails with a misleading error: `no such pool or
    dataset` when nothing is left at the path, or `unmount failed` when an
    empty leftover directory of the same name sits inside the covering
    filesystem. The GUI decides by checking the path itself, not the error
    text. Two shapes exist and the GUI recovers both automatically
    during **Unmount**: an *orphaned* mount (an ancestor is unmounted, for
    example after a parent was lazily unmounted) is recovered by remounting
    the unmounted parents and retrying; a *shadowed* mount (every ancestor is
    mounted but a later mount over an ancestor covers the path — typically a
    pool root with `canmount=noauto` mounted after its children) is recovered
    by unmounting the covering ancestor ("lifting the cover"), retrying, and
    remounting what was lifted afterwards. The cover is detached with a plain
    `umount` of its mountpoint — exactly that one mount layer — because
    `zfs unmount` on an ancestor also walks every mounted descendant and
    stops at the first shadowed one. If recovery fails, the message
    names the covering ancestor, its mountpoint, and what holds it — mounts
    made on top of it or processes using it — close or unmount that and retry;
    no reboot is needed. Never try to `mkdir` the missing mountpoint: that
    creates a new directory that the real mount is not attached to and only
    masks the problem. Shadowed mounts are also detected on their own: the
    Dashboard lists them in **Warnings** and enables **Repair Mount Order**,
    which unmounts the affected set, remounts it parents-first, and sets
    `canmount=on` on noauto ancestors so every later boot mounts parents
    before children. The Datasets page points at the same fix: its warning
    banner names the count and sends you to the Dashboard, where each
    affected dataset is listed.

!!! note "Unmounted parents (a dataset is not mounted while its children are)"
    A dataset can be unmounted while datasets beneath its mountpoint are
    mounted. ZFS then mounted the children without their parent, so each
    child sits on a directory of the filesystem above it. A pool root with
    `canmount=noauto` is the usual cause: boot mounts the children and skips
    the root. Nothing is out of reach in this state.

    The risk is one action away. Mounting the dataset covers every child
    beneath it, which is the shadowed mount described above. The GUI
    therefore reports the state and repairs it the same way:

    - The Dashboard lists the dataset in **Warnings**, with its children,
      and enables **Repair Mount Order**. The repair unmounts the children,
      mounts the dataset, remounts the children on top, and sets
      `canmount=on` on a `noauto` dataset so boot keeps that order.
    - The Datasets page shows the mount-order banner above the tree.
    - **Mount** and **Rewrite Data** refuse the dataset, name its children,
      and point at the Dashboard's **Repair Mount Order**.
    - An rsync destination beneath the dataset is refused with the same
      pointer, because mounting the dataset by hand is the one wrong move.

    A dataset that should stay unmounted needs `canmount=off`. ZFS can never
    mount such a dataset, so it covers nothing, and the GUI does not report
    it. **Mount** stays disabled for it. A dataset whose mountpoint is `/` is
    never reported as an unmounted parent.

### Mounting ZFS volumes (zvols)

A ZFS **volume** is a block device, not a filesystem, so it cannot be mounted
directly. Clicking **Mount** with a volume selected instead attaches the
volume's `/dev/zvol/…` device to a **read-only loop device** with partition
scanning (`losetup --find --show --partscan --read-only`). The attach is
read-only because these volumes are often live VM disks (in use via iSCSI) or
active backup targets; a read-write attach could corrupt them.

#### Live volume or snapshot

The volume row and its snapshot rows mount through the same steps, but they
attach different devices:

- **A volume row** attaches the volume's live device. Its contents change
  whenever something writes to the volume.
- **A snapshot row** attaches a read-only snapshot device: a point-in-time
  copy that nothing can change.

A snapshot device exists only while the volume's `snapdev` property is
`visible`. **Mount** on a snapshot row sets that property and records the
volume's own setting in `snapshot_device_exposures.json`, in the state
directory. When the last attached snapshot of the volume detaches, **Unmount**
restores the recorded setting and the snapshot devices disappear. A GUI that
closes with a snapshot attached leaves the property set. The first tree
refresh of the next GUI start restores every recorded volume that has no
snapshot attached, each under its dataset lock. A volume whose lock is held
by a running operation stays recorded for the next start.

A mount that fails after the property was set restores the recorded setting
at once: the snapshot's device did not appear within ten seconds, or the
attach was refused. A failed mount therefore leaves nothing for the next GUI
start to clean up.

A live disk changes while it is read, so its filesystems may refuse to mount
or read inconsistently. **Mount** therefore never attaches the live disk of a
running VM. A dialog names the VM and offers to mount the volume's newest
snapshot instead. When the volume has no snapshot, the dialog offers to take
one and mount it. The GUI asks for the VM's status on the compute host in
two-node mode, and locally otherwise. A volume whose VM cannot be asked about
is attached as a live device.

#### Rows and mount state

The volume row's mount state follows the loop device: while no loop device is
attached the row is drawn in teal like an unmounted filesystem (volumes report
no ZFS `mounted` property of their own), and attaching via **Mount** clears
the tint — detaching via **Unmount** restores it. A volume snapshot row
follows its own loop device the same way. The row's state and the
Mount/Unmount buttons always agree, since both ask the same loop-device
listing. That holds from the first draw of the page: a snapshot that is
already attached when the GUI starts is drawn mounted. **Mount** and
**Unmount** ask that listing again before they act, so a row that has gone
out of date — a loop device detached outside the page — never makes the
action do nothing.

Once attached, the volume's entry in the Datasets tree lists what the loop
device contains. A mounted volume snapshot lists its partitions under its own
row, above its holds. The GUI runs `udevadm settle` after the attach, so the
partition filesystem types are known before the rows are listed:

- **Partitioned volume** — one row per partition (`loop0p1`, …). The row's
  Type column shows the filesystem (`ext4`, `xfs`, …) or the signature found
  there (`swap`, `LVM2_member`, …). Each partition with a filesystem can be
  mounted with **Mount** (read-only) and then browsed with **Browse**. A
  partition without a filesystem is listed with Type `No filesystem` and
  cannot be mounted or browsed. A partition that holds a signature instead of
  a filesystem is listed with that signature and cannot be mounted either.
- **Whole-device filesystem** — if the volume has no partition table but does
  have a filesystem, the loop device itself (`loop0`) is listed as a single
  mountable/browseable row.

A volume's partitions mount under
`/mnt/zfsutilities/<volume-path>/<partition>`. A snapshot's partitions mount
under `/mnt/zfsutilities/<volume-path>/@<snapshot>/<partition>`.

Partition rows are views of the read-only loop device, not ZFS objects:
**Delete** never applies to them.

#### Read-only mount options

Each partition mounts with `mount -o ro`. A journal or log is never replayed,
because the kernel refuses a plain read-only mount of a filesystem with
unreplayed changes. A snapshot of a running VM's disk always has such
changes. The GUI adds the option that skips the replay:

- `ext3` and `ext4` mount as type `ext4` with `ro,noload`.
- `xfs` mounts with `ro,norecovery`.
- `f2fs` mounts with `ro,norecovery`.
- Every other filesystem mounts with `ro`, and the kernel detects the type.

A clean filesystem mounts the same way with these options as without them.

Skipping the replay has a price. The view shows the filesystem as it was
last written to its main data area, not as it was in its last seconds of
use. Changes made shortly before the snapshot was taken can be missing. A
cleanly shut-down VM's disk shows everything.

#### When the kernel refuses or reports errors

When `mount` refuses a partition, the GUI reads the kernel messages logged
for that attempt. The warning dialog then shows three things:

- a cause in plain words, such as "the filesystem reported inconsistent
  metadata";
- a next step, such as unmounting and mounting a snapshot of the volume;
- the kernel's own lines, quoted.

When a volume or a volume snapshot detaches, the GUI reviews the kernel
messages logged since the loop device was attached. It reports the errors it
finds with a count and a next step. The lines `unable to release extent
buffer` follow earlier errors: the kernel frees memory that those errors left
behind, and nothing was written to the volume.

#### Unmounting

Unmounting a mounted partition row releases just that partition. Unmounting
the volume row itself unmounts every mounted partition and then detaches the
loop device (`losetup -d`), removing the partition rows from the tree.
Unmounting a volume snapshot row does the same for its loop device. When it
was the volume's last attached snapshot, the volume's `snapdev` setting is
restored.

**Delete** and **Rollback** refuse a volume snapshot while it is attached to
a loop device. The logged warning says to unmount it on the Datasets page
first.

The unmount commands name the device, not the mountpoint, so exactly that
device's mount comes off. A filesystem stacked on the same mountpoint is
never touched, and a device mounted more than once is fully unmounted, one
layer per round. The volume row checks every partition for busy processes
before unmounting anything, so a busy partition never leaves the volume
half-unmounted.

Both unmounts take the volume's dataset lock first. A running backup or
other dataset action that already holds the lock refuses the unmount with a
message naming the holder. An unmount with nothing to do — no loop device
attached, or a partition already unmounted — is a success, not an error: it
logs a VERB line and refreshes the row, clearing a stale mount flag.

A failed detach names its cause: any partition that is still mounted, or a
process holding the loop device itself open.

---

## Dataset Selection Criteria

The **Advanced** expander on the [Backup](#backup-tab), [Offsite](#offsite-tab),
and [Restore](#restore-tab) tabs controls which datasets are included in an
operation. These settings are passed to
[`zfsbuildfsarray`](../commands-and-modules/modules.md#zfsbuildfsarray).

On the **Backup** tab, the same criteria (`includes`, `excludes`, `startwith`,
`endwith`) define the dataset list for both the send/receive steps **and** the
post-backup prune step: the prune step re-derives each step's source dataset
list at run time and prunes it on **both sides** — every source dataset and
its mapped destination name (via `zfscleanup`'s explicit `prune_datasets`
mode). When no send/receive steps are active, the prune step is skipped —
no new snapshots were created, so there is nothing to prune.

### Execution sequence

The filters are applied in this order:

1. **Start pool / source dataset** — every dataset under the source pool or
   dataset is enumerated.
2. **Includes** — keep only datasets that match at least one include pattern.
   If no includes are specified, all datasets are kept.
3. **Excludes** — remove any dataset that matches an exclude pattern.
4. **Depth** — limit recursion depth (`0` = root dataset only, `""` = unlimited).
5. **Startwith** — remove all datasets *before* the first match. The match
   itself is kept.
6. **Endwith** — remove all datasets *after* the first match. The match itself
   is kept.

If `startwith` or `endwith` is specified and no dataset matches it, the
operation aborts with an error.

### Fields

| Field         | GUI Widget | Purpose                                                                                                               |
| ------------- | ---------- | --------------------------------------------------------------------------------------------------------------------- |
| **Includes**  | Entry      | Space-separated list of substrings. Only datasets whose full name contains at least one of these substrings are kept. |
| **Excludes**  | Entry      | Space-separated list of substrings. Any dataset whose full name contains one of these substrings is dropped.          |
| **Depth**     | Entry      | Recursion depth passed to `zfs list -d`. `0` = root only, `""` = unlimited.                                           |
| **Startwith** | Entry      | A single substring. All datasets before the first match are discarded.                                                |
| **Endwith**   | Entry      | A single substring. All datasets after the first match are discarded.                                                 |

### Syntax

By default, every pattern is a **substring** match. It can appear anywhere in
the dataset name:

- `data` matches `pool/data` and `pool/data/dataset-a`
- `dataset-a` matches `pool/data/dataset-a`
- `dataset` matches any dataset with `dataset`

Prefix a pattern with `=` to require an **exact** match instead of a substring:

- `=pool/data` matches **only** `pool/data`
- `=pool/data/dataset-a` matches **only** that exact dataset

### Quoting

Patterns may be quoted with double quotes so that spaces become part of the
pattern rather than separators:

- `"dataset a"` — matches a dataset whose name contains `dataset a` (with a space)
- `="my exact dataset"` — exact-match a dataset name that contains spaces

Unquoted strings are split on whitespace, so `dataset a` is two separate patterns
(`dataset` and `a`).

### Examples

**Include only data datasets:**

- Includes: `data`
- Result: only dataset names containing `data` are included.

**Exclude temp and scratch datasets:**

- Excludes: `temp scratch`
- Result: any dataset whose name contains `temp` or `scratch` is skipped.

**Process only dataset-a through dataset-e:**

- Startwith: `dataset-a`
- Endwith: `dataset-e`
- Result: datasets are sorted alphabetically; everything before the first `dataset-a` and
  after the first `dataset-e` is removed.

**Exact-match a single dataset:**

- Includes: `=pool/data/dataset-a`
- Result: only that exact dataset is processed.

## Advanced Options

The **Advanced** expander on the [Backup](#backup-tab), [Offsite](#offsite-tab),
and [Restore](#restore-tab) tabs also exposes the variables below. They control
send/receive behaviour, holds, and verification rather than dataset selection.
The **Advanced Prune Options** expander on the
[Retention](#retention-tab) tab holds the *Ignore retention policies* toggle
and the *Mass Delete Filters* danger-zone frame that restricts mass deletes.

The expander label turns **orange** whenever any value inside the expander
differs from its default, so hidden non-default parameters are visible at a
glance even while the expander is collapsed. When the expander is open, the
differing values themselves are also shown in orange, so you can see exactly
which fields have been changed from their defaults.

| Variable                  | Tabs                     | Type | Purpose                                                                                             |
| ------------------------- | ------------------------ | ---- | --------------------------------------------------------------------------------------------------- |
| **label**                 | Backup, Offsite, Restore | text | Snapshot label for matching and bucket assignment (e.g. `dailybackup`, `offsite`).                  |
| **autoresume**            | Backup                   | Y/N  | `'Y'` = allow resumable-receive tokens to be picked up (`zfs receive -s`).                          |
| **autoproceed**           | Backup, Offsite, Restore | Y/N  | `'Y'` = copy without the *Press enter to continue* confirmation after the list of datasets to copy; `'N'` = ask once per step before copying (an unattended run continues). It gates that one confirmation only; the full-copy and rollback questions are separate. Default `'Y'` on Backup and Offsite, `'N'` on Restore (its Part 1). A dry run never stops to ask about a dataset with no snapshots; it plans the full copy the real run would make. |
| **receive_F_option**      | Backup, Offsite          | text | `'F'` = force rollback of destination modifications later than the common snapshot.                 |
| **releaseholds**          | Backup                   | Y/N  | `'Y'` = release holds on snapshots before destroying rather than refusing.                          |
| **doincrementals**        | Backup, Offsite          | Y/N  | `'Y'` = incremental send from the most recent common snapshot; `'N'` = full send.                   |
| **dointermediates**       | Backup, Offsite          | Y/N  | `'Y'` = include all intermediate snapshots (`-I`); `'N'` = skip them (`-i`); a full copy then sends only the newest snapshot whose label matches `nextsnap`. |
| **allow_destructive**     | Backup, Offsite          | Y/N  | `'Y'` = full copy may destroy an existing destination dataset and its children.                     |
| **verify_after_transfer** | Backup, Offsite          | Y/N  | `'Y'` = after each receive, compare destination snapshot GUID with source; treat mismatch as fatal. |
| **property_manifest**     | Offsite                  | Y/N  | `'Y'` = capture property manifests on first-hop transfers. Onward legs (a step whose source is another step's or the backup's destination) never capture — their manifest datasets are added to the step automatically. |
| **transfer_rate_limit**   | Backup, Offsite          | text | Max transfer rate (e.g. `200M`, `1G`); empty = no limit. The pacer `lib/pace_stream.py` enforces it on send/receive steps. On the Backup tab it also limits every rsync pull step and the ZFS keys copy, with the same pacer placed inside rsync's connection; see [Daily Backup — Rate Limiting Pull Steps](daily-backup.md#rate-limiting-pull-steps). |
| **applyholds**            | Offsite                  | Y/N  | `'Y'` = apply `offsite-<pool>` holds after each offsite step.                                       |

For more detail on how these map to the bash engine, see
[Architecture — Send/Receive Decision Flow](../developer-guide/architecture.md#sendreceive-decision-flow)
and [Commands & Modules — zfs-send-receive](../commands-and-modules/modules.md#zfs-send-receive).

---

## Dry Run Mode

A **Dry Run** toggle button appears in the action panel for the **Backup**,
**Offsite**, **Restore**, and **Retention** tabs. When enabled, operations are
simulated without making changes and the button label turns **red** so the
active state is obvious at a glance.

| Tab           | What Dry Run does                                                                                                         |
| ------------- | ------------------------------------------------------------------------------------------------------------------------- |
| **Backup**    | Skips rsync pulls, pre-backup commands, ZFS send/receive (logs what it would do), snapfile cleanup, and retention pruning |
| **Offsite**   | Skips ZFS send/receive (logs what it would do) and hold application                                                       |
| **Restore**   | Skips ZFS send/receive (logs what it would do) for both Part 1 and Part 2                                                 |
| **Retention** | Logs what snapshots would be pruned without deleting them; the preview applies each bucket's minimum-age policy, reporting too-young snapshots as kept |

The toggle state persists while the GUI is running and is reset by clicking it again or on GUI restart.

When you click **Add Profile to Schedule** in a tab, the current dry-run state
is captured in the profile. Scheduled executions of that profile then run in
dry-run mode automatically, independent of the GUI's live toggle. Recalling a
profile loads its saved dry-run flag into the tab so you can review or change it
before re-saving.

## Log Level

The **Log** dropdown in the bottom panel (next to the **Send** button) filters
which messages are shown in the live info panel. It does **not** affect what is
written to log files. Levels are `DEBUG`, `VERB`, `INFO`, `WARN`, and `FATAL` (default: `INFO`).

- `DEBUG` — shows verbose diagnostics
- `VERB` — shows INFO plus extra detail messages
- `INFO` — shows routine progress output
- `WARN` — shows warnings and fatal errors only
- `FATAL` — shows fatal errors only

The setting controls only the bottom-panel viewer. The [Logs tab](#logs-tab)
viewer has its own independent **Level** filter. Both filters use the same
rule: a message is visible when its priority is greater than or equal to the
selected level. Messages without a recognized priority prefix (raw subprocess
output, trailers, etc.) use the implied "(none)" level and are always displayed.

See [Messages — Priority prefixes](../messages/index.md#priority-prefixes)
for details on the priority tokens.

!!! tip "Session log files"
    Every GUI run, scheduled profile run, and direct CLI script execution
    automatically creates a session log file in
    `/var/log/zfsutilities/sessions/`. These files capture both
    `file:line`-prefixed `log_msg` output and raw subprocess stdout/stderr
    (dataset lists, `zfs receive` progress, separator lines, etc.). Every
    stored line carries a `[hostname]` tag right after its timestamp, so a
    line read anywhere names the host that wrote it. Use the
    [Logs tab](#logs-tab) to browse and search them.

    When multiple GUI runners are active at the same time (for example, a Backup
    and an Offsite job running concurrently), each runner writes its
    messages to its own session log so the logs do not cross-write.
    
    Scheduled backup profiles also stream rsync pull-step output (both remote
    pulls and local pulls that resolve to the current host) to
    `/var/log/zfsutilities/rsync-pull.log` instead of the session log, so the
    GUI Logs tab is not flooded with file-list progress from routine rsync jobs.
    
    For how the single-writer log mechanism works, see
    [Architecture — Session logging](../developer-guide/architecture.md#session-logging).

## Settings Menu

The GUI's **Settings** menu collects the application's configuration dialogs.

| Item                        | Purpose                                                                                        |
| --------------------------- | ---------------------------------------------------------------------------------------------- |
| **Notifications...**       | Open the [Notifications dialog](#notifications-dialog) to configure desktop and email alerts   |
| **Documentation Editor...** | Choose the external editor for the pencil (edit) icon inside the documentation viewer          |

## Help Menu

The **Help** menu contains:

| Item                    | Purpose                                                               |
| ----------------------- | --------------------------------------------------------------------- |
| **Documentation**       | Open the embedded documentation viewer                                |
| **Help with this page** | Open the viewer scrolled to the section for the currently visible tab |
| **About**               | Version, license, and credits                                         |

### Documentation Viewer

**Help → Documentation** opens a standalone window that renders the
documentation website using an embedded browser.

!!! note "Pre-built content only"
    The embedded viewer serves the last built copy of the documentation
    (`docs/site/`). It does not auto-rebuild when source Markdown files change.
    For live updates while editing, use `startdocserver` and a web browser as
    described in [Documentation Server](../developer-guide/doc-server.md).

The viewer serves the documentation belonging to the layout the GUI was
launched from: a GUI launched from a repository checkout reads the
repository's `docs/site/`, and a GUI launched from a deployment reads the
active version's site. A repository checkout without a built site shows the
`mkdocs build` instructions rather than the deployment's content, and the
pencil (edit) icon always opens the markdown file of the tree being
displayed.

The installer creates a symbolic link named **ZFSutilities Documentation**
in the installing user's home directory. This can be used to open the documentation viewer independently of the GUI. Open the link directly, or run `zfsutilities-docs`; the documentation viewer does not require root.

The viewer window includes a toolbar:

| Button | Action                                |
| ------ | ------------------------------------- |
| **←**  | Go back in page history               |
| **→**  | Go forward in page history            |
| **↻**  | Refresh the current page              |
| **⌂**  | Return to the documentation home page |
| **+**  | Zoom in                               |
| **−**  | Zoom out                              |
| **0**  | Reset zoom to 100%                    |

If a page fails to load, a status message appears and the **Home** button resets
the view.

#### Palette Toggle

The Material theme provides a light / dark palette toggle (sun/moon icon at the
top-right of each page). The selected mode persists across sessions via the
browser's local storage and is also remembered by the GUI so the viewer reopens
in the same mode.

#### Remembered State

The viewer remembers its window size, position, maximized state, zoom level,
and the active Material light / dark palette. When the viewer is opened from
the GUI or as root, these values are stored in the `ui_state.docs_viewer`
section of the system GUI configuration file. When it is opened without root
privileges (for example, from the **ZFSutilities Documentation** symlink in a
user's home directory), they are stored in that user's own configuration file
(`$XDG_CONFIG_HOME/zfsutilities/docs_viewer_state.json`, falling back to
`~/.config/zfsutilities/docs_viewer_state.json`). The values are restored the
next time the documentation window opens.

#### Editing Pages

Every documentation page has a pencil icon at the upper-right. Clicking it opens
the source `.md` (markdown) file in the editor configured via **Settings → Documentation Editor...**

- **Default** — if no editor is configured, the system default application for
  markdown files is used (`xdg-open`).
- **Custom command** — enter any executable path or command name (e.g.
  `gedit`, `/home/dan/MarkText/marktext`, `runuser -u dan xdg-open`).
  The file path is always appended as the final argument.

!!! note "Editor runs as the desktop user"
    The GUI runs as root when it is started, but the editor is automatically
    dropped to the original desktop user so Electron-based editors (such as
    MarkText) do not crash inside their sandboxes.

#### Blocked Links

Links that use unknown URI schemes (anything other than `http://`, `https://`,
`file://`, or `about:`) are cancelled and a brief status message is shown in
the toolbar. This prevents accidental navigation to external sites from the
offline documentation. Directory-style `file://` links are automatically
rewritten to `index.html` before loading.

#### Fallback Mode

If WebKit2 is not installed or the pre-built site is missing, the viewer shows
a plain-text markdown instead of the rendered page.

For how the embedded server and edit links are implemented, see
[Documentation Server](../developer-guide/doc-server.md).

## View Menu

The GUI's **View** menu contains global display actions.

| Item                  | Purpose                                                                                                                                  |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| **Minimize Width...** | Reset every resizable table column to its own minimum width, clear saved column widths, and shrink the main window as narrow as possible |
| **GUI Log Font**      | Change the bottom log panel's text size (**Larger**, **Smaller**, or **Default**)                                                          |
| **Log Viewer Font**   | Change the Logs tab log viewer's text size (**Larger**, **Smaller**, or **Default**)                                                       |

Choosing **Minimize Width...** flushes any pending save, discards saved widths,
and resets every resizable column to its own minimum width. The action asks for
confirmation before resizing the window.

**GUI Log Font** and **Log Viewer Font** size their text relatively rather than
in absolute values: **Larger** and **Smaller** move the font one step away from
the theme's default size (within a fixed range), and **Default** removes the
override so the system theme font returns exactly. The two widgets are sized
independently, the setting applies to their pop-out windows as well, and each
choice is saved in the GUI configuration and restored on the next start.

