"""Testy zadań i: numer rachunku bankowego na fakturze
sprzedaży — na PDF-ie i w XML wysyłanym do KSeF.

Cztery rzeczy pod testem:

1. `faktury.wystaw.wystaw` ODMAWIA wystawienia, gdy kartoteka
   `rachunek_bankowy` (migracja 0026) nie ma domyślnego, aktywnego
   rachunku własnego — TWARDY stop, PRZED rezerwacją numeru (tak jak
   art. 9a), żaden numer nie ginie.
2. Rachunek jest zapisywany jako SNAPSHOT na `faktura_sprzedazy`
   (migracja 0027) w chwili wystawienia — nie żywe wskazanie na
   kartotekę.
3. `faktury.wizualizacja.generuj_pdf` pokazuje rachunek na fakturze,
   a dla faktury bez zapisanego rachunku (NULL — sprzed migracji 0027)
   pokazuje wprost „nie zapisano”, nigdy pustą linijkę ani zgadnięty
   numer. `faktury.odtworz.odtworz_z_bazy` musi ten NULL przenieść
   wiernie, żeby przedruk starej faktury się nie domyślał.
4. `faktury.fa3.buduj_fa3` dopisuje TEN SAM rachunek do
   `Fa/Platnosc/RachunekBankowy` w XML wysyłanym do KSeF — PDF i
   dokument urzędowy mają mówić to samo. NULL nadal znaczy „pomiń
   sekcję”, nigdy „wstaw dzisiejszy domyślny rachunek” (`ksef.dosylka`
   i `ksef.rozstrzygnij` w ogóle nie budują XML od nowa, więc tego
   ryzyka strukturalnie nie mają).
"""

from __future__ import annotations

import base64
import re
import sqlite3
import zlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import numeracja
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.faktury.wizualizacja import generuj_pdf
from tests.stare_fikstury import wstaw_rachunek_wlasny_domyslny

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"
)

def _zbuduj_dane(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 28),
        data_sprzedazy=date(2026, 8, 28),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa testowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="zw",
            ),
        ),
    )

@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )

@pytest.fixture
def conn_bez_rachunku(tmp_path):
    """Zmigrowana baza BEZ żadnego wiersza w kartotece `rachunek_bankowy`
    — dokładnie stan, w jakim jest świeża baza właściciela dziś (kartoteka
    istnieje od migracji 0026, ale nikt jej jeszcze nie wypełnił)."""
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    wstaw_rachunek_wlasny_domyslny(
        polaczenie, iban="PL27114020040000300201355387", nazwa_banku="mBank"
    )
    yield polaczenie
    polaczenie.close()

def test_wystaw_odmawia_bez_domyslnego_rachunku_zaden_numer_nie_ginie(conn_bez_rachunku, cfg):
    """Odmowa jest TWARDA i musi paść PRZED rezerwacją numeru — tak samo
    jak stop 9a (`test_faktury_wystaw.py::
    test_stop_9a_blokuje_przed_rezerwacja_numeru_zaden_numer_nie_ginie`).
    Brak rachunku, tak jak brak numeru rachunku na fakturze, nie ma prawa
    zmarnować numeru z puli."""
    with pytest.raises(faktury_wystaw.FakturyError):
        faktury_wystaw.wystaw(
            cfg,
            conn_bez_rachunku,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
        )

    assert numeracja.niedokonczony_szkic(conn_bez_rachunku, rok=2026) is None
    conn_bez_rachunku.row_factory = sqlite3.Row
    assert (
        conn_bez_rachunku.execute("SELECT COUNT(*) AS n FROM faktura_sprzedazy").fetchone()["n"]
        == 0
    )

def test_wystaw_odmawia_gdy_rachunek_jest_ale_nieaktywny_lub_niedomyslny(conn_bez_rachunku, cfg):
    """Rachunek istniejący, ale nieoznaczony jako domyślny+aktywny naraz,
    NIE jest wystarczający — program nie zgaduje „jedynego, jaki jest”
    (patrz `FakturyError`, kod `faktury.brak_domyslnego_rachunku`).

: nazwa/docstring obiecuje DWA przypadki („nieaktywny LUB
    niedomyślny"), a to ciało konstruowało WYŁĄCZNIE aktywny-ale-nie-
    domyślny — implementacja sprawdzająca wyłącznie `domyslny=1` (bez
    `aktywny`) przeszłaby tu niezauważona. Dowód tego pierwszego
    przypadku zostaje niżej.

    Odwrotny przypadek — domyślny, ale NIEAKTYWNY — okazał się przy
    pomiarze NIEKONSTRUOWALNY, nie tylko nieprzetestowany: migracja 0026
    ma `CHECK (domyslny = 0 OR aktywny = 1)` na `rachunek_bankowy`
    wprost z komentarzem „Dezaktywowany rachunek też nie może być
    domyślny: to sprzeczność, której nie da się wyświetlić uczciwie na
    żadnym ekranie" — próba wstawienia takiego wiersza rzuca
    `sqlite3.IntegrityError` PRZED tym, jak `wystaw` w ogóle zobaczy tę
    bazę (dowód niżej). `AND aktywny = 1` w zapytaniu
    `wystaw.py::_rachunek_wlasny_domyslny` jest więc dziś nieosiągalną
    obroną w głąb (na wypadek poluzowania tego CHECK-a w przyszłości), a
    nie linią, którą dałoby się odróżnić żywymi danymi na poziomie
    `wystaw` — stąd druga połowa „lub" jest udowodniona NA POZIOMIE
    SCHEMATU, nie przez drugie wywołanie `wystaw`."""
    conn_bez_rachunku.execute(
        "INSERT INTO rachunek_bankowy "
        "(wlasciciel_typ, wlasciciel_nazwa, iban, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', 'Testowa', 'PL61109010140000071219812874', 'recznie', 1, 0)"
    )
    conn_bez_rachunku.commit()

    with pytest.raises(faktury_wystaw.FakturyError):
        faktury_wystaw.wystaw(
            cfg,
            conn_bez_rachunku,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
        )

def test_domyslny_ale_nieaktywny_jest_odrzucany_juz_przez_schemat(conn_bez_rachunku):
    """Druga połowa „nieaktywny lub niedomyślny" z testu wyżej: rachunek
    domyślny, ale NIEAKTYWNY, nie da się w ogóle zapisać — migracja 0026,
    `CHECK (domyslny = 0 OR aktywny = 1)`. To jest silniejsza gwarancja
    niż refusal w `wystaw`: nie „program odmówi wystawienia", tylko
    „taki wiersz nie istnieje i nie może zaistnieć", więc `wystaw` nie
    musi (i nie może) być testowane przeciwko tej kombinacji żywymi
    danymi — nie ma jak jej wstawić do bazy testu."""
    with pytest.raises(sqlite3.IntegrityError, match="domyslny"):
        conn_bez_rachunku.execute(
            "INSERT INTO rachunek_bankowy "
            "(wlasciciel_typ, wlasciciel_nazwa, iban, zrodlo, aktywny, domyslny) "
            "VALUES ('wlasny', 'Testowa', 'PL61109010140000071219812874', 'recznie', 0, 1)"
        )

def test_wystaw_zapisuje_snapshot_rachunku_na_fakturze(conn, cfg):
    wynik = faktury_wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=_zbuduj_dane,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="offline",
    )

    assert wynik.rachunek_iban == "PL27114020040000300201355387"
    assert wynik.rachunek_bank == "mBank"

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT rachunek_bankowy_iban, rachunek_bankowy_bank FROM faktura_sprzedazy WHERE id = ?",
        (wynik.faktura_id,),
    ).fetchone()
    assert wiersz["rachunek_bankowy_iban"] == "PL27114020040000300201355387"
    assert wiersz["rachunek_bankowy_bank"] == "mBank"

def test_zmiana_domyslnego_rachunku_nie_dotyka_juz_wystawionej_faktury(conn, cfg):
    """Dowód snapshotu, nie wskaźnika (migracja 0027): zmiana rachunku
    domyślnego PO wystawieniu faktury nie zmienia tego, co ta faktura już
    ma zapisane."""
    pierwsza = faktury_wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="offline"
    )
    assert pierwsza.rachunek_iban == "PL27114020040000300201355387"

    # Właściciel zmienia bank — nowy rachunek staje się domyślnym.
    conn.execute("UPDATE rachunek_bankowy SET domyslny = 0 WHERE domyslny = 1")
    conn.execute(
        "INSERT INTO rachunek_bankowy "
        "(wlasciciel_typ, wlasciciel_nazwa, iban, nazwa_banku, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', 'Testowa', 'PL02101000710000000000000099', 'Santander', 'recznie', 1, 1)"
    )
    conn.commit()

    druga = faktury_wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=lambda numer: _zbuduj_dane(numer),
        rok=2026,
        nabywca_nip="1111111111",
        tryb="offline",
    )
    assert druga.rachunek_iban == "PL02101000710000000000000099"

    # Pierwsza faktura, odczytana teraz z bazy, nadal ma STARY rachunek.
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT rachunek_bankowy_iban FROM faktura_sprzedazy WHERE id = ?",
        (pierwsza.faktura_id,),
    ).fetchone()
    assert wiersz["rachunek_bankowy_iban"] == "PL27114020040000300201355387"

def test_wystawiona_faktura_niesie_rachunek_w_xml_ksef_i_odtwarza_sie_bajt_w_bajt(conn, cfg):
    """OD ZADANIA rachunek WCHODZI do XML wysyłanego do KSeF
    (`Fa/Platnosc/RachunekBankowy/NrRB`) — inaczej nabywca pobierający
    fakturę z KSeF nie widziałby rachunku, który widnieje na PDF-ie.
    `odtworz_z_bazy` mimo to CZYTA rachunek z kolumn `faktura_sprzedazy`
    (tak jak `usluga_budowlana`), nie parsuje go z XML — `NrRB` niesie
    numer PO normalizacji (`faktury.fa3._numer_rachunku_do_xml`), a
    kolumna trzyma go W POSTACI, W JAKIEJ PODAŁ GO CZŁOWIEK; parsowanie
    z powrotem mogłoby stracić to formatowanie (patrz `faktury.odtworz`
    docstring modułu)."""
    wynik = faktury_wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="offline"
    )

    xml_bytes = Path(
        conn.execute(
            "SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (wynik.faktura_id,)
        ).fetchone()[0]
    ).read_bytes()
    # Dowód, że rachunek NAPRAWDĘ trafił do dokumentu wysyłanego do
    # KSeF, nie tylko do modelu w pamięci i do PDF-u.
    assert b"<RachunekBankowy><NrRB>PL27114020040000300201355387</NrRB>" in xml_bytes
    assert b"<NazwaBanku>mBank</NazwaBanku>" in xml_bytes

    odtworzone = faktury_odtworz.odtworz_z_bazy(conn, wynik.faktura_id)
    assert odtworzone.rachunek_iban == "PL27114020040000300201355387"
    assert odtworzone.rachunek_bank == "mBank"

    # Odwrotność jest prawdą: odtworzone dane odbudowują TEN SAM XML
    # bajt w bajt — łącznie z sekcją RachunekBankowy, teraz w nim
    # obecną.
    faktury_odtworz.sprawdz_odtworzenie(odtworzone, xml_bytes)

def test_odtworz_z_bazy_zwraca_none_dla_faktury_sprzed_migracji(conn, cfg):
    """Faktura wystawiona, zanim kolumny istniały, ma tam NULL —
    `odtworz_z_bazy` musi przenieść `None`, nie zgadnąć rachunku z
    dzisiejszej kartoteki (nawet jeśli kartoteka akurat ma jeden wpis,
    tak jak w tym teście)."""
    wynik = faktury_wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026, nabywca_nip="1111111111", tryb="offline"
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET rachunek_bankowy_iban = NULL, "
        "rachunek_bankowy_bank = NULL WHERE id = ?",
        (wynik.faktura_id,),
    )
    conn.commit()

    odtworzone = faktury_odtworz.odtworz_z_bazy(conn, wynik.faktura_id)
    assert odtworzone.rachunek_iban is None
    assert odtworzone.rachunek_bank is None

def _tekst_widoczny_w_pdf(sciezka_pdf: Path) -> bytes:
    """Wyciąga i łączy treść WSZYSTKICH strumieni PDF-a (`reportlab`
    koduje je domyślnie ASCII85 + Flate — `rl_settings.pageCompression`),
    żeby test mógł sprawdzić, co NAPRAWDĘ trafiło na stronę, a nie tylko
    że plik ma nagłówek `%PDF-` i jakiś rozmiar."""
    surowe = sciezka_pdf.read_bytes()
    polaczone = b""
    for strumien in re.findall(rb"stream\r?\n(.*?)endstream", surowe, re.DOTALL):
        try:
            polaczone += zlib.decompress(base64.a85decode(strumien.strip(), adobe=True))
        except (zlib.error, ValueError):
            continue  # obraz albo strumień, którego test nie potrzebuje
    return polaczone

def test_pdf_pokazuje_numer_rachunku(tmp_path):
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/1",
        data_wystawienia=date(2026, 8, 28),
        data_sprzedazy=date(2026, 8, 28),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="szt",
                cena_netto=Decimal("1000.00"), stawka_vat="zw",
            ),
        ),
        rachunek_iban="PL27114020040000300201355387",
        rachunek_bank="mBank",
    )
    sciezka = tmp_path / "f.pdf"
    generuj_pdf(dane, b"<Faktura/>", srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=sciezka)

    tresc = _tekst_widoczny_w_pdf(sciezka)
    # Grupy po cztery znaki — tak IBAN drukuje się dla człowieka.
    assert b"PL27 1140 2004 0000 3002 0135 5387" in tresc
    assert b"mBank" in tresc

def test_pdf_dla_faktury_bez_zapisanego_rachunku_mowi_to_wprost_nie_pomija(tmp_path):
    """`rachunek_iban=None` (faktura sprzed migracji 0027 albo błąd
    odtworzenia) — PDF musi to nazwać wprost, nie zostawić po prostu
    pustej linijki, żeby nie wyglądało to jak przeoczenie."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2026/2",
        data_wystawienia=date(2026, 8, 28),
        data_sprzedazy=date(2026, 8, 28),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="szt",
                cena_netto=Decimal("1000.00"), stawka_vat="zw",
            ),
        ),
    )
    assert dane.rachunek_iban is None
    sciezka = tmp_path / "f.pdf"
    generuj_pdf(dane, b"<Faktura/>", srodowisko="test", nr_ksef=None, sciezka_wyjsciowa=sciezka)

    tresc = _tekst_widoczny_w_pdf(sciezka)
    assert b"nie zapisano" in tresc
