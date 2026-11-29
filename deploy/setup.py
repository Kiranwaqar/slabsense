"""First-run local credentials and certificates; never overwrites existing secrets."""
import argparse
import base64
import hashlib
import os
import secrets
import subprocess
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
dest = ROOT / 'deploy/secrets'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--certs-only', action='store_true', help='Resume failed certificate generation; preserve credentials')
args = parser.parse_args()
if args.certs_only:
    if not (dest/'passwords').exists() or not Path('.env').exists():
        raise SystemExit('Run setup without --certs-only first')
    if (dest/'server.crt').exists():
        raise SystemExit('Existing certificate: refusing to overwrite')
else:
    if dest.exists() or Path('.env').exists():
        raise SystemExit('Existing .env or deploy/secrets: refusing to overwrite. See deploy/README.md.')
    dest.mkdir(mode=0o700)
    values = {name: secrets.token_hex(24) for name in ('INFLUX_PASSWORD', 'INFLUX_TOKEN', 'GRAFANA_PASSWORD',
              'WRITER_PASSWORD', 'FIXTURE_PASSWORD', 'EDGE_PASSWORD', 'REPLAYER_PASSWORD', 'HEALTH_PASSWORD',
              'SLAB_PASSWORD', 'PLUG_PASSWORD')}
    Path('.env').write_text('COMPOSE_PROJECT_NAME=slabsense-member4\n'+''.join(f'{k}={v}\n' for k,v in values.items()))
    # Mosquitto supported SHA512 password file format ($6$ + salt + digest).
    lines = []
    for user in ('writer','fixture','edge','replayer','health','slab','plug'):
        salt = secrets.token_bytes(12)
        digest = hashlib.sha512(values[user.upper()+'_PASSWORD'].encode()+salt).digest()
        lines.append(user+':$6$'+base64.b64encode(salt).decode()+'$'+base64.b64encode(digest).decode())
    (dest/'passwords').write_text('\n'.join(lines)+'\n')
# Isolated ephemeral OpenSSL container; no host OpenSSL installation required.
script = """set -eu
openssl req -x509 -newkey rsa:3072 -nodes -days 365 -keyout ca.key -out ca.crt -subj /CN=SlabSense-local-CA
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr -subj /CN=mosquitto
printf 'subjectAltName=DNS:mosquitto,DNS:localhost,IP:127.0.0.1\\nextendedKeyUsage=serverAuth\\n' > extensions
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out server.crt -days 365 -extfile extensions
chown 1883:1883 server.key passwords
chmod 600 server.key passwords ca.key
chmod 644 ca.crt server.crt
"""
subprocess.run(['docker','run','--rm','-v',str(dest)+':/certs','-w','/certs',
                '--entrypoint','sh','alpine/openssl','-c',script], check=True)
print('Created .env and deploy/secrets. Keep private; certificates expire in 365 days.')
