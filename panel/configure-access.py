"""Validate and configure optional access via the entry tunnel."""
import ipaddress
import json
from pathlib import Path
import subprocess
import sys


def output(*args):
    return subprocess.check_output(args, text=True, timeout=5)


def tunnel_address(client):
    peers = output("awg", "show", "awg0", "allowed-ips")
    if not any(f"{client}/32" in line.split()[1:] for line in peers.replace(",", " ").splitlines()):
        sys.exit("Укажите IPv4 активного клиентского профиля awg0 с маршрутом /32")
    interfaces = json.loads(output("ip", "-j", "-4", "address", "show", "dev", "awg0"))
    private = [ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    addresses = [
        ipaddress.IPv4Address(info["local"])
        for interface in interfaces
        for info in interface.get("addr_info", [])
        if info["family"] == "inet"
    ]
    address = next((address for address in addresses if any(address in net for net in private)), None)
    if address is None or address == client:
        sys.exit("На awg0 нужен отдельный частный IPv4 входного сервера")
    return str(address)


config_dir = Path("/etc/awg-panel")
settings_file = config_dir / "settings.json"
settings = json.loads(settings_file.read_text())
argument = sys.argv[1]
vpn_address = settings.get("vpn_address")
vpn_admin = settings.get("vpn_admin")
if argument == "off":
    vpn_address = vpn_admin = None
elif argument:
    try:
        vpn_admin = str(ipaddress.IPv4Address(argument))
    except ipaddress.AddressValueError:
        sys.exit("Укажите IPv4 профиля администратора без /32")
    vpn_address = tunnel_address(vpn_admin)

desired_san = "DNS:localhost,IP:127.0.0.1"
if vpn_address:
    desired_san += f",IP:{vpn_address}"
cert = config_dir / "panel.crt"
key = config_dir / "panel.key"
if not key.is_file() or not cert.is_file() or vpn_address != settings.get("vpn_address"):
    tmp_cert = cert.with_suffix(".tmp")
    args = ["openssl", "req", "-x509", "-days", "365", "-subj", "/CN=localhost",
            "-addext", f"subjectAltName={desired_san}", "-out", str(tmp_cert)]
    if key.is_file():
        args += ["-key", str(key)]
    else:
        args += ["-newkey", "rsa:2048", "-nodes", "-keyout", str(key)]
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)
    tmp_cert.replace(cert)

if vpn_address:
    settings.update(vpn_address=vpn_address, vpn_admin=vpn_admin)
else:
    settings.pop("vpn_address", None)
    settings.pop("vpn_admin", None)
tmp_config = settings_file.with_suffix(".tmp")
tmp_config.write_text(json.dumps(settings) + "\n")
tmp_config.replace(settings_file)
if vpn_address:
    print(vpn_address, vpn_admin)
