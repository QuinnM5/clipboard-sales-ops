"""Pull every account and contact into out/. Never touches raw/ (the frozen baseline)."""
import json
import os

import config
import crm_read


def main():
    os.makedirs(config.OUT_DIR, exist_ok=True)
    s = crm_read._session()
    for kind in ("accounts", "contacts"):
        rows = crm_read.get_all(kind, s)
        path = os.path.join(config.OUT_DIR, f"crm_{kind}.json")
        json.dump(rows, open(path, "w"), indent=1)
        print(f"pull: {len(rows)} {kind} -> {path}")


if __name__ == "__main__":
    main()
