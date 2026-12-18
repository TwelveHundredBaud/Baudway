"""Stand-in: this is station_social.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_social get the same module.
It goes once nothing uses the old names."""
import sys

import station_social

sys.modules[__name__] = station_social
