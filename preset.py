"""One-time, authenticated import of a private journal."""
import base64, json, os, hashlib, zlib
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from ledger import calculate

def unlock(password, db):
    raw = base64.urlsafe_b64decode(os.environ["SEALED"])
    # The key comes from a machine-generated 192-bit password.
    try:
        data = AESGCM(hashlib.sha256(password.encode()).digest()).decrypt(raw[:12],raw[12:],b"journal-v1")
    except InvalidTag:
        return False
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("CREATE TABLE IF NOT EXISTS imported (id TEXT PRIMARY KEY)")
        if c.execute("SELECT 1 FROM imported").fetchone():
            return True
        if c.execute("SELECT 1 FROM events").fetchone():
            raise ValueError("En befintlig journal får inte skrivas över")
        rows=json.loads(zlib.decompress(data))
        c.executemany("INSERT INTO events VALUES(?,?,?,?,?,?,?)",rows)
        report,pending=calculate(c.execute("SELECT * FROM events ORDER BY stamp,rowid"))
        if pending or not report:
            raise ValueError("Kunde inte läsa historiken")
        c.execute("INSERT INTO imported VALUES(?)",(hashlib.sha256(raw).hexdigest(),))
    return True
