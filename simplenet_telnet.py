"""Stand-in: this is station_telnet.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_telnet get the same module.
It goes once nothing uses the old names."""
import sys

import station_telnet

sys.modules[__name__] = station_telnet
