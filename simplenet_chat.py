"""Stand-in: this is station_chat.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_chat get the same module.
It goes once nothing uses the old names."""
import sys

import station_chat

sys.modules[__name__] = station_chat
