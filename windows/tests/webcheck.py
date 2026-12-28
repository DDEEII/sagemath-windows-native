"""Check a private loopback Jupyter server and stop only the child we started."""
import json,os,secrets,socket,subprocess,sys,time,urllib.request
from pathlib import Path
base=Path.cwd()
(base/'private/work').mkdir(exist_ok=True,parents=True)
with socket.socket() as s:
    s.bind(('127.0.0.1',0));port=s.getsockname()[1]
root='http://127.0.0.1:%s'%port
token=secrets.token_urlsafe()
def request(path,method='GET',body=None):
    r=urllib.request.Request(root+path,data=body,method=method,headers={'Authorization':'token '+token,'Content-Type':'application/json'})
    op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(r,timeout=20) as response: return response.read()
kind=sys.argv[1] if len(sys.argv)>1 else 'jupyterlab'
args=[sys.executable,'-m',kind,'--no-browser','--ip=127.0.0.1',f'--port={port}','--ServerApp.port_retries=0','--ServerApp.root_dir='+str(base/'private/work'),'--LabApp.extension_manager=readonly']
with open(os.devnull,'wb') as log:
    p=subprocess.Popen(args,cwd=base/'private/work',env=dict(os.environ,JUPYTER_TOKEN=token),stdout=log,stderr=subprocess.STDOUT)
    try:
        for _ in range(90):
            if p.poll() is not None: raise RuntimeError(f'Server process exited ({p.returncode})')
            try:
                resp=json.loads(request('/api/kernelspecs')); break
            except (urllib.error.URLError,ConnectionError):
                time.sleep(.5)
        else: raise RuntimeError('Timed out')
        print('default',resp['default'],'kernels',list(resp['kernelspecs']))
        assert resp['default']=='sagemath'
        for uri in ['/lab','/tree']:
            response=request(uri)
            assert b'<!doctype html>' in response.lower()
            print(uri,len(response),'bytes')
        child=json.loads(request('/api/kernels','POST',b'{}'))
        print('kernel',child['name'])
        assert child['name']=='sagemath'
        from jupyter_client import BlockingKernelClient
        conn=Path(os.environ['JUPYTER_RUNTIME_DIR'])/('kernel-'+child['id']+'.json')
        client=BlockingKernelClient(connection_file=str(conn))
        client.load_connection_file()
        client.start_channels()
        try:
            info=client.kernel_info(reply=True,timeout=60)
            assert info["content"]["implementation"]=="sage", info["content"]
            reply=client.execute('assert 2^10 == 1024; assert (1/3 + 1/6) == QQ(1)/2',reply=True,timeout=20)
            assert reply['content']['status']=='ok',reply['content']
            print('server kernel calculation OK')
        finally:
            client.stop_channels()
        request('/api/kernels/'+child['id'],'DELETE')
    finally:
        if p.poll() is None:
            try:
                request('/api/shutdown','POST',b'{}');p.wait(timeout=8)
            except Exception:
                p.terminate();p.wait(5)
print(kind,'OK')
