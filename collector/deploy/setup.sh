#!/usr/bin/env bash
# Turn a fresh Ubuntu 22.04/24.04 machine into the Horoscode (Praxos Audit) collection server.
#
#   sudo ./setup.sh audit-collect.example.com ops@example.com
#   sudo ./setup.sh --no-tls            # plain HTTP on port 80, for a test box or behind another proxy
#
# What it sets up, and nothing else:
#   - a locked-down user and a Python environment with the praxos-audit package (for its validator)
#   - app.py from this folder, run by gunicorn on 127.0.0.1:8787 under systemd
#   - nginx in front: HTTPS, a 16 KB body limit, a per-address rate limit held in memory only,
#     and NO access log, so no client address is ever written to disk
#   - automatic security updates and a firewall open on 22, 80 and 443 only
#
# Submissions land in /var/lib/praxos-audit/submissions.jsonl. Copy that file off the box and run
#   praxos-audit --build-cohort submissions.jsonl
set -euo pipefail

DOMAIN="${1:-}"; EMAIL="${2:-}"; TLS=1
if [ "$DOMAIN" = "--no-tls" ]; then TLS=0; DOMAIN="_"; fi
if [ -z "$DOMAIN" ] || { [ "$TLS" = 1 ] && [ -z "$EMAIL" ]; }; then
  echo "usage: sudo $0 <domain> <email-for-certificate>   |   sudo $0 --no-tls"; exit 2
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
PKG_VERSION="${PRAXOS_AUDIT_VERSION:-0.2.2}"

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3-venv nginx ufw unattended-upgrades curl >/dev/null
[ "$TLS" = 1 ] && apt-get install -y -qq certbot python3-certbot-nginx >/dev/null

id audit >/dev/null 2>&1 || useradd --system --home /opt/praxos-audit --shell /usr/sbin/nologin audit
install -d -o audit -g audit -m 750 /opt/praxos-audit /var/lib/praxos-audit
python3 -m venv /opt/praxos-audit/venv
/opt/praxos-audit/venv/bin/pip install -q --upgrade pip
/opt/praxos-audit/venv/bin/pip install -q "praxos-audit==${PKG_VERSION}" gunicorn
install -o audit -g audit -m 640 "$HERE/../app.py" /opt/praxos-audit/collector_app.py

cat > /etc/systemd/system/praxos-audit-collector.service <<UNIT
[Unit]
Description=Praxos Audit collection endpoint
After=network.target

[Service]
User=audit
Group=audit
WorkingDirectory=/opt/praxos-audit
Environment=PRAXOS_AUDIT_STORE=/var/lib/praxos-audit/submissions.jsonl
Environment=PRAXOS_AUDIT_DAILY_CAP=${PRAXOS_AUDIT_DAILY_CAP:-5000}
# One worker: submissions are appended to a single file under a lock.
ExecStart=/opt/praxos-audit/venv/bin/gunicorn --workers 1 --threads 4 --bind 127.0.0.1:8787 --access-logfile /dev/null collector_app:app
Restart=always
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/praxos-audit

[Install]
WantedBy=multi-user.target
UNIT

# Logging off for the whole web server, not just our site: certbot adds server blocks of its own
# (the http -> https redirect), and those would otherwise write client addresses to the default log.
[ -f /etc/nginx/nginx.conf.orig ] || cp /etc/nginx/nginx.conf /etc/nginx/nginx.conf.orig
sed -i -E 's|^(\s*)access_log\s+[^;]+;|\1access_log off;|; s|^(\s*)error_log\s+[^;]+;|\1error_log /var/log/nginx/error.log crit;|' /etc/nginx/nginx.conf
grep -qE '^\s*access_log off;' /etc/nginx/nginx.conf || sed -i 's|^http {|http {\n\taccess_log off;|' /etc/nginx/nginx.conf
rm -f /var/log/nginx/access.log*

cat > /etc/nginx/conf.d/praxos-audit-limit.conf <<'NGX'
# 2 a minute per address (2,880 a day) stays under the daily cap of 5,000, so one address cannot use it up.
# Held in memory only: about 16,000 addresses per megabyte, forgotten when nginx restarts.
limit_req_zone $binary_remote_addr zone=audit_submit:5m rate=2r/m;
# Looking up a friend's code: 30 a minute per address, so guessing codes (31^8 of them) gets nowhere.
limit_req_zone $binary_remote_addr zone=audit_lookup:5m rate=30r/m;
NGX

cat > /etc/nginx/sites-available/praxos-audit <<NGX
server {
    listen 80;
    server_name ${DOMAIN};
    access_log off;                 # no client address is written to disk
    error_log /var/log/nginx/praxos-audit-error.log crit;
    client_max_body_size 16k;

    location = /submit {
        limit_req zone=audit_submit burst=5 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8787;
        proxy_set_header Host \$host;   # deliberately no X-Forwarded-For: the app never learns the address
    }
    location = /health { proxy_pass http://127.0.0.1:8787; }
    location = /stats {
        limit_req zone=audit_lookup burst=10 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8787;
    }
    location ^~ /compare/ {
        limit_req zone=audit_lookup burst=10 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8787;
    }
    location / { return 404; }
}
NGX
ln -sf /etc/nginx/sites-available/praxos-audit /etc/nginx/sites-enabled/praxos-audit
rm -f /etc/nginx/sites-enabled/default
nginx -t

systemctl daemon-reload
systemctl enable --now praxos-audit-collector
systemctl reload nginx

# SSH stays open here so you are not locked out; close it at the cloud firewall if you manage the box another way.
ufw allow OpenSSH >/dev/null; ufw allow "Nginx Full" >/dev/null; ufw --force enable >/dev/null
dpkg-reconfigure -f noninteractive unattended-upgrades >/dev/null 2>&1 || true

if [ "$TLS" = 1 ]; then
  certbot --nginx -d "$DOMAIN" -m "$EMAIL" --agree-tos --non-interactive --redirect
  URL="https://${DOMAIN}"
else
  URL="http://localhost"
fi

sleep 1
echo "health: $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8787/health)"
echo "junk is refused: $(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{"x":1}' http://127.0.0.1:8787/submit)"
echo "Collecting at ${URL}/submit  ->  /var/lib/praxos-audit/submissions.jsonl"
