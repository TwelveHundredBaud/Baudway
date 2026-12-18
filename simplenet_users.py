"""Stand-in: this is station_users.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_users get the same module.
It goes once nothing uses the old names."""
import sys

import station_users

sys.modules[__name__] = station_users
