import flexible, hashlib
import os, sqlite3, secrets, threading, io
from contextlib import contextmanager
from datetime import datetime
from decimal import DecimalException
from flask import Flask, request, abort, redirect, render_template, send_file, session
from openpyxl import Workbook
from pathlib import Path
from ledger import units,symbol,amount
from ledger import calculate, exodus, number, SAT, TZ

app = Flask(__name__)
app.config.update(SECRET_KEY=secrets.token_bytes(32), SESSION_COOKIE_NAME="btc_declaration",
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
app.config["MAX_CONTENT_LENGTH"] = 5000000
from werkzeug.security import generate_password_hash, check_password_hash
from preset import restore,import_book,ImportIssue
token = secrets.token_hex(32)
status = {"sync":"CSV-läge"}
app.jinja_env.globals["amount"]=amount
kinds = ["Köp","Betalning/sälj","Mottaget","Egen flytt","Startsaldo","Ignorera"]


@contextmanager
def db(asset="BTC"):
    path=os.getenv("DATABASE","/data/btc.sqlite")
    if asset!="BTC":path+="."+symbol(asset)+".sqlite"
    conn = sqlite3.connect(path,timeout=15)
    if asset!="BTC":
        conn.execute("""CREATE TABLE IF NOT EXISTS events(
          id TEXT PRIMARY KEY,stamp TEXT,qty INTEGER,fee INTEGER,
          kind TEXT DEFAULT '',ore INTEGER DEFAULT 0,feeore INTEGER DEFAULT 0)""")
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


def save(items,asset="BTC"):
    with db(asset) as c:
        c.execute("BEGIN IMMEDIATE")
        for key, stamp, qty, fee in items:
            old = c.execute("SELECT qty,fee FROM events WHERE id=?",(key,)).fetchone()
            if not old and len(key)==64:
                hit=c.execute("SELECT id FROM events WHERE (id LIKE '%-Exodus' OR id LIKE 'xlsx-%') AND substr(stamp,1,10)=? AND qty=? AND fee=? ORDER BY rowid LIMIT 1",(stamp[:10],qty,fee)).fetchone()
                if hit:
                    c.execute("UPDATE events SET id=?,stamp=? WHERE id=?",(key,stamp,hit[0]))
                    continue
            if old and tuple(old)!=(qty,fee):
                raise ValueError("Samma transaktions-id har olika belopp")
            c.execute("INSERT OR IGNORE INTO events(id,stamp,qty,fee) VALUES(?,?,?,?)",
                      (key,stamp,qty,fee))
        return c.total_changes


@app.before_request
def guard():
    if request.method=="POST" and request.form.get("token")!=token:
        return 'Sidan har gått ut. <a href="/">Öppna appen igen</a>',403
    with db() as c:
        config=c.execute("SELECT verifier FROM settings").fetchone()
    if config is None:
        if request.endpoint=="start":
            if not secrets.compare_digest(request.form.get("claim","").strip().split("#")[-1].encode(),claim.encode()):
                return render_template("welcome.html",token=token,error="Ogiltig aktiveringskod. Använd den senaste koden från containerloggen."),403
            return
        if request.path=="/" and request.method=="GET":
            return render_template("welcome.html",token=token)
        abort(403)
    if request.endpoint=="start":
        return redirect("/",303)
    if request.endpoint=="login":
        return
    if not session.get("authenticated"):
        if request.path=="/" and request.method=="GET":
            return render_template("welcome.html",login=True,token=token)
        return render_template("welcome.html",login=True,token=token,error="Logga in igen för att fortsätta."),401


def enter():
    session.clear()
    session["authenticated"]=True
    return redirect("/",303)


@app.post("/login")
def login():
    with db() as c:
        verifier=c.execute("SELECT verifier FROM settings").fetchone()[0]
    if not check_password_hash(verifier,request.form.get("pw","")):
        return render_template("welcome.html",login=True,token=token,error="Fel lösenord. Försök igen."),401
    return enter()


@app.post("/logout")
def logout():
    session.clear()
    return redirect("/",303)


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
                if file.filename.lower().endswith(".xlsx"):
                    raw=file.read()
                    try:
                        c.execute("SAVEPOINT initial")
                        import_book(c,raw)
                        c.execute("RELEASE initial")
                    except ImportIssue:
                        c.execute("ROLLBACK TO initial")
                        c.execute("RELEASE initial")
                        enter()
                        return stage(raw)
                else: restore(c,file.read())
            c.execute("INSERT INTO settings VALUES(1,?)",(verifier,))
    except (ValueError,TypeError,sqlite3.IntegrityError,OverflowError):
        return render_template("welcome.html",token=token,error="Kontrollera journalfilen. Inget har ändrats."),400
    return enter()


@app.after_request
def headers(res):
    res.headers["Cache-Control"]="no-store"
    res.headers["Referrer-Policy"]="no-referrer"
    res.headers["Content-Security-Policy"]=f"script-src 'nonce-{token}'; default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"
    return res


def currencies():
    path=Path(os.getenv("DATABASE","/data/btc.sqlite"))
    return ["BTC","SOL"]+sorted({f.name[len(path.name)+1:-7] for f in path.parent.glob(path.name+".*.sqlite") if f.name[len(path.name)+1:-7].isalnum()}-{"BTC","SOL"})

def active_asset():
    try:return symbol(request.args.get("asset") or request.form.get("currency") or "BTC")
    except ValueError:abort(400,description="Ange en valutakod, t.ex. SOL.")

@app.post("/")
def change():
    f=request.form
    asset=active_asset()
    try:
        if "file" in request.files:
            upload=request.files["file"]
            if upload.filename.lower().endswith(".xlsx"):
                raw=upload.read()
                try:
                    if f.get("manual"):raise ImportIssue()
                    with db(asset) as c:
                        c.execute("BEGIN IMMEDIATE")
                        changed=import_book(c,raw,asset=asset)
                except ImportIssue:
                    return stage(raw,asset)
                session["notice"]=f"Excel inläst · {changed} nya eller kompletterade poster."
                return redirect("/?asset="+asset)
            if upload.filename.lower().endswith(".json"):
                if asset!="BTC":raise ImportIssue("JSON stöds bara för BTC.")
                with db(asset) as c:
                    c.execute("BEGIN IMMEDIATE")
                    restore(c,upload.read())
            else:
                items=list(exodus(upload.read(),asset))
                if not items:raise ImportIssue("Inga poster för "+asset+" i CSV-filen.")
                session["notice"]=f"{save(items,asset)} nya poster · {asset}"
        else:
            key=f.get("key")
            with db(asset) as c:
                if not key:
                    key="manuell-"+secrets.token_hex(8)
                    stamp=datetime.fromisoformat(f["stamp"]).isoformat(timespec="seconds")
                    qty=number(f["qty"],units(asset))*int(f["direction"])
                    fee=number(f["fee"],units(asset))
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
                if k in ("Köp","Startsaldo","Mottaget") and (qty<=0 or fee):
                    raise ValueError()
                if k=="Betalning/sälj" and (qty>=0 or val<charge):
                    raise ValueError()
                if k!="Ignorera" and bool(fee)!=bool(charge) and not (k=="Betalning/sälj" and fee and not charge):
                    raise ValueError()
                c.execute("UPDATE events SET kind=?,ore=?,feeore=? WHERE id=?",(k,val,charge,key))
    except ImportIssue as e:
        session["notice"]=str(e)
        return redirect("/?asset="+asset)
    except (ValueError,TypeError,DecimalException,KeyError,sqlite3.IntegrityError,OverflowError):
        return "Kontrollera CSV, riktning, transaktionstyp, kronor och avgift. Gå tillbaka och försök igen.",400
    return redirect("/?asset="+asset+"&year="+str(f.get("year","")))


@app.get("/")
@app.get("/rapport.xlsx")
def index():
    asset=active_asset()
    fmt="0.00000000" if asset=="BTC" else "0.000000000"
    with db(asset) as c:
        rows=c.execute("SELECT * FROM events ORDER BY stamp,rowid").fetchall()
    today=datetime.now(TZ)
    dates=[int(r["stamp"][:4]) for r in rows] or [today.year]
    years=list(range(min(dates),max(max(dates),today.year)+1))
    year=request.args.get("year",max(dates),type=int)
    if year not in years: year=max(dates)
    only=request.path=="/" or "year" in request.args
    through=[r for r in rows if int(r["stamp"][:4])<=year] if only else rows
    earlier=[r for r in through if int(r["stamp"][:4])<year]
    selected=[r for r in through if int(r["stamp"][:4])==year]
    error=""
    first=next((r["stamp"][:10] for r in through if not r["kind"]),None)
    opening=closing=None
    try:
        prev,blocked=calculate(earlier)
        if not blocked:
            opening=next((g["saldo"] for g in reversed(list(prev.values())) if "saldo" in g),(0,0))
        report,pending=calculate(through)
        if not pending:
            closing=report.get(year,{}).get("saldo",opening)
    except ValueError as e:
        error=str(e)
        report,pending={},0
    if only:
        rows=selected
        report={y:g for y,g in report.items() if y==year}
    if request.path!="/":
        if pending or error:
            abort(409)
        book=Workbook()
        s=book.active
        s.title="K4 D utkast"
        s.append(["Inkomstår","Valuta","Grupp","Antal "+asset,"Pris SEK","Omkostnad SEK","Resultat SEK"])
        for year,g in report.items():
            for kind in ("Vinst","Förlust"):
                q,v,b=g[kind]
                if q:
                    s.append([year,asset,kind,q/units(asset),round(v,2),round(b,2),round(v-b,2)])
        if only:
            overview=book.create_sheet("Årsöversikt")
            overview.append(["Inkomstår","Deklarationsår","Ingående "+asset,"Utgående "+asset,"Ingående omkostnad SEK","Utgående omkostnad SEK"])
            overview.append([year,year+1,opening[0]/units(asset),closing[0]/units(asset),opening[1],closing[1]])
            for col in ("C2","D2"):overview[col].number_format=fmt
        t=book.create_sheet("Journal")
        t.append(["Id","Tid","Antal "+asset,"Avgift "+asset,"Typ","Öre","Avgift öre"])
        for r in rows:
            t.append([r["id"],r["stamp"],r["qty"]/units(asset),r["fee"]/units(asset),r["kind"],r["ore"],r["feeore"]])
        for sheet, cols in [(s,("D",)),(t,("C","D"))]:
            for col in cols:
                for cell in sheet[col][1:]:
                    cell.number_format=fmt
        for sheet in book:
            sheet.freeze_panes="A2"
            for col in sheet.columns:
                sheet.column_dimensions[col[0].column_letter].width=max(18,max(len(str(x.value)) for x in col)+2)
        buf=io.BytesIO()
        book.save(buf)
        buf.seek(0)
        return send_file(buf,download_name=asset+"-K4-utkast.xlsx",as_attachment=True)
    stats=dict(incoming=sum(r["qty"] for r in rows if r["kind"] in ("Köp","Startsaldo","Mottaget")),
               outgoing=sum(-r["qty"] for r in rows if r["kind"]=="Betalning/sälj"),
               fees=sum(r["fee"] for r in rows if r["kind"]!="Ignorera"))
    return render_template("index.html",asset=asset,assets=currencies(),more=session.get("sheet_id") in pending_books,scale=units(asset),year=year,years=years,opening=opening,closing=closing,
        stats=stats,first=first,notice=session.pop("notice",None),current=today.year,**locals_for_page(rows,error,pending,report,through))


def locals_for_page(rows,error,pending,report,through):
    return dict(linked=linked(),local=bool(os.getenv("ESPLORA")),rows=rows,error=error,pending=pending,report=report,token=token,
                sealed=any(r["id"].startswith("20") and "-" in r["id"] for r in through),kinds=kinds,status=status,now=datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"))


import watcher
lock=threading.Lock()
cancel=threading.Event()
with db() as c:
    c.execute("CREATE TABLE IF NOT EXISTS wallet (id INTEGER PRIMARY KEY CHECK(id=1), specs TEXT NOT NULL)")


def linked():
    with db() as c:
        row=c.execute("SELECT specs FROM wallet").fetchone()
    return bool(row and row[0])


def restart_watch():
    global cancel
    with lock:
        cancel.set()
        cancel=threading.Event()
        with db() as c:
            row=c.execute("SELECT specs FROM wallet").fetchone()
        if row and row[0]:
            keys=row[0].splitlines()
        elif row is None and os.getenv("ESPLORA") and os.path.isfile("/data/watch.txt"):
            keys=None
        else:
            status["sync"]="Ingen automatisk bevakning"
            return
        current=cancel
        def guarded(items):
            with lock:
                if current.is_set(): raise InterruptedError()
                return save(items)
        status["sync"]="Söker bekräftade transaktioner…"
        threading.Thread(target=watcher.run,args=(guarded,status,keys,current),daemon=True).start()


@app.post("/wallet")
def wallet():
    action=request.form.get("action")
    if action=="connect":
        if not os.getenv("ESPLORA") and request.form.get("consent")!="yes":
            return "Godkänn adressuppslag först.",400
        try:
            raw=request.form.get("keys","")
            if len(raw)>2000: raise ValueError()
            specs="\n".join(watcher.parse_keys(raw))
        except Exception:
            return 'Kontrollera de publika nycklarna. En per rad. <a href="/">Tillbaka</a>',400
    elif action=="disconnect":
        specs=""
    elif action=="sync" and linked():
        restart_watch()
        return redirect("/",303)
    else:
        abort(400)
    with db() as c:
        c.execute("INSERT OR REPLACE INTO wallet VALUES(1,?)",(specs,))
    restart_watch()
    return redirect("/",303)


restart_watch()


# Uploaded spreadsheets stay in process memory for a short preview only.
pending_books={}
book_lock=threading.Lock()

def stage(raw,asset="BTC"):
    session["default_asset"]=asset
    uid=secrets.token_urlsafe(24)
    with book_lock:
        if len(pending_books)>=6: pending_books.pop(next(iter(pending_books)))
        pending_books[uid]=raw
    def expire():
        with book_lock:pending_books.pop(uid,None)
    timer=threading.Timer(900,expire)
    timer.daemon=True
    timer.start()
    session['sheet_id']=uid
    return redirect('/excel',303)

@app.route('/excel',methods=['GET','POST'])
def mapping():
    uid=session.get('sheet_id')
    with book_lock:raw=pending_books.get(uid)
    f=request.form
    if not raw or f.get('action')=='cancel':
        with book_lock:pending_books.pop(uid,None)
        session.pop("sheet_id",None)
        return redirect('/')
    try:ctx=flexible.table(raw,f,session.get("default_asset","BTC"))
    except Exception:
        session["notice"]="Filen kunde inte läsas. Kontrollera att den är en oskyddad XLSX-fil."
        return redirect('/')
    asset=ctx["asset"]
    entries=[]; notes=[]; error=''; conflicts=[]; summary={}; same=0
    try:
        entries,notes=flexible.parse(ctx)
        cols=('id','stamp','qty','fee','kind','ore','feeore')
        try:summary,_=calculate(sorted([dict(zip(cols,x)) for x in entries],key=lambda r:r['stamp']))
        except ValueError:notes.append("Filen saknar ingående saldo. Kontrolleras mot journalen vid import.")
        with db(asset) as c:
            c.execute('BEGIN IMMEDIATE')
            existing=c.execute('SELECT * FROM events ORDER BY stamp,rowid').fetchall()
            used=set()
            for row in entries:
                key,d,q,fee,k,v,a=row
                hits=[r for r in existing if r['id']==key or (r['stamp'][:7]==d[:7] and r['qty']==q and r['fee']==fee and r['id'] not in used)]
                if hits:
                    x=hits[0];used.add(x['id'])
                    if x['id']==key and list(x)==row:same+=1
                    else:conflicts.append((d,q,v,x['ore']))
            signature=hashlib.sha256(repr((uid,asset,ctx['sheet'],ctx['header'],entries,notes)).encode()).hexdigest()
            if f.get('action')=='apply' and session.get('preview')!=signature:
                notes.append('Urvalet har ändrats. Granska den nya förhandsvisningen och bekräfta igen.')
            elif not conflicts and f.get('action')=='apply':
                if not f.get('confirmed'):raise ImportIssue("Bekräfta förhandsvisningen.")
                changed=import_book(c,None,entries)
                session['notice']=f"Excel inläst · {changed} nya poster."
                return redirect('/?asset='+asset)
        session["preview"]=signature
    except ValueError as e:error=str(e)
    return render_template('mapping.html',token=token,error=error,entries=entries,notes=notes,
        conflicts=conflicts,summary=summary,same=same,**ctx)


@app.get("/alla.xlsx")
def all_assets():
    year=request.args.get("year",type=int)
    if not year or not 2009<=year<=2100:abort(400)
    book=Workbook()
    s=book.active
    s.title="K4 D utkast"
    s.append(["Inkomstår","Valuta","Grupp","Antal","Pris SEK","Omkostnad SEK","Resultat SEK"])
    balances=book.create_sheet("Årsöversikt")
    balances.append(["Inkomstår","Valuta","Saldo","Omkostnad SEK","Kontroll"])
    for coin in currencies():
        with db(coin) as c:
            records=c.execute("SELECT * FROM events WHERE stamp < ? ORDER BY stamp,rowid",(str(year+1),)).fetchall()
        if not records:continue
        try:
            groups,n=calculate(records)
            if n:raise ValueError()
        except ValueError:
            session["notice"]=f"Granska {coin} innan du exporterar alla valutor."
            return redirect(f"/?asset={coin}&year={year}")
        fmt="0.00000000" if coin=="BTC" else "0.000000000"
        q,cost=next((x["saldo"] for x in reversed(list(groups.values())) if "saldo" in x),(0,0))
        note="Kontrollera mottaget med 0 kr" if any(r["kind"]=="Mottaget" and not r["ore"] for r in records) else ""
        balances.append([year,coin,q/units(coin),round(cost,2),note])
        balances.cell(balances.max_row,3).number_format=fmt
        if year not in groups:continue
        for category in ("Vinst","Förlust"):
            q,v,b=groups[year][category]
            if q:
                s.append([year,coin,category,q/units(coin),round(v,2),round(b,2),round(v-b,2)])
                s.cell(s.max_row,4).number_format=fmt
    for sheet in book:
        sheet.freeze_panes="A2"
        for col in sheet.columns:sheet.column_dimensions[col[0].column_letter].width=30
    stream=io.BytesIO()
    book.save(stream)
    stream.seek(0)
    return send_file(stream,download_name=f"K4-alla-{year}.xlsx",as_attachment=True)
