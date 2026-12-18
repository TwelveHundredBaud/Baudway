"""Stand-in: this is station_saver.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_saver get the same module.
It goes once nothing uses the old names."""
import sys

import station_saver

sys.modules[__name__] = station_saver
