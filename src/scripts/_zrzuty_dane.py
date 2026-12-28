"""Fikcyjna firma na zrzutach okna (`zrzuty_gui.py`) i strony
(`zrzuty_strony.py`): config piaskownicy i dane w bazie.

Jedno źródło danych dla obu skryptów, żeby okno i strona pokazywały tę
samą firmę. Moduł nie importuje PySide6, więc korzysta z niego także
skrypt strony; importowany bez kropki, jak `_zrzuty_stany.py` (`scripts/`
nie jest pakietem, `sys.path[0]` wskazuje katalog uruchomionego skryptu).

Dane są w całości zmyślone: firmy, adresy, numery faktur i kwoty. NIP
pochodzą z puli testowej repozytorium (poprawna suma kontrolna). Baza
dostaje kilkumiesięczną historię JDG na podatku liniowym, czynnego
podatnika VAT: profil podatkowy, właściciel w kartotece ubezpieczonych z
okresem ubezpieczenia o kodzie 05 10 (zbieg tytułów; bez niego zaliczka i
DRA odmawiają), remanent początkowy, faktury sprzedaży
przyjęte w KSeF i zaksięgowane, faktury zakupu (listopadowe czekają na
zaksięgowanie), środek trwały oraz miesiące rozliczone w terminie.
Księgowanie idzie przez te same funkcje `uslugi`, które woła okno.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.core import kontekst as core_kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.klienci import polecenia
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksiegi.model import Strona
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import wplaty
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import podmiot as uslugi_podmiot
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia

KORZEN_REPO = Path(__file__).resolve().parents[2]

#: Nazwa fikcyjnej JDG. NIP, adres i podatnik pochodzą z przykładowego
#: `config.toml` (dane fikcyjne, NIP z puli testowej). Nazwa jest krótka,
#: bo pasek nagłówka okna przy szerokości 1180 px skraca dłuższe.
NAZWA_FIRMY = "Jan Kowalski"
#: Adres tej samej JDG, na dwa wiersze adresu FA(3) (ulica, kod i miasto).
ADRES_FIRMY_L1 = "ul. Przykładowa 1"
ADRES_FIRMY_L2 = "00-001 Warszawa"
#: Fikcyjna spółka: drugi podmiot rejestru na zrzutach JDG i podmiot
#: `zrzuty_gui_spolka.py`.
NIP_SPOLKI = "1122003023"
NAZWA_SPOLKI = "Ramka sp. z o.o."
#: Były pracodawca podatnika (art. 9a ust. 3 ustawy o PIT).
NIP_BYLEGO_PRACODAWCY = "1122003112"
#: Fikcyjny PESEL podatnika (urodzony 1990-01-01, jak `data_urodzenia` w
#: przykładowym `config.toml`; cyfra kontrolna poprawna).
PESEL_PODATNIKA = "90010100016"
#: Miesiąc przeliczany na zrzutach ekranów Podatki i VAT i JPK.
OKRES_PRZYKLADOWY = "2026-10"
#: Rok obrotowy fikcyjnej spółki na zrzutach `zrzuty_gui_spolka.py`.
ROK_SPOLKI = 2026


def podmien_wymagane(tresc: str, wzorzec: str, zamiennik: str, *, opis: str) -> str:
    """`str.replace`, ale GŁOŚNO pada, gdy `wzorzec` nie występuje w
    `tresc`. Zwykły `.replace` na nieznalezionym wzorcu cicho zwraca tekst
    BEZ ZMIAN: po zmianie przykładowego `config.toml` podmiana przestałaby
    działać bez ostrzeżenia, a piaskownica dostałaby na przykład ścieżkę do
    nieistniejącego katalogu. Wołający ma dostać wyjątek W MIEJSCU
    podmiany, nie tajemniczy błąd dwa kroki dalej, w GUI czytającym
    zepsuty config."""
    if wzorzec not in tresc:
        raise RuntimeError(
            f"Przygotowanie piaskownicy: nie znaleziono w config.toml "
            f"wzorca do podmiany ({opis}). Szukany tekst: {wzorzec!r}. "
            f"Prawdziwy config.toml się zmienił — dostosuj ten skrypt do "
            f"nowej treści, zamiast pozwolić mu cicho wyprodukować "
            f"środowisko z brakującą podmianą."
        )
    return tresc.replace(wzorzec, zamiennik, 1)


def config_piaskownicy(katalog: Path) -> str:
    """Treść `config.toml` fikcyjnej JDG: przykładowy config z korzenia repo
    z firmą ze zrzutów i ścieżkami przestawionymi na `katalog`. Bazę zakłada
    `zasiej`."""
    tresc = (KORZEN_REPO / "config.toml").read_text(encoding="utf-8")
    tresc = podmien_wymagane(
        tresc,
        'nazwa = "kowalski.example Jan Kowalski"',
        f'nazwa = "{NAZWA_FIRMY}"',
        opis="[firma] nazwa",
    )
    # PKD firmy ze zrzutów ustawiane wprost, niezależnie od wartości w
    # przykładowym configu: zrzuty pokazują firmę programistyczną.
    tresc, zmian = re.subn(r'(?m)^pkd = "[^"]*"$', 'pkd = "62.01.Z"', tresc)
    if zmian != 1:
        raise RuntimeError(
            "Przygotowanie piaskownicy: config.toml nie ma dokładnie jednej "
            "linii `pkd = \"…\"` w [firma] — dostosuj ten skrypt."
        )
    # Lista pracodawców z art. 9a ust. 3 ustawy o PIT ustalona, a nie pusta:
    # pusta lista to blokada na pulpicie i stop przy każdej fakturze.
    tresc = podmien_wymagane(
        tresc,
        "nip_pracodawcow = []",
        f'nip_pracodawcow = ["{NIP_BYLEGO_PRACODAWCY}"]',
        opis="[podatki] nip_pracodawcow",
    )
    # Ten sam urząd co w profilu podatkowym zakładanym przez `zasiej`.
    # Pola, które przykładowy config zostawia puste (DO UZUPEŁNIENIA, program odmawia bez nich), wypełnia
    # piaskownica: fikcyjne dane podatnika i firmy jak na zrzutach, status VAT i urząd jak w profilu z `zasiej`.
    tresc = podmien_wymagane(
        tresc,
        '\nadres = ""\n',
        f'\nadres = "{ADRES_FIRMY_L1}, {ADRES_FIRMY_L2}"\n',
        opis="[firma] adres",
    )
    tresc = podmien_wymagane(
        tresc,
        '\ndata_urodzenia = ""\nemail = ""\n',
        '\ndata_urodzenia = 1990-01-01\nemail = "jan@kowalski.example"\n',
        opis="[podatnik] data_urodzenia, email",
    )
    tresc = podmien_wymagane(
        tresc,
        'adres_zamieszkania = ""',
        f'adres_zamieszkania = "{ADRES_FIRMY_L1}, {ADRES_FIRMY_L2}"',
        opis="[podatnik] adres_zamieszkania",
    )
    tresc = podmien_wymagane(
        tresc,
        'status_vat = "niezarejestrowany"',
        'status_vat = "czynny"',
        opis="[dzialalnosc] status_vat",
    )
    tresc = podmien_wymagane(
        tresc,
        'kwota_przychodu_2024 = ""',
        'kwota_przychodu_2024 = "24500.00"',
        opis="[jpk] kwota_przychodu_2024",
    )
    tresc = podmien_wymagane(
        tresc,
        'kod_urzedu_skarbowego = ""',
        'kod_urzedu_skarbowego = "1435"',
        opis="[jpk] kod_urzedu_skarbowego",
    )
    # Logo i znak wodny są plikami spoza repo (`marka/`, obrazy nie są w gicie). Wskazany plik, którego nie ma,
    # odmawia PDF-u każdej faktury, więc piaskownica zostawia je puste: pusty wpis to faktura bez obrazu, którą
    # program rysuje bez odmowy (`faktury.wizualizacja.marka_z_konfiguracji`).
    tresc = podmien_wymagane(
        tresc,
        'logo = "marka/logo.png"',
        'logo = ""',
        opis="[faktura] logo",
    )
    tresc = podmien_wymagane(
        tresc,
        'znak_wodny = "marka/znak-wodny.png"',
        'znak_wodny = ""',
        opis="[faktura] znak_wodny",
    )
    # Ścieżki w configu są względne wobec korzenia repo. Podmieniamy je na
    # bezwzględne, celujące w piaskownicę — `podmien_wymagane` pada głośno,
    # gdy wzorzec zniknął z prawdziwego config.toml,
    # zamiast po cichu zostawić linię bez zmian.
    tresc = podmien_wymagane(
        tresc,
        'baza_danych = "dane/eliczydlo.db"',
        f'baza_danych = "{(katalog / "dane" / "eliczydlo.db").as_posix()}"',
        opis="baza_danych",
    )
    tresc = podmien_wymagane(
        tresc,
        'eksport = "dane/eksport"',
        f'eksport = "{(katalog / "eksport").as_posix()}"',
        opis="eksport",
    )
    tresc = podmien_wymagane(
        tresc,
        'biezace = "20_BIEZACE"',
        f'biezace = "{(katalog / "biezace").as_posix()}"',
        opis="biezace",
    )
    # `xsd` NIE jest podmieniane. Konfiguracja.
    # sciezka("xsd") ma teraz domyślną wartość — spakowany katalog schem
    # WEWNĄTRZ pakietu (`core.config.SCHEMATY_XSD_DOMYSLNE`), rozstrzygana
    # względem lokalizacji pliku `core/config.py`, NIE względem
    # `katalog_glowny`. To jest dokładnie ten katalog, który piaskownica
    # ma widzieć — nie trzeba nim niczego podmieniać, wystarczy, żeby
    # `[sciezki]` piaskownicy w ogóle nie miało klucza `xsd`. Dlatego
    # linia `xsd = "..."`, jeśli w ogóle jest w prawdziwym config.toml
    # jest tu USUWANA
    # w całości, a nie aktualizowana: usunięty kod nie zdezaktualizuje się
    # po raz drugi, niezależnie od tego, na co prawdziwy config.toml będzie
    # wskazywał w przyszłości. Brak dopasowania (real config bez `xsd`
    # wcale) jest tu OK — to już jest stan docelowy, nic do zrobienia.
    # Razem z linią schodzi też blok komentarza BEZPOŚREDNIO nad nią (ten
    # blok istnieje wyłącznie po to, żeby tę linię wyjaśniać) — inaczej w
    # piaskownicy zostałby osierocony komentarz tłumaczący linię, której
    # już tam nie ma.
    tresc = re.sub(r'(?m)^(?:[ \t]*#.*\n)*xsd[ \t]*=[ \t]*".*"\n?', "", tresc)
    return tresc


#: Kontrahenci na zrzutach: firmy zmyślone, NIP z puli testowej (poprawna
#: suma kontrolna). `(nip, nazwa, adres)`.
KLIENT_LOGISTYKA = ("1122003046", "Modrzewiowa Logistyka sp. z o.o.", "ul. Portowa 8, 81-341 Gdynia")
KLIENT_KANCELARIA = ("1122003052", "Kancelaria Sowa i Wspólnicy sp.k.", "ul. Długa 21, 31-147 Kraków")
KLIENT_PIEKARNIA = ("1122003069", "Piekarnia Złoty Kłos Anna Wiśniewska", "ul. Polna 3, 05-500 Piaseczno")
KLIENT_FUNDACJA = ("1122003075", "Fundacja Otwarty Kod", "ul. Kwiatowa 14, 60-101 Poznań")
DOSTAWCA_HOSTING = ("1122003081", "Serwerownia Północ sp. z o.o.", "ul. Morska 40, 80-299 Gdańsk")
DOSTAWCA_COWORKING = ("1122003098", "Cowork Centrum sp. z o.o.", "ul. Złota 9, 00-019 Warszawa")
DOSTAWCA_TELEFON = ("1122003106", "Sieć Mobilna Delta S.A.", "al. Jana Pawła II 30, 00-141 Warszawa")

#: Faktury sprzedaży: `(data, kontrahent, pozycja, netto)`. Wszystkie
#: przyjęte w KSeF i zaksięgowane w KPiR.
SPRZEDAZ = (
    (date(2026, 8, 14), KLIENT_LOGISTYKA, "Wdrożenie systemu ewidencji przesyłek, moduł magazynowy", "18000.00"),
    (date(2026, 9, 10), KLIENT_KANCELARIA, "Utrzymanie aplikacji kancelaryjnej, wrzesień", "4500.00"),
    (date(2026, 9, 30), KLIENT_LOGISTYKA, "Wdrożenie systemu ewidencji przesyłek, moduł raportów", "14000.00"),
    (date(2026, 10, 12), KLIENT_PIEKARNIA, "Sklep internetowy: wykonanie i konfiguracja", "6200.00"),
    (date(2026, 10, 30), KLIENT_KANCELARIA, "Utrzymanie aplikacji kancelaryjnej, październik", "4500.00"),
    (date(2026, 11, 16), KLIENT_FUNDACJA, "Audyt dostępności serwisu internetowego", "3800.00"),
)

#: Faktury zakupu: `(data, dostawca, numer, netto, czy zaksięgowana)`.
#: Listopadowe zostają do zaksięgowania, żeby ekran miał co pokazać.
ZAKUPY = (
    (date(2026, 8, 1), DOSTAWCA_COWORKING, "CC/08/2026/114", "650.00", True),
    (date(2026, 8, 3), DOSTAWCA_HOSTING, "SP/2026/08/0457", "199.00", True),
    (date(2026, 9, 1), DOSTAWCA_COWORKING, "CC/09/2026/121", "650.00", True),
    (date(2026, 9, 2), DOSTAWCA_HOSTING, "SP/2026/09/0502", "199.00", True),
    (date(2026, 9, 5), DOSTAWCA_TELEFON, "D/26/0918843", "80.00", True),
    (date(2026, 10, 1), DOSTAWCA_COWORKING, "CC/10/2026/127", "650.00", True),
    (date(2026, 10, 2), DOSTAWCA_HOSTING, "SP/2026/10/0549", "199.00", True),
    (date(2026, 10, 5), DOSTAWCA_TELEFON, "D/26/1019377", "80.00", True),
    (date(2026, 11, 2), DOSTAWCA_COWORKING, "CC/11/2026/133", "650.00", False),
    (date(2026, 11, 3), DOSTAWCA_HOSTING, "SP/2026/11/0596", "199.00", False),
)


#: Dekrety fikcyjnej spółki na zrzutach `zrzuty_gui_spolka.py`: `(data, opis, [(konto, strona, kwota), ...])`.
#: Konta z wzorcowego planu kont, kwoty zmyślone, każdy dekret się bilansuje. Konto 100 to kasa: wypłata z
#: rachunku (konto 130) zasila ją przed zakupem za gotówkę, więc saldo kasy nie schodzi poniżej zera.
DEKRETY_SPOLKI: tuple[tuple[date, str, list[tuple[str, Strona, str]]], ...] = (
    (date(ROK_SPOLKI, 1, 2), "Wniesienie kapitału zakładowego", [
        ("130", "Wn", "50000.00"), ("800", "Ma", "50000.00"),
    ]),
    (date(ROK_SPOLKI, 1, 31), "FS 1/2026 projekt identyfikacji wizualnej", [
        ("200", "Wn", "14760.00"), ("700", "Ma", "12000.00"), ("221", "Ma", "2760.00"),
    ]),
    (date(ROK_SPOLKI, 2, 5), "FZ 118/2026 najem biura, luty", [
        ("402", "Wn", "2800.00"), ("222", "Wn", "644.00"), ("210", "Ma", "3444.00"),
    ]),
    (date(ROK_SPOLKI, 2, 20), "Zapłata za FS 1/2026", [
        ("130", "Wn", "14760.00"), ("200", "Ma", "14760.00"),
    ]),
    (date(ROK_SPOLKI, 3, 10), "FZ 77/2026 licencje oprogramowania graficznego", [
        ("402", "Wn", "1450.00"), ("222", "Wn", "333.50"), ("210", "Ma", "1783.50"),
    ]),
    (date(ROK_SPOLKI, 3, 31), "Lista płac, marzec", [
        ("404", "Wn", "9200.00"), ("230", "Ma", "9200.00"),
    ]),
    (date(ROK_SPOLKI, 4, 10), "Wypłata z rachunku do kasy na drobne wydatki", [
        ("100", "Wn", "1000.00"), ("130", "Ma", "1000.00"),
    ]),
    (date(ROK_SPOLKI, 4, 15), "FS 2/2026 kampania reklamowa, kwiecień", [
        ("200", "Wn", "22140.00"), ("700", "Ma", "18000.00"), ("221", "Ma", "4140.00"),
    ]),
    (date(ROK_SPOLKI, 4, 30), "Zakup materiałów biurowych za gotówkę", [
        ("401", "Wn", "310.00"), ("100", "Ma", "310.00"),
    ]),
)


def _zapisz_xml_zakupu(
    cfg: core_config.Konfiguracja,
    dzien: date,
    nr_ksef: str,
    nip: str,
    nazwa: str,
    adres: str,
    numer: str,
    netto: Decimal,
) -> Path:
    """Plik FA(3) faktury zakupu z KSeF w katalogu faktur piaskownicy, tam gdzie `ksef pull` zapisuje pobrane
    faktury (`biezace/<rok>/koszty/<numer KSeF>.xml`). Dokument buduje generator programu, `faktury.fa3.buduj_fa3`,
    więc niesie wszystko, czego szukają czytniki zakupu: `P_16` = 2 (zwykła metoda rozliczeń), termin płatności,
    dostawcę w `Podmiot1` i nabywcę w `Podmiot2`. Zasilenie rejestru VAT odmawia zakupu bez pliku, więc plik musi
    być na dysku, zanim wiersz trafi do bazy."""
    katalog = cfg.sciezka("biezace") / str(dzien.year) / "koszty"
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka = katalog / f"{nr_ksef}.xml"
    adres_l1, adres_l2 = adres.split(", ", 1)
    dane = DaneFaktury(
        numer=numer,
        data_wystawienia=dzien,
        data_sprzedazy=dzien,
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=nip, nazwa=nazwa, adres_l1=adres_l1, adres_l2=adres_l2),
        nabywca=Podmiot(
            nip=cfg.firma_nip, nazwa=NAZWA_FIRMY, adres_l1=ADRES_FIRMY_L1, adres_l2=ADRES_FIRMY_L2
        ),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="usł.", cena_netto=netto, stawka_vat="23"
            ),
        ),
        termin_platnosci=dzien + timedelta(days=14),
        jst=False,
        gv=False,
    )
    sciezka.write_bytes(buduj_fa3(dane, data_wytworzenia=datetime.combine(dzien, time(12))))
    return sciezka


def _zapisz_xml_sprzedazy(
    cfg: core_config.Konfiguracja,
    dzien: date,
    numer: str,
    nabywca: tuple[str, str, str],
    opis: str,
    netto: Decimal,
) -> Path:
    """Plik FA(3) faktury sprzedaży w katalogu, w którym wystawienie zapisuje dokumenty (`biezace/<rok>/sprzedaz/`,
    nazwa z numeru jak w `faktury.wystaw`). Dokument buduje generator programu, `faktury.fa3.buduj_fa3`, więc
    `faktury.odtworz` odtwarza z niego ten sam bajt w bajt, a PDF powstaje z tego XML-u, jak po prawdziwym wystawieniu.
    Bez tego pliku `dokoncz_ksiegowanie` zostawiałoby w dzienniku brak PDF-u do domknięcia."""
    nip, nazwa, adres = nabywca
    adres_l1, adres_l2 = adres.split(", ", 1)
    katalog = cfg.sciezka("biezace") / str(dzien.year) / "sprzedaz"
    katalog.mkdir(parents=True, exist_ok=True)
    sciezka = katalog / f"{numer.replace('/', '_')}.xml"
    dane = DaneFaktury(
        numer=numer,
        data_wystawienia=dzien,
        data_sprzedazy=dzien,
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip=cfg.firma_nip, nazwa=NAZWA_FIRMY, adres_l1=ADRES_FIRMY_L1, adres_l2=ADRES_FIRMY_L2
        ),
        nabywca=Podmiot(nip=nip, nazwa=nazwa, adres_l1=adres_l1, adres_l2=adres_l2),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa=opis, ilosc=Decimal("1"), jm="usł.", cena_netto=netto, stawka_vat="23"
            ),
        ),
        termin_platnosci=dzien + timedelta(days=14),
        jst=False,
        gv=False,
    )
    sciezka.write_bytes(buduj_fa3(dane, data_wytworzenia=datetime.combine(dzien, time(12))))
    return sciezka


def _nr_ksef(nip: str, dzien: date, numer: str) -> str:
    """Numer KSeF w kształcie prawdziwego (NIP, data, 12 + 2 znaki
    szesnastkowe), wyliczony z numeru faktury, więc stały między uruchomieniami."""
    skrot = hashlib.sha256(numer.encode("utf-8")).hexdigest().upper()
    return f"{nip}-{dzien:%Y%m%d}-{skrot[:12]}-{skrot[12:14]}"


def zasiej(cfg: core_config.Konfiguracja, sciezka_bazy: Path) -> None:
    """Zakłada bazę fikcyjnej JDG i wypełnia ją danymi — patrz docstring modułu."""
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    uslugi_podmiot.zapewnij_podmiot(cfg, conn)
    nip_firmy = cfg.firma_nip

    # Forma miesiąca liczy się z jego pierwszego dnia, więc profil zaczyna się od 1. dnia
    # miesiąca rozpoczęcia, inaczej pierwszy miesiąc działalności nie miałby formy.
    polecenia.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=_kontekst_zasiewu(cfg, "profil podatkowy"),
        obowiazuje_od_tekst=cfg.data_rozpoczecia.replace(day=1).isoformat(),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102, 00-017 Warszawa",
    )
    # Zbieg tytułów: podatnik ma umowę o pracę, z działalności opłaca tylko
    # składkę zdrowotną. Program liczy zaliczkę i DRA tylko przy tym kodzie.
    id_ubezpieczonego = polecenia.zapisz_profil_ubezpieczonego(
        cfg,
        conn,
        kontekst=_kontekst_zasiewu(cfg, "profil ubezpieczonego"),
        imie=cfg.podatnik_imie,
        nazwisko=cfg.podatnik_nazwisko,
        pesel=PESEL_PODATNIKA,
        rola="wlasciciel",
    )
    polecenia.zapisz_okres_ubezpieczenia(
        cfg,
        conn,
        kontekst=_kontekst_zasiewu(cfg, "okres ubezpieczenia"),
        ubezpieczony_id=id_ubezpieczonego,
        kod_tytulu="05 10 00",
        obowiazuje_od_tekst=cfg.data_rozpoczecia.isoformat(),
        obowiazuje_do_tekst=None,
        zakres_skladek=("zdrowotne",),
        podstawa_zdrowotnej="dochod",
    )
    polecenia.zapisz_podstawe_etatu(
        cfg,
        conn,
        kontekst=_kontekst_zasiewu(cfg, "podstawa z etatu"),
        ubezpieczony_id=id_ubezpieczonego,
        miesiac_od=cfg.data_rozpoczecia.strftime("%Y-%m"),
        miesiac_do=None,
        kwota_tekst="5000.00",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, 2026, cfg.data_rozpoczecia, Decimal("0"), pozycje=[]
    )

    for nip, nazwa, adres in (
        KLIENT_LOGISTYKA, KLIENT_KANCELARIA, KLIENT_PIEKARNIA, KLIENT_FUNDACJA,
        DOSTAWCA_HOSTING, DOSTAWCA_COWORKING, DOSTAWCA_TELEFON,
    ):
        conn.execute(
            "INSERT OR REPLACE INTO kontrahenci_cache "
            "(nip, nazwa, adres, data_zapisu, status_vat) VALUES (?, ?, ?, ?, 'Czynny')",
            (nip, nazwa, adres, date(2026, 11, 20).isoformat()),
        )

    # Zapisy zasiewu sprzed sprzedaży zatwierdzone teraz: `transakcja` otwiera `BEGIN IMMEDIATE`, a ten nie startuje
    # w otwartej transakcji Pythona po niezatwierdzonym INSERT-cie.
    conn.commit()
    for nr_w_roku, (dzien, (nip, nazwa, adres), opis, netto_tekst) in enumerate(SPRZEDAZ, start=1):
        netto = Decimal(netto_tekst)
        vat = (netto * Decimal("0.23")).quantize(Decimal("0.01"))
        numer = f"FV/2026/{nr_w_roku}"
        nr_ksef = _nr_ksef(nip_firmy, dzien, numer)
        # XML powstaje przed wierszem, jak przy wystawieniu: PDF po zatwierdzeniu odtwarza go z pliku, więc bez niego
        # `dokoncz_ksiegowanie` zostawia brak PDF-u w dzienniku.
        sciezka_xml = _zapisz_xml_sprzedazy(cfg, dzien, numer, (nip, nazwa, adres), opis, netto)
        # Faktura z XML-em i próbą wysyłki zapisana jak po odpowiedzi KSeF w `faktury.wystaw`: próba zakończona,
        # przyjęta, z numerem KSeF. Bez próby nie wiadomo, w którym środowisku faktura jest, i PDF odmawia.
        with transakcja(conn):
            conn.execute(
                """
                INSERT INTO faktura_sprzedazy (
                    id, numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
                    sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
                    tryb_vat, netto, vat, brutto, status, tryb_wystawienia, nr_ksef, gtu, tp, sciezka_xml
                ) VALUES (?, ?, 2026, ?, ?, ?, ?, ?, ?, ?, 'vat', ?, ?, ?, 'przyjeta', 'online', ?, '', 0, ?)
                """,
                (
                    nr_w_roku, numer, nr_w_roku, dzien.isoformat(), dzien.isoformat(),
                    nip_firmy, nip, nazwa, adres,
                    str(netto), str(vat), str(netto + vat), nr_ksef, str(sciezka_xml),
                ),
            )
            conn.execute(
                """
                INSERT INTO pozycja_faktury_sprzedazy (
                    faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                    stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15
                ) VALUES (?, 1, ?, '1', 'usł.', ?, ?, '23', ?, ?, 0)
                """,
                (nr_w_roku, opis, str(netto), str(netto), str(vat), str(netto + vat)),
            )
            proba_id = ksef_proba.otworz_probe(conn, nr_w_roku, numer, "test")
            conn.execute(
                "UPDATE proba_wysylki_ksef SET zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
                "wynik = 'przyjeta', nr_ksef = ? WHERE id = ?",
                (nr_ksef, proba_id),
            )
        # Faktura przyjęta w KSeF, księgi domyka ta sama funkcja co przycisk
        # „Dokończ księgowanie”: wpis KPiR i rejestr VAT sprzedaży.
        uslugi_faktury.dokoncz_ksiegowanie(
            cfg, conn, nr_w_roku, kontekst=_kontekst_zasiewu(cfg, "faktura sprzedaży")
        )

    for id_zakupu, (dzien, (nip, nazwa, adres), numer, netto_tekst, ksieguj) in enumerate(
        ZAKUPY, start=1
    ):
        netto = Decimal(netto_tekst)
        vat = (netto * Decimal("0.23")).quantize(Decimal("0.01"))
        nr_ksef = _nr_ksef(nip, dzien, numer)
        sciezka_xml = _zapisz_xml_zakupu(cfg, dzien, nr_ksef, nip, nazwa, adres, numer, netto)
        conn.execute(
            """
            INSERT INTO faktura_zakupu (
                id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
                data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
                data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
                status_walidacji_xsd
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PLN', ?, 'ok')
            """,
            (
                id_zakupu, nr_ksef, numer, nip, nazwa, nip_firmy,
                dzien.isoformat(), dzien.isoformat(), dzien.isoformat(), dzien.isoformat(),
                str(netto), str(vat), str(netto + vat), str(sciezka_xml),
            ),
        )
        conn.commit()
        if ksieguj:
            # Zakup bez wskazanego rodzaju w scenie: pozostałe koszty (kolumna 15), jak w testach zakupu.
            uslugi_kpir.zaksieguj_zakup_i_eksportuj(
                cfg,
                conn,
                id_zakupu,
                kontekst=_kontekst_zasiewu(cfg, "faktura zakupu"),
                miesiac=f"{dzien:%Y-%m}",
                kolumna_kosztu="15",
            )
    # Faktury zakupu „pobrane z KSeF”: ślad pobrania w dzienniku zdarzeń,
    # inaczej pulpit ostrzegałby, że pobierania nigdy nie było.
    with transakcja(conn):
        for operacja in ("ksef_pull_start", "ksef_pull_koniec"):
            dziennik.zapisz(
                conn, operacja=operacja, encja="ksef_pull", dane_po={"srodowisko": "test"}
            )

    if kpir_zamkniecie_roku.wartosc_remanentu(conn, 2026, "koncowy") is None:
        kpir_zamkniecie_roku.zapisz_remanent_koncowy(
            conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
        )
    kpir_srodki.przyjmij_srodek_trwaly(
        conn,
        "Stacja robocza z dwoma monitorami",
        "491",
        date(2026, 7, 20),
        Decimal("12400.00"),
        Decimal("0.30"),
    )
    _zasiej_rozliczenia(cfg, conn)
    conn.close()


def _kontekst_zasiewu(cfg: core_config.Konfiguracja, powod: str) -> core_kontekst.Kontekst:
    return core_kontekst.Kontekst.nowy(
        entity_id=cfg.firma_nip, source="gui", reason=f"zrzuty: {powod}"
    )


def _zasiej_rozliczenia(cfg: core_config.Konfiguracja, conn: sqlite3.Connection) -> None:
    """Miesiące z terminem przed dniem uruchomienia rozliczone w terminie: DRA i
    JPK_V7M odnotowane w rejestrze złożeń, składka zdrowotna, zaliczka PIT
    i VAT wpłacone w kwocie wyliczonej przez program. Kwoty pochodzą z tych
    samych funkcji, którymi liczy ekran Podatki i lista zaległości, więc
    skrzynka pracy pokazuje tylko bieżące terminy, nie zmyślone zaległości."""
    zaliczki_wplacone = Decimal("0")
    for okres, termin in terminarz_model.wystapienia(
        cfg.data_rozpoczecia, date.today() - timedelta(days=1), terminarz_model.REGULA_DRA
    ):
        dzien_wplaty = termin.data - timedelta(days=3)
        for kanal, rodzaj in (("zus_dra", "ZUS DRA"), ("inny", "JPK_V7M")):
            uslugi_zlozenia.odnotuj(
                conn,
                kontekst=_kontekst_zasiewu(cfg, f"złożenie {rodzaj}"),
                kanal=kanal,
                rodzaj=rodzaj,
                zlozono=dzien_wplaty.isoformat(),
                status="przyjete",
                okres=okres,
            )
        # Brak JPK w zasiewie: P_39 miesiąca to nadwyżka wpisana usługą jako zero, a nie domyślne zero.
        uslugi_jpk.ustaw_nadwyzke_otwarcia(
            cfg, conn, okres, "0", kontekst=_kontekst_zasiewu(cfg, f"nadwyżka otwarcia {okres}")
        )
        wynik = uslugi_podatki.dane_zaliczki(cfg, conn, okres).wynik
        do_wplaty = (
            (wplaty.RODZAJ_SKLADKA_ZDROWOTNA, wynik.skladka_zdrowotna, "Składka zdrowotna"),
            (wplaty.RODZAJ_ZALICZKA_PIT, wynik.zaliczka_narastajaco - zaliczki_wplacone, "Zaliczka PIT-36L"),
            (wplaty.RODZAJ_VAT, jpk_dane.zbierz(conn, okres, cfg=cfg).p_51_do_zaplaty, "VAT"),
        )
        for rodzaj_wplaty, kwota, opis in do_wplaty:
            if kwota <= 0:
                continue
            wplaty.zapisz(
                conn,
                rodzaj=rodzaj_wplaty,
                data_wplaty=dzien_wplaty,
                okres=okres,
                kwota=kwota,
                uwagi=f"{opis} za {okres}",
            )
            if rodzaj_wplaty == wplaty.RODZAJ_ZALICZKA_PIT:
                zaliczki_wplacone += kwota
    conn.commit()
