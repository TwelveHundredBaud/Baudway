"""Stand-in: this is station_modules.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_modules get the same module.
It goes once nothing uses the old names."""
import sys

import station_modules

sys.modules[__name__] = station_modules
