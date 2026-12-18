"""Stand-in: this is station_gfx.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_gfx get the same module.
It goes once nothing uses the old names."""
import sys

import station_gfx

sys.modules[__name__] = station_gfx
