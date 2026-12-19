import os, tempfile, unittest, io
tmp=tempfile.TemporaryDirectory()
os.environ.update(DATABASE=tmp.name+"/test",PASSWORD="synthetic-testing",ESPLORA="")
from app import app,token,save,db
from ledger import calculate,exodus
from watcher import movements,addresses
from embit import bip32
from openpyxl import load_workbook


class Tests(unittest.TestCase):
    def test_derivation(self):
        key=bip32.HDKey.from_seed(bytes(range(32))).to_public().to_base58()
        self.assertEqual(len(set(addresses("84:"+key,lambda a:False))),40)

    def test_change(self):
        tx=dict(txid="x",fee=100,status=dict(confirmed=True,block_time=1700000000),
                vin=[dict(prevout=dict(value=5000,scriptpubkey_address="a"))],
                vout=[dict(value=900,scriptpubkey_address="b"),dict(value=4000)])
        self.assertEqual(list(movements([tx],{"a","b"}))[0][2:],(-4000,100))

    def test_web(self):
        client=app.test_client()
        self.assertIn(b"Logga in",client.get("/").data)
        self.assertEqual(client.post("/login",data=dict(token=token,pw="fel")).status_code,401)
        self.assertEqual(client.get("/rapport.xlsx").status_code,401)
        self.assertEqual(client.post("/login",data=dict(token=token,pw="synthetic-testing")).status_code,303)
        self.assertEqual(client.post("/").status_code,403)
        data=("DATE,TYPE,INCURRENCY,OUTCURRENCY,FEECURRENCY,FEEAMOUNT,INAMOUNT,INTXID\n"
              "2024-12-01T10:00:00Z,deposit,BTC,,,,0.01,"+"a"*64).encode()
        self.assertEqual(save(exodus(data)),1)
        self.assertEqual(save(exodus(data)),0)
        self.assertEqual(client.get("/rapport.xlsx").status_code,409)
        for k,kind,v,f in [("a"*64,"Köp","1000",""),("b","Betalning/sälj","700","1")]:
            if k=="b":
                save([(k,"2025-01-03T00:00:00",-500000,1000)])
            self.assertEqual(client.post("/",data=dict(token=token,key=k,kind=kind,value=v,charge=f)).status_code,302)
        self.assertEqual(client.get("/").status_code,200)
        x=load_workbook(io.BytesIO(client.get("/rapport.xlsx").data))
        self.assertEqual(x.active["G2"].value,199)
        self.assertEqual(x["Journal"]["C2"].value,0.01)
        self.assertEqual(x["Journal"]["D3"].value,0.00001)
        self.assertEqual(x["Journal"]["D3"].number_format,"0.00000000")
        with db() as c:
            self.assertEqual(calculate(c.execute("SELECT * FROM events ORDER BY stamp"))[0][2025]["saldo"],(499000,499))

    def test_setup_session(self):
        from app import claim
        with tempfile.TemporaryDirectory() as d:
            old=os.environ["DATABASE"]
            try:
                import sqlite3
                with db() as c:
                    dest=sqlite3.connect(d+"/fresh")
                    c.backup(dest)
                    dest.close()
                os.environ["DATABASE"]=d+"/fresh"
                with db() as c:
                    c.execute("DELETE FROM settings")
                client=app.test_client()
                form=dict(token=token,pw="test-åäö",claim="bad")
                self.assertEqual(client.post("/start",data=form).status_code,403)
                form["claim"]=claim
                res=client.post("/start",data=form,follow_redirects=True)
                self.assertEqual(res.status_code,200)
                self.assertIn(b"Logga ut",res.data)
                client.post("/logout",data=dict(token=token))
                self.assertNotIn(b"Logga ut",client.get("/").data)
                self.assertIn(b"Logga ut",client.post("/login",data=form,follow_redirects=True).data)
            finally:
                os.environ["DATABASE"]=old

class WatchTests(unittest.TestCase):
    def test_connect(self):
        import watcher
        from unittest.mock import patch
        key=bip32.HDKey.from_seed(bytes(range(32))).to_public().to_base58()
        self.assertEqual(watcher.parse_keys(key),["44:"+key])
        with self.assertRaises(ValueError):watcher.parse_keys("xprv")
        client=app.test_client()
        args=dict(action="connect",keys=key,token=token)
        self.assertEqual(client.post("/wallet",data=args).status_code,401)
        client.post("/login",data=dict(token=token,pw="synthetic-testing"))
        self.assertEqual(client.post("/wallet",data=args).status_code,400)
        with patch("app.threading.Thread") as thread:
            self.assertEqual(client.post("/wallet",data=dict(args,consent="yes")).status_code,303)
            thread.return_value.start.assert_called_once()
            self.assertNotIn(key.encode(),client.get("/").data)
            self.assertEqual(client.post("/wallet",data=dict(token=token,action="disconnect")).status_code,303)

class ExcelTests(unittest.TestCase):
    def test_import_twice(self):
        from openpyxl import Workbook
        from preset import import_book
        import sqlite3
        c=sqlite3.connect(":memory:")
        c.row_factory=sqlite3.Row
        c.execute("CREATE TABLE events(id TEXT PRIMARY KEY,stamp,qty,fee,kind,ore,feeore)")
        book=Workbook()
        s=book.active
        s.title="Journal"
        s.append(["Id","Tid","Antal BTC","Avgift BTC","Typ","Öre","Avgift öre"])
        s.append(["one","2023-12-31T12:00:00",0.01,0,"Köp",10000,0])
        s.append(["two","2024-01-01T12:00:00",-0.005,0,"Betalning/sälj",6000,0])
        data=io.BytesIO()
        book.save(data)
        self.assertEqual(import_book(c,data.getvalue()),2)
        self.assertEqual(import_book(c,data.getvalue()),0)
        report,_=calculate(c.execute("SELECT * FROM events ORDER BY stamp"))
        self.assertEqual(report[2024]["saldo"],(500000,50))
        c.close()

class FlexibleTest(unittest.TestCase):
    def test_unknown_sheet_and_reordered_columns(self):
        from openpyxl import Workbook
        from flexible import table,parse
        book=Workbook()
        s=book.active
        s.title="Min journal"
        s.append(["Transaktionslista"])
        s.append(["Köpbelopp SEK","Typ","Datum","Köpt/mottaget BTC","Sålt/skickat BTC","Nätverksavgift BTC","Försäljningspris SEK"])
        s.append([100,"Köp","2023-02",0.001,None,None,None])
        s.append([None,"Sälj","2023-05",None,0.0004,0.0001,80])
        s.append([None,"Justering","2023-06",None,0,0.0001,None])
        b=io.BytesIO()
        book.save(b)
        rows,notes=parse(table(b.getvalue(),{}))
        self.assertEqual(len(rows),3)
        keys=['id','stamp','qty','fee','kind','ore','feeore']
        report,n=calculate(dict(zip(keys,r)) for r in rows)
        self.assertEqual(report[2023]['saldo'],(40000,40))
        self.assertEqual(report[2023]['Vinst'][1],80)

class MultiAsset(unittest.TestCase):
    def test_isolation(self):
        from openpyxl import Workbook
        from flexible import table,parse
        from ledger import units
        from preset import import_book
        old=os.environ["DATABASE"]
        with tempfile.TemporaryDirectory() as d:
            try:
                os.environ["DATABASE"]=d+"/test"
                with db() as c:
                    c.execute("CREATE TABLE settings(id INTEGER,verifier TEXT)")
                    c.execute("INSERT INTO settings VALUES(1,'test')")
                    c.execute("CREATE TABLE events(id TEXT,stamp,qty,fee,kind,ore,feeore)")
                for coin in ["SOL","ETH"]:
                    book=Workbook()
                    s=book.active
                    s.title=coin
                    s.append(["Datum","Typ","Köpt/mottaget "+coin,"Köpbelopp SEK"])
                    s.append(["2025-03-01","Mottaget",0.000000001,0])
                    b=io.BytesIO()
                    book.save(b)
                    ctx=table(b.getvalue(),{})
                    self.assertEqual(ctx["asset"],coin)
                    rows,_=parse(ctx)
                    with db(coin) as c:
                        self.assertEqual(import_book(c,None,rows),1)
                        self.assertEqual(import_book(c,None,rows),0)
                        self.assertEqual(c.execute("SELECT qty FROM events").fetchone()[0],1)
                with db() as c:self.assertEqual(c.execute("SELECT count(*) FROM events").fetchone()[0],0)
                client=app.test_client()
                with client.session_transaction() as sx:sx["authenticated"]=True
                data=client.get("/alla.xlsx?year=2025").data
                sheet=load_workbook(io.BytesIO(data))["Årsöversikt"]
                self.assertEqual({sheet["B2"].value,sheet["B3"].value},{"SOL","ETH"})
            finally:os.environ["DATABASE"]=old
