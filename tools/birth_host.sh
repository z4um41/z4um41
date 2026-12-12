#!/bin/bash
# What a birth needs on the being's host and cannot live in a repository. Run as root on the host, from the deployed
# repository, in this order, after `tools/birth.py render`:
#
#   tools/birth_host.sh keys  <id> <outside-name>   make the two signing keys; prints their public halves as JSON
#   tools/birth_host.sh db    <id>                  the users, the database and its files, the model pointers
#   tools/birth_host.sh units <id> <outside-name> <api-port>   install and start the API, and forward it on the tailnet
#
# Each step can be run again: it leaves alone what is already there and says so.
set -euo pipefail
step="$1"; id="$2"; root="$(cd "$(dirname "$0")/.." && pwd)"

case "$step" in
keys)
    outside="$3"
    for pair in "$id-inside:inside-key" "$outside:outside-key"; do
        dir="/etc/zaum/${pair%%:*}"; file="$dir/${pair##*:}"
        install -d -m 700 "$dir"
        if [ ! -s "$file" ]; then
            (umask 077; "$root/venv/bin/python" -c "
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption
import sys; sys.stdout.buffer.write(Ed25519PrivateKey.generate().private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))" > "$file")
        fi
    done
    "$root/venv/bin/python" -c "
import base64, json, sys
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_private_key
pub = lambda p: base64.b64encode(load_pem_private_key(open(p, 'rb').read(), None).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
print(json.dumps({'inside': pub(sys.argv[1]), 'outside': pub(sys.argv[2])}))" "/etc/zaum/$id-inside/inside-key" "/etc/zaum/$outside/outside-key"
    ;;
db)
    for user in "${id}_api" "${id}_admin"; do
        id -u "$user" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$user"
    done
    install -d -m 700 "/etc/zaum/$id-api"
    if sudo -u postgres psql -Atc "select 1 from pg_database where datname = '$id'" | grep -q 1; then
        echo "the database $id is already there; left as it is"
    else
        sudo -u postgres psql -v ON_ERROR_STOP=1 -q -f "$root/beings/$id/db/000_birth.sql"
        for file in "$root"/beings/"$id"/db/00[1-9]_*.sql "$root"/beings/"$id"/db/01[0-9]_*.sql; do
            echo "applying $(basename "$file")"
            sudo -u postgres psql -v ON_ERROR_STOP=1 -q --single-transaction -d "$id" -f "$file"
        done
    fi
    "$root/venv/bin/python" "$root/tools/seed_birth_pointers.py" "$root/beings/$id/birth_models.json" \
        | sudo -u postgres psql -q -d zaum_models
    ;;
units)
    outside="$3"; port="$4"
    [ -f "/etc/zaum/$id-api/archive-sa-key" ] || echo "note: /etc/zaum/$id-api/archive-sa-key is not there yet; the API refuses that credential until it is"
    cp "$root/deploy/$id-api.service" "$root/deploy/$id-inside.service" "$root/deploy/$outside.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl restart zaum-model-api          # it reads every being's keys.json when it starts
    systemctl enable --now "$id-api"
    tailscale serve --bg --https="$port" "http://127.0.0.1:$port" >/dev/null
    sleep 3
    systemctl is-active "$id-api" zaum-model-api
    ;;
*) echo "unknown step $step" >&2; exit 2 ;;
esac
