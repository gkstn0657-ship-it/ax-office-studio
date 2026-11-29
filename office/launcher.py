"""Reuse the current folder's running console, or open a new local instance."""
import hashlib
import json
from pathlib import Path
import sys
import urllib.error
import urllib.request
import webbrowser

ROOT=Path(__file__).resolve().parent
address='http://127.0.0.1:8765'
if __name__=='__main__':
    try:
        with urllib.request.urlopen(address+'/api/about',timeout=2) as reply:
            product=json.load(reply)
        if product.get('instance')!=hashlib.sha256(str(ROOT).encode()).hexdigest():
            sys.exit('Port 8765 is in use by another application. Run app.py --open --port 8767.')
        webbrowser.open(address)
    except urllib.error.HTTPError:
        sys.exit('Port 8765 is in use by another application. Run app.py --open --port 8767.')
    except urllib.error.URLError:
        import runpy
        sys.argv=['app.py','--open']
        runpy.run_path(str(ROOT/'app.py'),run_name='__main__')

