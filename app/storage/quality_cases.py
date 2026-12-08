"""Player-initiated quality reports. Writing a report never modifies the glossary."""
import hashlib
import io
import re
from pathlib import Path

from app.storage import store
from app.storage.locking import config_lock

KINDS = ('意思译错', '游戏术语不准', '原文识别错', '译文没显示')


class QualityCases:
    def __init__(self, root):
        self.root = Path(root)
        self.path = Path(store.data_path(root, 'quality_cases.json'))

    def read(self):
        if not self.path.exists():
            return {}
        rows = store.read_json(self.path, None)
        if not isinstance(rows, dict) or any(not isinstance(v, dict) for v in rows.values()):
            raise ValueError('复查记录无法读取')
        return rows

    def save(self, key, report, *, revision=0):
        observed = report.get('observed_time', '')
        if observed and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?', observed):
            raise ValueError('观察时间格式为 HH:MM 或 HH:MM:SS')
        timed_miss = report['kind'] == KINDS[-1] and observed
        if report['kind'] not in KINDS or not (report['original'].strip() or
                report['correct_original'].strip() or report.get('image') or timed_miss):
            raise ValueError('请填写原文、附截图，或为漏读填写观察时间')
        with config_lock(str(self.path)):
            rows = self.read()
            if rows.get(key, {}).get('revision', 0) != revision:
                raise ValueError('这条记录已更新，请重新打开')
            rows[key] = dict(report, revision=revision + 1)
            if not store.atomic_write_json(str(self.path), rows):
                raise OSError('复查记录写入失败')
        return rows[key]

    def evidence(self, row):
        key = row.get('evidence_key', '')
        if re.fullmatch(r'[a-f0-9]{64}', key):
            path = self.root / 'backups/development/recognition-recent' / (key + '.png')
            if path.is_file():
                return path

    def image_path(self, digest):
        if re.fullmatch(r'[a-f0-9]{64}', digest):
            return self.path.parent / 'quality-images' / (digest + '.png')

    def keep_image(self, selected):
        from PIL import Image
        with Image.open(selected) as image:
            if image.width * image.height > 40_000_000:
                raise ValueError('截图超过 4000 万像素')
            output = io.BytesIO()
            image.convert('RGB').save(output, 'PNG')
        data = output.getvalue()
        digest = hashlib.sha256(data).hexdigest()
        path = self.image_path(digest)
        if not path.exists() and not store.atomic_write_bytes(str(path), data):
            raise OSError('截图保存失败')
        return digest
