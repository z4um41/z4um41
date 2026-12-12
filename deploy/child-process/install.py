"""Install the reviewed provisioner code and bind its socket to the API host UID."""
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess


def main():
    if os.geteuid() != 0:
        raise SystemExit('Install as root from the reviewed export')
    repo = Path(__file__).resolve().parents[2]
    target = Path('/opt/zaum/provisioner/provisioner')
    target.mkdir(parents=True, exist_ok=True)
    for source in (repo/'provisioner').glob('*.py'):
        shutil.copyfile(source, target/source.name)
        (target/source.name).chmod(0o644)
    config = Path('/etc/zaum/provisioner')
    config.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not (config/'registration-token').is_file():
        raise ValueError('Install the homeserver registration-token first (root 0600)')
    info = (config/'registration-token').stat()
    if info.st_uid != 0 or info.st_mode & 0o077:
        raise ValueError('Registration token must be root-only')
    identity = pwd.getpwnam('zaum_api')
    proposed = json.loads((repo/'deploy/child-process/config.example.json').read_text())
    proposed.update(api_uid=identity.pw_uid,api_gid=identity.pw_gid)
    path = config/'config.json'
    if path.exists():
        if json.loads(path.read_text()) != proposed:
            raise ValueError('Provisioner config differs; review it before installing')
    else:
        path.write_text(json.dumps(proposed,indent=2)+'\n')
        path.chmod(0o600)
    shutil.copyfile(repo/'deploy/child-process/zaum-provisioner.service', '/etc/systemd/system/zaum-provisioner.service')
    subprocess.run(['systemctl','daemon-reload'],check=True)
    subprocess.run(['systemctl','enable','--now','zaum-provisioner.service'],check=True)
    subprocess.run(['systemctl','is-active','--quiet','zaum-provisioner.service'],check=True)


if __name__ == '__main__':
    main()
