"""Install the reference books used by GAP's interactive help."""

import argparse
from pathlib import Path
import shutil
import tarfile

from bootstrap import ensure

VERSION = '4.16.1'
ARCHIVE = f'gap-{VERSION}-core.tar.gz'
URL = f'https://github.com/gap-system/gap/releases/download/v{VERSION}/{ARCHIVE}'
SHA256 = 'b4433a540a2f746d14b1645a0e95b3d499afb180aa421ebfd62b427f2b0cf74f'
SIZE = 39077885


def install(runtime, cache, offline=False):
    archive = Path(cache) / ARCHIVE
    ensure(archive, SHA256, SIZE, [URL], offline)
    dest = (Path(runtime) / 'share/gap/doc').resolve()
    prefix = f'gap-{VERSION}/doc/'
    count = 0
    with tarfile.open(archive, 'r|gz') as package:
        for item in package:
            if not item.isfile() or not item.name.startswith(prefix):
                continue
            path = dest / item.name.removeprefix(prefix)
            if not path.resolve().is_relative_to(dest):
                raise ValueError(f'Unexpected filename {item.name}')
            path.parent.mkdir(parents=True, exist_ok=True)
            with package.extractfile(item) as source, path.open('wb') as target:
                shutil.copyfileobj(source, target)
            count += 1
    for book in ['ref', 'tut']:
        for filename in ['manual.six', 'chap1.txt']:
            if not (dest / book / filename).is_file():
                raise FileNotFoundError(dest / book / filename)
    print(f'Installed {count} GAP {VERSION} documentation files in {dest}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--cache', type=Path, default=Path('work/gap'))
    parser.add_argument('--offline', action='store_true')
    options = parser.parse_args()
    install(options.runtime, options.cache, options.offline)
