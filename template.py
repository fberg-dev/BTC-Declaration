import base64, io, zipfile, xml.etree.ElementTree as ET
from pathlib import Path
def make(sealed=None):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
        for path in ('app.py','ledger.py','preset.py','watcher.py','requirements.txt','templates/index.html'):
            z.writestr(zipfile.ZipInfo(path),Path(path).read_bytes(),compress_type=zipfile.ZIP_DEFLATED)
    root=ET.Element('Container',version='2')
    def enc(b):return base64.urlsafe_b64encode(b).decode()
    for k,v in dict(Name='BTC-Declaration',Repository='python:3.12-slim',Network='bridge',Privileged='false',
        WebUI='http://[IP]:[PORT:8080]/',Overview='Svensk BTC-journal. Första starten hämtar Python-paket. Använd endast på betrott LAN.',
        ExtraParams='--security-opt=no-new-privileges:true',
        PostArgs="""python -c "import base64;exec(base64.urlsafe_b64decode('"""+enc(Path('launch.py').read_bytes())+"""'))" """).items():
        ET.SubElement(root,k).text=v
    def config(name,target,value,typ='Variable',mode='',display='always',mask='false'):
        ET.SubElement(root,'Config',Name=name,Target=target,Type=typ,Mode=mode,Default=value,Display=display,Required='true',Mask=mask).text=value
    config('WebUI','8080','8787','Port','tcp')
    config('Appdata','/data','/mnt/app.data/appdata/btc-declaration','Path','rw')
    config('Program','BUNDLE',enc(buf.getvalue()),display='advanced')
    if sealed:config('Krypterad journal','SEALED',sealed,display='advanced')
    else:config('Lösenord minst 16 tecken','PASSWORD','',mask='true')
    ET.indent(root)
    return ET.tostring(root,encoding='utf-8',xml_declaration=True)
if __name__=='__main__':Path('unraid.xml').write_bytes(make())
