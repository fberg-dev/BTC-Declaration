import os, sqlite3, secrets, threading, io
from contextlib import contextmanager
from datetime import datetime
from decimal import DecimalException
from flask import Flask, request, abort, redirect, render_template, send_file, Response
from openpyxl import Workbook
from ledger import calculate, exodus, number, SAT, TZ

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 5000000
from werkzeug.security import generate_password_hash, check_password_hash
from preset import restore
token = secrets.token_hex(32)
status = {"sync":"CSV-läge"}
kinds = ["Köp","Betalning/sälj","Egen flytt","Startsaldo","Ignorera"]


@contextmanager
def db():
    conn = sqlite3.connect(os.getenv("DATABASE","/data/btc.sqlite"),timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


with db() as c:
    c.execute("""CREATE TABLE IF NOT EXISTS events(
      id TEXT PRIMARY KEY,stamp TEXT,qty INTEGER,fee INTEGER,
      kind TEXT DEFAULT '',ore INTEGER DEFAULT 0,feeore INTEGER DEFAULT 0)""")


    c.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), verifier TEXT NOT NULL)")
    legacy=os.getenv("PASSWORD")
    if legacy and not c.execute("SELECT 1 FROM settings").fetchone():
        c.execute("INSERT INTO settings VALUES(1,?)",(generate_password_hash(legacy),))
    if os.getenv("SEALED"):
        raise RuntimeError("Använd den nya mallen utan SEALED")


claim=os.environ.get("FIRST_OPEN") or secrets.token_urlsafe(32)
with db() as c:
    if not os.getenv("FIRST_OPEN") and not c.execute("SELECT 1 FROM settings").fetchone():
        print("Öppna WebUI med suffixet /#"+claim,flush=True)


def save(items):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        for key, stamp, qty, fee in items:
            old = c.execute("SELECT qty,fee FROM events WHERE id=?",(key,)).fetchone()
            if old and tuple(old)!=(qty,fee):
                raise ValueError("Samma transaktions-id har olika belopp")
            c.execute("INSERT OR IGNORE INTO events(id,stamp,qty,fee) VALUES(?,?,?,?)",
                      (key,stamp,qty,fee))
        return c.total_changes


@app.before_request
def guard():
    if request.method=="POST" and request.form.get("token")!=token:
        abort(403)
    with db() as c:
        config=c.execute("SELECT verifier FROM settings").fetchone()
    if config is None:
        if request.endpoint=="start":
            if not secrets.compare_digest(request.form.get("claim","").encode(),claim.encode()):
                abort(403)
            return
        if request.path=="/" and request.method=="GET":
            return render_template("welcome.html",token=token)
        abort(403)
    if request.endpoint=="start":
        abort(409)
    auth=request.authorization
    if not config[0] or (not auth or auth.type!="basic" or auth.username!="btc" or
                      not check_password_hash(config[0],auth.password or "")):
        return Response("Logga in",401,{"WWW-Authenticate":'Basic realm="BTC", charset="UTF-8"'})


@app.post("/start")
def start():
    pw=request.form.get("pw","")
    if not pw: abort(400)
    verifier=generate_password_hash(pw)
    file=request.files.get("journal")
    try:
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM settings").fetchone():
                abort(409)
            if file:
                restore(c,file.read())
            c.execute("INSERT INTO settings VALUES(1,?)",(verifier,))
    except (ValueError,TypeError,sqlite3.IntegrityError,OverflowError):
        return render_template("welcome.html",token=token,error="Kontrollera journalfilen. Inget har ändrats."),400
    return redirect("/")


@app.after_request
def headers(res):
    res.headers["Cache-Control"]="no-store"
    res.headers["Referrer-Policy"]="no-referrer"
    res.headers["Content-Security-Policy"]=f"script-src 'nonce-{token}'; default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"
    return res


@app.post("/")
def change():
    f=request.form
    try:
        if "file" in request.files:
            upload=request.files["file"]
            if upload.filename.lower().endswith(".json"):
                with db() as c:
                    c.execute("BEGIN IMMEDIATE")
                    restore(c,upload.read())
            else:
                save(exodus(upload.read()))
        else:
            key=f.get("key")
            with db() as c:
                if not key:
                    key="manuell-"+secrets.token_hex(8)
                    stamp=datetime.fromisoformat(f["stamp"]).isoformat(timespec="seconds")
                    qty=number(f["qty"],SAT)*int(f["direction"])
                    fee=number(f["fee"],SAT)
                    if f["direction"] not in ("1","-1") or not (qty or fee):
                        raise ValueError()
                    c.execute("INSERT INTO events(id,stamp,qty,fee) VALUES(?,?,?,?)",(key,stamp,qty,fee))
                else:
                    qty,fee=c.execute("SELECT qty,fee FROM events WHERE id=?",(key,)).fetchone()
                k=f["kind"]
                val=number(f["value"],100)
                charge=number(f["charge"],100)
                if k not in kinds or (k in kinds[:2]+["Startsaldo"] and not val):
                    raise ValueError()
                if k in ("Köp","Startsaldo") and (qty<=0 or fee):
                    raise ValueError()
                if k=="Betalning/sälj" and (qty>=0 or val<charge):
                    raise ValueError()
                if k!="Ignorera" and bool(fee)!=bool(charge):
                    raise ValueError()
                c.execute("UPDATE events SET kind=?,ore=?,feeore=? WHERE id=?",(k,val,charge,key))
    except (ValueError,TypeError,DecimalException,KeyError,sqlite3.IntegrityError,OverflowError):
        return "Kontrollera CSV, riktning, transaktionstyp, kronor och avgift. Gå tillbaka och försök igen.",400
    return redirect("/")


@app.get("/")
@app.get("/rapport.xlsx")
def index():
    with db() as c:
        rows=c.execute("SELECT * FROM events ORDER BY stamp,rowid").fetchall()
    error=""
    try:
        report,pending=calculate(rows)
    except ValueError as e:
        error=str(e)
        report,pending={},0
    if request.path!="/":
        if pending or error:
            abort(409)
        book=Workbook()
        s=book.active
        s.title="K4 D utkast"
        s.append(["Inkomstår","Valuta","Grupp","Antal BTC","Pris SEK","Omkostnad SEK","Resultat SEK"])
        for year,g in report.items():
            for kind in ("Vinst","Förlust"):
                q,v,b=g[kind]
                if q:
                    s.append([year,"BTC",kind,q/SAT,round(v,2),round(b,2),round(v-b,2)])
        t=book.create_sheet("Journal")
        t.append(["Id","Tid","Satoshi","Avgift sat","Typ","Öre","Avgift öre"])
        for r in rows:
            t.append(list(r))
        for sheet in book:
            sheet.freeze_panes="A2"
            for col in sheet.columns:
                sheet.column_dimensions[col[0].column_letter].width=max(18,max(len(str(x.value)) for x in col)+2)
        buf=io.BytesIO()
        book.save(buf)
        buf.seek(0)
        return send_file(buf,download_name="BTC-K4-utkast.xlsx",as_attachment=True)
    return render_template("index.html",**locals_for_page(rows,error,pending,report))


def locals_for_page(rows,error,pending,report):
    return dict(rows=rows,error=error,pending=pending,report=report,token=token,
                sealed=any(r["id"].startswith("20") and "-" in r["id"] for r in rows),kinds=kinds,status=status,now=datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"))


if os.getenv("ESPLORA"):
    import watcher
    status["sync"]="Synkar…"
    threading.Thread(target=watcher.run,args=(save,status),daemon=True).start()
