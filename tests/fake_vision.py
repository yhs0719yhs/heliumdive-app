"""Plays heliumdive/local/vision_server.py: always finds the same place, without a model."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "heliumdive" / "local"))
import vision_server

mode = sys.argv[1] if len(sys.argv) > 1 else ""


class Finder:
    picture = ""

    def prepare(self, data):
        self.picture = str(len(data))
        return self.picture

    def find(self, what, picture="", data=None):
        if mode == "slow":
            time.sleep(3)
        if data is not None:
            picture = self.prepare(data)
        if picture != self.picture:
            raise vision_server.BadRequest("this picture is not prepared")
        return {"x": 104, "y": 175, "sure": 0.4 if mode == "unsure" else 0.93, "seconds": 0.1}


server = vision_server.Server(0)
print(json.dumps({"port": server.server_address[1]}), flush=True)
print("Loading weights: 100%", flush=True)
if mode == "broken":
    print(json.dumps({"ready": False, "error": "MemoryError: not enough"}), flush=True)
else:
    server.finder = Finder()
    print(json.dumps({"ready": True, "error": ""}), flush=True)
server.serve_forever()
