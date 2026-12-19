from pathlib import Path

def make():
    return "<Container version=\"2\">\n<Name>BTC-Declaration</Name><Repository>ghcr.io/fberg-dev/btc-declaration:latest</Repository>\n<Network>bridge</Network><Privileged>false</Privileged>\n<WebUI>http://[IP]:[PORT:8080]/</WebUI>\n<Config Name=\"WebUI\" Type=\"Port\" Mode=\"tcp\" Target=\"8080\" Default=\"8787\" Display=\"always\" Required=\"true\">8787</Config>\n<Config Name=\"Appdata\" Type=\"Path\" Mode=\"rw\" Target=\"/data\" Default=\"/mnt/user/appdata/btc-declaration\" Display=\"always\" Required=\"true\">/mnt/user/appdata/btc-declaration</Config>\n</Container>\n".encode()

if __name__ == "__main__":
    Path("unraid.xml").write_bytes(make())
