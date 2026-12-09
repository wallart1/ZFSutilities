#!/bin/bash
# j29 guest driver: an interactive Run Now under a real Cinnamon session.
#
# Runs as root in the guest. Starts a private Xorg server (the dummy video
# driver) with a genuine cinnamon-session on it — Muffin window manager +
# compositor, the desktop the product is used on — and launches the
# installed GUI as root on that display with the user's configuration
# pinned to a journey-owned state directory: the three test pools
# registered and one inactive backup profile. A bounded background holder
# takes the lock of the profile's source dataset the way a job does, so
# Run Now meets a dataset lock conflict and has a question to ask.
#
# The question is judged from OUTSIDE the process, the way a user meets it:
# the run's session log says a question is waiting, the answer is typed on
# the keyboard (XTEST, to the focused window) and confirmed with Enter, and
# the outcomes are read from the session log and the pools.
#
# Legs:
#   held-and-answered   the conflict menu is held, `1 S` skips the dataset,
#                       the run finishes rc 0, nothing is sent
#   unanswered          nobody answers: the question is released at its
#                       bound, the run waits its bounded headless wait and
#                       ends with the lock abort (rc 9)
#   gui-killed          the GUI is killed while the question is held: the
#                       kernel hangs the step up with its terminal, the run
#                       records it and ends rc 9, nothing is left behind
# Every leg also requires the run's own record: its session-log trailer
# and the newest history entry.
#
# Every wait is bounded. Every verdict is one line on stdout:
#     RESULT <tab> <name> <tab> pass|fail <tab> <detail>
# The journey maps the lines to its steps. Exit status is 0 when the driver
# ran to the end (verdicts may still be fail), 1 when it could not start.
set -u

export DISPLAY=":94"
export XAUTHORITY="/root/j29.Xauthority"
J=/root/j29
TREE=/root/ZFSutilities
GUI=/usr/local/lib/zfsutilities/current/bin/zfsutilities-gui
MAIN_TITLE="ZFS Utilities"
PROFILE="j29-lock-conflict"
SRC_DS="zfstest1/j29-src"
STATE="$J-state"
SESSIONS=/var/log/zfsutilities/sessions

# The product's bounds are ten minutes; a journey needs short ones. They
# ride the GUI's environment, which a Run Now child inherits.
HOLD_BOUND="${J29_HOLD_BOUND:-25}"
LOCK_WAIT="${J29_LOCK_WAIT:-10}"
LOCK_INTERVAL="${J29_LOCK_INTERVAL:-3}"

result() { printf 'RESULT\t%s\t%s\t%s\n' "$1" "$2" "$3"; }
say() { printf 'DRIVER\t%s\n' "$*"; }
shot() { import -window root "$J-shot-$1.png" > /dev/null 2>&1; }

# poll <seconds> <command...>: 0 once the command succeeds
poll() {
    local deadline=$(( SECONDS + $1 ))
    shift
    while (( SECONDS < deadline )); do
        "$@" && return 0
        sleep 0.5
    done
    "$@"
}

# --- X window inspection ------------------------------------------------

# x_prop <wid> <property>: the property's value, or empty
x_prop() {
    xprop -id "$1" "$2" 2>/dev/null | sed -n 's/^[^=]*= //p' | head -1
}

# viewable windows (larger than 1x1), one "<wid> <pid> <title>" per line
visible_windows() {
    local wid
    for wid in $(xwininfo -root -tree 2>/dev/null | sed -n 's/^ *\(0x[0-9a-f]*\) .*/\1/p'); do
        xwininfo -id "$wid" 2>/dev/null | grep -q 'Map State: IsViewable' || continue
        local w h
        w="$(xwininfo -id "$wid" 2>/dev/null | sed -n 's/^  Width: //p')"
        h="$(xwininfo -id "$wid" 2>/dev/null | sed -n 's/^  Height: //p')"
        (( ${w:-0} > 1 && ${h:-0} > 1 )) || continue
        printf '%s %s %s\n' "$wid" "$(x_prop "$wid" _NET_WM_PID)" "$(x_prop "$wid" _NET_WM_NAME)"
    done
}

# The desktop's own first-run screen (Linux Mint's welcome window) would
# sit over the GUI and could take the keyboard. Close it by its title; the
# GUI's own windows are never touched.
dismiss_desktop_dialogs() {
    local want_pid="$1" wid pid title
    while read -r wid pid title; do
        [[ -n "$wid" ]] || continue
        [[ "$pid" == "$want_pid" ]] && continue
        case "$title" in
            *Welcome*|*Linux\ Mint*) wmctrl -i -c "$wid" ;;
        esac
    done < <(visible_windows)
}

# --- the run's session log, the driver's window into the run -------------

newest_profile_log() {
    ls -t "$SESSIONS"/*_profile-"$PROFILE".log 2>/dev/null | head -1
}

# wait_new_log <previous newest>: echoes the next session log, or fails
wait_new_log() {
    local deadline=$(( SECONDS + 30 )) now
    while (( SECONDS < deadline )); do
        now="$(newest_profile_log)"
        if [[ -n "$now" && "$now" != "$1" ]]; then
            echo "$now"
            return 0
        fi
        sleep 0.5
    done
    return 1
}

# wait_log_has <log> <fixed string> <seconds>
wait_log_has() {
    local deadline=$(( SECONDS + $3 ))
    while (( SECONDS < deadline )); do
        grep -qF -- "$2" "$1" 2>/dev/null && return 0
        sleep 0.5
    done
    grep -qF -- "$2" "$1" 2>/dev/null
}

no_run_process() { ! pgrep -f "[p]rofile_runner.py run $PROFILE" > /dev/null; }
no_step_process() { ! pgrep -f "[z]fs-send-receive" > /dev/null; }
no_unattended_marker() {
    ! find /run/zfsutilities /run/lock/zfsutilities -name '*.unattended' 2>/dev/null | grep -q .
}
no_profile_lock() {
    ! find /run/lock/zfsutilities/profiles -name "$PROFILE.lock" 2>/dev/null | grep -q .
}
nothing_sent() { ! zfs list -H -o name -r zfstest2 2>/dev/null | grep -q 'j29-src'; }

# newest_history_result: the product's own history for this profile, newest first
newest_history_result() {
    python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import backup_history
entries = backup_history.load_history()
print(entries[0]["result"] if entries else "none")
' "$TREE/python" 2>/dev/null
}

# --- mouse paths through the GUI -----------------------------------------
# Offsets are from the window's client corner (xwininfo's absolute
# upper-left), measured on the 1600x1000 desktop this session builds: the
# sidebar's Schedule entry, the first profile row's Name column (not the
# Active toggle, not the editable Comment cell), and the Actions panel's
# first button, Run Now.
SCHEDULE_DX=60
SCHEDULE_DY=172
ROW_DX=290
ROW_DY=161
RUNNOW_DX=931
RUNNOW_DY=71

window_corner() {
    local g
    g="$(xwininfo -id "$1" 2>/dev/null)"
    CORNER_X="$(sed -n 's/^  Absolute upper-left X: //p' <<< "$g")"
    CORNER_Y="$(sed -n 's/^  Absolute upper-left Y: //p' <<< "$g")"
}

click_at() {          # <dx> <dy>: one click at a window-relative point
    xdotool mousemove $(( CORNER_X + $1 )) $(( CORNER_Y + $2 )) click 1
}

goto_schedule() {
    window_corner "$MAIN"
    xdotool windowactivate --sync "$MAIN" 2>/dev/null
    sleep 1
    click_at "$SCHEDULE_DX" "$SCHEDULE_DY"
    sleep 2
}

select_profile_row() {
    window_corner "$MAIN"
    click_at "$ROW_DX" "$ROW_DY"
    sleep 2
}

click_run_now() {
    window_corner "$MAIN"
    click_at "$RUNNOW_DX" "$RUNNOW_DY"
}

# run_now: select the row, click Run Now, and echo the run's session log
# once it appears. Fails (printing nothing) when no run starts.
run_now() {
    local before
    select_profile_row
    before="$(newest_profile_log)"
    click_run_now
    wait_new_log "$before"
}

cleanup() {
    if [[ -n "${BLOCKER_PID:-}" ]]; then
        # End the holder's sleep, not the holder: it then runs off the end
        # of its script and its exit trap removes the lock.
        pkill -P "$BLOCKER_PID" > /dev/null 2>&1
        for _ in $(seq 1 20); do
            kill -0 "$BLOCKER_PID" 2>/dev/null || break
            sleep 0.5
        done
        kill "$BLOCKER_PID" > /dev/null 2>&1
    fi
    [[ -n "${GUI_PID:-}" ]] && kill "$GUI_PID" > /dev/null 2>&1
    [[ -n "${SESSION_PID:-}" ]] && kill "$SESSION_PID" > /dev/null 2>&1
    [[ -n "${XSERVER_PID:-}" ]] && kill "$XSERVER_PID" > /dev/null 2>&1
    return 0
}
trap cleanup EXIT

# --- Stage 1: dependencies, display, desktop session ---------------------

say "stage 1: desktop session"
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    xserver-xorg-core xserver-xorg-video-dummy \
    > "$J-apt-xorg.log" 2>&1 || true
if DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
        xdotool wmctrl x11-utils imagemagick dbus-x11 \
        > "$J-apt.log" 2>&1 && command -v Xorg > /dev/null; then
    result deps pass "Xorg (dummy driver) xdotool wmctrl x11-utils imagemagick dbus-x11 present"
else
    result deps fail "apt-get install failed — see j29-apt.log / j29-apt-xorg.log"
    exit 1
fi

# Xvfb is no use here: it publishes no monitor modes, and Muffin then finds
# no output to manage and never starts.
cat > "$J-xorg.conf" <<'XORG'
Section "ServerFlags"
    Option "AutoAddGPU" "off"
EndSection
Section "Device"
    Identifier "dummy"
    Driver "dummy"
    VideoRam 256000
EndSection
Section "Monitor"
    Identifier "m"
    HorizSync 5.0-1000.0
    VertRefresh 5.0-200.0
    Modeline "1600x1000" 121.75 1600 1696 1864 2128 1000 1003 1009 1046
EndSection
Section "Screen"
    Identifier "s"
    Device "dummy"
    Monitor "m"
    DefaultDepth 24
    SubSection "Display"
        Depth 24
        Modes "1600x1000"
    EndSubSection
EndSection
XORG
Xorg "$DISPLAY" -config "$J-xorg.conf" -noreset -nolisten tcp \
    > "$J-xorg.log" 2>&1 &
XSERVER_PID=$!
sleep 4
if ! xdpyinfo > /dev/null 2>&1; then
    result session fail "Xorg did not come up on $DISPLAY — see j29-xorg.log"
    exit 1
fi
xauth -f "$XAUTHORITY" add "$DISPLAY" . "$(mcookie)"
chmod 644 "$XAUTHORITY"
mkdir -p /run/user/1000
chown 1000:1000 /run/user/1000

if ! id itfadmin > /dev/null 2>&1; then
    result session fail "no desktop user 'itfadmin' in this guest"
    exit 1
fi
setsid su itfadmin -c "
    export DISPLAY='$DISPLAY' XAUTHORITY='$XAUTHORITY' XDG_RUNTIME_DIR=/run/user/1000
    exec dbus-run-session -- cinnamon-session
" > "$J-session.log" 2>&1 &
SESSION_PID=$!

# A cold Cinnamon start on a software-rendered VM takes well over a minute.
wm_name=""
for _ in $(seq 1 600); do
    wm_name="$(wmctrl -m 2>/dev/null | sed -n 's/^Name: //p')"
    [[ -n "$wm_name" ]] && break
    sleep 0.5
done
if [[ -z "$wm_name" ]]; then
    result session fail "no window manager appeared in 300s — see j29-session.log"
    exit 1
fi
result session pass "window manager: $wm_name"

if [[ "$wm_name" != *Muffin* ]]; then
    result desktop fail "window manager is not Muffin: $wm_name"
    exit 1
fi
mode=""
for _ in $(seq 1 60); do
    mode="$(grep -o 'Animations: [a-z]* ([a-z]* rendering[^)]*)' "$J-session.log" | head -1)"
    [[ -n "$mode" ]] && break
    sleep 1
done
if [[ -z "$mode" ]]; then
    result desktop fail "Cinnamon reported no rendering mode in j29-session.log"
    exit 1
fi
result desktop pass "Cinnamon session rendering: $mode"

# --- Stage 2: the user's configuration, the source dataset, the holder ---

say "stage 2: configuration and lock holder"
if [[ ! -x "$GUI" || ! -d "$TREE/python" ]]; then
    result config fail "no launcher at $GUI or no tree at $TREE"
    exit 1
fi
# The GUI's environment pins where the product reads its configuration:
# the Python side follows the state directory, the bash side the config
# file. A Run Now child inherits both.
export ZFSUTILITIES_STATE_DIR="$STATE"
export ZFSCONFIG_PATH="$STATE/config.json"
export ZFSUTILITIES_INPUT_HOLD_TIMEOUT="$HOLD_BOUND"
export ZFSUTILITIES_HEADLESS_LOCK_WAIT_SECONDS="$LOCK_WAIT"
export ZFSLOCK_WAIT_INTERVAL="$LOCK_INTERVAL"

cfgver="$(python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import config_migrations
print(config_migrations.CONFIG_VERSION)
' "$TREE/python")"
if [[ ! "$cfgver" =~ ^[0-9]+$ ]]; then
    result config fail "could not read the tree's CONFIG_VERSION"
    exit 1
fi
mkdir -p "$STATE/profiles"
cat > "$STATE/config.json" <<EOF
{
 "config_version": $cfgver,
 "pools": [
  {"name": "zfstest1", "offsite_candidate": false},
  {"name": "zfstest2", "offsite_candidate": false},
  {"name": "zfstest3", "offsite_candidate": true}
 ],
 "retention": {"default": []}
}
EOF
# profile_manager's own profile schema: one backup profile, a real
# (not dry-run) send/receive step, inactive so no cron line exists.
cat > "$STATE/profiles/$PROFILE.json" <<EOF
{
 "profile_name": "$PROFILE",
 "tab_type": "backup",
 "created_at": "2026-12-05T00:00:00",
 "config": {
  "variables": {"label": "dailybackup"},
  "pull_steps": [],
  "pull_steps_active": false,
  "send_receive_steps": [
   {"active": true, "source": "$SRC_DS", "dest": "zfstest2"}
  ],
  "post_steps": {"remove_snapfile": false, "run_retention": false},
  "pause_scrubs": false
 },
 "dry_run": false,
 "cron": {"minute": "0", "hour": "2", "day": "*", "month": "*", "weekday": "*", "condition": ""},
 "active": false,
 "comment": "j29: one send/receive step that meets a lock conflict"
}
EOF
zfs create "$SRC_DS" 2>/dev/null || true
echo j29 > "/$SRC_DS/payload"

# The product's own readers must see what the GUI will show. (The one-liner
# also prints the state-directory notice on stderr; only the answer counts.)
listed="$(python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import config_core, profile_manager
names = [p["profile_name"] for p in profile_manager.list_profiles()]
pools = [p["name"] for p in config_core.load_config().get("pools", [])]
print(names, pools)
' "$TREE/python" 2>/dev/null)"
case "$listed" in
    *"['$PROFILE']"*"['zfstest1', 'zfstest2', 'zfstest3']"*)
        result config pass "pools registered, profile listed: $listed" ;;
    *)
        result config fail "product does not see the staged configuration: $listed"
        exit 1 ;;
esac

cat > "$J-holder.sh" <<EOF
#!/bin/bash
source /usr/local/lib/zfsutilities/current/bin/bashinit
bashinit
source /usr/local/lib/zfsutilities/current/bin/zfslockmanager
zfslock_init
zfslock_acquire "$SRC_DS" w "j29 lock holder" || { echo "HOLDER-RC=\$?"; exit 1; }
echo "HOLDER-RC=0"
sleep 1100
EOF
setsid bash "$J-holder.sh" > "$J-holder.log" 2>&1 &
BLOCKER_PID=$!
if poll 15 grep -q 'HOLDER-RC=0' "$J-holder.log"; then
    result holder pass "a background job holds the lock of $SRC_DS"
else
    result holder fail "the lock holder did not start — see j29-holder.log"
    exit 1
fi

# --- Stage 3: the GUI ----------------------------------------------------

say "stage 3: GUI"
setsid dbus-run-session -- "$GUI" > "$J-gui.log" 2>&1 &
GUI_PID=$!

MAIN=""
for _ in $(seq 1 180); do
    MAIN="$(xdotool search --onlyvisible --name "^${MAIN_TITLE}\$" 2>/dev/null | head -1)"
    [[ -n "$MAIN" ]] && break
    sleep 0.5
done
if [[ -z "$MAIN" ]]; then
    result gui-start fail "main window did not appear in 90s — see j29-gui.log"
    shot no-main
    exit 1
fi
sleep 3
GUI_WPID="$(x_prop "$MAIN" _NET_WM_PID)"
if [[ ! "$GUI_WPID" =~ ^[0-9]+$ ]]; then
    result gui-start fail "main window reports no owning pid"
    exit 1
fi
GUI_PID="$GUI_WPID"
result gui-start pass "main window $MAIN owned by pid $GUI_PID"

# The desktop's own screens go first; what is left belongs to the GUI or
# the desktop's panels.
dismiss_desktop_dialogs "$GUI_PID"
sleep 2
dismiss_desktop_dialogs "$GUI_PID"
sleep 1
while read -r wid pid title; do
    say "window $wid pid=${pid:-?} title=${title:-?}"
done < <(visible_windows)
overlapping=""
while read -r wid pid title; do
    [[ "$pid" == "$GUI_PID" ]] && continue
    case "$title" in
        *Welcome*|*Linux\ Mint*) overlapping+="$wid($title) " ;;
    esac
done < <(visible_windows)
if [[ -z "$overlapping" ]]; then
    result desktop-clear pass "no desktop dialog is left over the GUI"
else
    result desktop-clear fail "desktop windows still open: $overlapping"
fi
shot 1-gui-start

# --- Navigation: the Schedule page, the profile row, Run Now -------------

goto_schedule
shot 2-schedule-page
if ! LOG_A="$(run_now)" ; then
    result run-now-start fail \
        "Run Now started no run from the click — see j29-shot-2-schedule-page.png"
    shot 3-no-run
    exit 1
fi
result run-now-start pass "Run Now started a run: $(basename "$LOG_A")"

# --- Leg 1: held and answered --------------------------------------------

if wait_log_has "$LOG_A" "Waiting on the operator" 60; then
    result held pass "the run holds a question (session log: Waiting on the operator)"
else
    result held fail "no question was held within 60s — see $(basename "$LOG_A")"
    shot 4-no-question
    exit 1
fi
sleep 1
shot 4-held
xdotool windowactivate --sync "$MAIN" 2>/dev/null
sleep 0.5
xdotool type --delay 60 "1 S"
sleep 0.7
shot 5-typed
xdotool key Return

if wait_log_has "$LOG_A" "Skipping dataset $SRC_DS (lock conflict on source)" 30 \
        && wait_log_has "$LOG_A" "Operator answered" 10 \
        && wait_log_has "$LOG_A" "# END: rc=0" 30 \
        && poll 30 no_run_process; then
    result held-and-answered pass \
        "typed 1 S skipped the dataset and the run finished: \
$(sed -n 's/.*\(VERB: Operator answered.*\)$/\1/p' "$LOG_A" | tail -1)"
else
    result held-and-answered fail \
        "the answer did not resolve the question — see $(basename "$LOG_A")"
fi
shot 6-answered
recorded="$(newest_history_result)"
if nothing_sent && no_unattended_marker && no_profile_lock \
        && [[ "$recorded" == success ]]; then
    result answered-clean pass \
        "nothing sent to zfstest2; no marker or profile lock left; history records success"
else
    result answered-clean fail "residue, or history says: $recorded"
fi

# --- Leg 2: unanswered ---------------------------------------------------

say "leg 2: unanswered"
if ! LOG_B="$(run_now)"; then
    result unanswered fail "Run Now started no second run"
    exit 1
fi
if ! wait_log_has "$LOG_B" "Waiting on the operator" 60; then
    result unanswered fail "no question was held on the second run — see $(basename "$LOG_B")"
    exit 1
fi
shot 7-unanswered-held
if wait_log_has "$LOG_B" "No answer within ${HOLD_BOUND}s; continuing unattended" \
        $(( HOLD_BOUND + 20 )) \
        && wait_log_has "$LOG_B" "waited ${LOCK_WAIT}s" $(( LOCK_WAIT + LOCK_INTERVAL + 20 )) \
        && wait_log_has "$LOG_B" "# END: rc=9" 30 \
        && poll 30 no_run_process; then
    result unanswered pass \
        "released at ${HOLD_BOUND}s, bounded headless wait, run ended rc 9"
else
    result unanswered fail "the unanswered run did not end as designed — see $(basename "$LOG_B")"
fi
shot 8-unanswered-done
recorded="$(newest_history_result)"
if nothing_sent && no_unattended_marker && no_profile_lock \
        && [[ "$recorded" == failed ]]; then
    result unanswered-clean pass \
        "nothing sent to zfstest2; marker gone with the lock; history records failure"
else
    result unanswered-clean fail "residue after the unanswered run (history says: $recorded)"
fi

# --- Leg 3: the GUI is killed while the question is held -----------------

say "leg 3: gui killed"
if ! LOG_C="$(run_now)"; then
    result gui-killed fail "Run Now started no third run"
    exit 1
fi
if ! wait_log_has "$LOG_C" "Waiting on the operator" 60; then
    result gui-killed fail "no question was held on the third run — see $(basename "$LOG_C")"
    exit 1
fi
shot 9-killed-held
kill -9 "$GUI_PID"
GUI_PID=""
# Every step is a session leader, so the kernel hangs it up with its
# terminal the moment the GUI's end closes. What is judged is the record:
# the run names it, writes its end, and leaves nothing behind.
if wait_log_has "$LOG_C" "The GUI that launched this run is gone" 30 \
        && wait_log_has "$LOG_C" "Step ended on hangup" 10 \
        && wait_log_has "$LOG_C" "# END: rc=9" 30 \
        && poll 30 no_run_process && no_step_process; then
    result gui-killed pass \
        "with the GUI gone the step was hung up; the run recorded it and ended rc 9; \
no process left"
else
    result gui-killed fail \
        "the run left no complete record after the GUI was killed — see $(basename "$LOG_C")"
fi
shot 10-after-kill
recorded="$(newest_history_result)"
if nothing_sent && no_unattended_marker && no_run_process && no_profile_lock \
        && [[ "$recorded" == failed ]]; then
    result killed-clean pass \
        "nothing sent; no marker; no profile lock; history records the run as failed"
else
    result killed-clean fail "residue after the GUI was killed (history says: $recorded)"
fi

say "done"
exit 0
