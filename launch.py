"""Start the bundled app on the official Python image, without registry login."""
import os, sys, subprocess, zipfile, io, base64, tempfile, hashlib
os.umask(0o077)
os.chown('/data',99,100)
os.chmod("/data",0o700)
os.setgroups([])
os.setgid(100)
os.setuid(99)
os.environ['HOME']='/tmp'
os.chdir(tempfile.mkdtemp())
zipfile.ZipFile(io.BytesIO(base64.urlsafe_b64decode(os.environ.pop('BUNDLE')))).extractall()
tag=hashlib.sha256(open('requirements.txt','rb').read()+sys.version.encode()).hexdigest()[:16]
env='/data/runtime-'+tag
py=env+'/bin/python'
if not os.path.isfile(env+'/ready'):
    subprocess.check_call([sys.executable,'-m','venv',env])
    subprocess.check_call([py,'-m','pip','install','--disable-pip-version-check','-r','requirements.txt'])
    open(env+'/ready','w').close()
os.execv(py,[py,'-m','gunicorn','--no-control-socket','--bind=0.0.0.0:8080','--workers=1','--threads=4','app:app'])
