// overlay.asm - what the overlay example's core and its overlays share
// (#import it). Not built by itself.
//
// The slot: memory inside the core module's area where the server swaps in
// one overlay at a time (ctx.module_overlay). Every overlay starts with
// three jumps, so the core can call it without knowing which one it is:
.label SLOT     = $9000         // overlays are built for here
.label SLOT_END = $a000         // (the end of the high area)
.label OV_FRAME  = SLOT+0       // every frame, while it's ready
.label OV_START  = SLOT+3       // once, when it has arrived (from the data hook)
.label OV_REDRAW = SLOT+6       // when the client has drawn the page again
.label OV_STOP   = SLOT+9       // before the next one replaces it, or the core stops
