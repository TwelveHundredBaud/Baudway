"""Stand-in: this is station_doors.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_doors get the same module.
It goes once nothing uses the old names."""
import sys

import station_doors

sys.modules[__name__] = station_doors
