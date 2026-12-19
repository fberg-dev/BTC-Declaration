# BTC Declaration · svensk Bitcoin-journal

Första testversionen. Privat, lokal enanvändarapp. Ingen handel eller signering.
Inga riktiga kunduppgifter ingår. Lägg aldrig in återställningsord eller privata nycklar.

## Start på Unraid

Docker → Add Container → Advanced View. Ange ghcr.io/fberg-dev/btc-declaration:latest, bridge, TCP 8787 → 8080 och en egen appdata-mapp för /data. WebUI: `http://[IP]:[PORT:8080]/`. Klicka Apply och sedan på containerikonen → WebUI. Om en gammal mall saknar länken, fyll i WebUI under Edit → Advanced View och välj Apply.

Vid första starten finns aktiveringskoden efter /# i containerloggen. Klistra in den i WebUI och välj eget lösenord för btc. Skydda loggen och använd bara betrott nät eller HTTPS.

## Börja med historiken

1. Lägg in ett verifierat samlat startsaldo i BTC och kvarvarande omkostnadsbelopp i SEK före första nya händelsen.
   Alternativt registrera alla tidigare köp, betalningar och flyttavgifter i datumordning.
2. Importera Exodus CSV. Samma txid sparas en gång. Markera poster som redan täcks av startsaldot
   med Ignorera. Importera aldrig ett startsaldo två gånger. Manuella rader har egna id.
3. Öppna varje rad, välj typ och fyll i SEK. Köp använder mottagen mängd och total kostnad.
   Betalning/sälj använder mängd utan avgift och varans värde eller försäljningspris före avgift.
   Egen flytt förändrar bara totalen med betald BTC-avgift. Registrera avgiften en gång på utgående sida.
   En extern insättning från eget konto kräver att det ursprungliga köpet redan finns.
   Felaktig manuell rad kan ignoreras och ersättas.
4. Rapporten använder gemensamt löpande genomsnitt över alla år. Tid i Stockholm, samma tid i registreringsordning.
   Direkt försäljningsavgift minskar ersättningen och BTC-avgiften beräknas separat som avyttrad till avgiftens värde.
   Flyttavgift ger inget extra kostnadsavdrag. Detta är beräkningsantaganden. Kontrollera klassificering,
   kurser och kvitton före deklaration. K4 D summeras per år och tecken. Använd webbläsarens utskrift för PDF.
   https://www.skatteverket.se/privat/skatter/vardepapper/andratillgangar/kryptovalutor

## Automatisk läsning av bekräftade BTC-transaktioner

Frivilligt. Sätt ESPLORA till din egna betrodda Esplora API-bas i .env, nåbar från containern
(t.ex. http://esplora:3000 om tjänsten är på samma nät). Esplora och Bitcoin-nod ingår inte.
Skapa watch.txt i datakatalogen, läsbar endast för UID 99. En rad per publik kontonyckel,
t.ex. 84:zpub… för native SegWit eller 44:xpub… för legacy. 49 och 86 stöds också.
Välj rätt adressformat för varje Exodus-konto och portfölj. Kontrollera första adress och saldo
mot Exodus. https://www.exodus.com/support/en/articles/8598696-how-do-i-export-my-xpub-or-zpub
Nycklarna stannar lokalt men servern ser de härledda adresserna. Skydda även säkerhetskopior.
Sätt valfritt HA_WEBHOOK till lokal Home Assistant-webhook som tar emot JSON med antal nya poster.
Kör docker compose up -d --force-recreate. Scanning av båda grenarna slutar efter 20 oanvända adresser
i följd. Ny sökning 60 sekunder efter avslutad sökning. Ladda om sidan för uppdaterad vy.

Kontrollera manuellt vid kedjeomorganisation, flera avsändare, byten eller flera portföljer.
Blandade inputs stoppar synk. Historik raderas aldrig automatiskt. CSV och kedjan kan ge olika
belopp vid egna flyttar, vilket stoppar importen vid konflikt. Ingen automatisk SEK-kurs,
kvittoimport eller direktinlämning. Stäm av mot plånboken före export.
Säkerhetskopiera /data efter stopp eller använd SQLite backup. Håll alla privata filer utanför Git.
Testa lokalt med pip install -r requirements.txt och python -m unittest.
