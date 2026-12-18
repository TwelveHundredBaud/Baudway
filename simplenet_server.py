"""Stand-in: the server is station_server.py now (SimpleNet is Baudway
Station). This file only keeps old service files and scripts that run
simplenet_server.py working. It goes once nothing uses the old name."""
import runpy
import sys

if __name__ == "__main__":
    runpy.run_module("station_server", run_name="__main__", alter_sys=True)
else:
    import station_server
    sys.modules[__name__] = station_server
