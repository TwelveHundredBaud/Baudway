DOS doors for SimpleNet (Linux servers)
=======================================

SimpleNet runs DOS door games inside DOSEMU2. The door talks to COM1
through DOSEMU2's FOSSIL driver, and COM1 is wired to the terminal SimpleNet
shows on the C64.

1. Install DOSEMU2 (Debian/Ubuntu: the dosemu2 package from its PPA or
   your distribution; it brings FreeDOS). Run "dosemu" once as the
   SimpleNet account so it sets up ~/.dosemu.

2. Put each door in its own folder under drive_x here: drive_x/LORD for
   Legend of the Red Dragon. Inside DOS that is X:\LORD.

3. Set the door up with its own setup program (run it in dosemu yourself):
   - dropfile: DOOR.SYS (or DORINFO1.DEF) in X:\NODES\NODE1 for node 1,
     X:\NODES\NODE2 for node 2, and so on (as many as "nodes" in
     pages/35-games/15-doors/config.toml);
   - FOSSIL: yes, COM1;
   - ANSI colour.

4. Add the door: a file of its own in pages/35-games/15-doors/doors/, e.g. lord.toml
   (copy _template.toml there):

   name    = "Legend of the Red Dragon"
   shortname = "LorD"
   genre   = "RPG"
   type    = "dos"
   mode    = "half"          # most DOS doors draw 80x25 screens
   folder  = "doors/dos"
   command = ["sh", "run_dos_door.sh", "{node}", "{dropdir}", "LORD", "START.BAT {node}"]

   The last two are the door's folder under drive_x and the command that
   starts it (most doors take the node number).

If the door doesn't start, run the same command yourself in a terminal as
the SimpleNet account (with SN_DEBUG=1 in front, DOS stays open when the
program ends, so you can read any error; type exitemu to leave):
   SN_DEBUG=1 sh doors/dos/run_dos_door.sh 1 doors/nodes/node1 LORD "START.BAT 1"
   (for a console program: SN_DEBUG=1 SN_CONSOLE=1 sh ... HUMBUG HUMBUG.EXE)
(after visiting the door once, so node1 has dropfiles). Things that differ
between DOSEMU2 versions are set at the top of run_dos_door.sh: where
fossil.com and exitemu.com are, and the lredir path form. Some doors want
SHELL_LOADHIGH_DEFAULT=0 in the environment (TradeWars 2002) to find the
FOSSIL driver.

80 columns: "half" mode shows the left or right half of the door's screen
(F3 flips it, F6 shows the top or bottom); the view follows the cursor
after each key. With wide80.prg built (modules/wide80), members can turn
on the wide screen (W on the game's screen) and see all 80 columns.

Ordinary DOS programs (not doors)
---------------------------------
A text adventure or other DOS program that uses the screen and keyboard
(not a COM port) runs in DOSEMU2's terminal mode instead. Humbug comes with
SimpleNet as the example (drive_x/HUMBUG): a text adventure by Graham
Cluley (https://grahamcluley.com/), shareware until May 1997, when he placed
it in the public domain (see HUMBUG.DOC). Its entry
(pages/35-games/15-doors/doors/humbug.toml):

   name    = "Humbug"
   genre   = "Adventure"
   type    = "dos"
   console = true            # its screen, not COM1 (no FOSSIL, no dropfile)
   copy    = true            # each member gets their own copy (saved games)
   mode    = "half"
   folder  = "doors/dos"
   dos_dir = "HUMBUG"        # drive_x/HUMBUG
   command = ["sh", "run_dos_door.sh", "{node}", "{dropdir}", "{dos_dir}", "HUMBUG.EXE"]

With copy = true the first game makes drive_x/COPIES/U<account number>/HUMBUG
for that member, and {dos_dir} points there. dosemu_console.conf has the
settings for this mode.

The example multiplayer door: Usurper
-------------------------------------
Usurper 0.20e comes with SimpleNet (drive_x/USURPER): a multiplayer fantasy
door by Jakob Dangarden (JAS Software), released under the GNU General
Public License, version 2 or later. COPYING is its licence; source/ holds
its release archive, with the source inside (also at
https://github.com/rickparrish/Usurper). It has violence, drugs and adult
themes; its editor's configuration can turn the rough parts off.

Its entry is pages/35-games/15-doors/doors/usurper.toml: a FOSSIL door that
everyone shares (no copy), reading DOOR.SYS from X:\NODES\NODEn:

   command = ["sh", "run_dos_door.sh", "{node}", "{dropdir}", "{dos_dir}", 'USURPER.EXE /PX:\NODES\NODE{node}']

USURP.CTL is already set up for SimpleNet (BBSTYPE DOORSYS, XFOSSIL). Before
anyone plays, make its data once, as the SimpleNet account: run its editor
and choose RESET GAME (then CONFIGURATION, to look through its settings):

   SN_CONSOLE=1 SN_DEBUG=1 sh run_dos_door.sh 1 /tmp USURPER EDITOR.EXE

(type exitemu afterwards). That makes drive_x/USURPER/DATA, which holds the
game: players, news, mail. It stays out of git. Usurper runs its daily
maintenance itself when it's due.
