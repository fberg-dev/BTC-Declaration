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

from io import BytesIO
from zipfile import ZipFile
from openpyxl import load_workbook
from ledger import SAT,number,units

class ImportIssue(ValueError):
    pass

def excel(raw,asset="BTC"):
    with ZipFile(BytesIO(raw)) as z:
        if sum(f.file_size for f in z.infolist())>30000000: raise ImportIssue("För stor arbetsbok.")
    w=load_workbook(BytesIO(raw),read_only=True,data_only=False,keep_links=False)
    try:
        if "Journal" in w:
            it=w["Journal"].values
            h=next(it)
            if h[:4] not in [("Id","Tid","Antal "+asset,"Avgift "+asset),("Id","Tid","Satoshi","Avgift sat")]:
                raise ImportIssue("Okända kolumner i Journal.")
            scale=units(asset) if h[2]=="Antal "+asset else 1
            if scale==1 and asset!="BTC":raise ImportIssue("Fel valuta.")
            for r in it:
                if not any(r):continue
                key,stamp,q,f,k,v,a=r[:7]
                yield [key,stamp,number(abs(q),scale)*(-1 if q<0 else 1),number(f,scale),k or "",number(v),number(a)]
            return
        if asset!="BTC":raise ImportIssue("Välj flik.")
        years=sorted(n for n in w.sheetnames if re.fullmatch("20[0-9]{2}",n))
        if not years or any('förslag' in n.lower() for n in w.sheetnames):
            raise ImportIssue("Flera förslag eller okänd layout. Välj kontrollkopian med årsflikar eller appens Excel-export.")
        for y in years:
            sheet=w[y]
            if tuple(c.value for c in sheet[4][:7])!=("Datum","Wallet","Typ","Köp BTC","Avyttrat BTC","Köp SEK","Brutto SEK"):
                raise ImportIssue("Den äldre kalkylen har parallella beräkningar. Välj BTC_deklaration_2024-2027_kontrollkopia.xlsx.")
            rows=[]
            for i,r in enumerate(sheet.iter_rows(min_row=6,max_col=8,values_only=True),6):
                d,wallet,k,buy,out,cost,price,charge=r
                if d=="K4 D" or (not d and buy=="Antal BTC"):break
                if not d:
                    if any(r[1:]):raise ImportIssue(f"{y}, rad {i}: datum saknas.")
                    continue
                stamp=datetime.fromisoformat(str(d)).isoformat(timespec="seconds")
                if stamp[:4]!=y:raise ImportIssue(f"Fel år på rad {i} i {y}.")
                q=number(buy or out,SAT)
                key=f"{y}-{i}-{wallet}"
                if k=="Betalningsavgift":
                    if not rows or rows[-1][1]!=stamp or rows[-1][4]!="Betalning/sälj" or rows[-1][3] or rows[-1][-1]!=number(price,100):
                        raise ImportIssue(f"Kontrollera avgiften på rad {i} i {y}.")
                    rows[-1][3]=q
                elif k=="Flyttavgift":rows.append([key,stamp,0,q,"Egen flytt",0,number(price,100)])
                elif k=="Köp":rows.append([key,stamp,q,0,k,number(cost,100),0])
                elif k=="Betalning":rows.append([key,stamp,-q,0,"Betalning/sälj",number(price,100),number(charge,100)])
                else:raise ImportIssue(f"Okänd typ på rad {i} i {y}.")
            yield from rows
        if "Wallet" in w:
            for i,r in enumerate(w["Wallet"].values,1):
                if len(r)>=4 and r[1]=="Exodus" and str(r[2]).startswith("Från "):
                    yield [f"wallet-{i}-Exodus",datetime.fromisoformat(str(r[0])).isoformat(timespec="seconds"),number(r[3],SAT),0,"Egen flytt",0,0]
    finally:w.close()

def import_book(c,raw,items=None,asset="BTC"):
    try:
        if items is None:items=list(excel(raw,asset))
        if not items:raise ImportIssue("Filen saknar transaktioner.")
        used=set()
        count=0
        for row in items:
            key,stamp,q,f,k,v,a=row
            if not re.fullmatch("[A-Za-z0-9-]{1,101}",key) or k not in ("Köp","Startsaldo","Mottaget","Betalning/sälj","Egen flytt","Ignorera","Justering",""):raise ValueError()
            if datetime.fromisoformat(stamp+"-01" if len(stamp)==7 else stamp).year not in range(2009,2100):raise ValueError()
            if k in ("Köp","Startsaldo") and (q<=0 or f or not v):raise ValueError()
            if k=="Betalning/sälj" and (q>=0 or v<a):raise ValueError()
            if k not in ("Ignorera","Justering","") and bool(f)!=bool(a) and not (k=="Betalning/sälj" and f and not a):raise ValueError()
            old=c.execute("SELECT * FROM events WHERE id=?",(key,)).fetchone()
            if not old and key.endswith("-Exodus"):
                old=next((x for x in c.execute("SELECT * FROM events WHERE length(id)=64 AND substr(stamp,1,10)=? AND qty=? AND fee=? ORDER BY stamp",(stamp[:10],q,f)) if x["id"] not in used),None)
            if old:
                if list(old)[2:4]!=[q,f] or old["stamp"][:10]!=stamp[:10] or (old["kind"] and list(old)[4:]!=[k,v,a]):
                    raise ImportIssue("En post avviker från journalen. Inga ändringar sparades.")
                used.add(old["id"])
                if not old["kind"] and k:
                    c.execute("UPDATE events SET kind=?,ore=?,feeore=? WHERE id=?",(k,v,a,old["id"]))
                    count+=1
                continue
            c.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)",row)
            count+=1
        calculate(c.execute("SELECT * FROM events ORDER BY stamp,rowid"))
        return count
    except ImportIssue:raise
    except Exception as e:raise ImportIssue("Excel kunde inte läsas. Kontrollera datum, belopp och att historiken är komplett. Inget sparades.") from e
