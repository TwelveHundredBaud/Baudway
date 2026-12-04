// simplenet_module_vic20.asm - definitions for SimpleNet VIC-20 modules
// (KickAssembler). The VIC-20 counterpart of simplenet_module.asm: the same
// header, hooks and services, at the VIC-20 client's addresses. A VIC-20
// module starts with "SNV1" (a C64 one with "SNM1"): the server sends each
// machine only its own kind. These addresses must match
// client/simplenet_vic20.asm.
//
// ---------------------------------------------------------------------------
// Where a module can live (areas)
// ---------------------------------------------------------------------------
//   AREA_MAIN   $2800-$2FFF   2 KB   always (the client needs 16K)
//   AREA_BLK3   $6000-$7FFF   8 KB   with 24K or more
//   AREA_BLK5   $A000-$BFFF   8 KB   with the full 35K
//   AREA_LOW    $0400-$0FFF   3 KB   with the 3K expansion
// The client tells the server which it has (HELLO VIC20 PAL LOW BLK3 BLK5);
// a module for an area this VIC-20 doesn't have isn't sent. Use main if
// you can: every VIC-20 that runs SimpleNet has it.

.label AREA_MAIN        = $2800
.label AREA_MAIN_END    = $3000
.label AREA_BLK3        = $6000
.label AREA_BLK3_END    = $8000
.label AREA_BLK5        = $a000
.label AREA_BLK5_END    = $c000
.label AREA_LOW         = $0400
.label AREA_LOW_END     = $1000

// ---------------------------------------------------------------------------
// The header (at its load address)
// ---------------------------------------------------------------------------
//   +0   .byte $53,$4e,$56,$31  "SNV1"
//   +4   jmp init     once, after the visitor said Y to "Allow?"
//   +7   jmp stop     before it's removed (the visit ends, another module)
//   +10  jmp frame    every frame (60 a second) from the interrupt. Short!
//   +13  jmp key      A = key (PETSCII). Carry set: you used it; clear: the
//                     client has it. F1 and F2 never come here.
//   +16  jmp data     a 'D' block arrived: X/Y = its address, A = length
//                     (low byte). Once per reply, for the last block.
//   +19  jmp redraw   the client has just drawn the page (new text, after
//                     help, after "Allow?"): draw your things again.
//   +22  .word data_start, data_end   where the server may put data (0, 0: none)
//
// Rules: zero page $50-$5F is yours; don't touch the client's memory
// ($1201-$27FF, $3000-$5EFF) or the KERNAL's vectors; while MOD_COVERED is
// nonzero (help, "Allow?") don't draw.

.label ZP           = $50       // $50-$5F

// ---------------------------------------------------------------------------
// Services (jsr to these)
// ---------------------------------------------------------------------------
.label MOD_ACIA     = $1210     // (2 bytes) the modem's address ($9800 or $9C00)
.label MOD_COVERED  = $1212     // nonzero: help or "Allow?" is on the screen
.label MOD_VERSION  = $1213     // services version (1)
.label MOD_API      = $1214
.label ACIA_DRAIN   = MOD_API+0  // a received modem byte into the client's buffer
                                 // (for your own NMI handler); carry set if one
.label NMI_ON       = MOD_API+3  // X/Y = your NMI handler (ending with rti)
.label NMI_OFF      = MOD_API+6  // the NMI back to the client
.label REQUEST      = MOD_API+9  // X/Y = zero-terminated ASCII: "MOD text" to the
                                 // server (an app's module(ctx, text)), then its
                                 // reply. Only from your key code.
.label SFX          = MOD_API+12 // A/X = a sound effect (frames of: n, then n x
                                 // (register 0-4 = $900A-$900E, value); $FF ends)
.label REDRAW       = MOD_API+15 // redraw the page (doesn't call your redraw)

// ---------------------------------------------------------------------------
// The screen and the page layout (read only)
// ---------------------------------------------------------------------------
.label HIBASE       = $0288     // the screen's page ($10: $1000 with expansion RAM)
                                // colour RAM: $9400 for a screen at $1000
.label COLS         = 22
.label ROWS         = 23
.label LAYOUT       = $3000
.label L_BX         = LAYOUT+2  // text box: x, y, w, h (frame included)
.label L_BY         = LAYOUT+3
.label L_BW         = LAYOUT+4
.label L_BH         = LAYOUT+5
.label L_MW         = LAYOUT+11 // menu width (0: hidden, a full-screen page)

// Keys (PETSCII)
.label KEY_RETURN   = $0d
.label KEY_DOWN     = $11
.label KEY_UP       = $91
.label KEY_RIGHT    = $1d
.label KEY_LEFT     = $9d
.label KEY_DEL      = $14
.label KEY_F3       = $86
.label KEY_F5       = $87
.label KEY_F7       = $88
