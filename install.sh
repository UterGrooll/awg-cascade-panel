#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    echo "sudo bash install.sh [panel | exit | entry /путь/ru_host.conf]"
    exit 0
fi
if (( EUID != 0 )); then echo 'Запустите sudo bash install.sh' >&2; exit 1; fi
awg=/etc/amnezia/amneziawg
source cascade/setup.sh
mode=${1:-auto}
if [[ "$mode" == auto ]]; then
    if [[ -f "$awg/awg0.conf" && -f "$awg/awg1.conf" ]]; then
        mode=panel
    else
        read -rp 'Роль сервера [entry — вход, exit — выход]: ' mode
    fi
fi
case "$mode" in
    exit) setup_exit; exit 0 ;;
    entry)
        profile=${2:-}
        if [[ -z "$profile" ]]; then read -rp 'Путь к профилю европейского выхода: ' profile; fi
        setup_entry "$profile"
        ;;
    panel) ;;
    *) echo 'Использование: sudo bash install.sh [panel | exit | entry /путь/ru_host.conf]' >&2; exit 2 ;;
esac
for file in /root/awg/manage_amneziawg.sh /etc/amnezia/amneziawg/awg0.conf; do
    [[ -f "$file" ]] || { echo "Не обнаружен готовый каскад: $file" >&2; exit 1; }
done
for interface in awg0 awg1; do
    awg show "$interface" listen-port >/dev/null || { echo "Проверьте интерфейс $interface" >&2; exit 1; }
done
config=/etc/awg-panel
if [[ ! -s "$config/settings.json" ]]; then
    read -rp 'Ожидаемый публичный IPv4 европейского выхода: ' exit_ip
    python3 -c 'import ipaddress,sys; ipaddress.IPv4Address(sys.argv[1])' "$exit_ip"
fi
apt-get update -qq
apt-get install -y --no-install-recommends python3-flask gunicorn openssl curl
getent passwd awg-panel >/dev/null || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin awg-panel
install -d -m 750 -o root -g awg-panel "$config"
install -d -m 700 /var/lib/awg-panel-owners
install -d -m 700 -o awg-panel -g awg-panel /var/lib/awg-panel
install -d -m 755 /opt/awg-panel/{templates,static} /usr/local/libexec
install -m 644 panel/app.py /opt/awg-panel/
install -m 644 panel/templates/*.html /opt/awg-panel/templates/
install -m 644 panel/static/* /opt/awg-panel/static/
install -m 755 helper/awg-panel /usr/local/libexec/awg-panel
install -m 644 systemd/* /etc/systemd/system/
umask 077
if [[ ! -s "$config/settings.json" ]]; then
    python3 - "$exit_ip" <<'PY'
import hmac, json, secrets, sys
from pathlib import Path
password = secrets.token_urlsafe(24)
root = Path("/etc/awg-panel")
(root / "owner-password").write_text(password + "\n")
settings = {"eu": sys.argv[1], "secret_key": secrets.token_hex(32),
            "password_sha256": hmac.digest(b"vpn-panel-login", password.encode(), "sha256").hex()}
temp = root / "settings.tmp"
temp.write_text(json.dumps(settings))
temp.replace(root / "settings.json")
PY
fi
if [[ ! -s "$config/panel.key" || ! -s "$config/panel.crt" ]]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=localhost \
        -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1' \
        -keyout "$config/panel.key" -out "$config/panel.crt"
fi
chown root:awg-panel "$config"/{settings.json,panel.key,panel.crt}
chmod 640 "$config"/{settings.json,panel.key,panel.crt}
systemctl daemon-reload
systemctl enable --now awg-panel-helper.socket awg-panel.service
systemctl restart awg-panel.service
curl --silent --show-error --fail --retry 6 --retry-connrefused --retry-delay 1 \
    --cacert "$config/panel.crt" https://127.0.0.1:8443/login >/dev/null
printf '%s\n' 'Панель готова. На своём компьютере откройте туннель:' \
    'ssh -N -L 127.0.0.1:8443:127.0.0.1:8443 USER@ENTRY' \
    'В браузере: https://127.0.0.1:8443/' 'Пароль на входном сервере: sudo cat /etc/awg-panel/owner-password'
openssl x509 -in "$config/panel.crt" -noout -fingerprint -sha256
