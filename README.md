# Pályázat-figyelő

Naponta (7:00 körül) végignézi a pályázati oldalakat és hírkereséseket, és levelet küld az új,
számunkra érdekes felhívásokról (elsősorban eszközbeszerzés, önrész nélkül vagy kevés önrésszel).
A találatok grafikusan, bejelentkezéssel a weboldalon is látszanak: `https://<fiók>.github.io/palya/palyazat/`.

Beállítás (Settings → Secrets and variables → Actions):
- `EMAIL_KULDO` – a küldő Gmail-cím
- `EMAIL_JELSZO` – a Gmail alkalmazásjelszó
- `PALYAZAT_CIMZETT` – címzett(ek), vesszővel elválasztva

Kézi futtatás: Actions → 🔎 Pályázat-figyelő → Run workflow (újraküldés / csak weboldal).
