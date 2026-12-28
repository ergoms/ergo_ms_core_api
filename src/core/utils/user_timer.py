"""Регулярные команды ergoms в пользовательском systemd с восстановлением при загрузке."""

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


def _ctl(*args, missing=False):
    result = subprocess.run(['systemctl', '--user', *args], text=True, capture_output=True)
    if result.returncode and not (missing and result.returncode == 5):
        raise RuntimeError(result.stderr.strip() or f'systemctl {args[0]} ({result.returncode})')
    return result.stdout.strip()


def _escape(value):
    text = str(value)
    if any(c in text for c in '\x00\r\n'):
        raise ValueError('Недопустимый символ в параметре таймера')
    return text.replace('\\', '\\\\').replace('%', '%%').replace('"', '\\"')


@dataclass(frozen=True)
class UserTimer:
    root: Path
    name: str

    def __post_init__(self):
        if not re.fullmatch(r'[a-z][a-z0-9-]{2,100}', self.name):
            raise ValueError('Неверное имя таймера')

    def _file(self, kind):
        return self.root / 'core/deployment/wrappers/systemd' / f'{self.name}-auto.{kind}'

    def _retire_transient(self):
        for kind in ('timer', 'service'):
            unit = self.name + '.' + kind
            fragment = _ctl('show', '-p', 'FragmentPath', '--value', unit)
            if not fragment:
                continue
            if (Path(fragment).parent != Path(f'/run/user/{os.getuid()}/systemd/transient')
                    or _ctl('show', '-p', 'WorkingDirectory', '--value', self.name + '.service') != str(self.root)):
                raise RuntimeError(f'Чужая служба {unit}')
            _ctl('stop', unit, missing=True)

    def pause(self):
        timer = self._file('timer')
        service = self._file('service')
        if timer.exists():
            _ctl('disable', '--now', timer.name)
            _ctl('stop', service.name, missing=True)
        self._retire_transient()

    def schedule(self, args, interval, runtime, log):
        for value in (interval, runtime):
            if not re.fullmatch(r'[1-9]\d*[smh]', value):
                raise ValueError('Неверный интервал таймера')
        if not re.fullmatch(r'[\w.-]+\.log', log):
            raise ValueError('Неверное имя журнала')
        timer, service = self._file('timer'), self._file('service')
        timer.parent.mkdir(parents=True, exist_ok=True)
        (self.root / 'logs').mkdir(exist_ok=True)
        argv = [self.root / 'core/deployment/bin/ergoms', 'api', *args, '--resume']
        command = ' '.join('"' + _escape(v).replace('$', '$$') + '"' for v in argv)
        units = {
            service: f"""[Unit]
Description={self.name}

[Service]
Type=exec
WorkingDirectory={_escape(self.root)}
ExecStart={command}
StandardOutput=append:{_escape(self.root / 'logs' / log)}
StandardError=inherit
Nice=10
RuntimeMaxSec={runtime}
TimeoutStopSec=45s
""",
            timer: f"""[Unit]
Description={self.name} schedule

[Timer]
OnActiveSec=5s
OnUnitInactiveSec={interval}
AccuracySec=5s

[Install]
WantedBy=timers.target
""",
        }
        for path, body in units.items():
            existing = _ctl('show', '-p', 'FragmentPath', '--value', path.name)
            if existing and Path(existing).resolve() != path.resolve():
                raise RuntimeError(f'Имя занято другой установкой {path.name}')
            if path.is_symlink():
                raise RuntimeError(f'Ожидался файл службы {path.name}')
            if not path.exists() or path.read_text() != body:
                tmp = path.with_suffix(path.suffix + f'.{os.getpid()}.part')
                tmp.write_text(body)
                tmp.replace(path)
        subprocess.run(['systemd-analyze', '--user', 'verify', str(service), str(timer)], check=True)
        _ctl('link', str(service))
        _ctl('enable', str(timer))
        _ctl('daemon-reload')
        self._retire_transient()
        _ctl('start', timer.name)
        _ctl('is-enabled', timer.name)
        _ctl('is-active', timer.name)
