#!/bin/bash
# j28 guest driver: the modal darkening sheet under a real Cinnamon session.
#
# Runs as root in the guest. Starts a private Xorg server (the dummy video
# driver) with a genuine cinnamon-session on it — Muffin window manager +
# compositor, the desktop the product is used on — and launches the installed GUI as root on that
# display, opens the Help > About modal through the GUI's own menubar, and
# checks the modal's behavior from OUTSIDE the process, the way a user
# experiences it: which X windows the GUI owns, whether the dialog takes
# keyboard and mouse, whether anything follows the user to another
# workspace, whether anything is left behind, and whether the GUI can be
# closed at all.
#
# Every wait is bounded. Every verdict is one line on stdout:
#     RESULT <tab> <name> <tab> pass|fail <tab> <detail>
# The journey maps the lines to its steps. Exit status is 0 when the driver
# ran to the end (verdicts may still be fail), 1 when it could not start.
set -u

export DISPLAY=":94"
export XAUTHORITY="/root/j28.Xauthority"
J=/root/j28
GUI=/usr/local/lib/zfsutilities/current/bin/zfsutilities-gui
MAIN_TITLE="ZFS Utilities"
DLG_MATCH="About"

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

# viewable windows (larger than 1x1) that belong to process $1:
# one "<wid> <title>" per line
proc_windows() {
    local want="$1" wid pid
    for wid in $(xwininfo -root -tree 2>/dev/null | sed -n 's/^ *\(0x[0-9a-f]*\) .*/\1/p'); do
        pid="$(x_prop "$wid" _NET_WM_PID)"
        [[ "$pid" == "$want" ]] || continue
        xwininfo -id "$wid" 2>/dev/null | grep -q 'Map State: IsViewable' || continue
        local w h
        w="$(xwininfo -id "$wid" 2>/dev/null | sed -n 's/^  Width: //p')"
        h="$(xwininfo -id "$wid" 2>/dev/null | sed -n 's/^  Height: //p')"
        (( ${w:-0} > 1 && ${h:-0} > 1 )) || continue
        printf '%s %s\n' "$wid" "$(x_prop "$wid" _NET_WM_NAME)"
    done
}

window_by_title() {   # <pid> <substring>: the wid, or empty
    local line
    while read -r line; do
        [[ "$line" == *"$2"* ]] && { echo "${line%% *}"; return 0; }
    done < <(proc_windows "$1")
    return 1
}

# The menubar's items sit at fixed offsets from the window's top-left corner
# (File, View, Settings, Help — Help last; About is the menu's last item).
# Opened by mouse, the way a user does; verified by the dialog's title.
HELP_DX=167
HELP_DY=14
ABOUT_DX=195
ABOUT_DY=102

open_modal() {        # mouse path through the menubar: Help > About
    local g x y
    g="$(xwininfo -id "$1" 2>/dev/null)"
    x="$(sed -n 's/^  Absolute upper-left X: //p' <<< "$g")"
    y="$(sed -n 's/^  Absolute upper-left Y: //p' <<< "$g")"
    xdotool windowactivate --sync "$1" 2>/dev/null
    sleep 1
    xdotool mousemove $(( x + HELP_DX )) $(( y + HELP_DY )) click 1
    sleep 1
    xdotool mousemove $(( x + ABOUT_DX )) $(( y + ABOUT_DY )) click 1
}

cleanup() {
    [[ -n "${GUI_PID:-}" ]] && kill "$GUI_PID" > /dev/null 2>&1
    [[ -n "${SESSION_PID:-}" ]] && kill "$SESSION_PID" > /dev/null 2>&1
    [[ -n "${XSERVER_PID:-}" ]] && kill "$XSERVER_PID" > /dev/null 2>&1
    return 0
}
trap cleanup EXIT

# --- Stage 1: dependencies, display, desktop session ---------------------

say "stage 1: desktop session"
# The X server pieces are separate from the tools: the desktop baseline
# already carries them, and their absence must not block the tools.
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    xserver-xorg-core xserver-xorg-video-dummy \
    > "$J-apt-xorg.log" 2>&1 || true
if DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
        xdotool wmctrl x11-utils imagemagick dbus-x11 \
        > "$J-apt.log" 2>&1 && command -v Xorg > /dev/null; then
    result deps pass "Xorg (dummy driver) xdotool wmctrl x11-utils imagemagick dbus-x11 present"
else
    result deps fail "apt-get install failed — see j28-apt.log / j28-apt-xorg.log"
    exit 1
fi

# Xvfb is no use here: it publishes no monitor modes, and Muffin then finds
# no output to manage ("Invalid mode ... for monitor") and never starts.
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
    result session fail "Xorg did not come up on $DISPLAY — see j28-xorg.log"
    exit 1
fi
xauth -f "$XAUTHORITY" add "$DISPLAY" . "$(mcookie)"
chmod 644 "$XAUTHORITY"
mkdir -p /run/user/1000
chown 1000:1000 /run/user/1000

# The template's desktop user; the password is never recorded, and none is
# needed — root starts the session on its behalf.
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
    result session fail "no window manager appeared in 300s — see j28-session.log"
    exit 1
fi
result session pass "window manager: $wm_name"

# The desktop under judgment must be Cinnamon's own. Cinnamon 6 composites
# as part of its rendering and does NOT publish the _NET_WM_CM_S0
# selection (a real 6.6 desktop leaves it unset too), so the evidence is
# its session log's rendering-mode line.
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
    result desktop fail "Cinnamon reported no rendering mode in j28-session.log"
    exit 1
fi
result desktop pass "Cinnamon session rendering: $mode"

# --- Stage 2: the GUI ----------------------------------------------------

say "stage 2: GUI"
if [[ ! -x "$GUI" ]]; then
    result gui-start fail "no launcher at $GUI"
    exit 1
fi
setsid dbus-run-session -- "$GUI" > "$J-gui.log" 2>&1 &
GUI_PID=$!

MAIN=""
for _ in $(seq 1 180); do
    MAIN="$(xdotool search --onlyvisible --name "^${MAIN_TITLE}\$" 2>/dev/null | head -1)"
    [[ -n "$MAIN" ]] && break
    sleep 0.5
done
if [[ -z "$MAIN" ]]; then
    result gui-start fail "main window did not appear in 90s — see j28-gui.log"
    shot no-main
    exit 1
fi
sleep 3
GUI_WPID="$(x_prop "$MAIN" _NET_WM_PID)"
if [[ ! "$GUI_WPID" =~ ^[0-9]+$ ]]; then
    result gui-start fail "main window reports no owning pid"
    exit 1
fi
# The launcher may re-exec; the window's owner is the GUI from here on.
GUI_PID="$GUI_WPID"
result gui-start pass "main window $MAIN owned by pid $GUI_PID"
shot 1-before

# --- Stage 3: open the modal --------------------------------------------

open_modal "$MAIN"
DLG=""
for _ in $(seq 1 40); do
    DLG="$(window_by_title "$GUI_PID" "$DLG_MATCH")"
    [[ -n "$DLG" ]] && break
    sleep 0.5
done
if [[ -z "$DLG" ]]; then
    result modal-opened fail "no '$DLG_MATCH' dialog in 20s after Help > About"
    shot no-dialog
    exit 1
fi
result modal-opened pass "dialog $DLG open: $(x_prop "$DLG" _NET_WM_NAME)"
sleep 2

# --- Check 1: the GUI owns no window beyond main + dialog ---------------

mapfile -t OWNED < <(proc_windows "$GUI_PID")
if (( ${#OWNED[@]} == 2 )); then
    result no-extra-window pass "GUI owns exactly its main window and the dialog"
else
    result no-extra-window fail \
        "GUI owns ${#OWNED[@]} viewable windows: $(printf '%s; ' "${OWNED[@]}")"
fi
shot 2-modal

# --- Check 2: the dialog takes keyboard ---------------------------------

# XTEST to the focused window: a key sent with --window is an XSendEvent
# keystroke, which GTK ignores.
xdotool windowactivate --sync "$DLG"
sleep 1
xdotool key Escape
if poll 10 bash -c \
        "[[ -z \"\$(xdotool search --onlyvisible --name '.*${DLG_MATCH}.*' 2>/dev/null)\" ]]"; then
    result dialog-keyboard pass "Escape closed the dialog"
else
    result dialog-keyboard fail "dialog still open 10s after Escape"
fi
sleep 1

open_modal "$MAIN"
DLG=""
for _ in $(seq 1 40); do
    DLG="$(window_by_title "$GUI_PID" "$DLG_MATCH")"
    [[ -n "$DLG" ]] && break
    sleep 0.5
done
if [[ -z "$DLG" ]]; then
    result modal-reopened fail "dialog did not reopen"
    exit 1
fi
result modal-reopened pass "dialog reopened"
sleep 2

# --- Check 3: another workspace -----------------------------------------

NDesk="$(wmctrl -d 2>/dev/null | wc -l)"
if (( NDesk < 2 )); then
    wmctrl -n 2
    sleep 2
    NDesk="$(wmctrl -d 2>/dev/null | wc -l)"
fi
if (( NDesk < 2 )); then
    result workspace fail "desktop has one workspace and refused a second"
else
    wmctrl -s 1
    sleep 3
    sticky=""
    while read -r wid title; do
        desk="$(x_prop "$wid" _NET_WM_DESKTOP)"
        # A window that follows the user everywhere is what went wrong.
        [[ -z "$desk" || "$desk" == "4294967295" || "$desk" == "0xffffffff" ]] \
            && sticky+="$wid($title) "
    done < <(proc_windows "$GUI_PID")
    shot 3-other-workspace
    wmctrl -s 0
    sleep 3
    if [[ -z "$sticky" ]]; then
        result workspace pass "no GUI window followed to workspace 2"
    else
        result workspace fail "GUI windows present on workspace 2: $sticky"
    fi
fi

# --- Check 4: the dialog takes mouse ------------------------------------

geom="$(xwininfo -id "$DLG" 2>/dev/null)"
gx="$(sed -n 's/^  Absolute upper-left X: //p' <<< "$geom")"
gy="$(sed -n 's/^  Absolute upper-left Y: //p' <<< "$geom")"
gw="$(sed -n 's/^  Width: //p' <<< "$geom")"
gh="$(sed -n 's/^  Height: //p' <<< "$geom")"
# The About dialog's Close button sits at the bottom right; try the two
# points that cover the theme's margins.
closed=1
for off in "50 25" "40 18"; do
    read -r dx dy <<< "$off"
    xdotool mousemove $(( gx + gw - dx )) $(( gy + gh - dy )) click 1
    if poll 5 bash -c "! xdotool search --onlyvisible --name '.*${DLG_MATCH}.*' | grep -q ."; then
        closed=0
        break
    fi
done
if (( closed == 0 )); then
    result dialog-mouse pass "a mouse click on Close closed the dialog"
else
    result dialog-mouse fail "dialog still open after two clicks on its Close button"
    xdotool windowactivate --sync "$DLG"
    xdotool key Escape
    sleep 1
fi
sleep 1

# --- Check 5: the main window takes mouse (its menubar opens a menu) ----

mg="$(xwininfo -id "$MAIN" 2>/dev/null)"
mx="$(sed -n 's/^  Absolute upper-left X: //p' <<< "$mg")"
my="$(sed -n 's/^  Absolute upper-left Y: //p' <<< "$mg")"
menu_opened=1
# One click on the Help title, at the menubar's known offset; the open
# menu is one more viewable window owned by the GUI.
xdotool mousemove $(( mx + HELP_DX )) $(( my + HELP_DY )) click 1
sleep 2
n="$(proc_windows "$GUI_PID" | wc -l)"
(( n > 1 )) && menu_opened=0
xdotool key Escape
sleep 1
if (( menu_opened == 0 )); then
    result main-mouse pass "a mouse click on the Help title opened its menu"
else
    result main-mouse fail "a mouse click on the Help title opened no menu"
fi

# --- Check 6: nothing left behind ---------------------------------------

sleep 2
mapfile -t LEFT < <(proc_windows "$GUI_PID")
if (( ${#LEFT[@]} == 1 )) && [[ "${LEFT[0]}" == *"$MAIN_TITLE"* ]]; then
    result clean-state pass "only the main window remains"
else
    result clean-state fail "GUI owns ${#LEFT[@]} viewable windows: $(printf '%s; ' "${LEFT[@]}")"
fi
shot 4-after

# --- Check 7: the GUI can be closed -------------------------------------

wmctrl -i -c "$MAIN"
if poll 30 bash -c "! kill -0 $GUI_PID 2>/dev/null"; then
    result terminate pass "GUI exited within 30s of the window close request"
else
    result terminate fail "GUI pid $GUI_PID still alive 30s after the close request"
fi
say "done"
exit 0
