"""Run the shipped examples against the bundled Sage kernel, including plotting."""
import base64
from io import BytesIO
import json
from pathlib import Path
import sys

import nbformat
from jupyter_client.kernelspec import KernelSpecManager
from nbclient import NotebookClient
from PIL import Image

root = Path(sys.prefix)
nb = nbformat.read(root / 'SageMath-Windows.ipynb', as_version=4)
spec = KernelSpecManager().get_kernel_spec(nb.metadata.kernelspec.name)
assert Path(spec.resource_dir).resolve().is_relative_to(root.resolve())
NotebookClient(nb, timeout=140, startup_timeout=100).execute()
results = []
for cell in nb.cells:
    if cell.cell_type != 'code':
        continue
    stdout = ''.join(o.get('text', '') for o in cell.outputs if o.get('name') == 'stdout')
    row = {'cell': cell.id, 'output': stdout.strip()}
    for output in cell.outputs:
        png = output.get('data', {}).get('image/png')
        if png:
            with Image.open(BytesIO(base64.b64decode(png))) as im:
                assert im.format == 'PNG' and min(im.size) > 150
                assert im.convert('RGB').getextrema()[0][0] < 128
                row['png_dimensions'] = im.size
    results.append(row)
    print(row, flush=True)
assert len(results) == 4
assert results[0]['output'] == 't^3 + 3*t^2 + 3*t + 1\n1/2'
assert results[1]['output'] == '6\n[1 0]\n[0 1]'
assert results[2]['output'] == '1/3'
assert 'png_dimensions' in results[3]
Path('example.json').write_text(json.dumps(results, indent=2)+'\n', encoding='utf-8')
