#!/usr/bin/env python3
"""Pályázat-figyelő: nyilvános pályázati oldalakat és hírkereséseket olvas, szűri a számunkra
érdekes (elsősorban eszközbeszerzési, önrész nélküli / kevés önrészes) felhívásokat,
levelet küld az újakról, és titkosított adatot ír a weboldalnak (palyazat/adatok.json).

Környezeti változók:
  PROBA=1            próbafutás: nem küld levelet, nem ír állapotot
  UJRAKULD=1         a teljes mostani lista újraküldése (az eddig látottakat is)
  CSAK_WEB=1         csak a weboldal adatait építi újra, levél nélkül
  EMAIL_KULDO, EMAIL_JELSZO, PALYAZAT_CIMZETT (vesszős lista), SMTP_HOST, SMTP_PORT
"""
import base64, hashlib, json, os, re, smtplib, ssl, sys, time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape, unescape
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlparse
from urllib.request import Request, urlopen

ALLAPOT_FAJL = "palyazat_allapot.json"
WEB_MAPPA = "palyazat"
WEB_CIM = os.environ.get("WEB_CIM", "")
PROBA = os.environ.get("PROBA") == "1"
UJRAKULD = os.environ.get("UJRAKULD") in ("1", "true")
CSAK_WEB = os.environ.get("CSAK_WEB") in ("1", "true")
MAX_RESZLETES = 150
ALACSONY_ONRESZ = 25
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

# ───────────────────────── Források ─────────────────────────
GN = "https://news.google.com/rss/search?hl=hu&gl=HU&ceid=HU:hu&q="
FORRASOK = [
    {"nev": "Palyazatok.org", "url": "https://palyazatok.org/feed/", "tipus": "rss"},
    {"nev": "PAFI", "url": "https://pafi.hu/palyazatok", "tipus": "html", "link_minta": r"/p/"},
    {"nev": "Nonprofit.hu", "url": "https://www.nonprofit.hu/palyazatok", "tipus": "html", "link_minta": r"/palyazatok/."},
    {"nev": "Napitender", "url": "https://napitender.hu/feed/", "tipus": "rss"},
    {"nev": "Vállalkozz Ma", "url": "https://www.vallalkozzma.hu/palyazatok/", "tipus": "html"},
    {"nev": "Civil Információs Portál", "url": "https://civil.info.hu/palyazatok", "tipus": "html", "profil": "nonprofit"},
    # --- Állami ---
    {"nev": "NFSZ", "url": "https://nfsz.munka.hu/", "tipus": "html", "profil": "vallalkozas"},
    {"nev": "NKFIH", "url": "https://nkfih.gov.hu/palyazoknak/palyazatok/aktualis-felhivasok", "tipus": "html",
     "profil": "muszaki", "link_minta": r"palyazati-felhivas|/nkfi-alap/[^/]+/?$"},
    {"nev": "Vállalkozz Digitálisan", "url": "https://vallalkozzdigitalisan.hu/", "tipus": "html",
     "profil": "vallalkozas", "link_minta": r"palyazat|tamogatas", "rovid_cim": True},
    {"nev": "Bethlen Gábor Alapkezelő (NEA stb.)", "url": "https://bgazrt.hu/tamogatasok/nemzeti-egyuttmukodesi-alap/",
     "tipus": "html", "profil": "nonprofit", "link_minta": r"felhivas|kiiras|palyazat"},
    {"nev": "Bethlen Gábor Alapkezelő", "url": "https://bgazrt.hu/", "tipus": "html", "link_minta": r"felhivas|kiiras|palyazat"},
    # --- Kultúra, média, oktatás ---
    {"nev": "Nemzeti Kulturális Alap", "url": "https://nka.hu/kiemelt-kategoriak/palyaztatas/kollegiumok-felhivasai/felhivasok/",
     "tipus": "html", "link_minta": r"felhivas"},
    {"nev": "Médiatanács (NMHH)", "url": "https://nmhh.hu/media/palyazatok", "tipus": "html", "profil": "media",
     "link_minta": r"/cikk/|tamogatasi-program|palyazat"},
    {"nev": "Nemzeti Filmintézet", "url": "https://nfi.hu/", "tipus": "html", "profil": "media", "link_minta": r"palyazat|tamogatas"},
    {"nev": "Ökotárs Alapítvány", "url": "https://okotars.hu/", "tipus": "html", "profil": "nonprofit", "link_minta": r"palyazat|felhivas"},
    # --- Google Hírek keresések: bármelyik oldalon megjelent felhívást elkapják ---
    *[{"nev": f"Google Hírek: {k}", "tipus": "rss", "hir": True, "url": GN + quote(k + " when:14d")}
      for k in ["eszközbeszerzés pályázat", "eszközbeszerzési támogatás", "gépbeszerzés pályázat",
                "technológiai fejlesztés pályázat", "pályázati felhívás", "pályázat egyéni vállalkozó",
                "pályázat mikrovállalkozás", "vissza nem térítendő támogatás", "pályázat önrész nélkül",
                "pályázat nonprofit", "pályázat civil szervezet", "pályázat pedagógus",
                "pályázat informatika oktatás", "pályázat televízió műsor", "pályázat média tartalomgyártás",
                "Médiatanács pályázat", "NKA pályázat", "Erasmus+ pályázat", "pályázat munkavédelem",
                "pályázat repülés", "pályázat felnőttképzés", "pályázat Budapest", "pályázat Csepel",
                "Fővárosi Önkormányzat pályázat", "főváros pályázatot hirdet", "kormány pályázat vállalkozás",
                "Széchenyi Terv Plusz pályázat", "GINOP Plusz pályázat", "DIMOP Plusz pályázat",
                "uniós pályázat", "uniós forrás pályázati felhívás", "Kreatív Európa pályázat",
                "Horizont Európa pályázat", "Demján Sándor program"]],
    # --- Helyi ---
    {"nev": "Csepel.hu", "url": "https://csepel.hu/", "tipus": "html", "profil": "helyi"},
]

PROFILOK = {
    # elsődleges: eszközbeszerzés (ez van legelöl a levélben és a weboldalon)
    "eszkoz": {
        "cim": "🖥️ Eszközbeszerzés",
        "szavak": ["eszkozbeszerz", "eszkozfejleszt", "eszkoztamogat", "eszkozpark", "gepbeszerz", "berendezes",
                   "szamitogep", "laptop", "notebook", "kamera", "technikai eszkoz", "muszaki fejlesztes",
                   "technologiai fejleszt", "technologiafejleszt", "beruhazas", "gepek", "eszkozok"],
    },
    "allami": {
        "cim": "🏛️ Fővárosi / kormányzati / uniós",
        "szavak": ["fovarosi onkormanyzat", "fovarosi kozgyules", "fovaros", "kormany", "miniszterium",
                   "szechenyi terv", "ginop", "dimop", "efop", "kehop", "top plusz", "demjan sandor",
                   "unios", "europai unio", "horizont europa", "kreativ europa", "cerv", "interreg",
                   "erasmus", "helyreallitasi"],
    },
    "media": {
        "cim": "🎓 Oktatás / informatika / TV-média",
        "szavak": ["informatik", "digitalis", "oktat", "pedagogus", "tanar", "kepzes", "felnottkepz", "vizsg",
                   "televizi", "media", "musor", "film", "audiovizual", "ujsagir", "sajto", "hirportal",
                   "tartalomgyart", "erasmus", "kultur"],
    },
    "muszaki": {
        "cim": "✈️ Repülés / munkavédelem / mérnöki",
        "szavak": ["repul", "legi", "legikozleked", "dron", "munkavedelem", "munkabiztonsag", "mernok",
                   "muszaki", "innovaci", "k+f", "kutatas-fejleszt", "kfi"],
    },
    "nonprofit": {
        "cim": "🤝 Nonprofit / civil",
        "szavak": ["nonprofit", "civil", "kozhasznu", "nea", "egyesulet", "alapitvany", "tarsadalmi szervezet",
                   "kozossegi", "onkentes", "bethlen gabor alap"],
    },
    "vallalkozas": {
        "cim": "💼 Vállalkozás (EV, mikro, KKV)",
        "szavak": ["egyeni vallalkoz", "mikrovallalkoz", "kkv", "kis- es kozepvallalkoz", "vallalkozasfejleszt",
                   "vallalkozoi", "digitalizaci", "kamatmentes", "visszateritendo"],
    },
    "helyi": {
        "cim": "📍 Budapest / XXI. kerület",
        "szavak": ["budapest", "fovaros", "csepel", "xxi. kerulet", "xxi. ker"],
    },
}

# Ezek nélkül a link nem pályázat (menüpontok, cikkek kiszűrésére)
PALYAZAT_SZAVAK = ["palyaz", "felhivas", "kiiras", "tamogatas", "osztondij", "alap ", "program", "hitel"]
# hírcikkeknél (Google Hírek) erősebb jel kell, hogy tényleg megnyíló felhívásról szóljon
HIR_SZAVAK = ["palyazati felhivas", "kiir", "palyazhat", "igenyelhet", "beadhat", "nyilik", "megnyil", "indul",
              "jelentkez", "palyazatot hirdet", "palyazatot ir"]
# Ezekkel biztosan nem új lehetőség
KIZARO_SZAVAK = ["eredmeny", "nyertes", "dontes", "lezarult", "kiertekel", "hirlevel", "adatvedelem", "cookie",
                 "bejelentkez", "regisztracio", "palyazatiras", "elofizet", "kapcsolat", "szolgaltatas", "rolunk",
                 "gyik", "kozlemeny", "tajekoztatas", "beszamolo", "utmutato", "informaciok", "sablon",
                 "nyomtatvany", "karrier", "allaslehetoseg", "jogszabaly", "piackutat", "egyuttmukodesek",
                 "modosult", "nyilvantartasba", "archiv", "elszamolas", "palyazatkezelo", "tanfolyam",
                 "elominosit", "kedvezmeny", "tamogataspont", "kinevez", "bucsuz", "emlekez", "szemelyi valtozas",
                 "uj ablakban", "fesztivaldij", "fesztivalszerepl", "tamogatott projekt", "vezerigazgato",
                 "allasajanlat", "munkatars", "hogyan ", "mire keszuljon", "melyik illik", "mit nezzen",
                 "kozbeszerzesi ajanlat", "diplomadij", "nyari egyetem", "brandcontent", "ertekesites", "garazs"]
# Nem nekünk szóló felhívások
NEM_RELEVANS = ["hataron tul", "kulhoni", "karpatalja", "erdely", "felvidek", "vajdasag", "csango", "egyhaz",
                "nemzetisegi", "magyar falu", "falusi", "kistelepules", "allatved", "vallasturiszt", "mezogazdas",
                "agrar", "erdeszet", "halasz", "szabolcs", "frekvencia", "mhz", "hatartalanul", "zrinyi ilona",
                "vinum", "uzemeltetes", "berbead", "berleti", "ingatlan ertekesit", "elado ingatlan",
                "versenytargyal", "diaszpora", "nemzetisegi"]

HONAPOK = {"januar": 1, "februar": 2, "marcius": 3, "aprilis": 4, "majus": 5, "junius": 6, "julius": 7,
           "augusztus": 8, "szeptember": 9, "oktober": 10, "november": 11, "december": 12}

# ───────────────────────── Segédek ─────────────────────────
_ATIR = str.maketrans("áéíóöőúüűÁÉÍÓÖŐÚÜŰ", "aeiooouuuaeiooouuu")


def norm(s):
    """Kisbetű, ékezet nélkül; a hossza megegyezik az eredetiével (indexek átvihetők)."""
    return s.lower().translate(_ATIR)


def tartalmaz(szoveg, szo):
    return szo in szoveg


def get(url, timeout=25, probak=2):
    hiba = None
    for _ in range(probak):
        try:
            req = Request(url, headers={"User-Agent": UA, "Accept-Language": "hu,en;q=0.7"})
            with urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
                nyers = r.read(3_000_000)
                kod = r.headers.get_content_charset() or "utf-8"
            return nyers.decode(kod, errors="replace")
        except Exception as e:  # noqa: BLE001
            hiba = e
            time.sleep(1.5)
    raise hiba


class LinkGyujto(HTMLParser):
    def __init__(self):
        super().__init__()
        self.linkek, self._href, self._szoveg = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._szoveg = []

    def handle_data(self, d):
        if self._href is not None:
            self._szoveg.append(d)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.linkek.append((self._href, " ".join(" ".join(self._szoveg).split())))
            self._href = None


class SzovegGyujto(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form"}

    def __init__(self):
        super().__init__()
        self.reszek, self._mely, self.meta = [], 0, ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and (a.get("name") in ("description",) or a.get("property") == "og:description"):
            self.meta = self.meta or " ".join((a.get("content") or "").split())
        if tag in self.SKIP:
            self._mely += 1
        if tag in ("p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr", "dt", "dd"):
            self.reszek.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._mely:
            self._mely -= 1

    def handle_data(self, d):
        if not self._mely:
            self.reszek.append(d)


def oldal_szoveg(url):
    html = get(url, timeout=20, probak=1)
    p = SzovegGyujto()
    p.feed(html)
    szoveg = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.reszek))
    szoveg = re.sub(r"\n\s*\n+", "\n", szoveg).strip()
    return unescape(szoveg)[:60000], unescape(p.meta)


def html_elemek(tartalom, forras, latott):
    p = LinkGyujto()
    p.feed(tartalom)
    elemek = []
    for href, cim in p.linkek:
        if not href or not cim or len(cim) < 12 or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        link = urljoin(forras["url"], href).split("#")[0]
        if "?st=" in link:
            continue
        if forras.get("link_minta") and not re.search(forras["link_minta"], norm(link)):
            continue
        # a forrásoldal maga, vagy egy domain kezdőlapja nem felhívás
        if link in latott or link.rstrip("/") == forras["url"].rstrip("/") or urlparse(link).path.strip("/") == "":
            continue
        latott.add(link)
        elemek.append({"cim": cim[:160], "link": link, "leiras": ""})
    return elemek


def rss_elemek(tartalom):
    gyoker = ET.fromstring(tartalom.encode("utf-8"))
    elemek = []
    for item in gyoker.iter("item"):
        cim = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        leiras = re.sub(r"<[^>]+>", " ", unescape(item.findtext("description") or ""))
        if cim and link:
            elemek.append({"cim": unescape(cim)[:160], "link": link, "leiras": " ".join(leiras.split())[:400]})
    return elemek


def profilok(elem, forras):
    szoveg = norm(elem["cim"] + " " + elem["leiras"])
    if any(tartalmaz(szoveg, s) for s in KIZARO_SZAVAK + NEM_RELEVANS):
        return []
    if any(tartalmaz(norm(elem["link"]), s.replace(" ", "-")) for s in NEM_RELEVANS):
        return []
    if len(elem["cim"].split()) < 4 and not forras.get("rovid_cim"):
        return []  # „Aktuális pályázatok”, „Pályázati felhívások” és hasonló gyűjtőoldalak
    ev = datetime.now().year
    evek = [int(e) for e in re.findall(r"(?<!\d)(20\d\d)(?!\d)", szoveg + " " + elem["link"])]
    if evek and max(evek) < ev:
        return []  # csak régi évszám szerepel: archív
    if not any(tartalmaz(szoveg, s) for s in PALYAZAT_SZAVAK):
        return []
    if forras.get("hir") and not any(tartalmaz(szoveg, s) for s in HIR_SZAVAK):
        return []
    talalt = [k for k, p in PROFILOK.items() if any(tartalmaz(szoveg, s) for s in p["szavak"])]
    if forras.get("profil") and forras["profil"] not in talalt:
        talalt.append(forras["profil"])
    if forras.get("hir") and not talalt:
        return []
    if not talalt:
        return []
    return sorted(talalt, key=list(PROFILOK).index)


# ───────────────────── Önrész, határidő, összefoglaló ─────────────────────
def onresz(szoveg):
    """(rang, címke): 0 = önrész nélkül 🟢, 1 = kevés 🟡, 2 = nem derül ki ⚪, 3 = magas 🔴"""
    n = norm(szoveg)
    if re.search(r"onresz\W{0,12}(nelkul|nem szukseges|nem kell|mentes)|nincs onresz|nem igenyel onreszt|"
                 r"onresz biztositasa nem|100\s?%\W{0,6}(os\s)?(tamogatasi intenzitas|tamogatas|finansz)|"
                 r"teljes koltseg\w* (fedez|finansz)", n):
        return 0, "🟢 önrész nélkül"
    szazalekok = [int(m) for m in re.findall(r"onresz\w*[^%\d]{0,30}?(\d{1,3})\s?%", n)]
    szazalekok += [int(m) for m in re.findall(r"(\d{1,3})\s?%\W{0,3}(?:os\s)?(?:sajat forras|onresz)", n)]
    szazalekok = [s for s in szazalekok if 0 < s < 100]
    if not szazalekok:
        m = re.search(r"tamogatasi intenzitas\w*[^%\d]{0,30}?(\d{1,3})\s?%", n)
        if m and 0 < int(m.group(1)) <= 100:
            szazalekok = [100 - int(m.group(1))]
    if szazalekok:
        legkisebb = min(szazalekok)
        if legkisebb == 0:
            return 0, "🟢 önrész nélkül"
        if legkisebb <= ALACSONY_ONRESZ:
            return 1, f"🟡 {legkisebb}% önrész"
        return 3, f"🔴 {legkisebb}% önrész"
    tipus = "vissza nem térítendő" if re.search(r"vissza nem teritendo|nem visszaterit|vissza nem fizetendo", n) else ""
    return 2, "⚪ " + (tipus + ", " if tipus else "") + "önrész nem derül ki"


def datum(szoveg):
    """Az első dátum a szövegben (ISO, megjelenítendő szöveg) vagy (None, '')."""
    n = norm(szoveg)
    m = re.search(r"(20\d\d)\s?[.\-/]\s?(\d{1,2})\s?[.\-/]\s?(\d{1,2})", n)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return d.isoformat(), d.strftime("%Y.%m.%d.")
        except ValueError:
            pass
    m = re.search(r"(20\d\d)\.?\s*(" + "|".join(HONAPOK) + r")\w*\s*(\d{1,2})?", n)
    if m:
        nap = int(m.group(3)) if m.group(3) else 1
        try:
            d = date(int(m.group(1)), HONAPOK[m.group(2)], nap)
            return d.isoformat(), d.strftime("%Y.%m.%d.") if m.group(3) else d.strftime("%Y.%m.")
        except ValueError:
            pass
    return None, ""


def hatarido(szoveg):
    """(megjelenített szöveg, ISO dátum) a „határidő” környékén; ha nincs, ('', None)."""
    n = norm(szoveg)
    for m in re.finditer(r"hatarid|benyujt\w* (?:ig|idopont)|beadasi|palyazni lehet|-ig (?:nyujthato|adhato)", n):
        iso, kiir = datum(szoveg[m.start(): m.start() + 140])
        if iso:
            return kiir, iso
    return "", None


CIMKEK = [
    ("Cél", r"a (?:palyazat|felhivas|program|tamogatas) (?:celja|targya)|palyazat celja|a program celja|cel\b"),
    ("Kik pályázhatnak", r"kik palyazhatnak|palyazok kore|palyazhatok kore|jogosultak|tamogatast igenyelhet|kedvezmenyezett\w*"),
    ("Támogatás", r"tamogatas (?:merteke|osszege|mennyisege)|rendelkezesre allo (?:keret|forras)|keretosszeg|"
                  r"igenyelheto tamogatas|maximalis tamogatas"),
    ("Mire fordítható", r"tamogathato tevekenyseg\w*|mire fordithato|elszamolhato koltseg\w*|megvalosithato"),
]


def osszefoglalo(szoveg, meta="", leiras=""):
    """{"Cél": ..., "Kik pályázhatnak": ..., ...}; ha semmi nem található, a meta-/RSS-leírás."""
    n = norm(szoveg)
    eredmeny = {}
    for cimke, minta in CIMKEK:
        for m in re.finditer("(?:" + minta + r")(?![a-z])", n):
            darab = szoveg[m.end(): m.end() + 420]
            # a következő címkénél vége
            vege = [x.start() for c2, mm in CIMKEK if c2 != cimke for x in [re.search(mm, norm(darab))] if x and x.start() > 0]
            if vege:
                darab = darab[:min(vege)]
            darab = " ".join(darab.lstrip(" :–-.\n?,;!").split())
            if not darab[:1].isalpha() and not darab[:1].isdigit():
                continue
            mondat = re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÖŐÚÜŰ])", darab)
            kiv = " ".join(mondat[:2])[:260].strip()
            if len(kiv) >= 20:
                eredmeny[cimke] = kiv
                break
    if not eredmeny:
        alap = meta or leiras
        if "google hirek" in norm(alap):
            alap = leiras if "google hirek" not in norm(leiras) else ""
        if len(alap) >= 30:
            eredmeny["Röviden"] = alap[:300].rsplit(" ", 1)[0] + ("…" if len(alap) > 300 else "")
    return eredmeny


# ───────────────────────── Állapot, levél ─────────────────────────
def betolt():
    try:
        with open(ALLAPOT_FAJL, encoding="utf-8") as f:
            a = json.load(f)
    except (OSError, ValueError):
        a = {}
    a.setdefault("latott", [])
    a.setdefault("tetelek", {})
    a.setdefault("hibak", {})
    return a


def mentes(a):
    a["latott"] = a["latott"][-6000:]
    with open(ALLAPOT_FAJL, "w", encoding="utf-8") as f:
        json.dump(a, f, ensure_ascii=False, indent=1)


def azonosito(s):
    return hashlib.sha1(s.encode()).hexdigest()[:16]


def kuld_level(targy, html, cimzettek):
    host, port = os.environ.get("SMTP_HOST", "smtp.gmail.com"), int(os.environ.get("SMTP_PORT", "465"))
    kuldo, jelszo = os.environ.get("EMAIL_KULDO"), os.environ.get("EMAIL_JELSZO")
    if not (kuldo and jelszo and cimzettek):
        print("⚠️ Nincs beállítva levélküldés (EMAIL_KULDO / EMAIL_JELSZO / PALYAZAT_CIMZETT).")
        return False
    uzenet = MIMEMultipart("alternative")
    uzenet["Subject"], uzenet["From"], uzenet["To"] = targy, kuldo, ", ".join(cimzettek)
    uzenet.attach(MIMEText(html, "html", "utf-8"))
    with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context()) as s:
        s.login(kuldo, jelszo)
        s.sendmail(kuldo, cimzettek, uzenet.as_string())
    return True


def level_html(uj):
    sorok = []
    if WEB_CIM:
        sorok.append(f'<p>📊 <a href="{escape(WEB_CIM)}">Összes pályázat grafikusan a weboldalon</a></p>')
    for kulcs, p in PROFILOK.items():
        csoport = [e for e in uj if e["profilok"][0] == kulcs]
        csoport.sort(key=lambda e: (e["onresz"] == 3, e["onresz"], e.get("hatarido_iso") or "9999"))
        if not csoport:
            continue
        sorok.append(f'<h3 style="margin:18px 0 6px">{escape(p["cim"])}</h3>')
        for e in csoport:
            extra = []
            if len(e["profilok"]) > 1:
                extra.append("+ " + ", ".join(PROFILOK[k]["cim"].split(" ", 1)[1] for k in e["profilok"][1:]))
            sorok.append(
                f'<div style="margin:0 0 12px;padding:8px 10px;border-left:3px solid #1f5f8b;background:#f4f7fa">'
                f'<a href="{escape(e["link"])}" style="font-weight:600">{escape(e["cim"])}</a><br>'
                f'<span style="font-size:13px">{escape(e["onresz_sor"])}'
                + (f' · határidő: {escape(e["hatarido"])}' if e["hatarido"] else "")
                + (f' · {escape("; ".join(extra))}' if extra else "") + "</span>"
                + "".join(f'<div style="font-size:13px;margin-top:3px"><b>{escape(k)}:</b> {escape(v)}</div>'
                          for k, v in e["osszefoglalo"].items())
                + f'<div style="font-size:12px;color:#667">{escape(e["forras"])}</div></div>')
    return "<html><body style=\"font-family:Arial,sans-serif;font-size:14px\">" + "".join(sorok) + "</body></html>"


# ───────────────────── Titkosított weboldal-adat ─────────────────────
def weboldal_adatok(allapot, hibas, most):
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        print("⚠️ A cryptography csomag hiányzik, a weboldal adata nem készül el.")
        return
    try:
        with open(os.path.join(WEB_MAPPA, "kulcs.json"), encoding="utf-8") as f:
            kulcs = json.load(f)
    except OSError:
        print("⚠️ Nincs palyazat/kulcs.json, a weboldal adata nem készül el.")
        return
    ma = date.today().isoformat()
    tetelek = []
    for e in allapot["tetelek"].values():
        t = dict(e)
        t["hatarido_iso"] = t.pop("hatarido_iso", None)
        t["lejart"] = bool(t["hatarido_iso"] and t["hatarido_iso"] < ma)
        tetelek.append(t)
    adat = {"frissitve": most.isoformat(), "forrasok": len(FORRASOK), "hibas_forrasok": hibas,
            "profilok": {k: p["cim"] for k, p in PROFILOK.items()}, "tetelek": tetelek}
    nyers = json.dumps(adat, ensure_ascii=False).encode()
    aes, iv = os.urandom(32), os.urandom(12)
    titkos = AESGCM(aes).encrypt(iv, nyers, None)
    nyilvanos = serialization.load_der_public_key(base64.b64decode(kulcs["nyilvanos"]))
    burkolt = nyilvanos.encrypt(aes, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    with open(os.path.join(WEB_MAPPA, "adatok.json"), "w", encoding="utf-8") as f:
        json.dump({"kulcs": b(burkolt), "iv": b(iv), "adat": b(titkos)}, f)
    print(f"🌐 Weboldal adata kész: {len(tetelek)} tétel")


# ───────────────────────── Fő folyamat ─────────────────────────
def main():
    most = datetime.now(timezone.utc)
    print(f"🔎 Pályázat-figyelő – {most:%Y.%m.%d %H:%M} UTC" + (" (PRÓBA)" if PROBA else ""))
    allapot = betolt()
    if UJRAKULD or CSAK_WEB:
        allapot["latott"], allapot["tetelek"] = [], {}
    latott = set(allapot["latott"])
    hibas, jeloltek = [], []
    for forras in FORRASOK:
        try:
            tartalom = get(forras["url"])
            elemek = rss_elemek(tartalom) if forras["tipus"] == "rss" else html_elemek(tartalom, forras, set())
        except Exception as e:  # noqa: BLE001
            print(f"  ❌ {forras['nev']}: {type(e).__name__}: {e}")
            hibas.append(forras["nev"])
            allapot["hibak"][forras["nev"]] = allapot["hibak"].get(forras["nev"], 0) + 1
            continue
        allapot["hibak"].pop(forras["nev"], None)
        illo = 0
        for elem in elemek:
            prof = profilok(elem, forras)
            if not prof:
                continue
            azon = azonosito(elem["link"])
            cim_azon = azonosito(norm(re.sub(r"\W+", " ", elem["cim"])))
            elem.update(profilok=prof, forras=forras["nev"], azon=azon, cim_azon=cim_azon)
            illo += 1
            jeloltek.append(elem)
        print(f"  ✅ {forras['nev']}: {len(elemek)} link, {illo} illő")

    # duplikátumok (link és cím szerint), majd csak az újak
    lattak_cim = {e.get("cim_azon") for e in allapot["tetelek"].values()}
    uj, kesz_azon, kesz_cim = [], set(), set()
    for e in jeloltek:
        if e["azon"] in latott or e["azon"] in kesz_azon or e["cim_azon"] in kesz_cim or e["cim_azon"] in lattak_cim:
            continue
        kesz_azon.add(e["azon"])
        kesz_cim.add(e["cim_azon"])
        uj.append(e)
    uj = uj[:MAX_RESZLETES]

    jok = []
    for e in uj:
        szoveg, meta = "", ""
        try:
            szoveg, meta = oldal_szoveg(e["link"])
        except Exception:  # noqa: BLE001
            pass
        alap = szoveg or (e["cim"] + " " + e["leiras"])
        e["hatarido"], e["hatarido_iso"] = hatarido(alap)
        if e["hatarido_iso"] and e["hatarido_iso"] < date.today().isoformat():
            latott.add(e["azon"])  # lejárt felhívás
            continue
        rang, sor = onresz(alap + " " + e["cim"] + " " + e["leiras"])
        e["onresz"], e["onresz_sor"] = rang, sor
        e["osszefoglalo"] = osszefoglalo(szoveg, meta, e["leiras"])
        e["elso"] = date.today().isoformat()
        jok.append(e)

    for e in jok:
        latott.add(e["azon"])
        allapot["tetelek"][e["azon"]] = {k: e[k] for k in ("cim", "link", "forras", "profilok", "onresz", "onresz_sor",
                                                          "hatarido", "hatarido_iso", "osszefoglalo", "elso", "cim_azon")}

    print(f"🆕 Új találat: {len(jok)}")
    for e in jok:
        print(f"   [{','.join(e['profilok'])}] {e['onresz_sor']} | {e['hatarido']} | {e['cim']}  →  {e['link']}")
        for k, v in e["osszefoglalo"].items():
            print(f"        {k}: {v[:140]}")
    if PROBA:
        return

    cimzettek = [c.strip() for c in (os.environ.get("PALYAZAT_CIMZETT") or os.environ.get("EMAIL_CIMZETT") or "").split(",") if c.strip()]
    if jok and not CSAK_WEB:
        try:
            if kuld_level(f"🔎 Pályázat-figyelő: {len(jok)} új lehetőség", level_html(jok), cimzettek):
                print("📧 Levél elküldve.")
        except Exception as e:  # noqa: BLE001
            print(f"❌ Levélküldési hiba: {e}")

    for nev, db in allapot["hibak"].items():
        if db == 7 and not CSAK_WEB:
            try:
                kuld_level(f"⚠️ Pályázat-figyelő: a(z) {nev} forrás 7 napja nem elérhető",
                           f"<p>A(z) <b>{escape(nev)}</b> forrás 7 napja nem olvasható.</p>", cimzettek)
            except Exception:  # noqa: BLE001
                pass

    # a lejárt tételek 30 nap után kikerülnek
    hatar = (date.today() - timedelta(days=30)).isoformat()
    allapot["tetelek"] = {k: v for k, v in allapot["tetelek"].items() if not (v.get("hatarido_iso") and v["hatarido_iso"] < hatar)}
    allapot["latott"] = sorted(latott)
    mentes(allapot)
    weboldal_adatok(allapot, hibas, most)


if __name__ == "__main__":
    sys.exit(main())
