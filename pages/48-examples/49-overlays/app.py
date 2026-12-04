"""Overlays: the example of a module that swaps code in and out.

The module (modules/overlays/core.asm) keeps a slot in its memory. When you
press 1 or 2 it asks for that overlay (its REQUEST service sends
"MOD LOAD 1"); module() below answers with ctx.module_overlay(), which sends
the .prg into the slot. A game can work like this to be bigger than its
memory: the combat code in the slot while you fight, the map code while
you walk.
"""
OVERLAYS = {"LOAD 1": ("overlay1.prg", "The border changes colour."),
            "LOAD 2": ("overlay2.prg", "A character spins in the top-right corner.")}
TEXT = ("OVERLAYS\n\nThis page's module has a slot that holds one small program "
        "at a time. Press 1 or 2: it asks the server for that one, and it's "
        "swapped in.\n\n")


def enter(ctx):
    ctx.show(TEXT + "1  the border program\n2  the spinner program")


def module(ctx, text):
    name, what = OVERLAYS.get(text.strip().upper(), (None, None))
    if name:
        ctx.module_overlay(name)
        ctx.show(TEXT + f"Now in the slot: {name}\n{what}\n\nPress 1 or 2 to swap.")
    else:
        enter(ctx)


def key(ctx, k):
    if ctx.module_allowed is False:
        return ctx.show(TEXT + "(The module wasn't allowed this visit, so there's "
                        "nothing to swap.)")
    enter(ctx)
