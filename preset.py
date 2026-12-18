"""Load a local journal once, never overwrite existing records."""
import json,re
from ledger import calculate
from datetime import datetime

def restore(c, raw):
    if c.execute("SELECT 1 FROM events").fetchone():
        raise ValueError("Journalen innehåller redan poster.")
    rows=json.loads(raw)
    if not isinstance(rows,list) or not rows:
        raise ValueError()
    for row in rows:
        key,stamp,q,f,k,v,a=row
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,100}",key):
            raise ValueError()
        datetime.fromisoformat(stamp)
        if k not in ("Köp","Egen flytt","Betalning/sälj") or any(type(i)!=int or abs(i)>2100000000000000 for i in [q,f,v,a]) or min(f,v,a)<0:
            raise ValueError()
        c.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)",row)
    report,pending=calculate(c.execute("SELECT * FROM events ORDER BY stamp,rowid"))
    if pending or not report:
        raise ValueError()
    c.execute("CREATE TABLE IF NOT EXISTS imported (id TEXT PRIMARY KEY)")
    c.execute("INSERT INTO imported VALUES('local')")
