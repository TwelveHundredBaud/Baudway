#!/bin/sh
# Runs a DOS door under DOSEMU2 for Baudway. In pages/35-games/15-doors/config.toml:
#
#   [[door]]
#   name    = "Legend of the Red Dragon"
#   type    = "dos"
#   mode    = "half"
#   folder  = "doors/dos"
#   command = ["sh", "run_dos_door.sh", "{node}", "{dropdir}", "LORD", "START.BAT {node}"]
#
# The door's files go in doors/dos/drive_x/LORD (X:\LORD inside DOS). Each
# node's DOOR.SYS and DORINFO1.DEF are copied to X:\NODES\NODEn, so set the
# door up (its own config program) to read them from there. ("{dos_dir}" in
# place of LORD is the door's dos_dir, or each member's own copy of it.)
#
# An ordinary DOS program (not a door, e.g. a text adventure): console = true
# in config.toml. Station then sets SN_CONSOLE=1 and this runs DOSEMU2 in
# its terminal mode: the program's screen and keyboard instead of COM1.
#
# Untested with real doors from here: check the three settings below against
# your DOSEMU2 version (see doors/dos/README.txt). Trying it by hand, put
# SN_DEBUG=1 in front: DOS stays open when the program ends, to read errors.
set -e
NODE="$1"; DROPDIR="$2"; DOOR="$3"; shift 3; START="$*"

DOSEMU="${DOSEMU:-dosemu}"                  # the DOSEMU2 program
FOSSIL='C:\dosemu\fossil.com'               # DOSEMU2's built-in FOSSIL driver
EXIT='C:\dosemu\exitemu.com'                # ends DOSEMU when the door is done

CONSOLE="${SN_CONSOLE:-0}"

HERE="$(cd "$(dirname "$0")" && pwd)"
DRIVE="$HERE/drive_x"
CDRIVE="${DOSEMU_C:-$HOME/.dosemu/drive_c}" # DOSEMU2's C:
# Two Baudway servers on one machine share DOSEMU2's C:, and both have a
# node 1: this server's files there carry a tag from its folder, so they
# never overwrite each other's (G<tag><node>.BAT: 8.3 up to node 999)
TAG=$(printf '%04d' $(( $(printf '%s' "$HERE" | cksum | cut -d' ' -f1) % 10000 )))
GO="G$TAG$NODE.BAT"

mkdir -p "$DRIVE/NODES/NODE$NODE" "$CDRIVE"
for f in DOOR.SYS DORINFO1.DEF; do          # (console programs don't need them)
    [ -f "$DROPDIR/$f" ] && cp "$DROPDIR/$f" "$DRIVE/NODES/NODE$NODE/"
done

# X: as DOS sees a Linux folder: linux\fs, then the Linux path as it is
# (forward slashes): linux\fs/home/baudway/Baudway/doors/dos/drive_x
XPATH="linux\\fs$DRIVE"
if [ "$CONSOLE" = "1" ]; then
    FOSSIL="rem (no FOSSIL: a console program)"
    CONF="$HERE/dosemu_console.conf"
    MODE="-t"                               # terminal mode: the DOS screen as text
else
    CONF="$HERE/dosemu.conf"
    MODE=""
fi
case "$START" in                            # (CALL only for a batch file; a
    *.BAT*|*.bat*) RUN="call $START" ;;     # program just runs)
    *) RUN="$START" ;;
esac
if [ "${SN_DEBUG:-0}" = "1" ]; then         # trying it by hand: DOS stays open at the
    EXIT="echo (SN_DEBUG: type exitemu to leave)"   # end, so errors can be read
fi
printf '@echo off\r\n%s\r\nlredir x: %s\r\nx:\r\ncd \\%s\r\n%s\r\n%s\r\n' \
    "$FOSSIL" "$XPATH" "$DOOR" "$RUN" "$EXIT" > "$CDRIVE/$GO"

# DOSEMU2 only lets lredir reach folders listed in $_lredir_paths: the base
# settings plus just drive_x, in a config for this node
RUNCONF="$CDRIVE/../station_${TAG}_node$NODE.conf"
{ cat "$CONF"; printf '\n$_lredir_paths = "%s"\n' "$DRIVE"; } > "$RUNCONF"

exec "$DOSEMU" $MODE -f "$RUNCONF" -E "$GO"
