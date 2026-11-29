"""Reuse the current folder's running console, or open a new local instance."""
import hashlib
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request
import webbrowser
from phone_setup import loopback_port

ROOT=Path(__file__).resolve().parent
port = loopback_port(os.getenv('AX_CONSOLE_PORT', '8765'))
address = f'http://127.0.0.1:{port}'
if __name__=='__main__':
    try:
        with urllib.request.urlopen(address+'/api/about',timeout=2) as reply:
            product=json.load(reply)
        if product.get('instance')!=hashlib.sha256(str(ROOT).encode()).hexdigest():
            sys.exit(f'Port {port} is in use. Select an available AX_CONSOLE_PORT and AX_CALLBACK_PORT.')
        webbrowser.open(address)
    except urllib.error.HTTPError:
        sys.exit(f'Port {port} is in use. Select an available AX_CONSOLE_PORT and AX_CALLBACK_PORT.')
    except urllib.error.URLError:
        import runpy
        sys.argv=['app.py','--open']
        runpy.run_path(str(ROOT/'app.py'),run_name='__main__')

