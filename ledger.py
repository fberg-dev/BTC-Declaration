from decimal import Decimal as D, getcontext
from datetime import datetime
from zoneinfo import ZoneInfo
import csv, io, re

getcontext().prec = 38
SAT = 100000000
TZ = ZoneInfo("Europe/Stockholm")


def number(s, scale=1):
    x = D(str(s or 0).strip().replace(",", ".")) * scale
    if not x.is_finite() or not 0 <= x <= 21000000 * SAT or x != int(x):
        raise ValueError("Felaktig precision eller belopp")
    return int(x)


def exodus(data):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if not {"DATE","TYPE","INCURRENCY","OUTCURRENCY","FEEAMOUNT"} <= set(reader.fieldnames or []):
        raise ValueError("Välj Exodus CSV")
    for r in reader:
        if "BTC" not in (r["INCURRENCY"],r["OUTCURRENCY"],r["FEECURRENCY"]):
            continue
        incoming = r["TYPE"] == "deposit" and r["INCURRENCY"] == "BTC"
        if not incoming and not (r["TYPE"] == "withdrawal" and r["OUTCURRENCY"] == "BTC"):
            raise ValueError("Byte kräver manuell hantering")
        key = "IN" if incoming else "OUT"
        tx = r[key+"TXID"].strip().lower()
        if not re.fullmatch("[a-f0-9]{64}",tx):
            raise ValueError("Ogiltigt transaktions-id")
        qty = number(abs(D(r[key+"AMOUNT"])), SAT)
        fee = number(abs(D(r["FEEAMOUNT"] or 0)), SAT) if r["FEECURRENCY"]=="BTC" else 0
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
        if kind in ("Köp","Startsaldo"):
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
