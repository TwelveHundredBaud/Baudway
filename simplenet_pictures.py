"""Stand-in: this is station_pictures.py now (SimpleNet is Baudway Station).
Pages that still import simplenet_pictures get the same module.
It goes once nothing uses the old names."""
import sys

import station_pictures

sys.modules[__name__] = station_pictures
