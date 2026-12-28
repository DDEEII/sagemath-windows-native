"""Exercise actual Windows GP and Singular processes, including restarts."""
from pathlib import Path
import sys
from sage.all import gp, singular
from sage.interfaces.quit import is_running, expect_quitall
from sage.interfaces.singular import SingularError


def verify(app):
    child = None
    try:
        app._start()
        child = app.expect()
        child.timeout = 10
        pid = app.pid()
        assert app.is_running() and is_running(pid)
        assert str(app('1+1')) == '2'
        assert app.eval('2+3') == '5'
        assert app.eval('1+' * 700 + '0') == '700'
        assert app.pid() == pid
        if app is gp:
            assert Path(gp.get_default('datadir')).resolve() == (Path(sys.prefix) / 'share/pari').resolve()
            assert gp.eval('version()') == '[2, 17, 3]'
            assert str(gp(7) + gp(3)) == '10'
            assert gp.eval('aa=18;') == ''
            assert gp.eval('aa*2') == '36'
            assert '***' in gp.eval('1/0')
        else:
            assert str(singular('26') - singular('5')) == '21'
            ring = singular.ring(0, '(x,y)', 'dp')
            assert str(singular('(x+y)^2')) == 'x^2+2*x*y+y^2'
            assert singular.eval('factorial(5)') == '120'
            assert singular.eval('2+2; // comment') == '4'
            assert singular.eval('print("abc//def")') == 'abc//def'
            try:
                singular.eval('x/0')
            except SingularError as exc:
                assert 'SAGE_REPLY_' not in str(exc)
            else:
                raise AssertionError('Expected a SingularError on division by zero')
        assert app.eval('3+5') == '8'
        assert app.pid() == pid
        app.quit()
        assert child.closed and child.proc.poll() is not None
        assert not app.is_running()
        app._start()
        child = app.expect()
        child.timeout = 10
        assert str(app('9*8')) == '72'
        print(app, 'arithmetic, state, file input, error recovery and restart OK')
    finally:
        app.quit()
        if child is not None:
            assert child.closed and child.proc.poll() is not None


if __name__ == '__main__':
    verify(gp)
    verify(singular)
    expect_quitall()
