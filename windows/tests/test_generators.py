"""Run under Sage 11 Python. For pre-install testing, pass a stage directory."""
import os
from pathlib import Path
import sys
import importlib.util
if len(sys.argv) > 1:
    stage = Path(sys.argv[1]).resolve()
    lib = stage / 'lib/python3.14/site-packages/sage/graphs'
    os.environ['PATH'] = str(stage / 'bin') + os.pathsep + os.environ['PATH']
    os.environ['SAGE_NAUTY_BINS_PREFIX'] = str(stage / 'bin/nauty-')
    class StagedGenerators:
        @classmethod
        def find_spec(cls, fullname, path=None, target=None):
            if fullname in ['sage.graphs.' + n for n in ('graph_generators', 'digraph_generators', 'hypergraph_generators', 'generators.trees')]:
                return importlib.util.spec_from_file_location(fullname, next(lib.glob(fullname.split('.')[-1]+'.py')) if not fullname.endswith('.trees') else next((lib / 'generators').glob('trees*.pyd')))
    sys.meta_path.insert(0, StagedGenerators)

from sage.all import graphs,digraphs,hypergraphs
from sage.features.nauty import Nauty
from sage.features.graph_generators import Buckygen,Benzene,Plantri
for feature in (Nauty,Buckygen,Benzene,Plantri):
    result = feature().is_present()
    print(result, result.reason)
    assert result
if len(sys.argv) > 1:
    for name in ('graph_generators','digraph_generators','hypergraph_generators','generators.trees'):
        assert Path(importlib.import_module('sage.graphs.'+name).__file__).resolve().is_relative_to(stage)

def number(it):
    return sum(1 for _ in it)
checks = [
    ('geng', graphs.nauty_geng('7 -c'), 853),
    ('geng integer', graphs.nauty_geng(5), 34),
    ('genbgL', graphs.nauty_genbg('2 2'), 7),
    ('genktreeg',graphs.nauty_genktreeg('6'),5),
    ('gentreeg',graphs.nauty_gentreeg('7'),11),
    ('directg',digraphs.nauty_directg(graphs.nauty_geng('-c 3')),13),
    ('genposetg',digraphs.nauty_posetg('5 o'),63),
    ('gentourng',digraphs.tournaments_nauty(5),12),
    ('genbgL hypergraphs',hypergraphs.nauty(2,2,connected=True),1),
    ('buckygen',graphs.fullerenes(20),1),
    ('benzene',graphs.fusenes(2),1),
    ('plantri',graphs.plantri_gen('10'),233),
]
for name, data, expected in checks:
    count = number(data)
    print(name,count,flush=True)
    assert count == expected,(name,count,expected)
assert all(g.is_tournament() for g in digraphs.tournaments_nauty(5))
assert next(graphs.fusenes(2)).order() == 10
assert all(g.order() == 10 and g.size() == 24 for g in graphs.plantri_gen('10'))
assert next(graphs.fullerenes(20)).is_isomorphic(graphs.DodecahedralGraph())
assert list(hypergraphs.nauty(2,2,connected=True)) == [((0,), (0,1))]
print('All graph generation checks passed.')
