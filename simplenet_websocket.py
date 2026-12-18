"""Stand-in: this is station_websocket.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_websocket get the same module.
It goes once nothing uses the old names."""
import sys

import station_websocket

sys.modules[__name__] = station_websocket
