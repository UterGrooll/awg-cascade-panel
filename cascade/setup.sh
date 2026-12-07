# Sourced by install.sh after changing to the project directory.
# All new interfaces and routing units are installed only on an explicitly new entry.
choose_subnet() {
    python3 - "$@" <<'PYNET'
import ipaddress
import json
from pathlib import Path
import subprocess
import sys

routes = json.loads(subprocess.check_output(["ip", "-j", "-4", "route", "show", "table", "all"]))
used = [ipaddress.ip_network(route["dst"], strict=False)
        for route in routes if route.get("dst") not in (None, "default", "0.0.0.0/0")]
if len(sys.argv) == 3:
    for line in Path(sys.argv[2]).read_text().splitlines():
        key, _, values = line.partition("=")
        if key.strip().lower() == "address":
            used.extend(ipaddress.ip_interface(v.strip()).network for v in values.split(","))
for third in [int(sys.argv[1]), *range(1, 255)]:
    net = ipaddress.IPv4Network(f"172.16.{third}.0/24")
    if all(other.version != 4 or not net.overlaps(other) for other in used):
        print(f"{net.network_address + 1}/24")
        break
else:
    sys.exit("Свободная подсеть в 172.16.0.0/16 не найдена")
PYNET
}
setup_awg() {
    local subnet=$1 tmp digest
    shift
    tmp=$(mktemp -d)
    apt-get update -qq
    apt-get install -y --no-install-recommends ca-certificates curl ipset
    digest=b3f4c455ed45b3bcc4d5d750e5bc69d8feb5fb927047b44090b0f9464f61977b
    curl -fsSL --retry 3 https://github.com/bivlked/amneziawg-installer/releases/download/v6.7.0/install_amneziawg.sh -o "$tmp/install_amneziawg.sh"
    (cd "$tmp" && printf '%s  install_amneziawg.sh\n' "$digest" | sha256sum -c - &&
        bash ./install_amneziawg.sh --yes --route-all --allow-ipv6 --no-tweaks --subnet="$subnet" "$@")
}
setup_exit() {
    if [[ ! -f "$awg/awg0.conf" ]]; then
        [[ ! -e /root/awg/awgsetup_cfg.init ]] || { echo 'РћР±РЅР°СЂСѓР¶РµРЅР° РЅРµРїРѕР»РЅР°СЏ СѓСЃС‚Р°РЅРѕРІРєР° РІС‹С…РѕРґР°'; return 1; }
        local subnet
        subnet=$(choose_subnet 61)
        setup_awg "$subnet"
    fi
    awg show awg0 listen-port >/dev/null
    if ! grep -Fxq '#_Name = ru_host' "$awg/awg0.conf"; then
        bash /root/awg/manage_amneziawg.sh add ru_host --yes
    fi
    local profile
    for profile in /root/awg/{clients/,}ru_host.conf; do
        if [[ -s "$profile" ]]; then
            printf 'РџСЂРѕС„РёР»СЊ РґР»СЏ РїРµСЂРµРґР°С‡Рё РЅР° РІС…РѕРґ: %s\nР Р°Р·СЂРµС€РёС‚Рµ РІС…РѕРґСЏС‰РёР№ UDP-РїРѕСЂС‚ РІС‹С…РѕРґР°: ' "$profile"
            awg show awg0 listen-port
            return 0
        fi
    done
    echo 'Р”Р»СЏ ru_host РѕС‚СЃСѓС‚СЃС‚РІСѓРµС‚ РєР»РёРµРЅС‚СЃРєРёР№ .conf' >&2
    return 1
}
setup_entry() {
    local source=$1 state=/etc/awg-cascade-setup endpoint public signature subnet client_net
    [[ -r "$source" ]] || { echo 'РЈРєР°Р¶РёС‚Рµ РїСѓС‚СЊ Рє ru_host.conf'; return 1; }
    install -d -m 700 "$state"
    if [[ ! -e "$state/profile.sha256" ]]; then
        for path in "$awg/awg0.conf" "$awg/awg1.conf" /root/awg/awgsetup_cfg.init /root/awg/awg-routing.sh /etc/systemd/system/awg-routing.{service,timer}; do
            [[ ! -e "$path" ]] || { echo "РћР±РЅР°СЂСѓР¶РµРЅР° СЃСѓС‰РµСЃС‚РІСѓСЋС‰Р°СЏ СѓСЃС‚Р°РЅРѕРІРєР°: $path. Р”Р»СЏ РіРѕС‚РѕРІРѕРіРѕ РєР°СЃРєР°РґР° РёСЃРїРѕР»СЊР·СѓР№С‚Рµ СЂРµР¶РёРј panel."; return 1; }
        done
        if [[ -n $(ip -4 rule show priority 10000) || -n $(ip -4 route show table 100 2>/dev/null) ]]; then
            echo 'РўР°Р±Р»РёС†Р° 100 РёР»Рё РїСЂРёРѕСЂРёС‚РµС‚ 10000 СѓР¶Рµ РёСЃРїРѕР»СЊР·СѓСЋС‚СЃСЏ'; return 1
        fi
    fi
    signature=$(sha256sum < "$source")
    if [[ -s "$state/profile.sha256" && $(cat "$state/profile.sha256") != "$signature" ]]; then
        echo 'Р’С…РѕРґ СѓР¶Рµ РїСЂРёРІСЏР·Р°РЅ Рє РґСЂСѓРіРѕРјСѓ РїСЂРѕС„РёР»СЋ РІС‹С…РѕРґР°'; return 1
    fi
    umask 077
    endpoint=$(python3 cascade/prepare-link.py "$source" "$state/link.conf")
    printf '%s\n' "$signature" > "$state/profile.sha256"
    umask 022
    if [[ ! -s "$awg/awg0.conf" ]]; then
        read -rp 'РђРґСЂРµСЃ РІС…РѕРґР° РґР»СЏ РєР»РёРµРЅС‚РѕРІ (IPv4 РёР»Рё DNS): ' public
        [[ -n "$public" ]] || return 1
        subnet=$(choose_subnet 17 "$state/link.conf")
        setup_awg "$subnet" "--endpoint=$public"
    fi
    awg show awg0 listen-port >/dev/null
    install -m 600 "$state/link.conf" "$awg/awg1.conf"
    client_net=$(ip -j -4 address show dev awg0 | python3 -c 'import ipaddress,json,sys; a=json.load(sys.stdin)[0]["addr_info"][0]; print(ipaddress.ip_interface("{local}/{prefixlen}".format(**a)).network)')
    sed -e "s|^CLIENT_SUBNET=.*|CLIENT_SUBNET=\"$client_net\"|" -e "s/^AWG1_ENDPOINT=\"CHANGE_ME\"/AWG1_ENDPOINT=\"$endpoint\"/" cascade/awg-routing.sh > "$state/routing.sh"
    install -m 700 "$state/routing.sh" /root/awg/awg-routing.sh
    install -m 644 cascade/awg-routing.{service,timer} /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now awg-quick@awg1
    systemctl enable awg-routing.service
    systemctl start awg-routing.service
    systemctl enable --now awg-routing.timer
    printf 'UDP-РїРѕСЂС‚ РІС…РѕРґР° РґР»СЏ РєР»РёРµРЅС‚РѕРІ: '; awg show awg0 listen-port
    umask 022
}
