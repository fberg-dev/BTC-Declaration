import os
os.umask(0o077)
if os.geteuid()==0:
    if not os.access('/data',os.W_OK) or os.stat('/data').st_uid!=99:
        os.chown('/data',99,100)
    os.setgroups([])
    os.setgid(100)
    os.setuid(99)
os.execvp('gunicorn',['gunicorn','--no-control-socket','--bind=0.0.0.0:8080','--workers=1','--threads=4','app:app'])
