"""Stand-in: this is station_apps.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_apps get the same module.
It goes once nothing uses the old names."""
import sys

import station_apps

sys.modules[__name__] = station_apps
