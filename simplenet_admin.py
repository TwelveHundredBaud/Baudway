"""Stand-in: this is station_admin.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_admin get the same module.
It goes once nothing uses the old names."""
import sys

import station_admin

sys.modules[__name__] = station_admin
