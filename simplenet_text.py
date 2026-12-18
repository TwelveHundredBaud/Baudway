"""Stand-in: this is station_text.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_text get the same module.
It goes once nothing uses the old names."""
import sys

import station_text

sys.modules[__name__] = station_text
