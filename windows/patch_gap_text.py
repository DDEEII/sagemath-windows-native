"""Read GAP text files to EOF, including command history with Windows CRLF."""
import argparse
import hashlib
from pathlib import Path


SHA256 = 'b3211750d3ca15b90210dfc6f83f103628a670b26fa60b1f49759a6bed4ceb1d'
OLD = b'  str := READ_STRING_FILE(f![1]);'
NEW = b'''  # UCRT text-mode reads convert CRLF to LF. The old stat-based read loop
  # waits for bytes that have already been translated, even at EOF.
  str := READ_ALL_FILE(f![1], -1);
  if str = fail and IsEndOfStream(f) then
    str := "";
  fi;'''


def install(runtime):
    path = Path(runtime) / 'share/gap/lib/string.gi'
    data = path.read_bytes()
    if NEW in data:
        return
    if hashlib.sha256(data).hexdigest() != SHA256 or data.count(OLD) != 1:
        raise ValueError(f'Unexpected GAP StringFile implementation in {path}')
    path.write_bytes(data.replace(OLD, NEW))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    install(parser.parse_args().runtime)
