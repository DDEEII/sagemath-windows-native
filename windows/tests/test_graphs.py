"""Run this script under Sage's Python; pass a stage directory for pre-install testing."""
import os
from pathlib import Path
import sys
import random

if len(sys.argv) > 1:
    stage = Path(sys.argv[1]).resolve()
    lib = stage / 'lib/python3.14/site-packages/sage/graphs'
    dll_search = os.add_dll_directory(str(stage / 'bin'))
    import sage.graphs
    import sage.graphs.graph_decompositions
    sage.graphs.__path__.insert(0, str(lib))
    sage.graphs.graph_decompositions.__path__.insert(0, str(lib / 'graph_decompositions'))

from sage.all import Graph, DiGraph, graphs
from sage.graphs import bliss, mcqd
from sage.graphs.graph_decompositions import tdlib
from sage.graphs.graph_decompositions.tree_decomposition import is_valid_tree_decomposition
from sage.features.bliss import Bliss
from sage.features.mcqd import Mcqd
from sage.features.tdlib import Tdlib

for module, feature in [(bliss, Bliss), (mcqd, Mcqd), (tdlib, Tdlib)]:
    if len(sys.argv) > 1:
        assert Path(module.__file__).resolve().is_relative_to(stage)
    assert feature().is_present(), feature().is_present()
    assert feature().is_present_at_runtime()
    print(feature().is_present(), flush=True)

petersen = graphs.PetersenGraph()
renamed = petersen.relabel({i: ('vertex', (7*i+2)%10) for i in petersen}, inplace=False)
assert petersen.canonical_label(algorithm='bliss') == renamed.canonical_label(algorithm='bliss')
assert petersen.automorphism_group(algorithm='bliss').order() == 120
directed = DiGraph([(0,1), (1,2), (2,0)])
assert directed.automorphism_group(algorithm='bliss').order() == 3
print('Bliss canonical labels and automorphism groups passed.', flush=True)
assert mcqd.mcqd(Graph()) == []
assert len(mcqd.mcqd(graphs.CompleteGraph(10))) == 10
random_source = random.Random(1729)
for i in range(72):
    n = 1 + i % 16
    graph = Graph(n)
    graph.add_edges([(u,v) for u in range(n) for v in range(u) if random_source.randrange(2)])
    clique = mcqd.mcqd(graph)
    assert graph.is_clique(clique) and len(clique) == graph.clique_number(algorithm='Cliquer')
print('MCQD agreed with Cliquer on 72 graphs. Empty and complete graph checks passed.', flush=True)
for graph, expected in [(petersen,4), (renamed,4), (graphs.HouseGraph(),2), (graphs.CycleGraph(8),2), (graphs.CompleteGraph(5),4), (graphs.PathGraph(8),1)]:
    tree = tdlib.treedecomposition_exact(graph)
    assert is_valid_tree_decomposition(graph,tree)
    assert tdlib.get_width(tree) == expected
    assert graph.treewidth(algorithm='tdlib') == expected
print('TdLib produced valid optimal decompositions for all six test graphs.', flush=True)
for i in [0,1,2,3,4]:
    g = Graph(i)
    t = tdlib.treedecomposition_exact(g)
    assert tdlib.get_width(t) == (0 if i else -1)
    assert is_valid_tree_decomposition(g, t)
    assert g.canonical_label(algorithm='bliss') == g
    assert len(mcqd.mcqd(g)) == (1 if i else 0)
print('All modules passed the empty and edgeless graph checks.', flush=True)
