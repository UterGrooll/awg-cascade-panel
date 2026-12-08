from pathlib import Path
import json


settings = json.loads(Path("/etc/awg-panel/settings.json").read_text())
bind = ["127.0.0.1:8443"]
if settings.get("vpn_address"):
    bind.append(f'{settings["vpn_address"]}:8443')
