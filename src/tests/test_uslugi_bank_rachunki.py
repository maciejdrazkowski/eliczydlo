"""Testy `uslugi.bank.dodaj_rachunek`/`ustaw_rachunek_domyslny` — warstwa
usług nad `bank.rachunki`: koperta (`operacja`), dziennik
zdarzeń, i przede wszystkim dowód, że te dwie funkcje NAPRAWDĘ odblokowują
wystawienie faktury, które bez nich byłoby niemożliwe: tabela
`rachunek_bankowy` istniała od migracji 0026, ale żaden kod w Pythonie do
niej nie pisał."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import BankError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.uslugi import bank as uslugi_bank
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot

_IBAN_A = "PL61109010140000071219812874"
_IBAN_B = "PL51101000710000000000000077"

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
        data_wystawienia=date(2026, 8, 29),
        data_sprzedazy=date(2026, 8, 29),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa testowa", ilosc=Decimal("1"), jm="szt",
                cena_netto=Decimal("1000.00"), stawka_vat="zw",
            ),
        ),
    )

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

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

def test_konto_puste_odmawia_wystawienia_a_po_dodaniu_rachunku_dziala(conn, cfg):
    """Dowód end-to-end zadania: PRZED dodaniem rachunku wystawienie
    faktury jest niemożliwe, a jedynym legalnym sposobem
    naprawy tego stanu — bez tej funkcji — był surowy SQL."""
    kontekst = kontekst_testowy()

    with pytest.raises(faktury_wystaw.FakturyError):
        faktury_wystaw.wystaw(
            cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
            nabywca_nip="1111111111", tryb="offline",
        )

    uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example Jan Kowalski",
        iban=_IBAN_A, nazwa_banku="mBank", domyslny=True,
    )

    wynik = faktury_wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
        nabywca_nip="1111111111", tryb="offline",
    )
    assert wynik.rachunek_iban == _IBAN_A
    assert wynik.rachunek_bank == "mBank"

def test_dodaj_rachunek_wlasny_uzupelnia_nip_z_konfiguracji_gdy_pominiety(conn, cfg):
    kontekst = kontekst_testowy()
    rachunek_id = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example", iban=_IBAN_A,
    )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT wlasciciel_nip FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)
    ).fetchone()
    assert wiersz["wlasciciel_nip"] == cfg.firma_nip

def test_dodaj_rachunek_kontrahenta_nie_wymysla_nip_gdy_pominiety(conn, cfg):
    """`wlasciciel_nip=None` dla kontrahenta zostaje `None` — auto-uzupełnienie
    z `cfg.firma_nip` dotyczy WYŁĄCZNIE rachunków własnych (to byłby błąd:
    NIP firmy podstawiony jako NIP kontrahenta)."""
    kontekst = kontekst_testowy()
    rachunek_id = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="kontrahent", wlasciciel_nazwa="Gmina Testowa", iban=_IBAN_A,
    )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT wlasciciel_nip FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)
    ).fetchone()
    assert wiersz["wlasciciel_nip"] is None

def test_dodaj_rachunek_zapisuje_dziennik_zdarzen(conn, cfg):
    kontekst = kontekst_testowy()
    rachunek_id = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example", iban=_IBAN_A,
        domyslny=True,
    )
    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT operacja, encja, encja_id FROM dziennik_zdarzen "
        "WHERE operacja = 'rachunek_bankowy_dodaj'"
    ).fetchone()
    assert wpis["encja"] == "rachunek_bankowy"
    assert wpis["encja_id"] == rachunek_id

def test_dodaj_rachunek_z_blednym_iban_nie_zapisuje_nic(conn, cfg):
    kontekst = kontekst_testowy()
    with pytest.raises(BankError) as exc:
        uslugi_bank.dodaj_rachunek(
            cfg, conn, kontekst=kontekst,
            waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example",
            iban="PL02101000710000000000000099",  # zła suma kontrolna
        )
    assert exc.value.kod == "bank.rachunek_bankowy"
    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 0
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rachunek_bankowy_dodaj'"
        ).fetchone()[0]
        == 0
    )

def test_dodaj_rachunek_bez_waluty_nie_zgaduje_pln(conn, cfg):
    """Waluta nie ma wartości domyślnej. Rachunek w EUR dodany bez waluty dostawałby PLN, a wpływy
    w EUR dopasowywałyby się po kwocie do faktur w złotych. Brak waluty to błąd wołającego."""
    with pytest.raises(TypeError):
        uslugi_bank.dodaj_rachunek(
            cfg, conn, kontekst=kontekst_testowy(),
            wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example", iban=_IBAN_A,
        )
    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 0


def test_dodaj_rachunek_z_waluta_spoza_iso_odmawia_komunikatem(conn, cfg):
    """`eur` albo `E1R` nie przechodzi do CHECK kolumny. Ma być odmowa z kodem `bank.waluta` (a nie
    surowy `IntegrityError`), i bez wiersza w bazie."""
    for zla in ("eur", "EURO", "E1R"):
        with pytest.raises(BankError) as exc:
            uslugi_bank.dodaj_rachunek(
                cfg, conn, kontekst=kontekst_testowy(),
                waluta=zla, wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example", iban=_IBAN_A,
            )
        assert exc.value.kod == "bank.waluta"
    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 0


def test_ustaw_rachunek_domyslny_przez_usluge_nie_rusza_juz_wystawionych_faktur(conn, cfg):
    """Punkt 4 z odbioru zadania: zmiana rachunku domyślnego przez
    warstwę usług (nie surowy SQL) nie ma prawa dotknąć faktur już
    wystawionych — `faktura_sprzedazy.rachunek_bankowy_iban` (migracja
    0027) jest snapshotem."""
    kontekst = kontekst_testowy()
    rachunek_a = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example",
        iban=_IBAN_A, nazwa_banku="mBank", domyslny=True,
    )
    pierwsza = faktury_wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
        nabywca_nip="1111111111", tryb="offline",
    )
    assert pierwsza.rachunek_iban == _IBAN_A

    rachunek_b = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example",
        iban=_IBAN_B, nazwa_banku="Santander", domyslny=False,
    )
    uslugi_bank.ustaw_rachunek_domyslny(cfg, conn, rachunek_b, kontekst=kontekst)

    druga = faktury_wystaw.wystaw(
        cfg, conn, zbuduj_dane=_zbuduj_dane, rok=2026,
        nabywca_nip="1111111111", tryb="offline",
    )
    assert druga.rachunek_iban == _IBAN_B

    conn.row_factory = sqlite3.Row
    wiersz_pierwszej = conn.execute(
        "SELECT rachunek_bankowy_iban FROM faktura_sprzedazy WHERE id = ?",
        (pierwsza.faktura_id,),
    ).fetchone()
    assert wiersz_pierwszej["rachunek_bankowy_iban"] == _IBAN_A
    assert rachunek_a != rachunek_b  # dwa różne wiersze kartoteki, nie ten sam edytowany

def test_ustaw_rachunek_domyslny_zapisuje_dziennik_zdarzen(conn, cfg):
    kontekst = kontekst_testowy()
    rachunek_a = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example",
        iban=_IBAN_A, domyslny=True,
    )
    rachunek_b = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example",
        iban=_IBAN_B, domyslny=False,
    )
    uslugi_bank.ustaw_rachunek_domyslny(cfg, conn, rachunek_b, kontekst=kontekst)

    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT encja_id FROM dziennik_zdarzen "
        "WHERE operacja = 'rachunek_bankowy_ustaw_domyslny'"
    ).fetchone()
    assert wpis["encja_id"] == rachunek_b
    assert rachunek_a != rachunek_b

def test_dezaktywuj_rachunek_zapisuje_dziennik_zdarzen(conn, cfg):
    kontekst = kontekst_testowy()
    rachunek_id = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="kontrahent", wlasciciel_nazwa="Gmina Testowa",
        wlasciciel_nip="1111111111", iban=_IBAN_A,
    )
    uslugi_bank.dezaktywuj_rachunek(
        cfg, conn, rachunek_id, kontekst=kontekst, powod="Kontrahent zmienil bank"
    )

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT aktywny, powod_dezaktywacji FROM rachunek_bankowy WHERE id = ?",
        (rachunek_id,),
    ).fetchone()
    assert wiersz["aktywny"] == 0
    assert wiersz["powod_dezaktywacji"] == "Kontrahent zmienil bank"

    wpis = conn.execute(
        "SELECT encja_id FROM dziennik_zdarzen "
        "WHERE operacja = 'rachunek_bankowy_dezaktywuj'"
    ).fetchone()
    assert wpis["encja_id"] == rachunek_id

def test_dezaktywuj_rachunek_odrzuca_domyslny_przez_usluge(conn, cfg):
    kontekst = kontekst_testowy()
    rachunek_id = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example",
        iban=_IBAN_A, domyslny=True,
    )
    with pytest.raises(BankError, match="domy.lny") as exc:
        uslugi_bank.dezaktywuj_rachunek(
            cfg, conn, rachunek_id, kontekst=kontekst, powod="Zamkniety"
        )
    assert exc.value.kod == "bank.rachunek_bankowy"

def test_dodaj_rachunek_reaktywuje_zamiast_dublowac_po_dezaktywacji_przez_usluge(conn, cfg):
    """Ten sam dowod co w test_bank_rachunki.py, ale przez CALA warstwe
    uslug (dodaj_rachunek/dezaktywuj_rachunek), z koperta i dziennikiem
    -- nie surowe bank.rachunki. Realny przypadek zadania: wlasciciel
    wraca do banku, z ktorego wczesniej wyszedl."""
    kontekst = kontekst_testowy()
    pierwszy_id = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="kontrahent", wlasciciel_nazwa="Stara nazwa",
        wlasciciel_nip="1111111111", iban=_IBAN_A, nazwa_banku="Stary Bank",
    )
    uslugi_bank.dezaktywuj_rachunek(
        cfg, conn, pierwszy_id, kontekst=kontekst, powod="Zamkniety"
    )

    drugi_id = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="kontrahent", wlasciciel_nazwa="Nowa nazwa",
        wlasciciel_nip="1111111111", iban=_IBAN_A, nazwa_banku="Nowy Bank",
    )

    assert drugi_id == pierwszy_id
    conn.row_factory = sqlite3.Row
    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 1
    wiersz = conn.execute(
        "SELECT wlasciciel_nazwa, nazwa_banku, aktywny FROM rachunek_bankowy WHERE id = ?",
        (pierwszy_id,),
    ).fetchone()
    assert wiersz["wlasciciel_nazwa"] == "Nowa nazwa"
    assert wiersz["nazwa_banku"] == "Nowy Bank"
    assert wiersz["aktywny"] == 1

def test_wiersze_rachunkow_pusta_kartoteka_zwraca_puste(conn, cfg):
    assert uslugi_bank.wiersze_rachunkow(cfg, conn) == ()

def test_wiersze_rachunkow_rachunek_bez_sprawdzenia_jest_niesprawdzony(conn, cfg):
    kontekst = kontekst_testowy()
    rachunek_id = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example",
        iban=_IBAN_A, nazwa_banku="mBank", domyslny=True,
    )

    (wiersz,) = uslugi_bank.wiersze_rachunkow(cfg, conn)
    assert wiersz.rachunek_id == rachunek_id
    assert wiersz.wlasciciel_typ == "wlasny"
    assert wiersz.wlasciciel_nazwa == "kowalski.example"
    assert wiersz.wlasciciel_nip == "1122003017"
    assert wiersz.iban == _IBAN_A
    assert wiersz.nazwa_banku == "mBank"
    assert wiersz.zrodlo == "recznie"
    assert wiersz.biala_lista_status == "niesprawdzony"
    assert wiersz.biala_lista_data is None
    assert wiersz.aktywny is True
    assert wiersz.domyslny is True

def _zapisz_weryfikacje(conn, *, nip, rachunek, data_sprawdzenia, przypisany):
    conn.execute(
        "INSERT INTO weryfikacja_rachunku "
        "(nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            nip,
            rachunek,
            "".join(z for z in rachunek if z.isdigit()),
            data_sprawdzenia,
            przypisany,
        ),
    )
    conn.commit()

def test_wiersze_rachunkow_odczytuje_najswiezszy_stan_bialej_listy(conn, cfg):
    kontekst = kontekst_testowy()
    rachunek_id = uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="kontrahent", wlasciciel_nazwa="Gmina Testowa",
        wlasciciel_nip="1111111111", iban=_IBAN_A,
    )
    _zapisz_weryfikacje(
        conn, nip="1111111111", rachunek=_IBAN_A,
        data_sprawdzenia="2026-08-01", przypisany=0,
    )
    _zapisz_weryfikacje(
        conn, nip="1111111111", rachunek=_IBAN_A,
        data_sprawdzenia="2026-08-20", przypisany=1,
    )

    (wiersz,) = uslugi_bank.wiersze_rachunkow(cfg, conn)
    assert wiersz.rachunek_id == rachunek_id
    assert wiersz.biala_lista_status == "zweryfikowany"
    assert wiersz.biala_lista_data == date(2026, 8, 20)

def test_wiersze_rachunkow_odmowa_wykazu_to_poza_weryfikacja(conn, cfg):
    kontekst = kontekst_testowy()
    uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="kontrahent", wlasciciel_nazwa="Gmina Testowa",
        wlasciciel_nip="1111111111", iban=_IBAN_A,
    )
    _zapisz_weryfikacje(
        conn, nip="1111111111", rachunek=_IBAN_A,
        data_sprawdzenia="2026-08-20", przypisany=0,
    )

    (wiersz,) = uslugi_bank.wiersze_rachunkow(cfg, conn)
    assert wiersz.biala_lista_status == "poza_weryfikacja"

def test_wiersze_rachunkow_awaria_zapytania_to_niesprawdzony_nie_odmowa(conn, cfg):
    """`przypisany IS NULL` (migracja 0018: awaria sieci/API) NIE wolno
    mylic z odmowa (przypisany = 0) -- trzeci stan istnieje dokladnie
    po to."""
    kontekst = kontekst_testowy()
    uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="kontrahent", wlasciciel_nazwa="Gmina Testowa",
        wlasciciel_nip="1111111111", iban=_IBAN_A,
    )
    _zapisz_weryfikacje(
        conn, nip="1111111111", rachunek=_IBAN_A,
        data_sprawdzenia="2026-08-20", przypisany=None,
    )

    (wiersz,) = uslugi_bank.wiersze_rachunkow(cfg, conn)
    assert wiersz.biala_lista_status == "niesprawdzony"

def test_wiersze_rachunkow_filtruje_po_wlascicielu(conn, cfg):
    kontekst = kontekst_testowy()
    uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="wlasny", wlasciciel_nazwa="kowalski.example",
        iban=_IBAN_A, domyslny=True,
    )
    uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="kontrahent", wlasciciel_nazwa="Gmina Testowa",
        wlasciciel_nip="1111111111", iban=_IBAN_B,
    )

    tylko_wlasne = uslugi_bank.wiersze_rachunkow(cfg, conn, wlasciciel_typ="wlasny")
    assert [w.iban for w in tylko_wlasne] == [_IBAN_A]

    tylko_kontrahenci = uslugi_bank.wiersze_rachunkow(cfg, conn, wlasciciel_typ="kontrahent")
    assert [w.iban for w in tylko_kontrahenci] == [_IBAN_B]

    wszystkie = uslugi_bank.wiersze_rachunkow(cfg, conn)
    assert len(wszystkie) == 2

def test_wiersze_rachunkow_wlasny_bez_nip_dopasowuje_przez_cfg_firma_nip(conn, cfg):
    """rachunek_bankowy.wlasciciel_nip moze byc NULL nawet dla rachunku
    wlasnego (np. zasianego z importu wyciagu) -- dopasowanie do bialej
    listy spada wtedy na cfg.firma_nip, tak samo jak w dodaj_rachunek."""
    conn.execute(
        "INSERT INTO rachunek_bankowy "
        "(wlasciciel_typ, wlasciciel_nazwa, iban, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', 'kowalski.example', ?, 'import_z_banku', 1, 0)",
        (_IBAN_A,),
    )
    conn.commit()
    _zapisz_weryfikacje(
        conn, nip=cfg.firma_nip, rachunek=_IBAN_A,
        data_sprawdzenia="2026-08-20", przypisany=1,
    )

    (wiersz,) = uslugi_bank.wiersze_rachunkow(cfg, conn)
    assert wiersz.wlasciciel_nip is None
    assert wiersz.biala_lista_status == "zweryfikowany"

def test_wiersze_rachunkow_bez_konfiguracji_nip_firmy_nie_wybucha(conn, cfg):
    """Stan 9 ekranu: brak config.toml [firma] nip ma zablokowac
    PRZYCISK sprawdzenia rachunku wlasnego, nie sama liste -- funkcja
    czytajaca liste musi przezyc brakujaca konfiguracje, nie wywalic
    KeyError."""
    kontekst = kontekst_testowy()
    uslugi_bank.dodaj_rachunek(
        cfg, conn, kontekst=kontekst,
        waluta="PLN", wlasciciel_typ="kontrahent", wlasciciel_nazwa="Gmina Testowa",
        wlasciciel_nip="1111111111", iban=_IBAN_A,
    )

    cfg_bez_nip = Konfiguracja(katalog_glowny=cfg.katalog_glowny, dane_surowe={})
    wiersze = uslugi_bank.wiersze_rachunkow(cfg_bez_nip, conn)
    assert len(wiersze) == 1
    assert wiersze[0].biala_lista_status == "niesprawdzony"
