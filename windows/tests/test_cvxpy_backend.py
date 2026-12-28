from sage.numerical.backends.generic_backend import get_solver
from sage.numerical.mip import MixedIntegerLinearProgram
from copy import copy
import pytest

def test_change_type_after_constraint():
    p=get_solver(solver='CVXPY/HIGHS')
    p.add_variable(obj=1, upper_bound=3.5)
    p.add_linear_constraint([(0,1)], None, 2.75)
    for vtype,answer in [(1,2),(0,1),(-1,2.75)]:
        p.set_variable_type(0,vtype)
        assert p.solve()==0
        assert p.get_objective_value()==pytest.approx(answer)

def test_columns():
    p=get_solver(solver='CVXPY/HIGHS')
    p.add_linear_constraint([], 2, 4, name='interval')
    p.add_linear_constraint([], None, 3)
    p.add_col((i for i in [0,1]), iter([1,1]))
    assert p.row_name(0)=='interval'
    assert p.nrows()==2
    p.objective_coefficient(0,1)
    assert p.solve()==0 and p.get_objective_value()==pytest.approx(3)
    p.objective_coefficient(0,-1)
    assert p.solve()==0 and p.get_objective_value()==pytest.approx(-2)

def test_generators():
    p=get_solver(solver='CVXPY/HIGHS')
    p.add_variables(2)
    p.add_linear_constraint(zip([0,1],[1,2]), 5,5)
    p.set_objective([1,1])
    assert p.solve()==0 and p.get_objective_value()==pytest.approx(5)
    p.problem_name('copy')
    c=copy(p)
    assert c.problem_name()=='copy'
    c.add_col([2],[1])
    assert c.ncols()==3 and p.ncols()==2
    assert c.row(2)==([0,1,2],[1,2,1])
    assert p.row(2)==([0,1],[1,2])

def test_sage():
    program=MixedIntegerLinearProgram(solver='CVXPY/HIGHS',maximization=True)
    v=program.new_variable(nonnegative=True)
    program.add_constraint(v[0]+v[1]<=6)
    program.add_constraint(v[0]<=4)
    program.set_objective(3*v[0]+v[1])
    assert program.solve()==pytest.approx(14)
