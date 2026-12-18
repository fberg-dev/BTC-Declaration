import os, sqlite3, secrets, threading, io
from contextlib import contextmanager
from datetime import datetime
from decimal import DecimalException
from flask import Flask, request, abort, redirect, render_template, send_file, Response
from openpyxl import Workbook
from ledger import calculate, exodus, number, SAT, TZ

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 5000000
password = os.getenv("PASSWORD","")
sealed = bool(os.getenv("SEALED"))
from werkzeug.security import generate_password_hash, check_password_hash
verification = ""
def authorized(value):
    global verification
    if sealed:
        if verification:
            return check_password_hash(verification,value)
        from preset import unlock
        if not unlock(value,db):
            return False
        verification=generate_password_hash(value)
        return True
    return secrets.compare_digest(value.encode(),password.encode())

if sealed and password: raise RuntimeError("Välj en inloggningsmetod")
if not sealed and len(password)<16:
    raise RuntimeError("Minst 16 tecken")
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
    auth = request.authorization
    if not auth or auth.type!="basic" or auth.username!="btc" or not authorized(auth.password or ""):
        return Response("Logga in",401,{"WWW-Authenticate":'Basic realm="BTC", charset="UTF-8"'})
    if request.method=="POST" and request.form.get("token")!=token:
        abort(403)


@app.after_request
def headers(res):
    res.headers["Cache-Control"]="no-store"
    res.headers["Content-Security-Policy"]="default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"
    return res


@app.post("/")
def change():
    f=request.form
    try:
        if "file" in request.files:
            save(exodus(request.files["file"].read()))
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
    except (ValueError,TypeError,DecimalException,KeyError,OverflowError):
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
                sealed=sealed,kinds=kinds,status=status,now=datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"))


if os.getenv("ESPLORA"):
    import watcher
    status["sync"]="Synkar…"
    threading.Thread(target=watcher.run,args=(save,status),daemon=True).start()
