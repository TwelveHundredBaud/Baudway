"""Stand-in: this is station_notify.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_notify get the same module.
It goes once nothing uses the old names."""
import sys

import station_notify

sys.modules[__name__] = station_notify
