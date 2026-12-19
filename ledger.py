from decimal import Decimal as D, getcontext
from datetime import datetime
from zoneinfo import ZoneInfo
import csv, io, re

getcontext().prec = 38
SAT = 100000000
TZ = ZoneInfo("Europe/Stockholm")


def symbol(v):
    v=str(v).strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{1,16}",v) or not re.search("[A-Z]",v):
        raise ValueError("Ogiltig valutakod")
    return v

def units(asset):
    return SAT if asset=="BTC" else 10**9

def amount(n,asset):
    return format(D(n)/units(asset),".8f" if asset=="BTC" else ".9f").replace(".",",")

def number(s, scale=1):
    x = D(str(s or 0).strip().replace(",", ".")) * scale
    if not x.is_finite() or not 0 <= x <= 9223372036854775807 or x != int(x):
        raise ValueError("Felaktig precision eller belopp")
    return int(x)


def exodus(data,asset="BTC"):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if not {"DATE","TYPE","INCURRENCY","OUTCURRENCY","FEEAMOUNT"} <= set(reader.fieldnames or []):
        raise ValueError("Välj Exodus CSV")
    for r in reader:
        if asset not in (r["INCURRENCY"],r["OUTCURRENCY"],r["FEECURRENCY"]):
            continue
        incoming = r["TYPE"] == "deposit" and r["INCURRENCY"] == asset
        if not incoming and not (r["TYPE"] == "withdrawal" and r["OUTCURRENCY"] == asset):
            raise ValueError("Byte kräver manuell hantering")
        key = "IN" if incoming else "OUT"
        tx = r[key+"TXID"].strip().lower()
        if asset!="BTC":
            import hashlib
            raw=r[key+"TXID"].strip()
            if not raw: raise ValueError()
            tx="tx-"+hashlib.sha256(raw.encode()).hexdigest()
        elif not re.fullmatch("[a-f0-9]{64}",tx):
            raise ValueError("Ogiltigt transaktions-id")
        qty = number(abs(D(r[key+"AMOUNT"])), units(asset))
        if r["FEEAMOUNT"] and r["FEECURRENCY"]!=asset and D(r["FEEAMOUNT"]):raise ValueError()
        fee = number(abs(D(r["FEEAMOUNT"] or 0)), units(asset)) if r["FEECURRENCY"]==asset else 0
        stamp = datetime.fromisoformat(r["DATE"]).astimezone(TZ).replace(tzinfo=None)
        yield tx, stamp.isoformat(timespec="seconds"), qty if incoming else -qty, fee


def calculate(rows):
    balance = 0
    cost = D(0)
    report = {}
    pending = 0
    for r in rows:
        year = int(r["stamp"][:4])
        group = report.setdefault(year,{"Vinst":[0,D(0),D(0)],"Förlust":[0,D(0),D(0)]})
        kind, qty, fee = r["kind"], r["qty"], r["fee"]
        if kind == "Ignorera":
            continue
        if not kind:
            pending += 1
        if pending:
            continue
        price = D(r["ore"])/100
        charge = D(r["feeore"])/100
        if kind in ("Köp","Startsaldo","Mottaget"):
            balance += qty
            cost += price
        parts = []
        if kind == "Justering":
            if qty or fee<=0 or fee>balance:raise ValueError("Felaktig justering vid "+r["stamp"])
            cost-=cost*fee/balance
            balance-=fee
            fee=0
        if kind == "Betalning/sälj" and fee and not charge:
            parts.append((-qty+fee,price))
            fee=0
        elif kind == "Betalning/sälj":
            parts.append((-qty,price-charge))
        if fee:
            parts.append((fee,charge))
        for amount, value in parts:
            if amount <= 0 or amount > balance:
                raise ValueError("Otillräckligt saldo vid "+r["stamp"]+". Kontrollera historiken.")
            basis = cost*amount/balance
            balance -= amount
            cost -= basis
            line = group["Vinst" if value >= basis else "Förlust"]
            line[0] += amount
            line[1] += value
            line[2] += basis
        group["saldo"] = (balance,cost)
    return report,pending
