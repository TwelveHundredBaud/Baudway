SimpleNet clients
=================

Pick the one for where your modem cartridge sits:

  simplenet-c64-de00.prg    C64, modem at $DE00 (SwiftLink-style cartridges,
                            and VICE)
  simplenet-c64-df00.prg    C64, modem at $DF00 (e.g. a Turbo232 set to $DF00)
  simplenet-c64-df80.prg    C64, modem at $DF80
  simplenet-vic20-9800.prg  VIC-20, modem in I/O 2 ($9800)
  simplenet-vic20-9c00.prg  VIC-20, modem in I/O 3 ($9C00)

The same files are on simplenet-c64.d64 and simplenet-vic20.d64, for a real
floppy, an SD2IEC, or an emulator.

Load it with LOAD"SIMPLENET DE00",8 (or whichever) and RUN. The connect screen
starts with this server's address; you can type another one.

The VIC-20 client needs at least 16K of expansion RAM (blocks 1 and 2); with
more, it can also run more of the modules pages use.

An Ultimate 64 / 1541 Ultimate's modem works with any C64 build: set its
ACIA address to match the one you chose, and its interrupt to NMI.

VICE
----
Use simplenet-c64-de00.prg (or the C64 disk). In VICE, turn on the ACIA
cartridge at $DE00 in SwiftLink mode, on the NMI, at 38400 baud. The client
dials with ATDT host:port and waits for CONNECT, so VICE's RS232 device has
to go through a modem emulator such as tcpser, which answers the AT commands
and makes the connection. The menus differ between VICE versions, so look
for the RS232 / ACIA settings.
