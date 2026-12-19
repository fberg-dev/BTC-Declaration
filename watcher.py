import os, time, requests
from datetime import datetime
from embit import bip32, script
from ledger import TZ


def addresses(spec, used):
    mode, raw = spec.split(":")
    if not raw.startswith(("xpub","zpub","ypub")):
        raise ValueError()
    root = bip32.HDKey.from_base58(raw)
    if root.is_private:
        raise ValueError()
    formats = {"44":script.p2pkh,"84":script.p2wpkh,
               "49":lambda k:script.p2sh(script.p2wpkh(k)),"86":script.p2tr}
    for b in (0,1):
        gap = i = 0
        branch = root.child(b)
        while gap < 20:
            addr = formats[mode](branch.child(i).get_public_key()).address()
            gap = 0 if used(addr) else gap+1
            yield addr
            i += 1


def movements(txs, owned):
    for tx in txs:
        if not tx["status"]["confirmed"]:
            continue
        inputs = [v["prevout"] for v in tx["vin"] if v.get("prevout")]
        ours = [v for v in inputs if v.get("scriptpubkey_address") in owned]
        if ours and len(ours)!=len(inputs):
            raise ValueError("Mixed inputs")
        incoming = sum(v["value"] for v in tx["vout"] if v.get("scriptpubkey_address") in owned)
        fee = tx["fee"] if ours else 0
        qty = incoming-sum(v["value"] for v in ours)+fee
        stamp = datetime.fromtimestamp(tx["status"]["block_time"],TZ)
        yield tx["txid"],stamp.replace(tzinfo=None).isoformat(timespec="seconds"),qty,fee


def parse_keys(raw):
    import re
    keys=[]
    for line in raw.strip().splitlines():
        if not line.strip(): continue
        match=re.fullmatch(r'(?:(44|49|84|86):)?([xyz]pub[1-9A-HJ-NP-Za-km-z]{100,115})',line.strip())
        if not match: raise ValueError()
        mode,key=match.groups()
        spec=(mode or {"x":"44","z":"84","y":"49"}[key[0]])+":"+key
        next(addresses(spec,lambda a:False))
        if spec not in keys: keys.append(spec)
    if not 1<=len(keys)<=12: raise ValueError()
    return keys


def scan(keys=None,stop=None):
    base = (os.environ["ESPLORA"] if keys is None else os.getenv("ESPLORA") or "https://blockstream.info/api").rstrip("/")
    txs = {}
    def used(addr):
        path = base+"/address/"+addr+"/txs/chain"
        url = path
        while True:
            if stop and stop.wait(1 if not os.getenv("ESPLORA") else 0):
                raise InterruptedError()
            res = requests.get(url,timeout=12,allow_redirects=False)
            res.raise_for_status()
            batch = res.json()
            txs.update((t["txid"],t) for t in batch)
            if len(batch)<25:
                return bool(batch) or url!=path
            url = path+"/"+batch[-1]["txid"]
    owned = set()
    if keys is None:
        with open("/data/watch.txt") as f:
            keys=[line.strip() for line in f if line.strip()]
    for line in keys:
        owned.update(addresses(line,used))
    if not owned:
        raise ValueError()
    return list(movements(txs.values(),owned))


def run(save,status,keys=None,stop=None):
    while True:
        try:
            rows=scan(keys,stop)
            if stop and stop.is_set(): return
            count = save(sorted(rows,key=lambda row:row[1]))
            status["sync"] = datetime.now(TZ).strftime("Synkad %d/%m %H:%M")+f" · {len(rows)} hittade · {count} nya"
        except InterruptedError:
            return
        except requests.RequestException:
            status["sync"]="Nätverksfel · försöker igen automatiskt"
        except Exception:
            status["sync"] = "Synkfel · kontrollera Esplora, nycklar och transaktioner"
        else:
            if count and os.getenv("HA_WEBHOOK"):
                try:
                    requests.post(os.environ["HA_WEBHOOK"],json={"antal":count},timeout=8).raise_for_status()
                except Exception:
                    status["sync"] += " · notis misslyckades"
        if stop:
            if stop.wait(300): return
        else: time.sleep(60)
