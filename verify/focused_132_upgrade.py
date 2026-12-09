"""Check exact installers on an isolated runner without relying on shell link inspection."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from app.platform import rollback
from app.platform.update_install import program_files
from verify.installer_smoke import registration, snapshot


def main():
    old, new = (Path(arg).resolve(strict=True) for arg in sys.argv[1:3])
    for path, expected in zip((old, new), sys.argv[3:], strict=True):
        with path.open('rb') as stream:
            assert hashlib.file_digest(stream, 'sha256').hexdigest() == expected.lower()
    assert registration() is None
    scratch = Path('.temp/focused-upgrade').resolve()
    scratch.mkdir()
    target = scratch / 'locklingo'
    installer_temp = scratch / 'installer-temp'
    installer_temp.mkdir()
    env = dict(os.environ, TEMP=str(installer_temp), TMP=str(installer_temp), DEEPSEEK_API_KEY='')
    result = {}

    def install(exe, expected):
        run = subprocess.run([str(exe), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-',
                              f'/DIR={target}', '/TASKS=', f'/LOG={scratch / (expected + ".log")}'],
                             cwd=scratch, env=env, timeout=180, creationflags=subprocess.CREATE_NO_WINDOW)
        assert run.returncode == 0, run.returncode
        assert Path(registration()).resolve() == target
        assert rollback.version(target) == expected
        result[expected] = {'verified_program_files': len(program_files(target))}

    try:
        install(old, '1.3.1')
        data = target / 'data'
        data.mkdir(exist_ok=True)
        for name, value in {'config.json': {'translate_api': False}, 'game_terms_user.json': {'version': 1, 'entries': {}},
                            'glossary.json': {}, 'translations.json': {}, 'stats.json': {}}.items():
            (data / name).write_text(json.dumps(value), encoding='utf-8')
        before = snapshot(data)
        install(new, '1.3.2')
        assert snapshot(data) == before
        ready = rollback.read(rollback.directory(target) / 'ready.json')
        assert ready['from'] == '1.3.1'
        _, previous_files = rollback.verified(target, ready)
        result.update(unchanged_data_files=len(before), verified_rollback_files=len(previous_files), status='pass')
    finally:
        (scratch / 'report.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps(result))


if __name__ == '__main__':
    main()
