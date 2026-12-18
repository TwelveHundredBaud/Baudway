#!/bin/sh
# Builds Baudway Commuter (every client) for a release, into the release folder:
#   C64:    modem at $DE00 (SwiftLink-style, and VICE), $DF00, $DF80
#   VIC-20: modem at $9800 (I/O 2) and $9C00 (I/O 3), 22 and 40 columns
# plus commuter-c64.d64 and commuter-vic20.d64 holding them, and a readme.
#
# Run it from anywhere:  sh tools/build_clients.sh
# Needs Java, KickAssembler, and c1541 (it comes with VICE) for the disks.

# ---- Settings -------------------------------------------------------------
# The address the connect screen starts with (people can still type another).
# Use your public address here, never a local one like 192.168.x.x.
SERVER="bbs.example.com:6400"
# Where KickAss.jar is
KICKASS="$HOME/c64/KickAssembler/KickAss.jar"
# c1541 from VICE
C1541="c1541"
# ---------------------------------------------------------------------------

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/client"
OUT="$ROOT/release"

if [ "$SERVER" = "bbs.example.com:6400" ]; then
    echo "Set SERVER at the top of this script to your server's public address first."
    exit 1
fi
if [ ! -f "$KICKASS" ]; then
    echo "KickAss.jar isn't at $KICKASS: set KICKASS at the top of this script."
    exit 1
fi
mkdir -p "$OUT"
rm -f "$OUT"/commuter-*.prg "$OUT"/commuter-*.d64 "$OUT"/simplenet-*.prg "$OUT"/simplenet-*.d64

build() {   # build OUTPUT SOURCE [DEFINE]
    echo "  $1"
    if ! java -jar "$KICKASS" "$SRC/$2" ${3:+-define $3} ":server=$SERVER" -o "$OUT/$1" \
            > "$OUT/build.log" 2>&1; then
        echo "  KickAssembler stopped on $1:"
        cat "$OUT/build.log"
        exit 1
    fi
    rm -f "$OUT/build.log"
}

echo "Building the clients for $SERVER ..."
build commuter-c64-de00.prg   commuter_c64.asm ACIA_DE00
build commuter-c64-df00.prg   commuter_c64.asm ACIA_DF00
build commuter-c64-df80.prg   commuter_c64.asm
build commuter-vic20-9800.prg commuter_vic20.asm
build commuter-vic20-9c00.prg commuter_vic20.asm  ACIA_9C00
build commuter-vic40-9800.prg commuter_vic40.asm
build commuter-vic40-9c00.prg commuter_vic40.asm  ACIA_9C00

cp "$SRC/release_readme.txt" "$OUT/README.txt"

echo "Making the disk images ..."
if "$C1541" -format "commuter c64,bw" d64 "$OUT/commuter-c64.d64" \
        -write "$OUT/commuter-c64-de00.prg" "commuter de00" \
        -write "$OUT/commuter-c64-df00.prg" "commuter df00" \
        -write "$OUT/commuter-c64-df80.prg" "commuter df80" > /dev/null &&
   "$C1541" -format "commuter vic20,bw" d64 "$OUT/commuter-vic20.d64" \
        -write "$OUT/commuter-vic20-9800.prg" "commuter 9800" \
        -write "$OUT/commuter-vic20-9c00.prg" "commuter 9c00" \
        -write "$OUT/commuter-vic40-9800.prg" "commuter40 9800" \
        -write "$OUT/commuter-vic40-9c00.prg" "commuter40 9c00" > /dev/null; then
    echo
    echo "Done: the release folder has the .prg files, two .d64 disks and README.txt."
else
    echo
    echo "The .prg files are built, but c1541 didn't run, so there are no disk images."
    echo "Install VICE, or set C1541 at the top of this script."
    exit 1
fi
