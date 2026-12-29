"""Check the 0.7.2 source recovery kit and optionally run its offline tests."""
from pathlib import Path
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--test', action='store_true')
args = parser.parse_args()
files = json.loads((root / 'SOURCE-MANIFEST.json').read_text(encoding='utf-8'))['files']
for name, wanted in files.items():
    file = root / name
    if (not file.is_file() or file.resolve() != file or not file.is_relative_to(root)
            or hashlib.sha256(file.read_bytes()).hexdigest() != wanted):
        raise SystemExit('Check source file ' + name)
print(f'WB Swap v0.7.2: checked {len(files)} source files', flush=True)
if args.test:
    with tempfile.TemporaryDirectory(prefix='wb-swap-072-') as tmp:
        work = Path(tmp)
        (work / 'tmp').mkdir()
        folder = work / 'resource-finder'
        for name in files:
            if name.startswith('resource-finder/'):
                (work / name).parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(root / name, work / name)
        subprocess.run([sys.executable, '-B', '-X', 'utf8', '-m', 'unittest', 'discover'],
                       cwd=folder, check=True)
