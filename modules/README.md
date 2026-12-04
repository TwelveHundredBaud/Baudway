# SimpleNet modules

Machine-code add-ons that a SimpleNet page sends to the C64 client. The full
guide is [docs/modules.md](../docs/modules.md).

```
modules/
    simplenet_module.asm     definitions every module imports (don't edit)
    template/                a module to copy: start here
    sampleplayer/            plays sampled sounds (used by pages/48-examples/48-samples)
    boardedit/               the message boards' editor (pages/30-communication/15-boards)
    wide80/                  an 80-column screen for door games (pages/35-games/15-doors)
    simplenet_module_vic20.asm  the same for VIC-20 modules ("SNV1")
    vicdoor/                 the door window for the VIC-20 (pages/35-games/15-doors)
```

## The folder rule

Every module gets its own folder here, holding its source (and anything else
it needs). Its source imports the shared definitions one level up:

```
#import "../simplenet_module.asm"
```

`simplenet_module.asm` holds the addresses modules use (memory areas, client
services, screen, zero page) and the rules. It must match the client, so it
only changes when the client does.

## Making a module

1. Copy `template/` to a new folder, e.g. `mymodule/`, and rename
   `template.asm` to `mymodule.asm`.
2. Pick its memory area (`* = AREA_LOW`, `AREA_HIGH`, `AREA_VIC`,
   `AREA_PICTURE`, `AREA_BACKGROUND` or `AREA_MENU`) and write the code.
3. Build it straight into `pages/_shared/modules` (or a page folder):

   ```
   cd modules/mymodule
   java -jar KickAss.jar mymodule.asm -o ../../pages/_shared/modules/mymodule.prg
   ```

4. Add it to a page's `page.toml`:

   ```toml
   [module]
   file = "mymodule.prg"
   ```

## The modules

| Module | Area | What it does |
|---|---|---|
| `template` | low ($0400) | A pulsing dot in the top-right corner; C changes its colour. Shows every hook. |
| `sampleplayer` | picture ($5800) | Keys 1-9 play the page's WAV files, 0 stops, with a level meter. Built copy: `pages/_shared/modules/sampleplayer.prg`. |
