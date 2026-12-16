from pathlib import Path
import hashlib
import json
import time
import zipfile
import requests
from tqdm import tqdm

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / 'data/KuaiLive.zip'
EXPECTED = '9f0f13950f677a0d9d2224c3e7abb553'
URL = 'https://zenodo.org/records/16565801/files/KuaiLive.zip'

def md5(path):
    h = hashlib.md5()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def main():
    (ROOT / 'data/processed').mkdir(parents=True, exist_ok=True)
    (ROOT / 'outputs').mkdir(exist_ok=True)
    if TARGET.exists() and md5(TARGET) != EXPECTED:
        backup = TARGET.with_suffix(f'.invalid-{int(time.time())}.zip')
        TARGET.rename(backup)
        print(f'Checksum mismatch; preserved as {backup}', flush=True)
    if not TARGET.exists():
        part = TARGET.with_suffix('.zip.part')
        for attempt in range(12):
            try:
                offset = part.stat().st_size if part.exists() else 0
                headers = {'Range': f'bytes={offset}-'} if offset else {}
                with requests.get(URL, headers=headers, stream=True, timeout=(30, 120)) as r:
                    r.raise_for_status()
                    if r.status_code == 206:
                        assert r.headers['Content-Range'].startswith(f'bytes {offset}-')
                    else:
                        offset = 0
                    total = offset + int(r.headers.get('Content-Length', 0))
                    with part.open('ab' if offset else 'wb') as f, tqdm(total=total or None, initial=offset, unit='B', unit_scale=True, mininterval=10) as bar:
                        for chunk in r.iter_content(1024 * 1024):
                            if chunk:
                                f.write(chunk)
                                bar.update(len(chunk))
                break
            except (requests.RequestException, OSError) as exc:
                print(f'Attempt {attempt + 1}: {exc}', flush=True)
                if attempt == 11:
                    raise
                time.sleep(min(5 * (attempt + 1), 30))
        actual = md5(part)
        if actual != EXPECTED:
            raise ValueError(f'MD5 mismatch: {actual}; partial file retained')
        part.rename(TARGET)
    actual = md5(TARGET)
    assert actual == EXPECTED
    raw = ROOT / 'data/raw'
    with zipfile.ZipFile(TARGET) as z:
        for info in z.infolist():
            dest = (raw / info.filename).resolve()
            if not dest.is_relative_to(raw.resolve()):
                raise ValueError(f'Unsafe ZIP path: {info.filename}')
        bad = z.testzip()
        if bad:
            raise ValueError(f'CRC failed: {bad}')
        z.extractall(raw)
    files = [{'path': str(p.relative_to(raw)), 'bytes': p.stat().st_size} for p in sorted(raw.rglob('*')) if p.is_file()]
    result = {'url': URL, 'md5': actual, 'zip_bytes': TARGET.stat().st_size, 'crc': 'passed', 'files': files}
    (ROOT / 'outputs/download_manifest.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)

if __name__ == '__main__':
    main()
