"""Build a single offline HTML file from the host's synthetic replay."""
import argparse
import json
from pathlib import Path

from host import Store, UI, replay


def build(output):
    frames = []
    store = Store(":memory:", "replay")

    class RehearsalClock:
        def wait(self, seconds):
            frames.append({"duration_ms": round(1000 * seconds), "state": store.snapshot()})
            return False

    try:
        replay(store, RehearsalClock())
        frames.append({"duration_ms": 0, "state": store.snapshot()})
    finally:
        store.db.close()

    template = UI.read_text(encoding="utf-8")
    slot = "<!-- embedded-rehearsal -->"
    if template.count(slot) != 1:
        raise ValueError("Expected one rehearsal slot in index.html")
    payload = json.dumps(frames, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(template.replace(slot, '<script type="application/json" id="rehearsal-data">'
                                       + payload + "</script>"), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
