"""Bundle the tested Linux AMD64 Python 3.12 runtime for Docker."""
import zipfile, pathlib
root=pathlib.Path
with zipfile.ZipFile("btc.pyz","w",zipfile.ZIP_DEFLATED) as z:
    for folder,prefix in [('runtime','runtime'),('templates','templates')]:
        for f in root(folder).rglob('*'):
            if f.is_file() and '__pycache__' not in f.parts:
                z.write(f,f.as_posix())
    for f in ['app.py','ledger.py','preset.py','watcher.py','flexible.py']:
        z.write(f)
    z.writestr('__main__.py','''import tempfile,sys,os,zipfile,runpy
os.umask(0o077)
if os.geteuid()==0:
    os.chown('/data',99,100)
    os.setgroups([])
    os.setgid(100)
    os.setuid(99)
with tempfile.TemporaryDirectory() as d:
    with zipfile.ZipFile(sys.argv[0]) as z:
        z.extractall(d)
    os.chdir(d)
    sys.path[:0]=[d,d+'/runtime']
    sys.argv=['gunicorn','--no-control-socket','--bind=0.0.0.0:8080','--workers=1','--threads=4','app:app']
    runpy.run_module('gunicorn',run_name='__main__')
''')
