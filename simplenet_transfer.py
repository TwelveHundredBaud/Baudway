"""Stand-in: this is station_transfer.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_transfer get the same module.
It goes once nothing uses the old names."""
import sys

import station_transfer

sys.modules[__name__] = station_transfer
