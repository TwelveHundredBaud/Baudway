Baudway Commuter
=================

Pick the one for where your modem cartridge sits:

  commuter-c64-de00.prg    C64, modem at $DE00 (SwiftLink-style cartridges,
                            and VICE)
  commuter-c64-df00.prg    C64, modem at $DF00 (e.g. a Turbo232 set to $DF00)
  commuter-c64-df80.prg    C64, modem at $DF80
  commuter-vic20-9800.prg  VIC-20, modem in I/O 2 ($9800)
  commuter-vic20-9c00.prg  VIC-20, modem in I/O 3 ($9C00)
  commuter-vic40-9800.prg  VIC-20 with 40 columns (experimental), I/O 2
  commuter-vic40-9c00.prg  VIC-20 with 40 columns (experimental), I/O 3

The same files are on commuter-c64.d64 and commuter-vic20.d64, for a real
floppy, an SD2IEC, or an emulator.

Load it with LOAD"COMMUTER DE00",8 (or whichever) and RUN. The connect screen
starts with this server's address; you can type another one.

The VIC-20 clients need at least 16K of expansion RAM (blocks 1 and 2); with
more, the 22-column one can also run more of the modules pages use. The
40-column one draws its text into a bitmap: slower, and colours can clash.

An Ultimate 64 / 1541 Ultimate's modem works with any C64 build: set its
ACIA address to match the one you chose, and its interrupt to NMI.

VICE
----
Use commuter-c64-de00.prg (or the C64 disk). In VICE, turn on the ACIA
cartridge at $DE00 in SwiftLink mode, on the NMI, at 38400 baud. The client
dials with ATDT host:port and waits for CONNECT, so VICE's RS232 device has
to go through a modem emulator such as tcpser, which answers the AT commands
and makes the connection. The menus differ between VICE versions, so look
for the RS232 / ACIA settings.
