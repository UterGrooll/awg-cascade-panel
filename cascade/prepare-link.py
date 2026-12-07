"""Prepare an awg-quick client config for the inter-server link."""
import ipaddress
from pathlib import Path
import re
import sys

source, dest = map(Path, sys.argv[1:])
lines = source.read_text(encoding="utf-8-sig").splitlines()
section = ""
addresses, endpoint, routes = [], None, []
output = []
for line in lines:
    value = line.strip()
    if value.startswith("["):
        section = value
        if section not in ("[Interface]", "[Peer]") or section in output:
            sys.exit("Ожидается клиентский .conf с одним пиром")
        output.append(section)
        if section == "[Interface]":
            output.append("Table = off")
        continue
    key, _, raw = value.partition("=")
    key, raw = key.strip().lower(), raw.strip()
    if key in ("preup", "postup", "predown", "postdown", "saveconfig"):
        sys.exit("Нужен исходный клиентский профиль установщика без команд оболочки")
    if section == "[Interface]" and key in ("table", "dns"):
        continue
    if section == "[Interface]" and key == "address":
        addresses.extend(ipaddress.ip_interface(x.strip()) for x in raw.split(","))
    if section == "[Peer]" and key == "endpoint":
        match = re.fullmatch(r"([0-9.]+):(\d+)", raw)
        if not match or not 1 <= int(match[2]) <= 65535:
            sys.exit("В профиле выхода нужен Endpoint вида IPv4:порт")
        endpoint = ipaddress.IPv4Address(match[1])
    if section == "[Peer]" and key == "allowedips":
        routes.extend(x.strip() for x in raw.split(","))
    output.append(line)
if not endpoint or "0.0.0.0/0" not in routes or not any(a.version == 4 for a in addresses):
    sys.exit("Нужен полный IPv4-профиль выхода")
dest.write_text("\n".join(output) + "\n")
print(endpoint)
