from jupyter_client import KernelManager
from jupyter_client.kernelspec import KernelSpecManager
from pathlib import Path
import json,sys
print(KernelSpecManager().find_kernel_specs(),flush=True)
km=KernelManager(kernel_name="sagemath")
km.start_kernel()
try:
    kc=km.client()
    kc.start_channels()
    try:
        kc.wait_for_ready(timeout=75)
        msg_id=kc.execute("R.<x> = QQ[]\nprint((x+1)^3)\nprint(2^10, 1/3 + 1/6)")
        output=''
        while True:
            m=kc.get_iopub_msg(timeout=30)
            if m['parent_header'].get('msg_id')!=msg_id: continue
            content=m['content']
            if m['msg_type']=='stream': output+=content['text']
            if m['msg_type']=='error':raise ValueError(content)
            if m['msg_type']=='status' and content['execution_state']=='idle':break
        print(output,flush=True)
        assert 'x^3 + 3*x^2 + 3*x + 1' in output and '1024 1/2' in output
    finally:
        kc.stop_channels()
finally:
    km.shutdown_kernel(now=True)
print('Sage Jupyter kernel OK')
