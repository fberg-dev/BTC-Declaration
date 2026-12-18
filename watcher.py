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


def scan():
    base = os.environ["ESPLORA"].rstrip("/")
    txs = {}
    def used(addr):
        path = base+"/address/"+addr+"/txs/chain"
        url = path
        while True:
            res = requests.get(url,timeout=12,allow_redirects=False)
            res.raise_for_status()
            batch = res.json()
            txs.update((t["txid"],t) for t in batch)
            if len(batch)<25:
                return bool(batch) or url!=path
            url = path+"/"+batch[-1]["txid"]
    owned = set()
    with open("/data/watch.txt") as f:
        for line in f:
            if line.strip():
                owned.update(addresses(line.strip(),used))
    if not owned:
        raise ValueError()
    return list(movements(txs.values(),owned))


def run(save,status):
    while True:
        try:
            count = save(scan())
            status["sync"] = datetime.now(TZ).strftime("Synkad %d/%m %H:%M")
        except Exception:
            status["sync"] = "Synkfel · kontrollera Esplora, nycklar och transaktioner"
        else:
            if count and os.getenv("HA_WEBHOOK"):
                try:
                    requests.post(os.environ["HA_WEBHOOK"],json={"antal":count},timeout=8).raise_for_status()
                except Exception:
                    status["sync"] += " · notis misslyckades"
        time.sleep(60)
