"""Dokument spółki w księgach — warstwa usług.

Podmiot jest tu SYNTETYCZNĄ SPÓŁKĄ założoną procedurą startu
(`uslugi.inicjacja.zaloz_podmiot(..., forma_prawna="sp_zoo")`), a nie
ręcznie zbudowaną `Konfiguracja`. To jest różnica mierzalna: gałąź
`sp_zoo` szablonu `config.toml` nie ma sekcji `[podatnik]` ani
`[podatki] nip_pracodawcow`, więc kompozycja zbudowana na ręcznej
konfiguracji przeszłaby test, a na prawdziwym configu spółki wywróciłaby
się na pierwszym odczycie.

Cztery rzeczy pod pomiarem:

* **Droga faktura → dekret → rejestr VAT → rozrachunek** przechodzi w
  całości, a kwoty na jej końcu są kwotami z faktury.
* **Rozgałęzienie po formie prawnej mieszka w warstwie usług.** Podmiot
  prowadzący KPiR dostaje ODMOWĘ z tego modułu; `uslugi/faktury.py` i
  `kpir/**` nie mają o formie prawnej ani jednego warunku.
* **Koperta kontekstu** obowiązuje tu tak samo, jak w `uslugi.ksiegi`:
  cudza baza kończy się odmową, a mutacja zostawia ślad ze wspólnym
  `command_id`.
* **Domknięcie rozrachunku po dopasowaniu bankowym** — punkt odłożony
  przez migrację 0034 do chwili, w której powstanie most „dokument →
  dekret". `bank/**` nie zmienia logiki dopasowania; domknięcie tylko czyta z niego
  jedną funkcję (`waluta_wyciagu`), żeby wiedzieć, w jakiej walucie przyszła zapłata.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from eliczydlo.bank import dopasowanie as bank_dopasowanie
from eliczydlo.bank import rozrachunki as bank_rozrachunki
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont
from eliczydlo.bledy import (
    BankError,
    BazaError,
    FakturyError,
    KonfiguracjaError,
    KsefError,
    KsiegiError,
)
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.odtworz import _NS
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.bledy import VatJpkError
from eliczydlo.uslugi import kursy as uslugi_kursy
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.kursy import nbp as kursy_nbp
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi.faktury import OdswiezenieWizualizacji
from tests.conftest import (

    NIP_TESTOWY,
    kontekst_testowy,
    wstaw_rachunek_wlasny_domyslny,
)
from tests.test_rejestr_vat_model import plik_xml_zakupu

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_SPRZEDAZ = date(2027, 3, 10)
_TERMIN = date(2027, 3, 24)
_ZAPLATA = date(2027, 3, 20)
_NIP_ODBIORCY = "1111111111"
_KONTO_ODBIORCY = f"200.{_NIP_ODBIORCY}"


def _zaloz_spolke(
    katalog: Path, *, start: date, koniec: date, nazwa_okresu: str
) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Spółka z o.o. założona procedurą startu, z otwartym okresem obrotowym od `start` do `koniec`
    i zasianym planem kont."""
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=start,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=nazwa_okresu, data_od=start, data_do=koniec
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=start)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=start)
    return cfg, conn


@pytest.fixture
def spolka(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Spółka z o.o. założona procedurą startu, z otwartym okresem
    obrotowym i zasianym planem kont."""
    cfg, conn = _zaloz_spolke(tmp_path / "spolka", start=_START, koniec=_KONIEC, nazwa_okresu="2027")
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka_2026(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Spółka z o.o. z okresem obrotowym 2026, dla zdarzeń z 2026 roku (zaliczka z KSeF z listopada 2026)."""
    cfg, conn = _zaloz_spolke(
        tmp_path / "spolka", start=date(2026, 1, 1), koniec=date(2026, 12, 31), nazwa_okresu="2026"
    )
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Jednoosobowa działalność — ten sam start, druga gałąź szablonu."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa Jan Kowalski",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


def _wstaw_fakture_sprzedazy(
    conn: sqlite3.Connection,
    *,
    numer: str = "FV/2027/1",
    netto: str = "1000.00",
    vat: str = "230.00",
    brutto: str = "1230.00",
    z_dowodem: bool = True,
    data_sprzedazy: date = _SPRZEDAZ,
    data_wystawienia: date = _SPRZEDAZ,
    nabywca_nip: str = _NIP_ODBIORCY,
) -> int:
    """Wystawiona faktura sprzedaży wraz z pozycją i dowodem w rejestrze
    dokumentów — czyli stan, w jakim `faktury.wystaw` zostawia bazę.

    Wstawiona wprost, bo przedmiotem pomiaru jest DEKRETACJA; drogę
    wystawienia mierzy osobno `test_kompozycja_*` niżej."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
            netto, vat, brutto, status, tryb_wystawienia, sciezka_xml
        ) VALUES (?, 2027, ?, ?, ?, ?, ?, ?, 'vat', ?, ?, ?, 'przyjeta', 'online', ?)
        """,
        (
            numer,
            int(numer.rsplit("/", 1)[1]),
            data_wystawienia.isoformat(),
            data_sprzedazy.isoformat(),
            NIP_TESTOWY,
            nabywca_nip,
            "Gmina Testowa",
            netto,
            vat,
            brutto,
            f"20_BIEZACE/2027/sprzedaz/{numer.replace('/', '_')}.xml",
        ),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', ?, ?, '23', ?, ?)
        """,
        (faktura_id, netto, netto, vat, brutto),
    )
    if z_dowodem:
        conn.execute(
            """
            INSERT INTO dokument (
                rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu,
                kwota_brutto, sciezka, zrodlo, encja_typ, encja_id
            ) VALUES ('faktura_sprzedazy', ?, ?, ?, ?, ?, 'wystawienie',
                      'faktura_sprzedazy', ?)
            """,
            (
                numer,
                nabywca_nip,
                data_wystawienia.isoformat(),
                brutto,
                f"20_BIEZACE/2027/sprzedaz/{numer.replace('/', '_')}.xml",
                faktura_id,
            ),
        )
    conn.commit()
    return faktura_id


def _wstaw_rachunek_wyciagu_pln(conn: sqlite3.Connection) -> None:
    """Rachunek z `_wstaw_pozycje_wyciagu` w kartotece, w złotych. Bez waluty rachunku program nie wie, w czym jest
    kwota wyciągu, i odmawia przypisania oraz ruchu zaliczki."""
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
        "waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL61109010140000071219812874', NULL, 'PLN', 'recznie', 1, 0)"
    )
    conn.commit()


def _wstaw_pozycje_wyciagu(
    conn: sqlite3.Connection, *, faktura_id: int, kwota: str = "1230.00"
) -> int:
    """Pozycja wyciągu, którą `bank.dopasowanie` już związał z fakturą.

    Wstawiona wprost z tego samego powodu, co faktura wyżej: przedmiotem
    pomiaru jest DOMKNIĘCIE rozrachunku, nie dopasowanie bankowe — to
    drugie ma własne testy w `test_bank_*` i ten plik go nie dotyka."""
    cur = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, faktura_sprzedazy_id, pewnosc_dopasowania
        ) VALUES ('PL61109010140000071219812874', ?, ?, 'Zapłata FV/2027/1',
                  'wyciag.mt940', 'mt940', ?, ?, 'pewne')
        """,
        (_ZAPLATA.isoformat(), kwota, f"hash-{faktura_id}-{kwota}", faktura_id),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


# ---------------------------------------------------------------------
# Faktura -> dekret -> rejestr VAT -> rozrachunek
# ---------------------------------------------------------------------


def _rozrachunek_faktury_na_koncie_sprzed_zmiany(
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    konto: str,
    netto: str,
    vat: str,
    brutto: str,
) -> int:
    """Dekret faktury na koncie założonym starym kluczem (same cyfry), z dowodem tej faktury,
    tak jak zostawiał go zadekretowanie przed zmianą klucza."""
    nadrzedne = ksiegi_plan_kont.konto(conn, "200")
    assert nadrzedne is not None
    ksiegi_plan_kont.dodaj_konto(
        conn,
        numer=konto,
        nazwa="Odbiorca sprzed zmiany klucza",
        rodzaj=nadrzedne.rodzaj,
        typ_salda=nadrzedne.typ_salda,
        obowiazuje_od=_START,
    )
    dokument_id = conn.execute(
        "SELECT id FROM dokument WHERE encja_typ = 'faktura_sprzedazy' AND encja_id = ?",
        (faktura_id,),
    ).fetchone()[0]
    dekret_id = ksiegi_dziennik.zaksieguj(
        conn,
        data_operacji=_SPRZEDAZ,
        data_zaksiegowania=_SPRZEDAZ,
        opis="Faktura sprzedaży sprzed zmiany klucza",
        pozycje=[
            ksiegi_dziennik.PozycjaDekretu(konto, "Wn", Decimal(brutto)),
            ksiegi_dziennik.PozycjaDekretu("700", "Ma", Decimal(netto)),
            ksiegi_dziennik.PozycjaDekretu("221", "Ma", Decimal(vat)),
        ],
        dokument_id=dokument_id,
    )
    zapis_id = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (dekret_id, konto)
    ).fetchone()[0]
    return ksiegi_rozrachunki.otworz_rozrachunek(conn, zapis_id=zapis_id, termin=_TERMIN)


def test_faktura_dla_nabywcy_z_kropkami_w_nipie_dochodzi_do_dekretu_i_rejestru_vat(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Nabywca CHE-123.456.789, faktura 10 000,00 zł brutto. Ręcznie: 10 000,00 / 1,23 = 8 130,08 zł netto,
    VAT 23 % = 1 869,92 zł, suma 10 000,00 zł. Przed poprawką klucz `200.CHE123.456.789` wskazywał konto
    nadrzędne, którego nie ma, i dekret padał po przyjęciu faktury przez KSeF."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(
        conn,
        numer="FV/2027/7",
        nabywca_nip="CHE-123.456.789",
        netto="8130.08",
        vat="1869.92",
        brutto="10000.00",
    )

    wynik = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja FV/2027/7"),
        faktura_id=faktura_id,
        termin=_TERMIN,
    )
    assert wynik.konto_rozrachunkowe == "200.CHE123456789"
    assert wynik.rozrachunek_id is not None
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik.rozrachunek_id).kontrahent_nip == "CHE123456789"

    rejestr_id = rv_model.zasilanie_sprzedaz(conn, faktura_id)
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT k_19, k_20 FROM rejestr_vat_sprzedaz WHERE id = ?", (rejestr_id,)
    ).fetchone()
    assert Decimal(str(wiersz["k_19"])) == Decimal("8130.08")
    assert Decimal(str(wiersz["k_20"])) == Decimal("1869.92")


def test_domkniecie_rozrachunku_na_koncie_sprzed_zmiany_klucza(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Rozrachunek 5 000,00 zł na `200.12345678` (konto z czasów, gdy klucz był same cyframi), faktura dla
    nabywcy `U12345678`. Wpłata 5 000,00 zł domyka rozrachunek NA TYM KONCIE i nie zakłada `200.U12345678`.
    Ręcznie: 5 000,00 = 4 065,04 netto (5 000 / 1,23) + 934,96 VAT. Przed poprawką domknięcie liczyło konto z NIP-u,
    `rozlicz` odmawiało i pozycja zostawała otwarta."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(
        conn,
        numer="FV/2027/5",
        nabywca_nip="U12345678",
        netto="4065.04",
        vat="934.96",
        brutto="5000.00",
    )
    rozrachunek_id = _rozrachunek_faktury_na_koncie_sprzed_zmiany(
        conn,
        faktura_id=faktura_id,
        konto="200.12345678",
        netto="4065.04",
        vat="934.96",
        brutto="5000.00",
    )
    _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id, kwota="5000.00")

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie konta sprzed zmiany")
    )

    assert wynik.pominiete == ()
    assert [d.rozrachunek_id for d in wynik.domkniete] == [rozrachunek_id]
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).pozostalo == Decimal("0")
    assert ksiegi_plan_kont.konto(conn, "200.U12345678") is None
    konto_wplaty = conn.execute(
        "SELECT z.konto_numer FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
        "WHERE d.id = ? AND z.konto_numer LIKE '200.%'",
        (wynik.domkniete[0].dekret_id,),
    ).fetchone()[0]
    assert konto_wplaty == "200.12345678"


def test_filtr_po_nipie_rozstrzyga_konto_sprzed_zmiany_po_fakturze(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Konto `200.12345678` z dekretu faktury dla `U12345678`. Filtr po `U12345678` je znajduje, filtr po
    `12345678` (inny podmiot o tych samych cyfrach) nie: rozstrzyga faktura, a nie sam numer konta."""
    _cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(
        conn,
        numer="FV/2027/6",
        nabywca_nip="U12345678",
        netto="4065.04",
        vat="934.96",
        brutto="5000.00",
    )
    rozrachunek_id = _rozrachunek_faktury_na_koncie_sprzed_zmiany(
        conn,
        faktura_id=faktura_id,
        konto="200.12345678",
        netto="4065.04",
        vat="934.96",
        brutto="5000.00",
    )

    assert [r.id for r in ksiegi_rozrachunki.rozrachunki(conn, nip="U12345678")] == [rozrachunek_id]
    assert ksiegi_rozrachunki.rozrachunki(conn, nip="12345678") == []


def test_faktura_spolki_dochodzi_do_dekretu_rejestru_vat_i_rozrachunku(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Cztery kotwice w jednym przebiegu:
    dekret zbilansowany, kwoty zapisów równe kwotom faktury, VAT należny
    na koncie 221 z zasianego planu kont, rozrachunek otwarty na
    `200.<NIP>` kontrahenta."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)

    wynik = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja FV/2027/1"),
        faktura_id=faktura_id,
        termin=_TERMIN,
    )

    # 1. Dekret zbilansowany i zatwierdzony.
    naglowek = ksiegi_dziennik.dekret(conn, wynik.dekret_id)
    assert naglowek is not None and naglowek["status"] == "zatwierdzony"
    saldo = conn.execute(
        "SELECT SUM(CASE strona WHEN 'Wn' THEN kwota_grosze ELSE -kwota_grosze END)"
        " FROM zapis WHERE dekret_id = ?",
        (wynik.dekret_id,),
    ).fetchone()[0]
    assert saldo == 0

    # 2. Kwoty zapisów = kwoty faktury, 3. VAT na koncie 221 z seedu.
    zapisy = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    assert [(p.konto_numer, p.strona, p.kwota) for p in zapisy] == [
        (_KONTO_ODBIORCY, "Wn", Decimal("1230.00")),
        ("700", "Ma", Decimal("1000.00")),
        ("221", "Ma", Decimal("230.00")),
    ]

    # 4. Rozrachunek otwarty na koncie analitycznym kontrahenta.
    assert wynik.konto_rozrachunkowe == _KONTO_ODBIORCY
    assert wynik.rozrachunek_id is not None
    otwarty = ksiegi_rozrachunki.rozrachunek(conn, wynik.rozrachunek_id)
    assert otwarty.rodzaj == "naleznosc"
    assert otwarty.pozostalo == Decimal("1230.00")
    assert otwarty.termin == _TERMIN

    # Rejestr VAT dostaje TĘ SAMĄ fakturę i te same kwoty.
    from eliczydlo.rejestr_vat import model as rv_model

    rejestr_id = rv_model.zasilanie_sprzedaz(conn, faktura_id)
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (rejestr_id,)
    ).fetchone()
    assert Decimal(str(wiersz["k_19"])) == Decimal("1000.00")
    assert Decimal(str(wiersz["k_20"])) == Decimal("230.00")

    # Kotwica arytmetyczna rozrachunków: suma otwartych = saldo konta.
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200").sprawdz()


def test_zestawienie_obrotow_i_sald_domyka_sie_po_dekretacji(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Jedyna kontrola, na której stoi odbiór całego toru ksiąg. Gdyby
    dekretacja gubiła grosz albo myliła stronę, bilans próbny by się nie
    domknął."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        faktura_id=faktura_id,
        termin=_TERMIN,
    )
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres.id).sprawdz()


def _wstaw_fakture_zakupu(
    conn: sqlite3.Connection,
    *,
    sprzedawca_nazwa: str = "Dostawca sp. j.",
    nr_ksef: str = "KSEF-1",
    numer: str = "FZ 7/2027",
    waluta: str = "PLN",
    netto: str = "1000.00",
    vat: str = "230.00",
    brutto: str = "1230.00",
) -> int:
    """Faktura zakupu z dowodem w rejestrze dokumentów — domyślnie netto 1000,00,
    VAT 230,00, brutto 1230,00 (kwoty można podstawić parametrami).

    Wstawiona wprost, z tego samego powodu, co
    `_wstaw_fakture_sprzedazy`: pobranie z KSeF ma własne testy, a
    przedmiotem tych jest droga faktury zakupu przez księgi.

    `sprzedawca_nazwa` domyślnie jest zwykłym dostawcą — parametr
    istnieje, żeby test odmowy sprzedawcy testowego mógł podstawić
    `NAZWA_SPRZEDAWCY_TESTOWEGO` bez własnego INSERT-u."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            hash_sha256_ksef, status_walidacji_xsd
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?,
                  ?, ?, ?, ?, ?, ?, 'ok')
        """,
        (
            nr_ksef,
            numer,
            _NIP_ODBIORCY,
            sprzedawca_nazwa,
            NIP_TESTOWY,
            _SPRZEDAZ.isoformat(),
            _SPRZEDAZ.isoformat(),
            _SPRZEDAZ.isoformat(),
            _SPRZEDAZ.isoformat(),
            netto,
            vat,
            brutto,
            waluta,
            plik_xml_zakupu(conn, nr_ksef),
            f"hash-{nr_ksef}",
        ),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo,
                              encja_typ, encja_id)
        VALUES ('faktura_zakupu', ?, 'zakup.xml', 'ksef',
                'faktura_zakupu', ?)
        """,
        (numer, faktura_id),
    )
    conn.commit()
    return faktura_id


def test_faktura_zakupu_dostaje_konto_kosztu_od_wolajacego(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)

    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )
    zapisy = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    assert [(p.konto_numer, p.strona) for p in zapisy] == [
        ("402", "Wn"),
        ("222", "Wn"),
        (f"210.{_NIP_ODBIORCY}", "Ma"),
    ]


def test_dekret_z_innym_prawem_niz_wiersz_rejestru_odmawia_bez_dekretu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wiersz rejestru VAT tej faktury już istnieje z prawem 'pelne' (np. zapisany przed dekretem).
    Dekret z 'brak' nie może wejść do ksiąg: odmowa, zero dekretów, wiersz bez zmian."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")
    rv_model.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")

    with pytest.raises(VatJpkError, match="ma już wiersz rejestru VAT zakupu") as odmowa:
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("dekretacja zakupu"),
            faktura_id=faktura_id,
            konto_kosztu="402",
            termin=_TERMIN,
            odliczenie="brak",
            proporcja=None,
            srodek_trwaly=False,
        )

    # Komunikat składa się z wartości: bez `f` przed `{...}` zostawał w tekście kod Pythona.
    assert (
        "Podano: prawo 'brak', proporcja brak, środek trwały nie, źródło brak, metoda kasowa nie, DokumentZakupu MK nie."
    ) in str(odmowa.value)
    assert "{" not in str(odmowa.value)
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    assert wiersz["prawo_do_odliczenia"] == "pelne"
    assert wiersz["k_43"] == "2300.00"


def _storno_zakupu(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int) -> None:
    """Storno żywą drogą (`uslugi.ksiegi.stornuj_dekret`, tą samą co CLI i strona) czynnego dekretu faktury."""
    ksiegi_dokumenty.wymagaj_ksiegi_handlowe(cfg)
    dokument_id = conn.execute(
        "SELECT id FROM dokument WHERE encja_typ = 'faktura_zakupu' AND encja_id = ?", (faktura_id,)
    ).fetchone()[0]
    dekret = ksiegi_dekretacja.dekret_dokumentu(conn, dokument_id)
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("korekta"),
        dekret_id=int(dekret["id"]),
        data_zaksiegowania=date(2027, 3, 25),
        opis="Storno FZ 7/2027",
    )


def _dekret_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    odliczenie: str,
    proporcja: Decimal | None,
    srodek_trwaly: bool = False,
    podstawa_czesciowego: str | None = None,
) -> ksiegi_dokumenty.WynikDekretacjiZakupu:
    return ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie=odliczenie,
        proporcja=proporcja,
        srodek_trwaly=srodek_trwaly,
        podstawa_czesciowego=podstawa_czesciowego,
    )


def test_zadekretowana_faktura_zakupu_nie_jest_do_zaksiegowania(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C218#2. Dekretacja w spółce nie zmienia kolumny `status_ksiegowania`, więc sama kolumna nie mówi,
    że faktura jest w księgach (widok liczy status z czynnego dekretu). Faktura z czynnym dekretem nie może być oznaczona jako do zaksięgowania (blokuje
    to zamknięcie miesiąca i zachęca do pominięcia) ani pominięta. Dane fikcyjne: netto 1000,00, VAT 230,00.
    Przed dekretem warunek jest spełniony (status walidacji 'ok', niezaksięgowana), więc odmowa idzie
    wyłącznie z dekretu."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    conn.execute("UPDATE faktura_zakupu SET status_walidacji_xsd = 'ok' WHERE id = ?", (faktura_id,))
    conn.commit()
    przed = next(w for w in ksef_widok.faktury_zakupu_roku(conn, 2027) if w.id == faktura_id)
    assert przed.mozna_zaksiegowac is True

    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)

    po = next(w for w in ksef_widok.faktury_zakupu_roku(conn, 2027) if w.id == faktura_id)
    assert po.status_ksiegowania == "zaksiegowana"
    assert po.mozna_zaksiegowac is False
    with pytest.raises(uslugi_ksef.KsefError):
        uslugi_ksef.pomin_fakture_zakupu(
            cfg, conn, faktura_id, powod="pomyłka", kontekst=kontekst_testowy()
        )
    assert conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 0


def test_storno_dekretu_nie_pozwala_pominac_faktury_z_wierszem_rejestru(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C218#2. Storno dekretu zostawia wiersz rejestru VAT, bo JPK może już pójść. Faktura nie ma wtedy
    czynnego dekretu, ale wiersz w rejestrze zostaje, więc pominięcie ma odmówić zamiast zapisać "nie księguję"
    przy fakturze, która nadal jest w rejestrze. Dane fikcyjne: netto 1000,00, VAT 230,00, jeden wiersz przed i po stornie."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    conn.execute("UPDATE faktura_zakupu SET status_walidacji_xsd = 'ok' WHERE id = ?", (faktura_id,))
    conn.commit()
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _storno_zakupu(cfg, conn, faktura_id)

    assert conn.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
    ).fetchone()[0] == 1
    with pytest.raises(uslugi_ksef.KsefError):
        uslugi_ksef.pomin_fakture_zakupu(
            cfg, conn, faktura_id, powod="pomyłka", kontekst=kontekst_testowy()
        )
    assert conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 0


def test_storno_i_ponowny_dekret_poprawia_prawo_w_wierszu_rejestru(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Dekret z 'pelne' trafił w pomyłce. Po stornie dekret z 'czesciowe' 0,5 poprawia wiersz rejestru.

    Liczby policzone ręcznie, dane fikcyjne: netto 10 000, VAT 2 300. Po poprawie koszt 11 150
    (10 000 + nieodliczone 1 150), 222 zostaje 1 150, K_42 10 000, K_43 1 150, pary K_40/K_41 puste.
    Storno zostawia wiersz, więc zmianę wiersza robi dopiero ponowny dekret. Ślad w dzienniku
    niesie wartości przed i po."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")
    pierwszy = _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _storno_zakupu(cfg, conn, faktura_id)
    # Udział z poprzedniego wyboru pojazd-50 nie może zostać przy nowym prawie: korekta roczna liczyłaby od niego.
    conn.execute("UPDATE rejestr_vat_zakup SET udzial_pojazdu = '0.5' WHERE faktura_zakupu_id = ?", (faktura_id,))
    conn.commit()

    drugi = _dekret_zakupu(
        cfg, conn, faktura_id, odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )

    assert drugi.dekret_id != pierwszy.dekret_id
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, udzial_pojazdu, k_40, k_41, k_42, k_43 "
        "FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    assert wiersz["prawo_do_odliczenia"] == "czesciowe"
    assert wiersz["udzial_pojazdu"] is None
    assert Decimal(wiersz["proporcja_odliczenia"]) == Decimal("0.5")
    assert (wiersz["k_40"], wiersz["k_41"]) == (None, None)
    assert wiersz["k_42"] == "10000.00"
    assert wiersz["k_43"] == "1150.00"

    kwoty = {(p.konto_numer, p.strona): p.kwota for p in ksiegi_dziennik.pozycje_dekretu(conn, drugi.dekret_id)}
    assert kwoty[("222", "Wn")] == Decimal("1150.00")
    assert kwoty[("402", "Wn")] == Decimal("11150.00")

    slad = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'rejestr_vat_zakup_popraw_odliczenie'"
    ).fetchall()
    assert len(slad) == 1
    assert '"prawo_do_odliczenia": "pelne"' in slad[0][0]
    assert '"prawo_do_odliczenia": "czesciowe"' in slad[0][1]


def test_poprawa_po_stornie_odmawia_gdy_jpk_za_okres_zlozony(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """JPK_V7M za okres wiersza poszedł do urzędu. Program nie zmienia wiersza, który jest już w złożonym
    pliku: zero nowych dekretów, wiersz bez zmian."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _storno_zakupu(cfg, conn, faktura_id)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('inny', 'JPK_V7M', '2027-03', '2027-04-25', 'przyjete', 'recznie')"
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(VatJpkError, match="złożono już JPK"):
        _dekret_zakupu(
        cfg, conn, faktura_id, odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )

    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    assert wiersz["prawo_do_odliczenia"] == "pelne"
    assert wiersz["k_43"] == "2300.00"


def test_plik_jpk_v7k_za_pierwszy_miesiac_kwartalu_nie_blokuje_poprawy(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Podatnik kwartalny złożył JPK_V7K za 2027-01. Ten plik niesie ewidencję stycznia i nie ma deklaracji
    kwartalnej (ta jest w pliku za marzec), więc wiersz za 2027-03 da się poprawić. Dotychczas warunek liczył każdy
    plik od początku kwartału i styczniowy odmawiał poprawy wiersza, którego nie niesie. Liczby: netto 10 000,
    VAT 2 300, przy 0,5 K_43 = 1 150."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _storno_zakupu(cfg, conn, faktura_id)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('jpk_v7k', 'JPK_V7K', '2027-01', '2027-02-20', 'przyjete', 'recznie')"
    )

    _dekret_zakupu(
        cfg, conn, faktura_id, odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    assert wiersz["prawo_do_odliczenia"] == "czesciowe"
    assert wiersz["k_42"] == "10000.00"
    assert wiersz["k_43"] == "1150.00"


def test_poprawa_po_stornie_odmawia_gdy_wysylka_prod_bez_wyniku(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """JPK_V7M za 2027-03 poszedł na bramkę produkcyjną, a odpytywanie o status się przerwało: próba zostaje
    bez `zakonczono_ts`, więc deklaracja mogła dojść do urzędu. Program nie zmienia wiersza: zero nowych
    dekretów, K_43 bez zmian."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _storno_zakupu(cfg, conn, faktura_id)
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2027-03', 'jpk.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2027-03', 'prod', 'dane_autoryzujace')"
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(VatJpkError, match="nie ma wyniku"):
        _dekret_zakupu(
        cfg, conn, faktura_id, odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )

    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    assert wiersz["prawo_do_odliczenia"] == "pelne"
    assert wiersz["k_43"] == "2300.00"


def test_poprawa_po_stornie_odmawia_dla_wiersza_pojazdu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura ma wiersz pojazdu (art. 86a), który prowadzi własną korektę. Poprawa prawa zwykłym
    dekretem by go rozjechała, więc program odmawia i nie zapisuje dekretu."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _storno_zakupu(cfg, conn, faktura_id)
    conn.execute(
        "INSERT INTO rejestr_vat_pojazd (faktura_zakupu_id, przewoz_10_osob, ewidencja_przebiegu, udzial) "
        "VALUES (?, 0, 1, '0.5')",
        (faktura_id,),
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(VatJpkError, match="wiersz pojazdu"):
        _dekret_zakupu(
        cfg, conn, faktura_id, odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )

    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_poprawa_po_stornie_odmawia_gdy_faktura_ma_wpis_kpir(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura ma wpis KPiR (`zrodlo_typ = 'faktura_zakupu'`). Poprawa prawa zmieniłaby wiersz, z którego
    liczy się koszt w księdze, więc program odmawia i nie zapisuje dekretu."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _storno_zakupu(cfg, conn, faktura_id)
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ, zrodlo_id) "
        "VALUES (2027, 1, '2027-03', '2027-03-10', 'Zakup', 'faktura_zakupu', ?)",
        (faktura_id,),
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(VatJpkError, match="faktura ma wpis w KPiR"):
        _dekret_zakupu(
        cfg, conn, faktura_id, odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )

    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    assert wiersz["prawo_do_odliczenia"] == "pelne"
    assert wiersz["k_43"] == "2300.00"


def test_poprawa_znacznika_srodka_przenosi_vat_do_pary_k41_bez_podwojenia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Znacznik środka trwałego pomylony przy 'pelne': po stornie wiersz idzie do K_40/K_41, a para K_42/K_43
    zeruje się. Bez zerowania VAT stałby w K_41 i K_43 naraz (podwójnie w deklaracji)."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _storno_zakupu(cfg, conn, faktura_id)

    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None, srodek_trwaly=True)

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT srodek_trwaly, k_40, k_41, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    assert wiersz["srodek_trwaly"] == 1
    assert wiersz["k_40"] == "10000.00"
    assert wiersz["k_41"] == "2300.00"
    assert (wiersz["k_42"], wiersz["k_43"]) == (None, None)


# ---------------------------------------------------------------------
# Zakup: dekret i rejestr VAT zakupu razem albo wcale
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("odliczenie", "proporcja", "podstawa", "koszt", "naliczony"),
    [
        ("pelne", None, None, Decimal("10000.00"), Decimal("2300.00")),
        ("czesciowe", Decimal("0.5"), "art90", Decimal("11150.00"), Decimal("1150.00")),
        ("brak", None, None, Decimal("12300.00"), Decimal("0")),
    ],
)
def test_dekret_zakupu_z_odliczeniem_czesciowym_bilansuje_sie_a_nieodliczony_vat_jest_w_koszcie(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    odliczenie: str,
    proporcja: Decimal | None,
    podstawa: str | None,
    koszt: Decimal,
    naliczony: Decimal,
) -> None:
    """Faktura: netto 10 000, VAT 2 300, brutto 12 300 (liczby policzone ręcznie, dane fikcyjne).

    VAT, którego nie odlicza się, jest częścią ceny nabycia (art. 28 ust. 2 UoR), więc idzie na
    konto kosztu z netto. Przy `brak` koszt 12 300, a 222 zero. Przy `czesciowe` 0,5 koszt 11 150
    (10 000 + nieodliczone 1 150), a na 222 zostaje odliczone 1 150. Przy `pelne` koszt 10 000 i 222 2 300.
    Dekret zawsze bilansuje się do brutto 12 300 po stronie dostawcy. Rejestr VAT zakupu liczy tę samą
    kwotę do K_43, więc 222 i deklaracja się zgadzają."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")

    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie=odliczenie,
        proporcja=proporcja,
        srodek_trwaly=False,
        podstawa_czesciowego=podstawa,
    )

    zapisy = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    wn = sum((p.kwota for p in zapisy if p.strona == "Wn"), Decimal("0"))
    ma = sum((p.kwota for p in zapisy if p.strona == "Ma"), Decimal("0"))
    assert wn == ma == Decimal("12300.00")

    kwoty = {(p.konto_numer, p.strona): p.kwota for p in zapisy}
    assert kwoty[("402", "Wn")] == koszt
    assert kwoty.get(("222", "Wn"), Decimal("0")) == naliczony
    assert kwoty[(f"210.{_NIP_ODBIORCY}", "Ma")] == Decimal("12300.00")

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT k_43 FROM rejestr_vat_zakup WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    if odliczenie == "brak":
        assert wiersz["k_43"] is None
    else:
        assert Decimal(str(wiersz["k_43"])) == naliczony


def test_zakup_daje_dekret_i_wiersz_rejestru_vat_jednym_wywolaniem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Konto 222 (VAT naliczony) obciążone dekretem i kwota tego samego
    podatku w rejestrze VAT zakupu — dwa skutki JEDNEGO wywołania.

    Zanim to ogniwo powstało, `rejestr_vat.model.zasilanie_zakup` miał w
    całym pakiecie jednego wołającego (`uslugi.kpir.
    zaksieguj_zakup_i_eksportuj`), za bramą `wymagaj_kpir` — czyli spółka
    nie miała ŻADNEJ drogi, którą faktura zakupu trafia do rejestru.
    Skutkiem była deklaracja VAT bez podatku, który księgi już widzą.

    MUTACJA-DOWOD: celem jest ogniwo „→ rejestr VAT" gałęzi
    ZAKUPU, czyli wywołanie `rv_model.zasilanie_zakup` w
    `uslugi.ksiegi_dokumenty.zadekretuj_fakture_zakupu`. Rozbrojenie go
    (`rejestr_vat_id = None` zamiast wywołania) ma zaczerwienić DOKŁADNIE
    trzy testy zakupu tego pliku plus `test_krok4_zakup_zasila_rejestr_
    vat_zakupu` odbioru — i nic poza nimi. Zmierzone na
    `fix/vat-zakup-spolki`: przed mutacją 31 zielonych (12 odbioru + 19
    tutaj), po mutacji 27 zielonych i 4 czerwone — ten test, sąsiedni
    test środka trwałego, test wycofania po awarii i krok 4 odbioru.
    Dekret zakupu, rozrachunek dostawcy, wyciąg, amortyzacja, bilans,
    zamknięcie, CIT i JPK zostały zielone, więc żaden z nich rejestru
    VAT zakupu nie mierzy — mierzą go tylko te cztery."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)

    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )

    zapisy = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    assert (("222", "Wn"), Decimal("230.00")) == (
        (zapisy[1].konto_numer, zapisy[1].strona),
        zapisy[1].kwota,
    )

    assert wynik.rejestr_vat_id is not None
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM rejestr_vat_zakup WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert wiersz is not None
    assert wiersz["faktura_zakupu_id"] == faktura_id
    # Domyślnie zakup NIE jest środkiem trwałym — pozostałe nabycia idą
    # do K_42/K_43, a K_40/K_41 zostają puste.
    assert Decimal(str(wiersz["k_42"])) == Decimal("1000.00")
    assert Decimal(str(wiersz["k_43"])) == Decimal("230.00")
    assert wiersz["k_40"] is None and wiersz["k_41"] is None


def test_zakup_srodka_trwalego_idzie_do_k40_k41_bo_wolajacy_tak_powiedzial(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """`srodek_trwaly` jest ODPOWIEDZIĄ WOŁAJĄCEGO, tak samo jak
    `konto_kosztu`, i przechodzi wprost do `zasilanie_zakup`.

    Faktura nie niesie tej informacji, a wyprowadzenie jej z numeru konta
    kosztu („010 znaczy środek trwały") byłoby regułą podatkową ukrytą w
    planie kont — właściciel złamałby ją, przenumerowując plan, i nic by
    się nie zaczerwieniło."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)

    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="010",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=True,
    )

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM rejestr_vat_zakup WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert Decimal(str(wiersz["k_40"])) == Decimal("1000.00")
    assert Decimal(str(wiersz["k_41"])) == Decimal("230.00")
    assert wiersz["k_42"] is None and wiersz["k_43"] is None


def test_awaria_rejestru_vat_wycofuje_takze_dekret_zakupu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Awaria PO zapisie dekretu, ale W TRAKCIE zasilenia rejestru VAT.

    Ten sam pomiar, co `test_zaksieguj_zakup_i_eksportuj_wycofuje_koszt_i_
    rejestr_vat_razem_gdy_rejestr_vat_pada` robi dla toru KPiR — bo to
    ten sam inwariant pod inną księgą: „Koszt w księdze i podatek
    naliczony w rejestrze VAT muszą powstać razem albo wcale."

    Gdyby dekret i rejestr stały w dwóch transakcjach, po tej awarii
    zostałby dekret obciążający konto 222 kwotą, której deklaracja VAT
    nie wykaże — i program nie miałby czym tej rozbieżności wykryć."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)

    def wybuchnij(*_a: object, **_k: object) -> int:
        raise ValueError("symulacja awarii rejestru VAT")

    monkeypatch.setattr(ksiegi_dokumenty.rv_model, "zasilanie_zakup", wybuchnij)

    with pytest.raises(ValueError, match="symulacja awarii rejestru VAT"):
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("dekretacja zakupu"),
            faktura_id=faktura_id,
            konto_kosztu="402",
            termin=_TERMIN,
            odliczenie="pelne",
            proporcja=None,
            srodek_trwaly=False,
        )

    conn.row_factory = None
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == 0
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (faktura_id,),
        ).fetchone()[0]
        == 0
    )


def test_zakup_od_sprzedawcy_testowego_odmawia_i_nie_tworzy_dekretu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """ faktura od sprzedawcy
    syntetycznego środowiska testowego KSeF
    (`NAZWA_SPRZEDAWCY_TESTOWEGO`, ta sama stała co `kpir.model`) nie ma
    prawa wejść do ksiąg. Dekret bez wiersza rejestru VAT pokazałby w
    JPK_V7M mniej podatku, niż widzą księgi — ten sam inwariant, co
    awaria transakcji wyżej, tyle że wykryty PRZED, a nie W TRAKCIE
    zapisu.

    MUTACJA-DOWOD: sprawdzenie sprzedawcy biegnie PRZED
    `with operacja`, więc odmowa nie zapisuje NIC. Przeniesienie
    tego sprawdzenia do wnętrza transakcji (np. tuż przed `return`, już
    PO `with transakcja(conn):`) zaczerwieniłoby asercję o pustej
    tabeli `dekret` poniżej, a nie asercję o wyjątku — to jest różnica
    między „odmówiło" a „odmówiło, nie zapisawszy"."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(
        conn, sprzedawca_nazwa=ksiegi_dokumenty.NAZWA_SPRZEDAWCY_TESTOWEGO
    )

    with pytest.raises(FakturyError) as exc:
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("dekretacja zakupu testowego"),
            faktura_id=faktura_id,
            konto_kosztu="402",
            termin=_TERMIN,
            odliczenie="pelne",
            proporcja=None,
            srodek_trwaly=False,
        )
    assert exc.value.kod == "faktury.faktura_testowa"

    conn.row_factory = None
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == 0
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (faktura_id,),
        ).fetchone()[0]
        == 0
    )


def _zapisz_kurs_faktury(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kurs_nbp: str | None,
    tabela_nbp: str | None = None,
    data_wykonania: str | None = None,
) -> None:
    conn.execute(
        "UPDATE faktura_zakupu SET kurs_nbp = ?, tabela_nbp = ?, data_wykonania = ? WHERE id = ?",
        (kurs_nbp, tabela_nbp, data_wykonania, faktura_id),
    )
    conn.commit()


def _klient_nbp(*, tabela: str, dzien: str, kurs: str) -> httpx.Client:
    """Atrapa api.nbp.pl. Tabela A jest w każdym dniu roboczym: dla `dzien` podaje `kurs`, dla innych dni
    roboczych inny kurs (9,9999), a w weekend 404 jak NBP. Zapytanie o złą datę daje więc inną kwotę,
    a nie ciche trafienie w kurs z właściwego dnia."""

    def odpowiedz(request: httpx.Request) -> httpx.Response:
        dzien_zapytania = date.fromisoformat(request.url.path.rstrip("/").rsplit("/", 1)[-1])
        if dzien_zapytania.weekday() >= 5:
            return httpx.Response(404)
        if dzien_zapytania.isoformat() == dzien:
            tabela_dnia, kurs_dnia = tabela, kurs
        else:
            tabela_dnia, kurs_dnia = "999/A/NBP/9999", "9.9999"
        tresc = (
            f'[{{"table": "A", "no": "{tabela_dnia}", "effectiveDate": "{dzien_zapytania.isoformat()}", '
            f'"rates": [{{"code": "EUR", "mid": {kurs_dnia}}}]}}]'
        )
        return httpx.Response(200, content=tresc, headers={"content-type": "application/json"})

    return httpx.Client(transport=httpx.MockTransport(odpowiedz))


def _dekret_zakupu_w_eur(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kursy_client: httpx.Client | None = None,
    termin: date = _TERMIN,
) -> ksiegi_dokumenty.WynikDekretacjiZakupu:
    return ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja zakupu w walucie obcej"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=termin,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        kursy_client=kursy_client,
    )


def test_zakup_w_walucie_obcej_z_kursem_z_faktury_daje_dekret_w_zlotych(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura 1000,00 EUR netto i 230,00 EUR VAT, wystawiona 10.03.2027 bez daty
    wykonania. Dzień operacji to dzień wystawienia, więc dzień kursu faktury (9.03.2027,
    dzień roboczy przed wystawieniem) jest dniem operacji i kurs z faktury wygrywa.
    Ręcznie: 1000,00 x 4,3100 = 4310,00 zł; 230,00 x 4,3100 = 991,30 zł. Dekret i rejestr
    VAT dostają te same złotówki, a kurs zostaje przy dekrecie. Sieć nie jest potrzebna."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR")
    _zapisz_kurs_faktury(conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")

    wynik = _dekret_zakupu_w_eur(cfg, conn, faktura_id)

    kwoty = {(z.konto_numer, z.strona): z.kwota for z in ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)}
    assert kwoty[("402", "Wn")] == Decimal("4310.00")
    assert kwoty[("222", "Wn")] == Decimal("991.30")
    assert wynik.kurs is not None
    assert (wynik.kurs.zrodlo, wynik.kurs.kurs, wynik.kurs.data_kursu) == (
        "faktura",
        Decimal("4.3100"),
        date(2027, 3, 9),
    )

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM rejestr_vat_zakup WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert Decimal(str(wiersz["k_42"])) == Decimal("4310.00")
    assert Decimal(str(wiersz["k_43"])) == Decimal("991.30")

    kurs_przy_dekrecie = conn.execute(
        "SELECT kurs, zrodlo, tabela_nbp, data_kursu, netto_waluty, vat_waluty "
        "FROM dekret_kurs_waluty WHERE dekret_id = ?",
        (wynik.dekret_id,),
    ).fetchone()
    assert tuple(kurs_przy_dekrecie) == (
        "4.3100",
        "faktura",
        "173/A/NBP/2027",
        "2027-03-09",
        "1000.00",
        "230.00",
    )


def test_zakup_w_walucie_obcej_bierze_kurs_nbp_gdy_operacja_wypada_przed_dniem_kursu_faktury(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wykonanie 8.03.2027 (poniedziałek), wystawienie 10.03.2027. Kurs z faktury to kurs
    z 9.03, a dzień roboczy przed 8.03 to 5.03 (6 i 7.03 to sobota i niedziela). Kurs
    z faktury nie jest więc kursem dnia operacji: program bierze kurs NBP z 5.03.2027
    i zapisuje go przy dekrecie. Ręcznie: 1000,00 x 4,2950 = 4295,00 zł;
    230,00 x 4,2950 = 987,85 zł. Dekret datowany dniem operacji, zaksięgowany dniem wystawienia."""
    monkeypatch.setattr(kursy_nbp, "_dzis", lambda: date(2027, 3, 20))
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR")
    _zapisz_kurs_faktury(
        conn,
        faktura_id,
        kurs_nbp="4,3100",
        tabela_nbp="173/A/NBP/2027",
        data_wykonania="2027-03-08",
    )

    wynik = _dekret_zakupu_w_eur(
        cfg,
        conn,
        faktura_id,
        kursy_client=_klient_nbp(tabela="045/A/NBP/2027", dzien="2027-03-05", kurs="4.2950"),
    )

    assert wynik.kurs is not None
    assert (wynik.kurs.zrodlo, wynik.kurs.kurs, wynik.kurs.data_kursu) == (
        "nbp",
        Decimal("4.2950"),
        date(2027, 3, 5),
    )
    kwoty = {(z.konto_numer, z.strona): z.kwota for z in ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)}
    assert kwoty[("402", "Wn")] == Decimal("4295.00")
    assert kwoty[("222", "Wn")] == Decimal("987.85")

    conn.row_factory = sqlite3.Row
    dekret = conn.execute("SELECT data_operacji FROM dekret WHERE id = ?", (wynik.dekret_id,)).fetchone()
    assert dekret["data_operacji"] == "2027-03-08"
    wiersz = conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert Decimal(str(wiersz["k_42"])) == Decimal("4295.00")
    assert Decimal(str(wiersz["k_43"])) == Decimal("987.85")


def test_zakup_w_walucie_obcej_bez_kursu_odmawia_bez_zapisu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Faktura bez kursu, a NBP nie odpowiada: dekret się nie tworzy, bo program nie
    zgaduje kursu. Odmowa biegnie przed `with operacja`, więc nie ma ani dekretu, ani
    zapisu, ani wiersza rejestru VAT, ani kursu przy dekrecie."""
    monkeypatch.setattr(kursy_nbp, "_dzis", lambda: date(2027, 3, 20))
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR")

    with pytest.raises(KsiegiError) as exc:
        _dekret_zakupu_w_eur(
            cfg,
            conn,
            faktura_id,
            kursy_client=httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(500))),
        )
    assert exc.value.kod == "ksiegi.brak_kursu_waluty"

    for tabela in ("dekret", "zapis", "rejestr_vat_zakup", "dekret_kurs_waluty"):
        assert conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0] == 0  # noqa: S608 — stała nazwa tabeli


def test_zakup_w_walucie_obcej_wykonanie_po_wystawieniu_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Dekret datuje się dniem wystawienia, więc wykonanie po wystawieniu nie ma gdzie
    wejść. Program odmawia przed kursem i zapisem, zamiast wybrać datę za użytkownika."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR")
    _zapisz_kurs_faktury(
        conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027", data_wykonania="2027-03-12"
    )

    with pytest.raises(KsiegiError) as exc:
        _dekret_zakupu_w_eur(cfg, conn, faktura_id)
    assert exc.value.kod == "ksiegi.zakup_wykonanie_po_wystawieniu"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_zakup_100_eur_z_kursem_z_faktury_daje_431_zl_jak_w_planie(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Liczby z przykładu rachunkowego: faktura 100,00 EUR netto i 23,00 EUR VAT, wystawiona 8.09.2027
    (środa), z kursem 4,3100 z dnia roboczego przed wystawieniem (7.09.2027). Dzień operacji
    to dzień wystawienia, więc kurs z faktury wygrywa. Ręcznie: 100,00 x 4,3100 = 431,00 zł
    (koszt netto); 23,00 x 4,3100 = 99,13 zł (VAT naliczony)."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR")
    conn.execute(
        "UPDATE faktura_zakupu SET netto = '100.00', vat = '23.00', brutto = '123.00', "
        "data_wystawienia = '2027-09-08', data_przyjecia_ksef = '2027-09-08', "
        "data_nadania_numeru = '2027-09-08' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    _zapisz_kurs_faktury(conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")

    wynik = _dekret_zakupu_w_eur(cfg, conn, faktura_id, termin=date(2027, 9, 24))

    kwoty = {(z.konto_numer, z.strona): z.kwota for z in ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)}
    assert kwoty[("402", "Wn")] == Decimal("431.00")
    assert kwoty[("222", "Wn")] == Decimal("99.13")
    assert wynik.kurs is not None
    assert (wynik.kurs.zrodlo, wynik.kurs.data_kursu) == ("faktura", date(2027, 9, 7))


def test_zakup_w_eur_operacja_6_09_bierze_kurs_nbp_z_3_09_jak_w_planie(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Liczby z przykładu rachunkowego: operacja 6.09.2027 (poniedziałek), wystawienie 8.09.2027. Dzień
    roboczy przed operacją to 3.09.2027 (5 i 4.09 to weekend), a kurs z faktury to kurs
    z 7.09, więc nie pasuje. Program bierze kurs NBP z 3.09.2027. Ręcznie: 100,00 x 4,2950
    = 429,50 zł; 23,00 x 4,2950 = 98,785, czyli 98,79 zł po zaokrągleniu w górę do grosza."""
    monkeypatch.setattr(kursy_nbp, "_dzis", lambda: date(2027, 9, 20))
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR")
    conn.execute(
        "UPDATE faktura_zakupu SET netto = '100.00', vat = '23.00', brutto = '123.00', "
        "data_wystawienia = '2027-09-08', data_przyjecia_ksef = '2027-09-08', "
        "data_nadania_numeru = '2027-09-08' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    _zapisz_kurs_faktury(conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027", data_wykonania="2027-09-06")

    wynik = _dekret_zakupu_w_eur(
        cfg,
        conn,
        faktura_id,
        kursy_client=_klient_nbp(tabela="171/A/NBP/2027", dzien="2027-09-03", kurs="4.2950"),
        termin=date(2027, 9, 24),
    )

    assert wynik.kurs is not None
    assert (wynik.kurs.zrodlo, wynik.kurs.data_kursu) == ("nbp", date(2027, 9, 3))
    kwoty = {(z.konto_numer, z.strona): z.kwota for z in ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)}
    assert kwoty[("402", "Wn")] == Decimal("429.50")
    assert kwoty[("222", "Wn")] == Decimal("98.79")


def test_kurs_przy_dekrecie_nie_zmienia_sie_po_zapisie(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Kurs jest częścią dowodu: po zapisie nie da się go zmienić ani skasować."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR")
    _zapisz_kurs_faktury(conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")
    wynik = _dekret_zakupu_w_eur(cfg, conn, faktura_id)

    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE dekret_kurs_waluty SET kurs = '9.0000' WHERE dekret_id = ?", (wynik.dekret_id,))
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM dekret_kurs_waluty WHERE dekret_id = ?", (wynik.dekret_id,))


def test_faktura_bez_dowodu_odmawia_zamiast_dekretowac_bez_mostu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Dekret bez wskazania dowodu nie odpowiedziałby później na pytanie
    „czy ta faktura jest już zaksięgowana" — a druga dekretacja
    zaksięgowałaby ją po raz drugi."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn, z_dowodem=False)
    with pytest.raises(FakturyError) as exc:
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            faktura_id=faktura_id,
            termin=_TERMIN,
        )
    assert exc.value.kod == "faktury.faktura_bez_dowodu"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


# ---------------------------------------------------------------------
# Rozgałęzienie po formie prawnej — w warstwie usług i nigdzie indziej
# ---------------------------------------------------------------------


def test_jednoosobowa_dzialalnosc_dostaje_odmowe_z_instrukcja(
    jdg: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Cały `if` po formie prawnej tego toru stoi w
    `wymagaj_ksiegi_handlowe` — i to on odmawia, zanim powstanie
    jakikolwiek wiersz."""
    cfg, conn = jdg
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    with pytest.raises(KonfiguracjaError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            faktura_id=faktura_id,
            termin=_TERMIN,
        )
    assert "kpir" in str(blad.value).lower()
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


@pytest.mark.parametrize("pominiety", ["odliczenie", "proporcja", "srodek_trwaly"])
def test_zadekretuj_zakupu_wymaga_odliczenia_proporcji_i_srodka_trwalego(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    pominiety: str,
) -> None:
    """Wymaganie: `odliczenie`, `proporcja`
    i `srodek_trwaly` są argumentami OBOWIĄZKOWYMI `zadekretuj_fakture_
    zakupu` — bez wartości domyślnej w SAMEJ USŁUDZE, niezależnie od
    tego, co wymusza CLI (`__main__.py`) czy okno.

    MUTACJA-DOWOD: przywrócenie `= "pelne"` / `= None` / `= False`
    przy `odliczenie`/`proporcja`/`srodek_trwaly` w
    `ksiegi_dokumenty.py:308-310` sprawia, że wywołanie bez tych trzech
    argumentów PRZESTAJE rzucać `TypeError` — ten test jest jedynym w
    pakiecie, który mierzy sygnaturę usługi wprost (testy CLI mierzą
    NIEZALEŻNĄ bramę `argparse`, która zostaje nawet po tej mutacji)."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)

    # Każdy przypadek pomija dokładnie jeden argument i podaje pozostałe dwa. `match=` zawęża wyjątek do nazwy
    # pominiętego: TypeError o innym argumencie nie zalicza przypadku.
    podane: dict[str, Any] = {"odliczenie": "pelne", "proporcja": None, "srodek_trwaly": False}
    del podane[pominiety]
    with pytest.raises(TypeError, match=f"required keyword-only argument: '{pominiety}'"):
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("dekretacja zakupu"),
            faktura_id=faktura_id,
            konto_kosztu="402",
            termin=_TERMIN,
            **podane,
        )
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_moduly_domenowe_nie_pytaja_o_forme_prawna() -> None:
    """Reguła architektury: `ksiegi/**`, `kpir/**` i
    `uslugi/faktury.py` nie mają ani jednego warunku o formie prawnej.
    Sprawdzane na TEKŚCIE plików, bo to jest granica, którą łamie się
    dopisaniem jednej linii — a wtedy nic się nie czerwieni."""
    from eliczydlo import kpir as pakiet_kpir
    from eliczydlo import ksiegi as pakiet_ksiegi
    from eliczydlo.uslugi import faktury as uslugi_faktury

    korzenie = [
        Path(pakiet_ksiegi.__file__).parent,
        Path(pakiet_kpir.__file__).parent,
    ]
    pliki = [p for korzen in korzenie for p in korzen.rglob("*.py")]
    pliki.append(Path(uslugi_faktury.__file__))

    winne = [
        str(plik)
        for plik in pliki
        if "cfg.forma_prawna" in plik.read_text(encoding="utf-8")
        or "rodzaj_ksiegi" in plik.read_text(encoding="utf-8")
    ]
    assert winne == [], (
        "forma prawna rozstrzyga wyłącznie w warstwie usług "
        "(`uslugi.ksiegi_dokumenty.wymagaj_ksiegi_handlowe`); te pliki pytają o "
        f"nią same: {winne}"
    )


# ---------------------------------------------------------------------
# Koperta kontekstu
# ---------------------------------------------------------------------


def test_dekretacja_na_cudzej_bazie_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    with pytest.raises(BazaError):
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy("cudza baza", nip="9999999999"),
            faktura_id=faktura_id,
            termin=_TERMIN,
        )
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_dekretacja_zostawia_slad_z_jednym_command_id(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    kontekst = kontekst_testowy("dekretacja FV/2027/1")
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst, faktura_id=faktura_id, termin=_TERMIN
    )
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT operacja, command_id FROM dziennik_zdarzen"
        " WHERE encja IN ('dekret', 'rozrachunek') ORDER BY id"
    ).fetchall()
    assert [w["operacja"] for w in wpisy] == [
        "utworzenie_dekretu",
        "zatwierdzenie_dekretu",
        "otwarcie_rozrachunku",
    ]
    assert {w["command_id"] for w in wpisy} == {kontekst.command_id}


# ---------------------------------------------------------------------
# Storno przy korekcie
# ---------------------------------------------------------------------


def test_storno_faktury_zdejmuje_naleznosc_i_pozwala_zadekretowac_od_nowa(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    pierwszy = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("korekta"),
        dekret_id=pierwszy.dekret_id,
        data_zaksiegowania=date(2027, 4, 1),
        opis="Storno FV/2027/1",
    )
    assert pierwszy.rozrachunek_id is not None
    assert ksiegi_rozrachunki.rozrachunek(conn, pierwszy.rozrachunek_id).rozliczony
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200").sprawdz()

    drugi = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    assert drugi.dekret_id != pierwszy.dekret_id


# ---------------------------------------------------------------------
# Domknięcie rozrachunku po dopasowaniu bankowym
# ---------------------------------------------------------------------


def test_zaplata_rozdzielona_na_dwie_faktury_zakupu_zamyka_oba_rozrachunki(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wydatek 1 460,00 zł rozdzielony na FZ 7/2027 (1 230,00 zł) i FZ 8/2027 (230,00 zł). Domknięcie z wyciągu
    zdejmuje oba rozrachunki po kwocie przydziału i nie zgaduje jednej faktury z całej kwoty pozycji. Przed poprawką
    pozycja bez FK na fakturę była pomijana, więc `domkniete` było puste."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    cfg, conn = spolka
    faktura_1 = _wstaw_fakture_zakupu(conn)
    faktura_2 = _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-2", numer="FZ 8/2027", netto="190.24", vat="39.76", brutto="230.00"
    )
    _dekret_zakupu(cfg, conn, faktura_1, odliczenie="pelne", proporcja=None)
    _dekret_zakupu(cfg, conn, faktura_2, odliczenie="pelne", proporcja=None)
    iban = "PL61109010140000071219812874"
    if conn.execute("SELECT 1 FROM rachunek_bankowy WHERE iban = ?", (iban,)).fetchone() is None:
        conn.execute(
            "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
            "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', NULL, 'Testowa spółka', ?, NULL, 'PLN', 'recznie', 1, 0)",
            (iban,),
        )
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji) VALUES (?, ?, '-1460.00', 'Przelew za FZ 7/2027 i FZ 8/2027', 'wyciag.mt940', 'mt940', "
        "'hash-rozdzial-1460')",
        (iban, _ZAPLATA.isoformat()),
    )
    conn.commit()
    pozycja_id = int(kursor.lastrowid or 0)
    bank_dopasowanie.rozdziel_zaplate_zakupu(
        conn, pozycja_id, przydzialy=[(faktura_1, Decimal("1230.00")), (faktura_2, Decimal("230.00"))]
    )

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu")
    )

    assert wynik.pominiete == ()
    assert sorted((d.faktura_id, d.kwota) for d in wynik.domkniete) == [
        (faktura_1, Decimal("1230.00")),
        (faktura_2, Decimal("230.00")),
    ]
    assert {d.pozycja_id for d in wynik.domkniete} == {pozycja_id}
    assert all(ksiegi_rozrachunki.rozrachunek(conn, d.rozrachunek_id).rozliczony for d in wynik.domkniete)


def _rozdzial_1845_na_dwie_faktury(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[int, int, int]:
    """Przelew 1845,00 zł rozdzielony na FZ 7/2027 (1230,00 zł) i FZ 8/2027 (615,00 zł). Dane fikcyjne: druga faktura
    ma netto 500,00 i VAT 115,00 zł (500,00 + 115,00 = 615,00). Zwraca id pozycji wyciągu i id obu faktur."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    faktura_1 = _wstaw_fakture_zakupu(conn)
    faktura_2 = _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-2", numer="FZ 8/2027", netto="500.00", vat="115.00", brutto="615.00"
    )
    _dekret_zakupu(cfg, conn, faktura_1, odliczenie="pelne", proporcja=None)
    _dekret_zakupu(cfg, conn, faktura_2, odliczenie="pelne", proporcja=None)
    iban = "PL61109010140000071219812874"
    if conn.execute("SELECT 1 FROM rachunek_bankowy WHERE iban = ?", (iban,)).fetchone() is None:
        conn.execute(
            "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
            "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', NULL, 'Testowa spółka', ?, NULL, 'PLN', 'recznie', 1, 0)",
            (iban,),
        )
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji) VALUES (?, ?, '-1845.00', 'Przelew za FZ 7/2027 i FZ 8/2027', 'wyciag.mt940', 'mt940', "
        "'hash-rozdzial-1845')",
        (iban, _ZAPLATA.isoformat()),
    )
    conn.commit()
    pozycja_id = int(kursor.lastrowid or 0)
    bank_dopasowanie.rozdziel_zaplate_zakupu(
        conn, pozycja_id, przydzialy=[(faktura_1, Decimal("1230.00")), (faktura_2, Decimal("615.00"))]
    )
    return pozycja_id, faktura_1, faktura_2


def _powiazania_wplaty_rozdzialu(conn: sqlite3.Connection, pozycja_id: int) -> list[tuple[int, int, int]]:
    """Wiersze `wyciag_pozycja_dekret_wplaty` pozycji: (faktura, dekret, rozrachunek)."""
    return [
        (int(w[0]), int(w[1]), int(w[2]))
        for w in conn.execute(
            "SELECT faktura_id, dekret_id, rozrachunek_id FROM wyciag_pozycja_dekret_wplaty "
            "WHERE pozycja_id = ? ORDER BY faktura_id",
            (pozycja_id,),
        ).fetchall()
    ]


def test_rozdzial_zakupu_ponowne_domkniecie_po_cofnieciu_rozlicza_ten_sam_zapis(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Przelew 1845,00 zł na FZ 7/2027 (1230,00 zł) i FZ 8/2027 (615,00 zł). Liczby ręcznie: bank Ma 1845,00 zł,
    czyli saldo konta 130 -184500 gr. Domknięcie, `ksiegi rozrachunki cofnij` obu rozliczeń (zapisy zostają), ponowne
    domknięcie. Ma użyć tych samych dekretów: bez nowego dekretu i z bankiem dalej na 1845,00 zł."""
    cfg, conn = spolka
    pozycja_id, faktura_1, faktura_2 = _rozdzial_1845_na_dwie_faktury(cfg, conn)

    pierwsze = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu")
    )
    assert pierwsze.pominiete == ()
    assert sorted((d.faktura_id, d.kwota) for d in pierwsze.domkniete) == [
        (faktura_1, Decimal("1230.00")),
        (faktura_2, Decimal("615.00")),
    ]
    assert _saldo_konta_grosze(conn, "130") == -184500
    powiazania = _powiazania_wplaty_rozdzialu(conn, pozycja_id)
    assert [f for f, _d, _r in powiazania] == [faktura_1, faktura_2]

    for domkniecie in pierwsze.domkniete:
        ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=domkniecie.rozliczenie_id)
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    drugie = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("ponowne domknięcie z wyciągu")
    )

    assert drugie.pominiete == ()
    assert sorted((d.faktura_id, d.kwota) for d in drugie.domkniete) == [
        (faktura_1, Decimal("1230.00")),
        (faktura_2, Decimal("615.00")),
    ]
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert _powiazania_wplaty_rozdzialu(conn, pozycja_id) == powiazania
    assert _saldo_konta_grosze(conn, "130") == -184500
    assert all(ksiegi_rozrachunki.rozrachunek(conn, d.rozrachunek_id).rozliczony for d in drugie.domkniete)


def test_cofniecie_rozdzialu_przy_czynnym_dekrecie_odmawia_i_nic_nie_zmienia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Po cofnięciu rozliczeń dekret wpłaty jest nadal czynny, więc `cofnij-rozdzial-zakupu` ma odmówić
    (`bank.cofniecie_dekret_czynny`) i nie ruszy ani przydziałów, ani dekretów, ani salda banku."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    cfg, conn = spolka
    pozycja_id, _faktura_1, _faktura_2 = _rozdzial_1845_na_dwie_faktury(cfg, conn)
    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu")
    )
    for domkniecie in wynik.domkniete:
        ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=domkniecie.rozliczenie_id)

    przydzialy_przed = conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0]
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
    powiazania_przed = _powiazania_wplaty_rozdzialu(conn, pozycja_id)

    with pytest.raises(BankError) as blad:
        bank_dopasowanie.cofnij_rozdzial_zakupu(conn, pozycja_id)
    assert blad.value.kod == "bank.cofniecie_dekret_czynny"

    assert conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == przydzialy_przed == 2
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert _powiazania_wplaty_rozdzialu(conn, pozycja_id) == powiazania_przed
    assert _saldo_konta_grosze(conn, "130") == -184500


def test_cofniecie_rozdzialu_po_stornie_dekretow_przechodzi(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Storno obu dekretów zdejmuje ich rozliczenia i wpłatę z banku (saldo 130 wraca do 0). Wtedy
    `cofnij-rozdzial-zakupu` przechodzi i zdejmuje oba przydziały."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie
    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

    cfg, conn = spolka
    pozycja_id, _faktura_1, _faktura_2 = _rozdzial_1845_na_dwie_faktury(cfg, conn)
    ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu"))
    for _faktura_id, dekret_id, _rozrachunek_id in _powiazania_wplaty_rozdzialu(conn, pozycja_id):
        uslugi_ksiegi.stornuj_dekret(
            conn,
            kontekst=kontekst_testowy("storno wpłaty"),
            dekret_id=dekret_id,
            data_zaksiegowania=_ZAPLATA,
            opis="Storno zapłaty testowej",
        )
    assert _saldo_konta_grosze(conn, "130") == 0

    bank_dopasowanie.cofnij_rozdzial_zakupu(conn, pozycja_id)

    assert conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 0


def test_cofniete_rozliczenie_jednej_faktury_rozdzialu_domyka_tylko_ja(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Przelew 1845,00 zł na FZ 7/2027 (1230,00 zł) i FZ 8/2027 (615,00 zł). Po domknięciu cofam tylko rozliczenie
    FZ 7/2027. Rozliczenie FZ 8/2027 zostaje, więc pozycja nie jest już "zrobiona" w całości. Ponowne domknięcie ma
    rozliczyć tylko FZ 7/2027 (1230,00 zł) i użyć jej starego zapisu: bez nowego dekretu, saldo banku -184500 gr.
    Przed poprawką rozliczenie FZ 8/2027 ukrywało całą pozycję i FZ 7/2027 nie wracała do ksiąg."""
    cfg, conn = spolka
    pozycja_id, faktura_1, faktura_2 = _rozdzial_1845_na_dwie_faktury(cfg, conn)
    pierwsze = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu")
    )
    rozliczenie_1 = next(d.rozliczenie_id for d in pierwsze.domkniete if d.faktura_id == faktura_1)
    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_1)
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    drugie = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("ponowne domknięcie z wyciągu")
    )

    assert drugie.pominiete == ()
    assert [(d.faktura_id, d.kwota) for d in drugie.domkniete] == [(faktura_1, Decimal("1230.00"))]
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert _saldo_konta_grosze(conn, "130") == -184500
    assert ksiegi_rozrachunki.rozrachunek(conn, drugie.domkniete[0].rozrachunek_id).rozliczony
    rozrachunek_drugiej = next(r for f, _d, r in _powiazania_wplaty_rozdzialu(conn, pozycja_id) if f == faktura_2)
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_drugiej).rozliczony


def _rozrachunek_zakupu(conn: sqlite3.Connection, faktura_id: int) -> int:
    """Rozrachunek zatwierdzonego dekretu faktury zakupu."""
    return int(
        conn.execute(
            "SELECT r.id FROM rozrachunek AS r JOIN zapis AS z ON z.id = r.zapis_id "
            "JOIN dekret AS d ON d.id = z.dekret_id JOIN dokument AS dok ON dok.id = d.dokument_id "
            "WHERE dok.encja_typ = 'faktura_zakupu' AND dok.encja_id = ?",
            (faktura_id,),
        ).fetchone()[0]
    )


def _wplata_na_konto_dostawcy(conn: sqlite3.Connection, konto: str, kwota: str) -> int:
    """Wydatek z banku zaksięgowany na koncie dostawcy: Wn konto, Ma 130. Zwraca ID jego zapisu rozrachunkowego."""
    dekret_id = ksiegi_dziennik.zaksieguj(
        conn,
        data_operacji=_ZAPLATA,
        data_zaksiegowania=_ZAPLATA,
        opis="Wpłata na konto dostawcy",
        pozycje=[
            ksiegi_dziennik.PozycjaDekretu(konto, "Wn", Decimal(kwota)),
            ksiegi_dziennik.PozycjaDekretu("130", "Ma", Decimal(kwota)),
        ],
    )
    return int(
        conn.execute(
            "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (dekret_id, konto)
        ).fetchone()[0]
    )


def test_rozlicz_trzecia_faktura_pozycja_rozdzialu_zakupu_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Przelew 1845,00 zł rozdzielony na FZ 7/2027 (1230,00 zł) i FZ 8/2027 (615,00 zł). Trzecia faktura zakupu,
    FZ 9/2027 (615,00 zł), nie jest w tym rozdziale, więc przelew nie może zdjąć jej długu. `rozlicz` z tą pozycją
    odmawia kodem `ksiegi.pozycja_inna_faktura` przed zapisem, a rozliczeń jest 0."""
    cfg, conn = spolka
    pozycja_id, _faktura_1, _faktura_2 = _rozdzial_1845_na_dwie_faktury(cfg, conn)
    faktura_3 = _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-3", numer="FZ 9/2027", netto="500.00", vat="115.00", brutto="615.00"
    )
    _dekret_zakupu(cfg, conn, faktura_3, odliczenie="pelne", proporcja=None)
    rozrachunek_3 = _rozrachunek_zakupu(conn, faktura_3)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_3).konto_numer
    zapis_wplaty = _wplata_na_konto_dostawcy(conn, konto, "615.00")

    with pytest.raises(KsiegiError) as odmowa:
        ksiegi_rozrachunki.rozlicz(
            conn,
            rozrachunek_id=rozrachunek_3,
            zapis_id=zapis_wplaty,
            kwota=Decimal("615.00"),
            wyciag_pozycja_id=pozycja_id,
            waluta_pozycji="PLN",
        )

    assert odmowa.value.kod == "ksiegi.pozycja_inna_faktura"
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == 0


def test_rozlicz_ponad_przydzial_zakupu_w_pozycji_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Przelew 1500,00 zł rozdzielony na FZ 7/2027 (przydział 885,00 zł) i FZ 8/2027 (przydział 615,00 zł).
    Liczby ręcznie: 885,00 + 615,00 = 1500,00 zł. Rozliczenie FZ 7/2027 kwotą 900,00 zł tą pozycją przekracza jej
    przydział o 15,00 zł, więc `rozlicz` odmawia kodem `ksiegi.pozycja_wyciagu_wyczerpana` przed zapisem. Wpłata
    1500,00 zł jest na koncie dostawcy i ma wystarczająco wolnej kwoty, więc odmowa nie wynika z zapisu."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    cfg, conn = spolka
    faktura_1 = _wstaw_fakture_zakupu(conn)
    faktura_2 = _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-2", numer="FZ 8/2027", netto="500.00", vat="115.00", brutto="615.00"
    )
    _dekret_zakupu(cfg, conn, faktura_1, odliczenie="pelne", proporcja=None)
    _dekret_zakupu(cfg, conn, faktura_2, odliczenie="pelne", proporcja=None)
    iban = "PL61109010140000071219812874"
    if conn.execute("SELECT 1 FROM rachunek_bankowy WHERE iban = ?", (iban,)).fetchone() is None:
        conn.execute(
            "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
            "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', NULL, 'Testowa spółka', ?, NULL, 'PLN', 'recznie', 1, 0)",
            (iban,),
        )
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji) VALUES (?, ?, '-1500.00', 'Przelew za FZ 7/2027 i FZ 8/2027', 'wyciag.mt940', 'mt940', "
        "'hash-rozdzial-1500')",
        (iban, _ZAPLATA.isoformat()),
    )
    conn.commit()
    pozycja_id = int(kursor.lastrowid or 0)
    bank_dopasowanie.rozdziel_zaplate_zakupu(
        conn, pozycja_id, przydzialy=[(faktura_1, Decimal("885.00")), (faktura_2, Decimal("615.00"))]
    )

    rozrachunek_1 = _rozrachunek_zakupu(conn, faktura_1)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_1).konto_numer
    zapis_wplaty = _wplata_na_konto_dostawcy(conn, konto, "1500.00")

    with pytest.raises(KsiegiError) as odmowa:
        ksiegi_rozrachunki.rozlicz(
            conn,
            rozrachunek_id=rozrachunek_1,
            zapis_id=zapis_wplaty,
            kwota=Decimal("900.00"),
            wyciag_pozycja_id=pozycja_id,
            waluta_pozycji="PLN",
        )

    assert odmowa.value.kod == "ksiegi.pozycja_wyciagu_wyczerpana"
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == 0


def test_zakup_walutowy_zamkniety_w_ksiegach_zlotowka_ma_saldo_zero(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zakup 1230,00 EUR po kursie z faktury 4,3100 zł: dekret 5 301,30 zł (1230,00 x 4,31). Zapłata 5 301,30 zł z
    rachunku w złotych, przypisana do faktury i rozliczona w księgach w całości: 5 301,30 - 5 301,30 = 0,00 zł. Program
    nie zna kwoty w EUR tej zapłaty, ale księgi zamknęły rozrachunek, więc saldo w walucie faktury to zero i faktura nie
    jest w zakupach prognozy. Przed poprawką `saldo_zakupu_do_zaplaty` dawało `(None, uwaga)`."""
    from eliczydlo.bank import rozrachunki as bank_rozrachunki
    from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR", netto="1000.00", vat="230.00", brutto="1230.00")
    _zapisz_kurs_faktury(conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")
    _dekret_zakupu_w_eur(cfg, conn, faktura_id)
    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer

    iban = "PL61109010140000071219812874"
    if conn.execute("SELECT 1 FROM rachunek_bankowy WHERE iban = ?", (iban,)).fetchone() is None:
        conn.execute(
            "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
            "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', NULL, 'Testowa spółka', ?, NULL, 'PLN', 'recznie', 1, 0)",
            (iban,),
        )
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania) VALUES (?, ?, '-5301.30', 'Przelew za FZ 7/2027', "
        "'wyciag.mt940', 'mt940', 'hash-eur-zlotowka', ?, 'pewne')",
        (iban, _ZAPLATA.isoformat(), faktura_id),
    )
    conn.commit()
    pozycja_id = int(kursor.lastrowid or 0)
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "5301.30"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    wynik = bank_rozrachunki.saldo_zakupu_do_zaplaty(conn, faktura_id, Decimal("1230.00"), "EUR")
    assert (wynik.saldo, wynik.uwaga, wynik.zamkniete_w_ksiegach) == (Decimal("0"), None, True)
    assert "FZ 7/2027" not in [z.numer for z in uslugi_prognoza._zakupy_prognozy(conn, _TERMIN)]


def _pozycja_wyciagu(
    conn: sqlite3.Connection,
    *,
    kwota: str,
    opis: str,
    hash_pozycji: str,
    iban: str,
    waluta: str = "PLN",
    faktura_zakupu_id: int | None = None,
) -> int:
    """Pozycja wyciągu z rachunku `iban` w `waluta`; rachunek dopisywany do kartoteki, gdy go nie ma."""
    if conn.execute("SELECT 1 FROM rachunek_bankowy WHERE iban = ?", (iban,)).fetchone() is None:
        conn.execute(
            "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
            "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', NULL, 'Testowa spółka', ?, NULL, ?, 'recznie', 1, 0)",
            (iban, waluta),
        )
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, faktura_zakupu_id) VALUES (?, ?, ?, ?, 'wyciag.mt940', 'mt940', ?, ?)",
        (iban, _ZAPLATA.isoformat(), kwota, opis, hash_pozycji, faktura_zakupu_id),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def test_rozliczenie_z_nieprzypisanej_pozycji_zamyka_saldo_zakupu_pln(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zakup 500,00 zł (400,00 netto + 100,00 VAT) zadekretowany. Rozrachunek rozliczony pozycją wyciągu -500,00 zł,
    która nie jest przypisana do żadnej faktury. Saldo w złotych: 500,00 - 500,00 = 0,00 zł, a znacznik zamknięcia
    w księgach to False, bo dotyczy tylko faktur walutowych. Przed poprawką saldo wynosiło 500,00 zł, bo rozliczenia
    z pozycji bez przypisania nie czytano."""
    from eliczydlo.bank import rozrachunki as bank_rozrachunki

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, numer="FZ 7/2027", netto="400.00", vat="100.00", brutto="500.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    pozycja_id = _pozycja_wyciagu(
        conn, kwota="-500.00", opis="Przelew za FZ 7/2027", hash_pozycji="hash-pln-nieprzypisana",
        iban="PL61109010140000071219812874",
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "500.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    wynik = bank_rozrachunki.saldo_zakupu_do_zaplaty(conn, faktura_id, Decimal("500.00"), "PLN")
    assert (wynik.saldo, wynik.uwaga, wynik.zamkniete_w_ksiegach) == (Decimal("0"), None, False)


def test_pozycja_przypisana_i_rozliczona_liczy_sie_w_saldzie_raz(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """To samo co wyżej, ale pozycja -500,00 zł jest przypisana do faktury w jej polu. Liczy się raz, jako wpłata
    z wyciągu (500,00 zł), a jej rozliczenie w księgach nie dolicza się drugi raz: saldo 500,00 - 500,00 = 0,00 zł.
    Podwójne odjęcie dałoby -500,00 zł, więc test pilnuje, że pozycja nie jest liczona dwa razy."""
    from eliczydlo.bank import rozrachunki as bank_rozrachunki

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, numer="FZ 7/2027", netto="400.00", vat="100.00", brutto="500.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    pozycja_id = _pozycja_wyciagu(
        conn, kwota="-500.00", opis="Przelew za FZ 7/2027", hash_pozycji="hash-pln-przypisana",
        iban="PL61109010140000071219812874", faktura_zakupu_id=faktura_id,
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "500.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    wynik = bank_rozrachunki.saldo_zakupu_do_zaplaty(conn, faktura_id, Decimal("500.00"), "PLN")
    assert (wynik.saldo, wynik.uwaga, wynik.zamkniete_w_ksiegach) == (Decimal("0"), None, False)


@pytest.mark.parametrize(
    "kwota, waluta, iban",
    [
        ("-1000.00", "EUR", "DE89370400440532013000"),
        ("-100000.00", "CZK", "CZ6508000000192000145399"),
    ],
)
def test_rozliczona_pozycja_w_walucie_obcej_jest_zajeta_bez_porownania_kwot(
    spolka: tuple[Konfiguracja, sqlite3.Connection], kwota: str, waluta: str, iban: str
) -> None:
    """Rachunek w EUR (pozycja -1000,00 EUR, 100 000 gr) albo w CZK (pozycja -100 000,00 CZK, 10 000 000 gr).
    Rozliczenie rozrachunku 500,00 zł (50 000 gr) tą pozycją. Rozliczenie jest w złotych, a pozycja w walucie
    rachunku, więc kwot nie porównuje się i pozycja jest zajęta: nie wraca na listę nierozliczonych, a `sprawdz_niezajeta`
    odmawia kodem `bank.pozycja_juz_rozstrzygnieta`. Przed poprawką porównanie 50 000 >= 100 000 (EUR) i 50 000 >= 10 000 000
    (CZK) było fałszywe, więc pozycja została na liście."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie
    from eliczydlo.bledy import BankError

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, numer="FZ 7/2027", netto="400.00", vat="100.00", brutto="500.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    pozycja_id = _pozycja_wyciagu(
        conn, kwota=kwota, opis="Przelew w walucie obcej", hash_pozycji=f"hash-zajeta-{waluta}",
        iban=iban, waluta=waluta,
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "500.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji=waluta,
    )

    assert pozycja_id not in {w.pozycja_id for w in bank_dopasowanie.pozycje_nierozliczone(conn)}
    with pytest.raises(BankError) as blad:
        bank_dopasowanie.sprawdz_niezajeta(conn, pozycja_id)
    assert blad.value.kod == "bank.pozycja_juz_rozstrzygnieta"


def _rozlicz_zakup_pozycja_bez_przypisania(cfg, conn, faktura_id: int, kwota: str) -> None:
    """Zakup PLN zadekretowany, rozrachunek rozliczony pozycją wyciągu -`kwota` zł, której nie przypisano do faktury."""
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    pozycja_id = _pozycja_wyciagu(
        conn, kwota=f"-{kwota}", opis="Przelew bez przypisania", hash_pozycji=f"hash-bez-przypisania-{kwota}",
        iban="PL61109010140000071219812874",
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, kwota),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )


def test_kontrahent_liczy_rozliczenie_z_nieprzypisanej_pozycji_raz(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zakup 500,00 zł rozliczony w księgach pozycją -500,00 zł bez przypisania. Lista „Do zapłaty” (`_zaplacono_z_wyciagu`
    i zbiorczo `_zaplacono_pln_zbiorczo`) ma zapłacone 500,00 zł, a nie 0,00 zł. Przed poprawką obie ścieżki
    czytały tylko pozycje przypisane, więc wynosiło 0,00 zł."""
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, numer="FZ 7/2027", netto="400.00", vat="100.00", brutto="500.00")
    _rozlicz_zakup_pozycja_bez_przypisania(cfg, conn, faktura_id, "500.00")

    assert uslugi_kontrahenci._zaplacono_z_wyciagu(conn, faktura_id, "PLN") == Decimal("500.00")
    assert uslugi_kontrahenci._zaplacono_pln_zbiorczo(conn, [faktura_id]) == {faktura_id: Decimal("500.00")}


def test_kontrahent_przypisana_i_rozliczona_pozycja_liczy_sie_raz(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Ta sama pozycja -500,00 zł, ale przypisana do faktury w jej polu. Wpłata z wyciągu to 500,00 zł, a jej
    rozliczenie w księgach już się w niej nie liczy: zapłacone 500,00 zł, nie 1000,00 zł. Podwójne liczenie
    dałoby 1000,00 zł, więc test pilnuje, że pozycja jest liczona raz."""
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, numer="FZ 7/2027", netto="400.00", vat="100.00", brutto="500.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    pozycja_id = _pozycja_wyciagu(
        conn, kwota="-500.00", opis="Przelew za FZ 7/2027", hash_pozycji="hash-kontrahent-przypisana",
        iban="PL61109010140000071219812874", faktura_zakupu_id=faktura_id,
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "500.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    assert uslugi_kontrahenci._zaplacono_z_wyciagu(conn, faktura_id, "PLN") == Decimal("500.00")
    assert uslugi_kontrahenci._zaplacono_pln_zbiorczo(conn, [faktura_id]) == {faktura_id: Decimal("500.00")}


def test_do_zaplaty_nie_pokazuje_faktury_rozliczonej_pozycja_bez_przypisania(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zakup PLN 500,00 zł zadekretowany, bez zapłaty na liście: 500,00 zł do zapłaty. Potem rozliczenie rozrachunku
    pozycją wyciągu -500,00 zł bez przypisania do faktury. Saldo 500,00 - 500,00 = 0,00 zł, więc faktura nie jest na liście
    „Do zapłaty” (`do_zaplaty`), a `faktura_do_zaplaty` daje `None`. Kontrola przed rozliczeniem: faktura na liście jest,
    więc asercja o zniknięciu coś dowodzi. Przed poprawką `_stan_zaplat` nie znał rozliczeń spoza przydziałów,
    faktura została na liście z 500,00 zł i dałaby się zapłacić drugi raz."""
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, numer="FZ 7/2027", netto="400.00", vat="100.00", brutto="500.00")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    assert "FZ 7/2027" in [p.faktura.numer_faktury for p in uslugi_kontrahenci.do_zaplaty(conn, _TERMIN)]

    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    pozycja_id = _pozycja_wyciagu(
        conn, kwota="-500.00", opis="Przelew bez przypisania", hash_pozycji="hash-do-zaplaty-bez-przypisania",
        iban="PL61109010140000071219812874",
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "500.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    assert "FZ 7/2027" not in [p.faktura.numer_faktury for p in uslugi_kontrahenci.do_zaplaty(conn, _TERMIN)]
    assert uslugi_kontrahenci.faktura_do_zaplaty(conn, faktura_id, _TERMIN) is None


def test_prognoza_pln_rozliczona_w_ksiegach_znika_z_zakupow(
    tmp_path: Path, spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zakup PLN 500,00 zł rozliczony w księgach pozycją -500,00 zł bez przypisania: saldo 500,00 - 500,00 = 0,00 zł,
    więc faktura nie jest w zakupach prognozy. Przed poprawką saldo PLN nie czytało rozliczeń i faktura była na liście z 500,00 zł."""
    from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, numer="FZ 7/2027", netto="400.00", vat="100.00", brutto="500.00")
    _rozlicz_zakup_pozycja_bez_przypisania(cfg, conn, faktura_id, "500.00")

    assert "FZ 7/2027" not in [z.numer for z in uslugi_prognoza._zakupy_prognozy(conn, _TERMIN)]


def test_zaplata_zlotowka_pokrywajaca_brutto_pln_zeruje_saldo_walutowe(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zakup 1230,00 EUR po kursie 4,3100 zł = 5 301,30 zł (brutto w złotych). Zapłata 5 301,30 zł z rachunku w złotych,
    przypisana do faktury, bez rozliczenia w księgach i bez `kwota_waluty`. Zapłata w złotych dochodzi do brutto_pln,
    więc saldo w walucie faktury to zero i bez uwagi: 5 301,30 - 5 301,30 = 0,00 zł. Przed poprawką saldo było `None`."""
    from eliczydlo.bank import rozrachunki as bank_rozrachunki

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR", netto="1000.00", vat="230.00", brutto="1230.00")
    _zapisz_kurs_faktury(conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")
    _dekret_zakupu_w_eur(cfg, conn, faktura_id)
    _pozycja_wyciagu(
        conn, kwota="-5301.30", opis="Przelew w złotych", hash_pozycji="hash-zlotowka-pelna",
        iban="PL61109010140000071219812874", faktura_zakupu_id=faktura_id,
    )

    wynik = bank_rozrachunki.saldo_zakupu_do_zaplaty(conn, faktura_id, Decimal("1230.00"), "EUR")
    assert (wynik.saldo, wynik.uwaga) == (Decimal("0"), None)


def test_zaplata_zlotowka_nie_pokrywa_naleznosci_po_korekcie_saldo_nieznane(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zakup 1230,00 EUR po kursie 4,31 zł (brutto pierwotnej 5 301,30 zł). Korekta +246,00 EUR (1 060,26 zł) podnosi
    należność grupy do 1230,00 + 246,00 = 1476,00 EUR, czyli 1476,00 x 4,31 = 6 361,56 zł. Zapłata 5 301,30 zł z rachunku
    w złotych, przypisana do faktury, bez rozliczenia w księgach: pokrywa pierwotną, ale nie grupę. Saldo jest
    nieznane (`None`) z uwagą, bo zapłaty w złotych nie da się porównać z należnością po korekcie bez własnego kursu.
    Przed poprawką porównanie z brutto_pln pierwotnej dawało saldo 0, więc 246,00 EUR znikało z prognozy."""
    from eliczydlo.bank import rozrachunki as bank_rozrachunki

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR", netto="1000.00", vat="230.00", brutto="1230.00")
    _zapisz_kurs_faktury(conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")
    _dekret_zakupu_w_eur(cfg, conn, faktura_id)
    _pozycja_wyciagu(
        conn, kwota="-5301.30", opis="Przelew w złotych", hash_pozycji="hash-zlotowka-bez-korekty",
        iban="PL61109010140000071219812874", faktura_zakupu_id=faktura_id,
    )

    wynik = bank_rozrachunki.saldo_zakupu_do_zaplaty(conn, faktura_id, Decimal("1476.00"), "EUR")
    assert wynik.saldo is None
    assert wynik.uwaga is not None


def test_czesciowo_zuzyta_pozycja_nie_przypisuje_sie_do_drugiej_faktury(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Pozycja wyciągu -1000,00 zł rozliczona w księgach kwotą 400,00 zł na FZ-A (rozliczenie zajęte, ale 600,00 zł
    nadal wolne). Próba przypisania tej samej pozycji do FZ-B na 1000,00 zł odmawia kodem `bank.pozycja_juz_rozstrzygnieta`
    i nie zapisuje przypisania: FZ-B nie dostaje rozliczenia ani przydziału. Przed poprawką pozycja została przypisana, a obie
    faktury znikały z prognozy, choć 400,00 zł nadal było długiem."""
    from eliczydlo.bank import dopasowanie as dop
    from eliczydlo.bledy import BankError

    cfg, conn = spolka
    fz_a = _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-A", numer="FZ A 1/2027", netto="800.00", vat="184.00", brutto="984.00")
    fz_b = _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-B", numer="FZ B 1/2027", netto="813.01", vat="186.99", brutto="1000.00")
    _dekret_zakupu(cfg, conn, fz_a, odliczenie="pelne", proporcja=None)
    _dekret_zakupu(cfg, conn, fz_b, odliczenie="pelne", proporcja=None)
    rozrachunek_a = _rozrachunek_zakupu(conn, fz_a)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_a).konto_numer
    pozycja_id = _pozycja_wyciagu(
        conn, kwota="-1000.00", opis="Przelew na FZ A i B", hash_pozycji="hash-czesciowo-zuzyta",
        iban="PL61109010140000071219812874",
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_a,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "400.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    with pytest.raises(BankError) as odmowa:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=fz_b, typ="zakup")
    assert odmowa.value.kod == "bank.pozycja_juz_rozstrzygnieta"
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup").fetchone()[0] == 0
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None


def test_zaplata_zlotowka_niepokrywajaca_brutto_pln_zostaje_z_uwaga(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Ten sam zakup 1230,00 EUR (5 301,30 zł). Zapłata 5 000,00 zł nie dochodzi do brutto_pln: 5 000,00 < 5 301,30 zł.
    Saldo jest nieznane (`None`) z uwagą o zapłacie nieprzeliczonej na walutę faktury, a faktura zostaje na liście."""
    from eliczydlo.bank import rozrachunki as bank_rozrachunki

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, waluta="EUR", netto="1000.00", vat="230.00", brutto="1230.00")
    _zapisz_kurs_faktury(conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")
    _dekret_zakupu_w_eur(cfg, conn, faktura_id)
    _pozycja_wyciagu(
        conn, kwota="-5000.00", opis="Przelew za mało", hash_pozycji="hash-zlotowka-niepelna",
        iban="PL61109010140000071219812874", faktura_zakupu_id=faktura_id,
    )

    wynik = bank_rozrachunki.saldo_zakupu_do_zaplaty(conn, faktura_id, Decimal("1230.00"), "EUR")
    assert wynik.saldo is None
    assert wynik.uwaga is not None


def _xml_korekty_zakupu(conn: sqlite3.Connection, numer: str, nr_ksef_korygowanej: str) -> None:
    """Korekta zakupu z `NrKSeFFaKorygowanej` wskazującym fakturę. Bez tego wskazania korekta nie grupuje się z fakturą."""
    from tests.test_uslugi_prognoza_gotowki import _SZABLON_XML_KOREKTY_ZAKUPU

    katalog = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    sciezka = katalog / f"{numer.replace('/', '_').replace(' ', '_')}-korekta.xml"
    sciezka.write_bytes(_SZABLON_XML_KOREKTY_ZAKUPU.format(numer=numer, nr_ksef=nr_ksef_korygowanej).encode("utf-8"))
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE numer_faktury = ?", (str(sciezka), numer))
    conn.commit()


def _dekret_zakupu_id(conn: sqlite3.Connection, faktura_id: int) -> int:
    """Czynny dekret dokumentu faktury zakupu."""
    return int(
        conn.execute(
            "SELECT d.id FROM dekret AS d JOIN dokument AS dok ON dok.id = d.dokument_id "
            "WHERE dok.encja_typ = 'faktura_zakupu' AND dok.encja_id = ? AND d.status = 'zatwierdzony' "
            "AND d.storno_do_dekretu_id IS NULL",
            (faktura_id,),
        ).fetchone()[0]
    )


def _rozrachunek_sprzedazy(conn: sqlite3.Connection, faktura_id: int) -> int:
    """Rozrachunek zatwierdzonego dekretu faktury sprzedaży."""
    return int(
        conn.execute(
            "SELECT r.id FROM rozrachunek AS r JOIN zapis AS z ON z.id = r.zapis_id "
            "JOIN dekret AS d ON d.id = z.dekret_id JOIN dokument AS dok ON dok.id = d.dokument_id "
            "WHERE dok.encja_typ = 'faktura_sprzedazy' AND dok.encja_id = ?",
            (faktura_id,),
        ).fetchone()[0]
    )


def _wplata_od_odbiorcy(conn: sqlite3.Connection, konto: str, kwota: str) -> int:
    """Wpłata odbiorcy na konto rozrachunkowe: Wn 130, Ma `konto`. Zwraca ID jego zapisu rozrachunkowego."""
    dekret_id = ksiegi_dziennik.zaksieguj(
        conn,
        data_operacji=_ZAPLATA,
        data_zaksiegowania=_ZAPLATA,
        opis="Wpłata odbiorcy",
        pozycje=[
            ksiegi_dziennik.PozycjaDekretu("130", "Wn", Decimal(kwota)),
            ksiegi_dziennik.PozycjaDekretu(konto, "Ma", Decimal(kwota)),
        ],
    )
    return int(
        conn.execute("SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (dekret_id, konto)).fetchone()[0]
    )


def test_korekta_walutowa_przy_zamknietej_w_ksiegach_fakturze_zostaje_osobno(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zakup 1230,00 EUR po kursie 4,3100 zł: dekret 5 301,30 zł (1230 x 4,31). Płatność 5 301,30 zł z rachunku w złotych,
    rozliczona w księgach w całości, bez `kwota_waluty`. Korekta -123,00 EUR (-100,00 netto, -23,00 VAT) wskazuje tę fakturę
    w XML. Należność grupy: 1230,00 - 123,00 = 1107,00 EUR. Saldo grupy wynosi zero, bo księgi zamknęły rozrachunek
    (`zamkniete_w_ksiegach` = True), więc korekta nie trafia do `pominiete` i zostaje osobną pozycją -123,00 EUR.
    Faktura pierwotna znika z prognozy. Test pilnuje, że zero z księgowego zamknięcia nie zdejmuje korekty."""
    from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-8", numer="FZ 8/2027", waluta="EUR", netto="1000.00", vat="230.00", brutto="1230.00")
    _zapisz_kurs_faktury(conn, faktura_id, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")
    _dekret_zakupu_w_eur(cfg, conn, faktura_id)
    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-8-K", numer="FZ 8/2027-K", waluta="EUR", netto="-100.00", vat="-23.00", brutto="-123.00")
    _xml_korekty_zakupu(conn, "FZ 8/2027-K", "KSEF-8")
    pozycja_id = _pozycja_wyciagu(
        conn, kwota="-5301.30", opis="Przelew za FZ 8/2027", hash_pozycji="hash-eur-korekta-osobno",
        iban="PL61109010140000071219812874", faktura_zakupu_id=faktura_id,
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "5301.30"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    assert [(z.numer, z.brutto) for z in uslugi_prognoza._zakupy_prognozy(conn, _TERMIN)] == [
        ("FZ 8/2027-K", Decimal("-123.00")),
    ]


def test_korekta_zerowa_domknietej_faktury_pln_nie_wraca(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura PLN 1230,00 zł zadekretowana i zapłacona z rachunku w złotych 1230,00 zł, przypisana i rozliczona w księgach.
    Korekta 0,00 zł wskazuje tę fakturę. Należność grupy: 1230,00 + 0,00 = 1230,00 zł; zapłaty 1230,00 zł; saldo
    1230,00 - 1230,00 = 0,00 zł. Faktura i korekta 0,00 zł są w `pominiete`, więc prognoza zakupów jest pusta."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-9", numer="FZ 9/2027")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-9-K", numer="FZ 9/2027-K", netto="0.00", vat="0.00", brutto="0.00")
    _xml_korekty_zakupu(conn, "FZ 9/2027-K", "KSEF-9")
    pozycja_id = _pozycja_wyciagu(
        conn, kwota="-1230.00", opis="Przelew za FZ 9/2027", hash_pozycji="hash-pln-korekta-zero",
        iban="PL61109010140000071219812874", faktura_zakupu_id=faktura_id,
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "1230.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza

    assert not uslugi_prognoza._zakupy_prognozy(conn, _TERMIN)


def test_faktura_pln_po_stornie_i_ponownym_zadekretowaniu_wraca_bez_starego_rozliczenia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Ta sama faktura PLN 1230,00 zł z korektą 0,00 zł. Przed stornem cofnięto rozliczenie wpłaty i odpięto wpłatę od
    faktury (storno odmawia przy rozliczeniu wpłatą). Storno dekretu, potem ponowne zadekretowanie. Nowy rozrachunek nie
    ma rozliczeń, więc saldo 1230,00 - 0,00 = 1230,00 zł: faktura wraca do prognozy z tą kwotą. Korekta 0,00 zł zostaje
    w grupie i nie pojawia się osobno. Test pilnuje, że stare rozliczenie nie zdejmuje długu po ponownym zadekretowaniu."""
    from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
    from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-10", numer="FZ 10/2027")
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    rozrachunek_id = _rozrachunek_zakupu(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-10-K", numer="FZ 10/2027-K", netto="0.00", vat="0.00", brutto="0.00")
    _xml_korekty_zakupu(conn, "FZ 10/2027-K", "KSEF-10")
    pozycja_id = _pozycja_wyciagu(
        conn, kwota="-1230.00", opis="Przelew za FZ 10/2027", hash_pozycji="hash-pln-storno",
        iban="PL61109010140000071219812874", faktura_zakupu_id=faktura_id,
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_na_konto_dostawcy(conn, konto, "1230.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )
    rozliczenie_id = int(conn.execute("SELECT id FROM rozliczenie_rozrachunku ORDER BY id LIMIT 1").fetchone()[0])
    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_id)
    conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = NULL WHERE id = ?", (pozycja_id,))
    conn.commit()

    ksiegi_dekretacja.stornuj_dekret(
        conn, dekret_id=_dekret_zakupu_id(conn, faktura_id), data_zaksiegowania=_TERMIN, opis="Storno próbny"
    )
    _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)

    # Storno dopisuje własne rozliczenie zapisu storna (zamyka stary rozrachunek), więc liczą się tylko rozliczenia
    # z wpłaty: po cofnięciu i stornie żadne nie zostaje na zapisie wpłaty.
    assert conn.execute(
        "SELECT COUNT(*) FROM rozliczenie_rozrachunku AS rr JOIN zapis AS z ON z.id = rr.zapis_id "
        "JOIN dekret AS d ON d.id = z.dekret_id WHERE d.opis = 'Wpłata na konto dostawcy'"
    ).fetchone()[0] == 0
    assert [(z.numer, z.brutto) for z in uslugi_prognoza._zakupy_prognozy(conn, _TERMIN)] == [
        ("FZ 10/2027", Decimal("1230.00")),
    ]


def test_sprzedaz_rozliczona_pozycja_nieprzypisana_nie_zostawia_naleznosci_ani_nadplaty(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura sprzedaży 1230,00 zł (1000,00 netto + 230,00 VAT). Wpłata 1230,00 zł na rachunku w złotych, nieprzypisana
    do faktury, rozliczona rozrachunkiem w księgach. Należność: 1230,00 - 1230,00 = 0,00 zł, więc faktury nie ma w
    rozrachunkach banku. Po przypisaniu tej samej pozycji do faktury pokrycie liczy się raz (wpłata z wyciągu 1230,00),
    a rozliczenie tej pozycji nie dolicza się drugi raz: wynik nadal 0,00 zł, nie -1230,00 zł (nadpłata)."""
    from eliczydlo.bank import rozrachunki as bank_rozrachunki

    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy("dekretacja sprzedaży"), faktura_id=faktura_id, termin=_TERMIN
    )
    rozrachunek_id = _rozrachunek_sprzedazy(conn, faktura_id)
    konto = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).konto_numer
    pozycja_id = _pozycja_wyciagu(
        conn, kwota="1230.00", opis="Wpłata odbiorcy FV 1/2027", hash_pozycji="hash-sprzedaz-nieprzypisana",
        iban="PL61109010140000071219812874",
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=_wplata_od_odbiorcy(conn, konto, "1230.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    assert "FV/2027/1" not in [n.numer for n in bank_rozrachunki.zbuduj_raport(conn, _TERMIN).nieoplacone_faktury]

    conn.execute("UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ? WHERE id = ?", (faktura_id, pozycja_id))
    conn.commit()

    assert "FV/2027/1" not in [n.numer for n in bank_rozrachunki.zbuduj_raport(conn, _TERMIN).nieoplacone_faktury]


def test_zwrot_zaliczki_ta_sama_pozycja_rozdzialu_zakupu_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Przelew 1845,00 zł rozdzielony na FZ 7/2027 i FZ 8/2027, jeszcze niedomknięty. Ten sam wydatek nie może być
    też zwrotem nadpłaty zaliczki (dwa zapisy naraz). Odmowa idzie przed zapisem: bez dekretu i bez ruchu zaliczki."""
    cfg, conn = spolka
    pozycja_id, faktura_1, _faktura_2 = _rozdzial_1845_na_dwie_faktury(cfg, conn)
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as odmowa:
        ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg,
            conn,
            kontekst=kontekst_testowy("zwrot zaliczki z wyciągu"),
            pozycja_id=pozycja_id,
            faktura_id=faktura_1,
        )

    assert odmowa.value.kod == "ksiegi.pozycja_przypisana"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_ruch_wyciagu").fetchone()[0] == 0


def test_dopasowanie_bankowe_domyka_rozrachunek_bez_udzialu_czlowieka(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Punkt, który migracja 0034 odłożyła jawnie do chwili powstania
    mostu „dokument → dekret". Automat nie zgaduje: idzie łańcuchem
    pozycja wyciągu → faktura → dowód → dekret → rozrachunek, bez
    dopasowania po kwocie ani po dacie."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    zadekretowana = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu")
    )

    assert len(wynik.domkniete) == 1
    assert wynik.pominiete == ()
    domkniecie = wynik.domkniete[0]
    assert domkniecie.pozycja_id == pozycja_id
    assert domkniecie.rozrachunek_id == zadekretowana.rozrachunek_id
    assert domkniecie.kwota == Decimal("1230.00")

    assert zadekretowana.rozrachunek_id is not None
    rozrachunek = ksiegi_rozrachunki.rozrachunek(conn, zadekretowana.rozrachunek_id)
    assert rozrachunek.rozliczony

    # Dekret wpłaty: pieniądze na rachunku bieżącym, należność zdjęta.
    wplata = ksiegi_dziennik.pozycje_dekretu(conn, domkniecie.dekret_id)
    assert [(p.konto_numer, p.strona, p.kwota) for p in wplata] == [
        ("130", "Wn", Decimal("1230.00")),
        (_KONTO_ODBIORCY, "Ma", Decimal("1230.00")),
    ]

    # Pozycja wyciągu jest DOWODEM zapłaty zapisanym po stronie ksiąg.
    conn.row_factory = sqlite3.Row
    rozliczenia = ksiegi_rozrachunki.rozliczenia(conn, zadekretowana.rozrachunek_id)
    assert [r.wyciag_pozycja_id for r in rozliczenia] == [pozycja_id]

    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200").sprawdz()


def test_domkniecie_nie_pisze_ani_jednej_kolumny_do_wyciagu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Reguła 6 architektury z drugiej strony: powiązanie z bankiem
    mieszka w `rozliczenie_rozrachunku.wyciag_pozycja_id`, a moduł
    `bank/**` nie musi wiedzieć, że księgi istnieją."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    conn.row_factory = sqlite3.Row
    przed = dict(
        conn.execute(
            "SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
        ).fetchone()
    )

    ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy()
    )

    po = dict(
        conn.execute(
            "SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
        ).fetchone()
    )
    assert po == przed


def test_wplata_czesciowa_zostawia_rozrachunek_otwarty_na_reszte(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """`kwota=None` znaczy „ile się da", a nie „całość": przy wpłacie
    mniejszej od faktury rozliczenie jest częściowe i reszta zostaje
    widoczna."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    zadekretowana = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id, kwota="500.00")

    ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy()
    )

    assert zadekretowana.rozrachunek_id is not None
    rozrachunek = ksiegi_rozrachunki.rozrachunek(conn, zadekretowana.rozrachunek_id)
    assert rozrachunek.rozliczono == Decimal("500.00")
    assert rozrachunek.pozostalo == Decimal("730.00")
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200").sprawdz()


def test_pozycja_faktury_niezadekretowanej_jest_pomijana_z_powodem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Dekret wpłaty zdejmujący dług, którego księgi nie widziały,
    postawiłby saldo konta rozrachunkowego po niewłaściwej stronie —
    pominięcie ma być NAZWANE, nie ciche."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy()
    )

    assert wynik.domkniete == ()
    assert [p.pozycja_id for p in wynik.pominiete] == [pozycja_id]
    assert "zadekretuj" in wynik.pominiete[0].powod
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_rozrachunek_rozliczony_recznie_idzie_do_pominietych_a_reszta_sie_domyka(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C196#11: pozycja wyciągu, której należność już zdjęto ręcznie, nie przerywa domknięcia.

    Liczby: dwie faktury sprzedaży po 1230,00 zł brutto. Pierwsza ma ręczną wpłatę 1230,00 zł
    (rozliczenie bez pozycji wyciągu), druga ma pozycję wyciągu 1230,00 zł. Oczekiwane: druga
    domknięta, pierwsza w pominiętych z powodem, saldo rozrachunku pierwszej zero.
    Bez poprawki `rozlicz` rzucał „Nie ma czego rozliczyć” przy pierwszej pozycji i całe domknięcie padało.
    """
    cfg, conn = spolka
    f_pierwsza = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1")
    pierwsza = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=f_pierwsza, termin=_TERMIN
    )
    f_druga = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2")
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=f_druga, termin=_TERMIN
    )
    wplata_reczna = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("wplata_od_odbiorcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(
            netto=Decimal("0"), vat=Decimal("0"), brutto=Decimal("1230.00")
        ),
        data_operacji=_ZAPLATA,
        data_zaksiegowania=_ZAPLATA,
        opis="Wpłata przyjęta ręcznie",
        nip=_NIP_ODBIORCY,
        dokument_id=None,
    )
    assert pierwsza.rozrachunek_id is not None
    assert wplata_reczna.zapis_rozrachunkowy_id is not None
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=pierwsza.rozrachunek_id,
        zapis_id=wplata_reczna.zapis_rozrachunkowy_id,
        kwota=None,
    )
    pozycja_pierwszej = _wstaw_pozycje_wyciagu(conn, faktura_id=f_pierwsza, kwota="1230.00")
    pozycja_drugiej = _wstaw_pozycje_wyciagu(conn, faktura_id=f_druga, kwota="1230.00")

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy()
    )

    assert [d.pozycja_id for d in wynik.domkniete] == [pozycja_drugiej]
    assert [p.pozycja_id for p in wynik.pominiete] == [pozycja_pierwszej]
    assert "rozliczony" in wynik.pominiete[0].powod
    assert pierwsza.rozrachunek_id is not None
    assert ksiegi_rozrachunki.rozrachunek(conn, pierwsza.rozrachunek_id).pozostalo == Decimal("0")
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200").sprawdz()


def test_odmowa_domenowa_jednej_pozycji_nie_przerywa_domkniecia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C196#11: odmowa domenowa przy jednej pozycji (tu: wypływ -1230,00 zł przypisany do faktury sprzedaży, więc
    zapłata nie zdejmuje należności) idzie do pominiętych z powodem. Druga pozycja domyka się normalnie.
    Odmawia dopiero rozliczenie, po dekrecie wpłaty, więc dekret tej pozycji ma się wycofać razem z nim.
    Bez poprawki KsiegiError wychodził z całego domknięcia.
    """
    cfg, conn = spolka
    f_pierwsza = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1")
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=f_pierwsza, termin=_TERMIN
    )
    f_druga = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2")
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=f_druga, termin=_TERMIN
    )
    pozycja_pierwszej = _wstaw_pozycje_wyciagu(conn, faktura_id=f_pierwsza, kwota="-1230.00")
    pozycja_drugiej = _wstaw_pozycje_wyciagu(conn, faktura_id=f_druga, kwota="1230.00")

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy()
    )

    assert [d.pozycja_id for d in wynik.domkniete] == [pozycja_drugiej]
    assert [p.pozycja_id for p in wynik.pominiete] == [pozycja_pierwszej]
    assert "nie zdejmuje długu tego kierunku" in wynik.pominiete[0].powod
    # Dwie faktury (po jednym dekrecie) i jedna wpłata z drugiej pozycji; odmowa nie zostawia dekretu.
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 3
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200").sprawdz()


def test_drugi_przebieg_domkniecia_niczego_nie_powtarza(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Pozycja z rozliczeniem wypada z odczytu `pozycje_wyciagu_bez_
    rozliczenia`, więc powtórzone wywołanie nie księguje wpłaty po raz
    drugi."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)

    pierwszy = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy()
    )
    drugi = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy()
    )
    assert len(pierwszy.domkniete) == 1
    assert drugi.domkniete == () and drugi.pominiete == ()
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 2


# ---------------------------------------------------------------------
# Kompozycja: wystaw -> KSeF -> zadekretuj -> zasil rejestr VAT
# ---------------------------------------------------------------------


_SPRZEDAWCA = Podmiot(
    nip=NIP_TESTOWY,
    nazwa="Testowa sp. z o.o.",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip=_NIP_ODBIORCY,
    nazwa="Gmina Testowa",
    adres_l1="ul. Urzędowa 5",
    adres_l2="00-002 Testowo",
)


def _zbuduj_dane(
    numer: str, *, data_sprzedazy: date = _SPRZEDAZ, data_wystawienia: date = _SPRZEDAZ
) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_sprzedazy,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa testowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="23",
            ),
        ),
    )


def test_kompozycja_wystawia_dekretuje_i_zasila_rejestr_vat(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Lustro `uslugi.faktury.wystaw_i_zaksieguj` dla spółki: w miejscu,
    w którym tamta kompozycja robi wpis KPiR, ta robi DEKRET. Reszta
    drogi — wystawienie, PDF, rejestr VAT — jest ta sama, bo nie zależy
    od formy prawnej. PDF tu nie powstaje: faktura offline bez numeru KSeF
    i bez certyfikatu offline nie ma czym podpisać KODU II.

    Tryb `offline` zamiast `online`, żeby pomiar nie zależał od atrapy
    KSeF: przedmiotem tego testu jest szew między wystawieniem a
    księgami, nie protokół wysyłki (ten ma własne testy)."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )

    wynik = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _zbuduj_dane,
        kontekst=kontekst_testowy("wystawienie FV/2027/1"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="offline",
        # Data 2027: tryb offline z jawnym przypadkiem awaryjnym
        # (niedostępność KSeF, art. 106nh ustawy o VAT).
        offline_przypadek="niedostepnosc",
    )

    zapisy = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    assert [(p.konto_numer, p.strona, p.kwota) for p in zapisy] == [
        (_KONTO_ODBIORCY, "Wn", Decimal("1230.00")),
        ("700", "Ma", Decimal("1000.00")),
        ("221", "Ma", Decimal("230.00")),
    ]
    assert wynik.rozrachunek_id is not None
    assert wynik.rejestr_vat_id > 0
    assert wynik.sciezka_pdf is None
    assert wynik.nie_dokonczono is None

    # Most dokument -> dekret zamknięty tą samą drogą, którą chodzi
    # dopasowanie bankowe.
    conn.row_factory = sqlite3.Row
    dokument = conn.execute(
        "SELECT id FROM dokument WHERE encja_typ = 'faktura_sprzedazy' AND encja_id = ?",
        (wynik.wystawienie.faktura_id,),
    ).fetchone()
    znaleziony = ksiegi_dekretacja.dekret_dokumentu(conn, int(dokument["id"]))
    assert znaleziony is not None and int(znaleziony["id"]) == wynik.dekret_id

    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres.id).sprawdz()


def test_brak_osoby_odpowiedzialnej_odmawia_przed_numerem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#5: brak osoby odpowiedzialnej za księgi na dzień zaksięgowania odmawia PRZED numerem i KSeF.

    Dotąd odmowa przychodziła z wyzwalacza dekretu, czyli po wysłaniu faktury: numer był zużyty, a faktura
    została w rejestrze krajowym bez ksiąg. Osoba obowiązuje od 01.06.2027, sprzedaż 10.03.2027.
    """
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    conn.execute("UPDATE osoba_odpowiedzialna_ksiag SET od = '2027-06-01'")
    conn.commit()

    with pytest.raises(KsiegiError) as blad:
        _wystaw_offline_fv(cfg, conn, numer="FV/2027/1")

    assert blad.value.kod == "ksiegi.osoba_brak"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0, "numer nie zużyty"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_konto_schematu_nieczynne_odmawia_przed_numerem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C196#7: konto schematu, którego nie ma w planie, odmawia PRZED numerem i KSeF.

    Dotąd konto sprawdzał dopiero zapis dekretu, po wysyłce. Konto podstawione 799 (przychód) nie istnieje.
    """
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst_testowy("wystawienie FV/2027/1"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=_TERMIN,
            tryb="offline",
            offline_przypadek="niedostepnosc",
            konta={"przychod": "799"},
        )

    assert blad.value.kod == "ksiegi.konto_nieznane"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0, "numer nie zużyty"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_termin_przed_sprzedaza_odmawia_przed_numerem_i_wysylka(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C196#8: termin płatności wcześniejszy niż data sprzedaży odmawia PRZED numerem i wysyłką.

    Dotąd `otworz_rozrachunek` rzucał `ValueError` dopiero przy dekrecie, czyli po KSeF: faktura została
    w rejestrze krajowym bez dekretu. Liczby: sprzedaż 10.03.2027, termin 01.03.2027, brutto 1230,00 zł.
    """
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst_testowy("wystawienie FV/2027/1"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=date(2027, 3, 1),
            tryb="offline",
            offline_przypadek="niedostepnosc",
        )

    assert blad.value.kod == "ksiegi.termin_przed_sprzedaza"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0, "numer nie zużyty"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_termin_przed_sprzedaza_odmawia_dokonczenia_dekretacji(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C196#8, droga dokończenia: faktura już wysłana, a termin z poleceniem wcześniejszy niż sprzedaż.
    Odmowa KsiegiError przed dekretem; dotychczas `ValueError` z rozrachunku po zapisie."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy("dekretacja FV/2027/1"),
            faktura_id=faktura_id,
            termin=date(2027, 3, 1),
        )

    assert blad.value.kod == "ksiegi.termin_przed_sprzedaza"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_odrzucona_faktura_sprzedazy_nie_jest_dekretowana(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#7: faktura odrzucona przez KSeF nie istnieje w KSeF. Jej dekret dałby przychód, VAT i należność
    bez dokumentu, a po zastępczej podwójnie. Odmowa przed dekretem, bez żadnego zapisu."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    conn.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona' WHERE id = ?", (faktura_id,))
    conn.commit()

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy("dekretacja odrzuconej"),
            faktura_id=faktura_id,
            termin=date(2027, 4, 10),
        )

    assert blad.value.kod == "ksiegi.faktura_nieprzyjeta"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_dokonczenie_zasila_rejestr_gtu_i_tp_zapisane_przy_wystawieniu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C195#12: GTU_12 i TP wybrane przy wystawieniu są zapisane przy fakturze. Dokończenie bez argumentów
    zasila rejestr VAT tymi oznaczeniami, a nie wartościami domyślnymi: GTU_12 = 1, GTU_10 = 0, TP = 1."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    conn.execute("UPDATE faktura_sprzedazy SET gtu = '12', tp = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    monkeypatch.setattr(ksiegi_dokumenty, "eksportuj_po_zmianie", lambda *a, **k: None)
    monkeypatch.setattr(
        "eliczydlo.uslugi.faktury.odswiez_pdf_po_zatwierdzeniu", lambda *a, **k: OdswiezenieWizualizacji()
    )

    wynik = ksiegi_dokumenty.dokoncz_dekretacje(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("dokonczenie dekretacji"), termin=date(2027, 4, 10)
    )

    assert wynik.rejestr_vat_id is not None
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT gtu_12, gtu_10, tp FROM rejestr_vat_sprzedaz WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert (wiersz["gtu_12"], wiersz["gtu_10"], wiersz["tp"]) == (1, 0, 1)


def test_dokonczenie_dekretacji_z_odmowa_pdf_wynikiem_zostaje_niedokonczone(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dekret zapisany, PDF odmówiony wynikiem (zła sekcja, brak certyfikatu). Dokończenie spółki ma to odnotować
    jak wyjątek: `nie_dokonczono` niepuste, więc CLI kończy kodem 1 zamiast „Domknięto”. Bez poprawki pole zostaje
    `None`, bo odmowa wraca tylko w `wizualizacja.powod_odmowy`, a to pole sprawdza tylko wyjątek."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    monkeypatch.setattr(ksiegi_dokumenty, "eksportuj_po_zmianie", lambda *a, **k: None)
    monkeypatch.setattr(
        "eliczydlo.uslugi.faktury.odswiez_pdf_po_zatwierdzeniu",
        lambda *a, **k: OdswiezenieWizualizacji(powod_odmowy="ZDANIE O PDF-ie"),
    )

    # Bez oznaczeń na fakturze program nie zgaduje GTU i TP (odmowa), więc scena podaje je jawnie.
    wynik = ksiegi_dokumenty.dokoncz_dekretacje(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy("dokonczenie dekretacji"),
        termin=date(2027, 4, 10),
        gtu=frozenset(),
        tp=False,
    )

    assert wynik.nie_dokonczono == "ZDANIE O PDF-ie"
    assert wynik.rejestr_vat_id is not None


def test_dokonczenie_z_podanymi_oznaczeniami_zapisuje_je_przy_fakturze_i_zasila_rejestr(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Faktura sprzed migracji 0316 dostaje GTU i TP podane przy dokończeniu: GTU_12 = 1, TP = 1. Oznaczenia
    zostają przy fakturze (kolumny `gtu`, `tp`) i niesie je rejestr VAT, bez wartości domyślnych."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    monkeypatch.setattr(ksiegi_dokumenty, "eksportuj_po_zmianie", lambda *a, **k: None)
    monkeypatch.setattr(
        "eliczydlo.uslugi.faktury.odswiez_pdf_po_zatwierdzeniu", lambda *a, **k: OdswiezenieWizualizacji()
    )

    wynik = ksiegi_dokumenty.dokoncz_dekretacje(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy("dokonczenie dekretacji"),
        termin=date(2027, 4, 10),
        gtu=frozenset({"12"}),
        tp=True,
    )

    assert wynik.rejestr_vat_id is not None
    conn.row_factory = sqlite3.Row
    faktura = conn.execute("SELECT gtu, tp FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    assert (faktura["gtu"], faktura["tp"]) == ("12", 1)
    wiersz = conn.execute(
        "SELECT gtu_12, gtu_10, tp FROM rejestr_vat_sprzedaz WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert (wiersz["gtu_12"], wiersz["gtu_10"], wiersz["tp"]) == (1, 0, 1)


def test_dokonczenie_podane_sprzeczne_z_zapisanymi_odmawia_przed_dekretem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Zapisane przy wystawieniu GTU_12 i TP, a podane bez GTU i bez TP: odmowa kodem `rejestr_vat.oznaczenia_sprzeczne`
    PRZED dekretem. Nic nie zapisane: ani dekret, ani wiersz rejestru, ani zmiana oznaczeń na fakturze."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    conn.execute("UPDATE faktura_sprzedazy SET gtu = '12', tp = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    monkeypatch.setattr(ksiegi_dokumenty, "eksportuj_po_zmianie", lambda *a, **k: None)

    with pytest.raises(VatJpkError) as blad:
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy("dokonczenie dekretacji"),
            termin=date(2027, 4, 10),
            gtu=frozenset(),
            tp=False,
        )

    assert blad.value.kod == "rejestr_vat.oznaczenia_sprzeczne"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 0
    # Kod księgowy zmienia `row_factory` tego połączenia na `sqlite3.Row`, a wiersz Row nie jest równy
    # krotce: porównujemy wartości.
    assert tuple(conn.execute("SELECT gtu, tp FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()) == ("12", 1)


def test_dokonczenie_odmawia_gdy_gtu_i_tp_nie_zapisano_przy_wystawieniu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C195#12: faktura bez zapisanych GTU i TP (sprzed migracji 0316) nie dostaje cichych wartości domyślnych.
    Rejestr VAT nie powstaje, a odmowa pada z kodem rejestru."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    monkeypatch.setattr(ksiegi_dokumenty, "eksportuj_po_zmianie", lambda *a, **k: None)

    with pytest.raises(VatJpkError) as blad:
        ksiegi_dokumenty.dokoncz_dekretacje(
            cfg, conn, faktura_id, kontekst=kontekst_testowy("dokonczenie dekretacji"), termin=date(2027, 4, 10)
        )

    assert blad.value.kod == "rejestr_vat.gtu_nieznane"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 0


def test_zamkniety_okres_spolki_odmawia_przed_numerem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zamknięty okres obrotowy odmawia PRZED rezerwacją numeru i wysyłką (C140#1): po KSeF
    dekret cofałby się razem z rejestrem VAT, a faktura zostałaby w rejestrze krajowym bez ksiąg."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    # Zamknięcie okresu wymaga polityki rachunkowości (program nie wybiera wariantu sprawozdania sam):
    # rekomendacja w całości, uchwalona przed początkiem okresu, jak w `test_ksiegi_zamkniecie`.
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamkniecie"), okres_id=okres.id)

    with pytest.raises(KsiegiError) as exc:
        ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst_testowy("wystawienie FV/2027/1"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=_TERMIN,
            tryb="offline",
            offline_przypadek="niedostepnosc",
        )

    assert exc.value.kod == "ksiegi.okres_zamkniety"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0, "numer nie zużyty"


def test_termin_wczesniejszy_niz_sprzedaz_odmawia_przed_numerem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Sprzedaż 10.03.2027, termin 09.03.2027: program odmawia przed numerem. Bez tej kontroli
    numer był zużyty, a rozrachunek odmówił dopiero po zapisie."""
    cfg, conn = spolka
    with pytest.raises(KsiegiError) as exc:
        ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst_testowy("wystawienie FV/2027/1"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=date(2027, 3, 9),
            tryb="offline",
            offline_przypadek="niedostepnosc",
        )

    assert exc.value.kod == "ksiegi.termin_przed_sprzedaza"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0, "numer nie zużyty"


def test_blad_eksportu_po_zapisie_spolki_wraca_wynikiem(
    spolka: tuple[Konfiguracja, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Eksport księg pada PO zatwierdzeniu dekretu i rejestru VAT: wynik niesie zdanie o niedokończeniu
    i zakaz ponownej wysyłki, a zapisane dekret i rejestr zostają."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )

    def zablokowany(*_a: object, **_kw: object) -> list[Path]:
        raise PermissionError("plik eksportu otwarty w Excelu")

    monkeypatch.setattr(ksiegi_dokumenty, "eksportuj_po_zmianie", zablokowany)
    wynik = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _zbuduj_dane,
        kontekst=kontekst_testowy("wystawienie FV/2027/1"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="offline",
        offline_przypadek="niedostepnosc",
    )

    assert wynik.nie_dokonczono is not None
    assert "PermissionError" in wynik.nie_dokonczono
    assert "NIE WYSTAWIAJ" in wynik.nie_dokonczono
    assert wynik.dekret_id is not None, "dekret zatwierdzony przed eksportem zostaje"
    assert wynik.rejestr_vat_id is not None


def test_kompozycja_zostawia_zrzut_ksiag_w_katalogu_eksportu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Eksport `dane/eksport/` spółki po `faktury wystaw`.

    Do tej pory ta kompozycja jako jedyna droga wystawienia faktury spółki
    NIE wołała `eksportuj_po_zmianie` — uzasadniał to akapit docstringu,
    że tamta funkcja zna wyłącznie tor KPiR. Po paczce to przestało
    być prawdą (`uslugi/eksport.py` rozgałęzia się po `prowadzi_ksiegi_
    handlowe`), a katalog eksportu spółki zostawał pusty: kryterium
    odbioru („`ls dane/eksport/` zawiera dziennik i obroty spółki")
    nie zachodziło na żadnej drodze, którą chodzi właściciel.

    Dowodem są PLIKI NA DYSKU, nie lista zwrócona przez funkcję
    (reguła twarda 3) — kompozycja wyniku eksportu nie zwraca.

    MUTACJA-DOWOD: usunięcie `eksportuj_po_zmianie(cfg, conn, rok)`
    z końca `wystaw_zadekretuj_i_zasil_rejestr` czerwieni ten test na
    asercji `dziennik`, bo katalog eksportu w ogóle nie powstaje."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    katalog = cfg.sciezka("eksport")

    ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _zbuduj_dane,
        kontekst=kontekst_testowy("wystawienie FV/2027/1"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="offline",
        # Data 2027: tryb offline z jawnym przypadkiem awaryjnym
        # (niedostępność KSeF, art. 106nh ustawy o VAT).
        offline_przypadek="niedostepnosc",
    )

    # `is_dir` przed `iterdir`: bez eksportu katalog w ogóle nie
    # powstaje, a `FileNotFoundError` byłby dowodem mniej czytelnym niż
    # pusta lista pod asercją, która mówi, czego brakuje.
    nazwy = sorted(p.name for p in katalog.iterdir()) if katalog.is_dir() else []
    dziennik = [n for n in nazwy if n.startswith("dziennik-") and n.endswith(".csv")]
    obroty = [n for n in nazwy if n.startswith("obroty-salda-")]
    assert dziennik, nazwy
    assert obroty, nazwy
    assert "rejestr-vat-sprzedaz-2027.csv" in nazwy, nazwy

    # Cudzej księgi w katalogu spółki nie ma — gałąź zostaje
    # nienaruszona przez dołożenie wywołania.
    for cudzy in ("kpir-2027.csv", "remanenty.csv", "srodki-trwale.csv", "zamkniecia.csv"):
        assert cudzy not in nazwy, (cudzy, nazwy)


def _wystaw_offline_fv(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    numer: str,
    zastepuje_fakture_id: int | None = None,
) -> ksiegi_dokumenty.WynikWystawieniaIZadekretowania:
    """Faktura offline przez kompozycję spółki, jak w testach kompozycji wyżej."""
    return ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _zbuduj_dane,
        kontekst=kontekst_testowy(f"wystawienie {numer}"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        zastepuje_fakture_id=zastepuje_fakture_id,
    )


def _odrzuc_w_bazie(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Stan po dosyłce, która dostała odmowę: to samo, co zapisuje `ksef.dosylka`."""
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = 'test' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()


def _saldo_ma(conn: sqlite3.Connection, konto: str) -> Decimal:
    """Saldo konta po stronie Ma ze WSZYSTKICH dekretów. Pierwotny dekret stornowany zostaje
    w księdze (`stornuj_czerwonym` nie rusza jego treści), więc liczy się go razem z storno."""
    suma = Decimal("0")
    for (dekret_id,) in conn.execute("SELECT id FROM dekret").fetchall():
        for poz in ksiegi_dziennik.pozycje_dekretu(conn, int(dekret_id)):
            if poz.konto_numer == konto:
                suma += poz.kwota if poz.strona == "Ma" else -poz.kwota
    return suma


def test_zastepcza_spolki_zdejmuje_ujecie_odrzuconej_offline(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura offline odrzucona przez KSeF była już zadekretowana. Zastępcza spółki ma zdjąć
    jej ujęcie storno czerwonym i usunąć wiersz rejestru VAT, zanim zaksięguje siebie.

    MUTACJA-DOWOD: bez `_zdejmij_ujecie_odrzuconej` przychód 700 wyniesie 2000,00 zł,
    a w rejestrze VAT zostaną dwa wiersze."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    odrzucona = _wystaw_offline_fv(cfg, conn, numer="FV/2027/1")
    odrzucona_id = odrzucona.wystawienie.faktura_id
    assert _saldo_ma(conn, "700") == Decimal("1000.00")
    _odrzuc_w_bazie(conn, odrzucona_id)

    zastepcza = _wystaw_offline_fv(
        cfg, conn, numer="FV/2027/2", zastepuje_fakture_id=odrzucona_id
    )

    # Pierwotny dekret stornowany, storno wiąże się z nim, rozrachunek odrzuconej zamknięty.
    assert conn.execute(
        "SELECT status FROM dekret WHERE id = ?", (odrzucona.dekret_id,)
    ).fetchone()[0] == "stornowany"
    assert conn.execute(
        "SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id = ?", (odrzucona.dekret_id,)
    ).fetchone()[0] == 1
    assert ksiegi_rozrachunki.rozrachunek(conn, odrzucona.rozrachunek_id).pozostalo == Decimal("0")

    # Przychód liczy się raz: zastępcza, bo storno zdejmuje pierwotny.
    assert _saldo_ma(conn, "700") == Decimal("1000.00")
    assert zastepcza.wystawienie.faktura_id != odrzucona_id

    # Rejestr VAT: tylko wiersz zastępczej.
    wiersze = conn.execute("SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz").fetchall()
    assert [int(w[0]) for w in wiersze] == [zastepcza.wystawienie.faktura_id]

    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres.id).sprawdz()


def test_zastepcza_spolki_zdejmuje_ujecie_calego_lancucha_odrzuconych(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """F1 offline odrzucona przez dosyłkę, zadekretowana: 1000,00 zl w przychodzie 700. F2 zastępuje F1
    i dostaje odmowę online, więc nie ma dekretu ani wiersza rejestru VAT (symulowane wystawieniem bez
    dekretacji). F3 zastępuje F2 i jest zadekretowana. Dekret F1 musi zostać stornowany, bo inaczej
    przychód 700 wyniesie 2000,00 zł i dwa wiersze w rejestrze VAT.

    MUTACJA-DOWOD: bez przejścia po łańcuchu w `_zdejmij_ujecie_odrzuconej` saldo wyniesie 2000,00 zł."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    pierwsza = _wystaw_offline_fv(cfg, conn, numer="FV/2027/1")
    pierwsza_id = pierwsza.wystawienie.faktura_id
    _odrzuc_w_bazie(conn, pierwsza_id)
    assert _saldo_ma(conn, "700") == Decimal("1000.00")

    druga = faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane,
        rok=2027, nabywca_nip=_NIP_ODBIORCY, tryb="offline", offline_przypadek="niedostepnosc",
        srodowisko="test", zastepuje_fakture_id=pierwsza_id,
    )
    _odrzuc_w_bazie(conn, druga.faktura_id)

    trzecia = _wystaw_offline_fv(cfg, conn, numer="FV/2027/3", zastepuje_fakture_id=druga.faktura_id)

    assert _saldo_ma(conn, "700") == Decimal("1000.00")
    wiersze = conn.execute("SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz").fetchall()
    assert [int(w[0]) for w in wiersze] == [trzecia.wystawienie.faktura_id]


def _przerwana_zastepcza_bez_dekretu(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[int, int]:
    """F1 offline zadekretowana i odrzucona przez dosyłkę: 1000,00 zł w przychodzie 700. F2 zastępuje F1
    i zostaje bez dekretacji (wysyłka przerwana przed księgowaniem), a rozstrzygnięcie próby daje „doszła”,
    więc F2 ma status przyjęta. Zwraca (id F1, id F2)."""
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    pierwsza_id = _wystaw_offline_fv(cfg, conn, numer="FV/2027/1").wystawienie.faktura_id
    _odrzuc_w_bazie(conn, pierwsza_id)
    druga_id = faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane,
        rok=2027, nabywca_nip=_NIP_ODBIORCY, tryb="offline", offline_przypadek="niedostepnosc",
        srodowisko="test", zastepuje_fakture_id=pierwsza_id,
    ).faktura_id
    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (druga_id,))
    conn.commit()
    return pierwsza_id, druga_id


def _sprawdz_ujecie_po_zastepczej(conn: sqlite3.Connection, druga_id: int) -> None:
    """700 = 1000,00 zł (tylko zastępcza), jedno storno dekretu odrzuconej, jeden wiersz rejestru VAT."""
    assert _saldo_ma(conn, "700") == Decimal("1000.00")
    assert conn.execute("SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL").fetchone()[0] == 1
    wiersze = conn.execute("SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz").fetchall()
    assert [int(w[0]) for w in wiersze] == [druga_id]
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres.id).sprawdz()


def test_dokoncz_dekretacje_spolki_zdejmuje_ujecie_odrzuconej(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Dokończenie dekretacji zastępczej w spółce zdejmuje ujęcie odrzuconej, tak jak wystawienie.

    MUTACJA-DOWOD: bez `_zdejmij_ujecie_zastepowanej` w `dokoncz_dekretacje` saldo 700 wyniesie
    2000,00 zł, a rejestr VAT zostanie z dwoma wierszami."""
    cfg, conn = spolka
    _pierwsza_id, druga_id = _przerwana_zastepcza_bez_dekretu(cfg, conn)
    assert _saldo_ma(conn, "700") == Decimal("1000.00")

    ksiegi_dokumenty.dokoncz_dekretacje(
        cfg, conn, druga_id, kontekst=kontekst_testowy("dokonczenie FV/2027/2"), termin=_TERMIN,
    )

    _sprawdz_ujecie_po_zastepczej(conn, druga_id)


def test_zadekretuj_spolki_zdejmuje_ujecie_odrzuconej(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Ręczne „Zadekretuj” zastępczej w spółce (`zadekretuj_fakture_sprzedazy`) zdejmuje ujęcie odrzuconej.
    Ta funkcja pisze tylko dekret, więc zastępcza zostaje na liście niedokończonych z brakiem wiersza VAT,
    a dokończenie go dopisuje. Bez tego sprzedaż zniknęłaby z rejestru bez śladu.

    MUTACJA-DOWOD: bez `_zdejmij_ujecie_zastepowanej` w `zadekretuj_fakture_sprzedazy` saldo 700
    wyniesie 2000,00 zł, a rejestr VAT zostanie z wierszem odrzuconej."""
    cfg, conn = spolka
    _pierwsza_id, druga_id = _przerwana_zastepcza_bez_dekretu(cfg, conn)

    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy("zadekretuj FV/2027/2"), faktura_id=druga_id, termin=_TERMIN,
    )

    assert _saldo_ma(conn, "700") == Decimal("1000.00")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 0
    (brak,) = [f for f in ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) if f.faktura_id == druga_id]
    assert (brak.brak_kpir, brak.brak_rejestru_vat) == (False, True)

    ksiegi_dokumenty.dokoncz_dekretacje(
        cfg, conn, druga_id, kontekst=kontekst_testowy("dokonczenie FV/2027/2"), termin=_TERMIN,
    )

    _sprawdz_ujecie_po_zastepczej(conn, druga_id)


def _przerwana_zastepcza_w_szkicu(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[int, int]:
    """F1 odrzucona i zadekretowana (1000,00 zł). F2 zastępuje F1, wysyłka przerwana, rozstrzygnięcie
    próby „nie doszła”: F2 zostaje szkicem (status 'robocza') z zapisanym wskazaniem na F1. Zwraca (id F1, id F2)."""
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    pierwsza_id = _wystaw_offline_fv(cfg, conn, numer="FV/2027/1").wystawienie.faktura_id
    _odrzuc_w_bazie(conn, pierwsza_id)
    druga_id = faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane,
        rok=2027, nabywca_nip=_NIP_ODBIORCY, tryb="offline", offline_przypadek="niedostepnosc",
        srodowisko="test", zastepuje_fakture_id=pierwsza_id,
    ).faktura_id
    conn.execute("UPDATE faktura_sprzedazy SET status = 'robocza' WHERE id = ?", (druga_id,))
    conn.commit()
    return pierwsza_id, druga_id


def _zastepuje_w_bazie(conn: sqlite3.Connection, faktura_id: int) -> int | None:
    return conn.execute(
        "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()[0]


def test_wznowienie_przerwanej_zastepczej_z_flaga_przechodzi(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Szkic zastępczej wznawiany z `--zastepuje` przechodzi. Wcześniej szkic liczył się jako druga
    zastępcza i odmowa brzmiała „ma już fakturę zastępczą”. Wznowiony szkic dostaje to samo id, a F1 zdejmuje
    się: przychód 700 = 1000,00 zł.

    MUTACJA-DOWOD: bez `id IS NOT ?` w `_sprawdz_zastepowana` wznowienie odmawia „ma już fakturę zastępczą”."""
    cfg, conn = spolka
    pierwsza_id, druga_id = _przerwana_zastepcza_w_szkicu(cfg, conn)

    wznowiona = _wystaw_offline_fv(cfg, conn, numer="FV/2027/2", zastepuje_fakture_id=pierwsza_id)

    assert wznowiona.wystawienie.faktura_id == druga_id
    assert _zastepuje_w_bazie(conn, druga_id) == pierwsza_id
    assert _saldo_ma(conn, "700") == Decimal("1000.00")


def test_wznowienie_bez_flagi_zachowuje_wskazanie_i_zdejmuje_ujecie(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wznowienie bez `--zastepuje` nie kasuje zapisanego wskazania. Wskazanie zostaje, więc ujęcie F1
    zdejmuje się tak samo jak przy fladze: 700 = 1000,00 zł, a nie 2000,00 zł.

    MUTACJA-DOWOD: bez `zastepowana_wystawienia` wskazanie zapisze się jako NULL, F1 zostaje i saldo wynosi 2000,00 zł."""
    cfg, conn = spolka
    pierwsza_id, druga_id = _przerwana_zastepcza_w_szkicu(cfg, conn)

    wznowiona = _wystaw_offline_fv(cfg, conn, numer="FV/2027/2")

    assert wznowiona.wystawienie.faktura_id == druga_id
    assert _zastepuje_w_bazie(conn, druga_id) == pierwsza_id
    assert _saldo_ma(conn, "700") == Decimal("1000.00")


def test_wznowienie_szkicu_z_innym_wskazaniem_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Szkic zastępujący F1 nie wznowi się jako zastępca innej faktury: program nie zgaduje, którą
    sprzedaż szkic zastępuje. Odmowa pada przed numerem, a wskazanie szkicu zostaje.

    MUTACJA-DOWOD: bez `zastepowana_wystawienia` odmowa padnie inaczej (“nie ma faktury”) albo wskazanie
    zostanie nadpisane."""
    cfg, conn = spolka
    pierwsza_id, druga_id = _przerwana_zastepcza_w_szkicu(cfg, conn)
    obca_id = pierwsza_id + 100

    with pytest.raises(FakturyError, match="zastępuje już fakturę"):
        _wystaw_offline_fv(cfg, conn, numer="FV/2027/2", zastepuje_fakture_id=obca_id)

    assert _zastepuje_w_bazie(conn, druga_id) == pierwsza_id


def test_zastepcza_spolki_z_inna_data_po_potwierdzeniu_przenosi_dekret(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Zastępcza spółki z datą 2027-04-02 po potwierdzeniu: storno F1 w marcu (2027-03-10), dekret F2 w kwietniu.
    Saldo 700 to 1000,00 zł, a dekret zastępczej ma datę operacji 2027-04-02.

    MUTACJA-DOWOD: bez `potwierdzono_zmiane_daty` w `wystaw_zadekretuj_i_zasil_rejestr` wywołanie kończy się odmową."""
    from dataclasses import replace

    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    odrzucona = _wystaw_offline_fv(cfg, conn, numer="FV/2027/1")
    odrzucona_id = odrzucona.wystawienie.faktura_id
    _odrzuc_w_bazie(conn, odrzucona_id)

    zastepcza = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg, conn,
        lambda numer: replace(_zbuduj_dane(numer), data_wystawienia=date(2027, 4, 2), data_sprzedazy=date(2027, 4, 2)),
        kontekst=kontekst_testowy("wystawienie FV/2027/2"),
        rok=2027, nabywca_nip=_NIP_ODBIORCY, termin=date(2027, 4, 16),
        tryb="offline", offline_przypadek="niedostepnosc",
        zastepuje_fakture_id=odrzucona_id, potwierdzono_zmiane_daty=True,
    )

    assert _saldo_ma(conn, "700") == Decimal("1000.00")
    data_dekretu = conn.execute(
        "SELECT data_operacji FROM dekret WHERE id = ?", (zastepcza.dekret_id,)
    ).fetchone()[0]
    assert str(data_dekretu)[:10] == "2027-04-02"


def test_zastepcza_spolki_odmawia_przed_numerem_gdy_okres_odrzuconej_zamkniety(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Storno w okresie odrzuconej, a okres zamknięty: odmowa PRZED rezerwacją numeru.

    Bez tej odmowy numer zastępczej poszedłby do KSeF, a storno padłoby dopiero w dekretacji,
    po wysyłce, bez sposobu, żeby ją cofnąć.

    MUTACJA-DOWOD: bez `_sprawdz_zdjecie_ujecia_odrzuconej` zastępcza powstaje, a kod błędu
    jest inny (okres z dekretacji)"""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    odrzucona = _wystaw_offline_fv(cfg, conn, numer="FV/2027/1")
    odrzucona_id = odrzucona.wystawienie.faktura_id
    _odrzuc_w_bazie(conn, odrzucona_id)
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety'")
    conn.commit()

    with pytest.raises(KsiegiError) as blad:
        _wystaw_offline_fv(cfg, conn, numer="FV/2027/2", zastepuje_fakture_id=odrzucona_id)
    assert blad.value.kod == "ksiegi.zastepcza_w_zamknietym_okresie"

    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 1
    assert conn.execute(
        "SELECT status FROM dekret WHERE id = ?", (odrzucona.dekret_id,)
    ).fetchone()[0] == "zatwierdzony"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 1


def test_kompozycja_odmawia_jednoosobowej_dzialalnosci(
    jdg: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Odmowa PRZED wystawieniem: żaden numer faktury nie ma prawa zginąć
    na tym, że ktoś zawołał kompozycję spółki dla JDG."""
    cfg, conn = jdg
    with pytest.raises(KonfiguracjaError):
        ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            _zbuduj_dane,
            kontekst=kontekst_testowy(),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=_TERMIN,
            tryb="offline",
        )
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0


# ---------------------------------------------------------------------
# `prowadzi_ksiegi_handlowe`: brak pola to NIE to samo, co literówka
#
# ---------------------------------------------------------------------


def _config_firmy(tmp_path: Path, *, forma: str | None) -> core_config.Konfiguracja:
    """Najmniejszy config, jaki wczytuje `core.config` — z polem
    `forma_prawna`, bez niego albo z wartością nieznaną.

    Tu ręczna `Konfiguracja` jest na miejscu (inaczej niż w reszcie
    pliku): przedmiotem pomiaru jest ODCZYT SUROWEGO SŁOWNIKA `[firma]`,
    czyli dokładnie to, czego procedura startu nigdy nie wytworzy —
    `zaloz_podmiot` przyjmuje wyłącznie wartości z `FORMY_PRAWNE`.
    """
    linia_formy = "" if forma is None else f'forma_prawna = "{forma}"\n'
    tmp_path.mkdir(parents=True, exist_ok=True)
    plik = tmp_path / "config.toml"
    plik.write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n{linia_formy}'
        "[dzialalnosc]\ndata_rozpoczecia = 2027-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return core_config.wczytaj(sciezka_config=plik)


def test_prowadzi_ksiegi_handlowe_bez_pola_daje_false(tmp_path: Path) -> None:
    """Konfiguracja SPRZED pola `forma_prawna` — czyli podmiot z czasów,
    gdy istniał wyłącznie tor KPiR. Odpowiedź „nie prowadzi ksiąg” jest
    dla niego prawdziwa i musi paść BEZ wyjątku: inaczej okno i CLI
    przestałyby działać każdemu, kto nie tknął config.toml."""
    cfg = _config_firmy(tmp_path, forma=None)

    assert ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg) is False


def test_prowadzi_ksiegi_handlowe_literowka_odmawia(tmp_path: Path) -> None:
    """Wartość spoza `FORMY_PRAWNE` to NIE jest „nie prowadzi ksiąg".

    MUTACJA-DOWOD: powrót do jednej linii `RODZAJ_KSIEGI.get(wartosc) ==
    ...` sprawia, że literówka `sp_zo` cicho daje `False`, czyli spółka
    dostaje ekran i tor KPiR — wpis do księgi, której nie prowadzi. Ten
    test jest jedynym miejscem, które tę różnicę mierzy."""
    cfg = _config_firmy(tmp_path, forma="sp_zo")

    with pytest.raises(KonfiguracjaError, match="sp_zo"):
        ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)


def test_prowadzi_ksiegi_handlowe_zna_obie_znane_formy(tmp_path: Path) -> None:
    """Dwie znane formy prawne dają dwie różne odpowiedzi — bez tego
    poprzedni test spełniłaby funkcja, która odmawia zawsze."""
    assert (
        ksiegi_dokumenty.prowadzi_ksiegi_handlowe(
            _config_firmy(tmp_path / "spolka", forma="sp_zoo")
        )
        is True
    )
    assert (
        ksiegi_dokumenty.prowadzi_ksiegi_handlowe(
            _config_firmy(tmp_path / "jdg", forma="jdg")
        )
        is False
    )


def test_zakup_w_zlotych_ma_date_operacji_z_wykonania(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Usługa wykonana przed wystawieniem faktury należy do okresu wykonania (art. 6 ust. 1 UoR)."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    wykonanie = _SPRZEDAZ - timedelta(days=1)
    conn.execute(
        "UPDATE faktura_zakupu SET data_wykonania = ? WHERE id = ?", (wykonanie.isoformat(), faktura_id)
    )

    wynik = _zadekretuj_zakup_pelny(cfg, conn, faktura_id)

    data_operacji, data_zaksiegowania = conn.execute(
        "SELECT data_operacji, data_zaksiegowania FROM dekret WHERE id = ?", (wynik.dekret_id,)
    ).fetchone()
    assert (data_operacji, data_zaksiegowania) == (wykonanie.isoformat(), _SPRZEDAZ.isoformat())


def _daty_dekretu(conn: sqlite3.Connection, dekret_id: int | None) -> tuple[str, str]:
    wiersz = conn.execute(
        "SELECT data_operacji, data_zaksiegowania FROM dekret WHERE id = ?", (dekret_id,)
    ).fetchone()
    return (wiersz[0], wiersz[1])


def test_dekret_sprzedazy_datuje_operacje_data_sprzedazy(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C300#2: usługa wykonana 31.03.2027, faktura wystawiona 5.04.2027. Operacja należy do okresu, w którym zaszła,
    czyli do marca: `data_operacji` to data sprzedaży. Zaksięgowanie to późniejsza z dat, czyli 5.04.2027.
    Regresja `data_operacji=data_wystawienia` przesuwa przychód do kwietnia i tylko ten test ją widzi."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(
        conn, data_sprzedazy=date(2027, 3, 31), data_wystawienia=date(2027, 4, 5)
    )
    wynik = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=date(2027, 4, 30)
    )
    assert _daty_dekretu(conn, wynik.dekret_id) == ("2027-03-31", "2027-04-05")


def test_kompozycja_sprzedazy_datuje_operacje_data_sprzedazy(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C300#2 dla kompozycji: ta sama reguła na drodze wystawienie -> dekret -> rejestr VAT.
    Dane: sprzedaż 31.03.2027, wystawienie 5.04.2027, dekret ma mieć 2027-03-31 i 2027-04-05."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    wynik = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _zbuduj_dane(
            numer, data_sprzedazy=date(2027, 3, 31), data_wystawienia=date(2027, 4, 5)
        ),
        kontekst=kontekst_testowy("wystawienie FV/2027/1"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=date(2027, 4, 30),
        tryb="offline",
        offline_przypadek="niedostepnosc",
    )
    assert _daty_dekretu(conn, wynik.dekret_id) == ("2027-03-31", "2027-04-05")


def test_zadekretowanego_zakupu_nie_da_sie_pominac(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Dekret nie zmienia `status_ksiegowania`, więc odmowa patrzy na czynny dekret."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    _zadekretuj_zakup_pelny(cfg, conn, faktura_id)

    with pytest.raises(KsefError, match="czynny dekret"):
        uslugi_ksef.pomin_fakture_zakupu(
            cfg, conn, faktura_id, powod="nie księguję", kontekst=kontekst_testowy("pominięcie")
        )
    assert conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 0


def test_zadekretowany_zakup_spolki_nie_wisi_jako_niezaksiegowany(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#4: dekret zakupu spółki zamyka sprawę `zakup_niezaksiegowany`, a storno ją przywraca.

    Dotąd `status_ksiegowania` zostawał `niezaksiegowana` (kolumna należy do KPiR, którego spółka nie
    prowadzi), więc miesiąc nie mógł się zamknąć mimo zadekretowanej faktury. Liczby: netto 1000,00,
    VAT 230,00, brutto 1230,00; przed dekretem faktura jest do zaksięgowania, po dekrecie nie, po storno znowu tak.
    """
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    conn.execute("UPDATE faktura_zakupu SET status_walidacji_xsd = 'ok' WHERE id = ?", (faktura_id,))
    conn.commit()

    assert _wiersz_zakupu(conn, faktura_id).mozna_zaksiegowac is True

    _zadekretuj_zakup_pelny(cfg, conn, faktura_id)
    po_dekrecie = _wiersz_zakupu(conn, faktura_id)
    assert po_dekrecie.mozna_zaksiegowac is False
    assert po_dekrecie.status_ksiegowania == "zaksiegowana"

    _storno_zakupu(cfg, conn, faktura_id)
    assert _wiersz_zakupu(conn, faktura_id).mozna_zaksiegowac is True


def test_pominietego_zakupu_nie_da_sie_zadekretowac(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Kierunek odwrotny do `test_zadekretowanego_zakupu_nie_da_sie_pominac` (C015#4): faktura
    pominięta decyzją „nie księguję” nie dostaje dekretu ani wiersza rejestru VAT. Bez tej odmowy
    trafiłaby do ksiąg i do JPK mimo decyzji, a ekran i CSV mówiłyby „pominięta”."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_id, powod="nie księguję", kontekst=kontekst_testowy("pominięcie")
    )

    with pytest.raises(KsiegiError, match="cofnij-pominiecie") as blad:
        _zadekretuj_zakup_pelny(cfg, conn, faktura_id)

    assert blad.value.kod == "ksiegi.faktura_zakupu_pominieta"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM pominiecie_faktury_zakupu").fetchone()[0] == 1


def _wiersz_zakupu(conn: sqlite3.Connection, faktura_id: int) -> ksef_widok.WierszFakturyZakupu:
    return next(w for w in ksef_widok.faktury_zakupu_roku(conn, 2027) if w.id == faktura_id)


def _zadekretuj_zakup_pelny(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int
) -> ksiegi_dokumenty.WynikDekretacjiZakupu:
    return ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )


def test_dekret_zakupu_odmawia_dla_pominietej_faktury(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#8: faktura pominita `ksef pomin` nie wchodzi do ksiąg także tym torem (`ksiegi dekret zakup`),
    tak jak w KPiR. Netto 1000,00, VAT 230,00, brutto 1230,00. Po odmowie zero dekretów i zero wierszy rejestru VAT.
    Bez poprawki dekret powstaje, więc test jest czerwony."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, faktura_id, powod="duplikat", kontekst=kontekst_testowy("pominiecie")
    )

    with pytest.raises(KsiegiError) as blad:
        _zadekretuj_zakup_pelny(cfg, conn, faktura_id)
    assert blad.value.kod == "ksiegi.faktura_zakupu_pominieta"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


_KONTO_ZALICZEK = "240"
_KONTO_DOSTAWCY_ZAKUP = ksiegi_rozrachunki.numer_analityczny(ksiegi_rozrachunki.KONTO_DOSTAWCY, _NIP_ODBIORCY)


def _sumy_dekretu(conn: sqlite3.Connection, dekret_id: int | None) -> dict[tuple[str, str], int]:
    """Suma groszy po (konto, strona) jednego dekretu."""
    wiersze = conn.execute(
        "SELECT konto_numer, strona, SUM(kwota_grosze) FROM zapis WHERE dekret_id = ? GROUP BY konto_numer, strona",
        (dekret_id,),
    ).fetchall()
    return {(w[0], w[1]): int(w[2]) for w in wiersze}


def _zaliczka_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    odliczenie: Any = "pelne",
    proporcja: Decimal | None = None,
    podstawa_czesciowego: str | None = None,
    nr_ksef: str = "KSEF-1",
    numer: str = "FZ 7/2027",
    netto: str = "1000.00",
    vat: str = "230.00",
    brutto: str = "1230.00",
) -> tuple[int, ksiegi_dokumenty.WynikDekretacjiZakupu]:
    """Faktura zaliczkowa (ZAL) zadekretowana na konto zaliczek 240 (w teście: konto wskazane przez właściciela)."""
    faktura_id = _wstaw_fakture_zakupu(conn, nr_ksef=nr_ksef, numer=numer, netto=netto, vat=vat, brutto=brutto)
    conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'ZAL' WHERE id = ?", (faktura_id,))
    conn.commit()
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zaliczka zakupu"),
        faktura_id=faktura_id,
        konto_kosztu=None,
        konto_zaliczek=_KONTO_ZALICZEK,
        termin=_TERMIN,
        odliczenie=odliczenie,
        proporcja=proporcja,
        srodek_trwaly=False,
        podstawa_czesciowego=podstawa_czesciowego,
    )
    return faktura_id, wynik


def _saldo_konta(conn: sqlite3.Connection, konto: str) -> int:
    """Saldo groszy konta po wszystkich zapisach, Wn minus Ma."""
    saldo = conn.execute(
        "SELECT SUM(CASE strona WHEN 'Wn' THEN kwota_grosze ELSE -kwota_grosze END) FROM zapis WHERE konto_numer = ?",
        (konto,),
    ).fetchone()[0]
    return int(saldo or 0)


def _rozlicz_zaliczke_pelna(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    zal_netto: str = "3000.00",
    zal_vat: str = "690.00",
    zal_brutto: str = "3690.00",
    netto: str = "7000.00",
    vat: str = "1610.00",
    brutto: str = "8610.00",
    odliczenie: Any = "pelne",
    proporcja: Decimal | None = None,
    proporcja_koncowa: Decimal | None = None,
    podstawa_czesciowego: str | None = None,
) -> tuple[int, ksiegi_dokumenty.WynikDekretacjiZakupu, int, ksiegi_dokumenty.WynikDekretacjiZakupu]:
    """Zamówienie 10000,00 + 2300,00 rozliczone zaliczką (domyślnie 3000,00 + 690,00) i fakturą końcową na resztę
    (domyślnie 7000,00 + 1610,00), jak po art. 106f ust. 3 ustawy o VAT."""
    zal_id, wynik_zal = _zaliczka_zakupu(
        cfg,
        conn,
        odliczenie=odliczenie,
        proporcja=proporcja,
        podstawa_czesciowego=podstawa_czesciowego,
        netto=zal_netto,
        vat=zal_vat,
        brutto=zal_brutto,
    )
    fv_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-2", numer="FZ 8/2027", netto=netto, vat=vat, brutto=brutto
    )
    wynik_fv = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("faktura końcowa zakupu"),
        faktura_id=fv_id,
        konto_kosztu="402",
        konto_zaliczek=None,
        zaliczki=(zal_id,),
        termin=_TERMIN,
        odliczenie=odliczenie,
        proporcja=proporcja if proporcja_koncowa is None else proporcja_koncowa,
        srodek_trwaly=False,
        podstawa_czesciowego=podstawa_czesciowego,
    )
    return zal_id, wynik_zal, fv_id, wynik_fv


def test_zaliczka_dostawcy_ksieguje_netto_na_konto_zaliczek(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: faktura zaliczkowa nie idzie w koszt. Netto 1000,00, VAT 230,00, brutto 1230,00, prawo pełne.
    Dekret: Wn 240 1000,00, Wn 222 230,00, Ma dostawca 1230,00. Rejestr VAT: K_42 1000,00, K_43 230,00.
    Bez poprawki ZAL dostaje odmowę (ksiegi.zakup_zaliczkowy_nieobslugiwany), więc test jest czerwony."""
    cfg, conn = spolka
    zal_id, wynik = _zaliczka_zakupu(cfg, conn)
    assert _sumy_dekretu(conn, wynik.dekret_id) == {
        (_KONTO_ZALICZEK, "Wn"): 100000,
        ("222", "Wn"): 23000,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 123000,
    }
    assert conn.execute("SELECT COUNT(*) FROM zapis WHERE konto_numer = '402'").fetchone()[0] == 0
    rejestr = conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (zal_id,)
    ).fetchone()
    assert (Decimal(str(rejestr[0])), Decimal(str(rejestr[1]))) == (Decimal("1000.00"), Decimal("230.00"))
    assert conn.execute(
        "SELECT konto_zaliczek FROM zaliczka_zakupu WHERE faktura_zakupu_id = ?", (zal_id,)
    ).fetchone()[0] == _KONTO_ZALICZEK


def test_zaliczka_dostawcy_bez_konta_zaliczek_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: ZAL bez konta zaliczek odmawia przed dekretem. Program nie zgaduje konta, a plan wzorcowy go nie ma.
    Bez poprawki ZAL dostawał odmowę innym kodem (ksiegi.zakup_zaliczkowy_nieobslugiwany), więc test jest czerwony."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'ZAL' WHERE id = ?", (faktura_id,))
    conn.commit()
    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("zaliczka bez konta"),
            faktura_id=faktura_id,
            konto_kosztu=None,
            konto_zaliczek=None,
            termin=_TERMIN,
            odliczenie="pelne",
            proporcja=None,
            srodek_trwaly=False,
        )
    assert blad.value.kod == "ksiegi.konto_zaliczek_niewskazane"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def _zaliczka_z_ksef_2026(conn: sqlite3.Connection, *, sciezka_xml: Path) -> int:
    """Zaliczka od dostawcy z KSeF bez daty wykonania: wystawiona i przyjęta 25.11.2026, netto 10 000,00 zł,
    VAT 2 300,00 zł, brutto 12 300,00 zł. Plik XML podaje `sciezka_xml`."""
    fv_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-ZAL-2026", numer="FZ 1/2026", netto="10000.00", vat="2300.00", brutto="12300.00"
    )
    conn.execute(
        "UPDATE faktura_zakupu SET rodzaj_faktury = 'ZAL', data_wystawienia = '2026-11-25', "
        "data_przyjecia_ksef = '2026-11-25', data_nadania_numeru = '2026-11-25', data_wykonania = NULL, "
        "sciezka_xml = ? WHERE id = ?",
        (str(sciezka_xml), fv_id),
    )
    conn.commit()
    return fv_id


def test_zaliczka_z_p6_w_grudniu_liczy_okres_vat_z_wykonania(
    spolka_2026: tuple[Konfiguracja, sqlite3.Connection], tmp_path: Path
) -> None:
    """Zaliczka z KSeF z P_6 = 10.12.2026, wpływ 25.11.2026. Okres VAT to max(wpływ, wykonanie) = grudzień 2026.
    Data wykonania utrwala się PRZED dekretem, więc rejestr dostaje 2026-12, a kolumna daty 2026-12-10. Bez poprawki
    dekret zapisuje zakup, `utrwal` już nic nie robi, a okres liczy się z wystawienia: listopad. Test jest czerwony."""
    cfg, conn = spolka_2026
    fv_id = _zaliczka_z_ksef_2026(conn, sciezka_xml=_plik_p6(tmp_path, "2026-12-10"))

    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zaliczka z KSeF"),
        faktura_id=fv_id,
        konto_kosztu=None,
        konto_zaliczek=_KONTO_ZALICZEK,
        termin=date(2026, 12, 24),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )

    assert wynik.dekret_id is not None
    assert conn.execute("SELECT data_wykonania FROM faktura_zakupu WHERE id = ?", (fv_id,)).fetchone()[0] == "2026-12-10"
    assert conn.execute(
        "SELECT okres FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fv_id,)
    ).fetchone()[0] == "2026-12"


def test_zaliczka_bez_daty_wykonania_po_wycofaniu_dostaje_okres_z_p6(
    spolka_2026: tuple[Konfiguracja, sqlite3.Connection], tmp_path: Path
) -> None:
    """Zaliczka wystawiona 25.11.2026 z P_6 = 10.12.2026. Stan sprzed wydania: wiersz rejestru ma okres
    z daty wystawienia (2026-11), a `data_wykonania` jest pusta. Droga naprawy: storno dekretu, `ksiegi dekret wycofaj-vat`,
    ponowne zadekretowanie. Zadekretowanie utrwala datę z P_6 przed zapisem wiersza, więc okres wiersza to 2026-12."""
    cfg, conn = spolka_2026
    fv_id = _zaliczka_z_ksef_2026(conn, sciezka_xml=_plik_p6(tmp_path, "2026-12-10"))

    pierwszy = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zaliczka przed wydaniem"),
        faktura_id=fv_id,
        konto_kosztu=None,
        konto_zaliczek=_KONTO_ZALICZEK,
        termin=date(2026, 12, 24),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )
    conn.execute("UPDATE faktura_zakupu SET data_wykonania = NULL WHERE id = ?", (fv_id,))
    conn.execute("UPDATE rejestr_vat_zakup SET okres = '2026-11' WHERE faktura_zakupu_id = ?", (fv_id,))
    conn.commit()
    assert conn.execute("SELECT okres FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fv_id,)).fetchone()[0] == "2026-11"

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("korekta zaliczki"),
        dekret_id=pierwszy.dekret_id,
        data_zaksiegowania=date(2026, 12, 28),
        opis="Storno zaliczki FZ 1/2026",
    )
    _wycofaj_vat(cfg, conn, pierwszy.dekret_id)
    assert _wiersze_vat(conn, fv_id) == 0

    ponowny = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zaliczka po wycofaniu"),
        faktura_id=fv_id,
        konto_kosztu=None,
        konto_zaliczek=_KONTO_ZALICZEK,
        termin=date(2026, 12, 24),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )

    assert ponowny.dekret_id != pierwszy.dekret_id
    assert conn.execute("SELECT data_wykonania FROM faktura_zakupu WHERE id = ?", (fv_id,)).fetchone()[0] == "2026-12-10"
    assert conn.execute("SELECT okres FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fv_id,)).fetchone()[0] == "2026-12"
    assert _wiersze_vat(conn, fv_id) == 1


def test_zaliczka_z_prawem_bez_pliku_xml_odmawia_bez_dekretu_rejestru_i_daty(
    spolka_2026: tuple[Konfiguracja, sqlite3.Connection], tmp_path: Path
) -> None:
    """Ta sama zaliczka z prawem do odliczenia bez pliku XML: nie ma daty wykonania, więc odmowa przed dekretem.
    Po odmowie w bazie nie ma ani dekretu, ani wiersza rejestru VAT, ani daty wykonania."""
    cfg, conn = spolka_2026
    fv_id = _zaliczka_z_ksef_2026(conn, sciezka_xml=tmp_path / "zniknal.xml")

    with pytest.raises(VatJpkError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("zaliczka bez XML"),
            faktura_id=fv_id,
            konto_kosztu=None,
            konto_zaliczek=_KONTO_ZALICZEK,
            termin=date(2026, 12, 24),
            odliczenie="pelne",
            proporcja=None,
            srodek_trwaly=False,
        )
    assert blad.value.kod == "faktury.zakup_bez_xml"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0
    assert conn.execute("SELECT data_wykonania FROM faktura_zakupu WHERE id = ?", (fv_id,)).fetchone()[0] is None


def test_zaliczka_z_prawem_brak_bez_pliku_xml_przechodzi_bez_daty_wykonania(
    spolka_2026: tuple[Konfiguracja, sqlite3.Connection], tmp_path: Path
) -> None:
    """Zaliczka z KSeF z prawem `brak` bez pliku XML. Wiersz bez prawa do odliczenia nie wchodzi do JPK, więc brak pliku
    nie zatrzymuje dekretu: dekret powstaje, a data wykonania zostaje pusta, bo z XML nie ma czego odczytać. Odmowa przy
    prawie `pelne` to osobny test wyżej, bo tam plik jest potrzebny."""
    cfg, conn = spolka_2026
    fv_id = _zaliczka_z_ksef_2026(conn, sciezka_xml=tmp_path / "zniknal.xml")

    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zaliczka bez XML przy prawie brak"),
        faktura_id=fv_id,
        konto_kosztu=None,
        konto_zaliczek=_KONTO_ZALICZEK,
        termin=date(2026, 12, 24),
        odliczenie="brak",
        proporcja=None,
        srodek_trwaly=False,
    )

    assert wynik.dekret_id is not None
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1
    assert conn.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fv_id,)).fetchone()[0] == "brak"
    assert conn.execute("SELECT data_wykonania FROM faktura_zakupu WHERE id = ?", (fv_id,)).fetchone()[0] is None


def test_korekta_zaliczki_dostawcy_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: korekta zaliczki (KOR_ZAL) zmienia saldo zaliczki, którego program jeszcze nie zdejmuje, więc
    odmawia kodem ksiegi.zakup_korekta_zaliczki_nieobslugiwana. Zero dekretów i wierszy rejestru.
    Bez poprawki KOR_ZAL dostawał odmowę innym kodem, więc test jest czerwony."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR_ZAL' WHERE id = ?", (faktura_id,))
    # Dowód z KSeF jest powiązany z fakturą, więc nie ma go na liście `dokumenty lezace`. Komunikat ma podać jego id.
    dokument_id = conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, sciezka, zrodlo, encja_typ, encja_id) "
        "VALUES ('faktura_zakupu', 'KOR/ZAL/1', '1122003017', '20_BIEZACE/KOR_ZAL_1.xml', 'ksef', 'faktura_zakupu', ?)",
        (faktura_id,),
    ).lastrowid
    conn.commit()
    with pytest.raises(KsiegiError) as blad:
        _zadekretuj_zakup_pelny(cfg, conn, faktura_id)
    assert blad.value.kod == "ksiegi.zakup_korekta_zaliczki_nieobslugiwana"
    assert f"w rejestrze dokumentów: {dokument_id} (numer KOR/ZAL/1)" in str(blad.value)
    assert "dokumenty lezace" not in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_faktura_koncowa_rozlicza_zaliczke_dostawcy(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: zaliczka 3000,00 + 690,00, faktura końcowa na resztę 7000,00 + 1610,00 (art. 106f ust. 3 ustawy o VAT).
    Dekret końcowej: Wn 402 7000,00, Wn 222 1610,00, Ma dostawca 8610,00. Rozliczenie zaliczki: Wn 402 3000,00,
    Ma 240 3000,00, bez 201 i bez odwrócenia 222. Koszt łącznie 10000,00, 222 łącznie 2300,00, konto zaliczek 0,00.
    Rozrachunek zaliczki otwarty na 3690,00 (niezapłacona), końcowej na 8610,00. Rejestr VAT: zaliczka 3000,00 / 690,00,
    końcowa 7000,00 / 1610,00. Bez poprawki końcowa odejmowała zaliczkę, więc kwoty i saldo 240 nie zgadzają się."""
    cfg, conn = spolka
    zal_id, wynik_zal, fv_id, wynik_fv = _rozlicz_zaliczke_pelna(cfg, conn)
    assert _sumy_dekretu(conn, wynik_fv.dekret_id) == {
        ("402", "Wn"): 700000,
        ("222", "Wn"): 161000,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 861000,
    }
    rozliczenie = conn.execute(
        "SELECT dekret_rozliczenia_id, rozliczona_przez_faktura_id FROM zaliczka_zakupu WHERE faktura_zakupu_id = ?",
        (zal_id,),
    ).fetchone()
    assert rozliczenie[1] == fv_id
    assert _sumy_dekretu(conn, rozliczenie[0]) == {
        ("402", "Wn"): 300000,
        (_KONTO_ZALICZEK, "Ma"): 300000,
    }
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik_zal.rozrachunek_id).pozostalo == Decimal("3690.00")
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik_fv.rozrachunek_id).pozostalo == Decimal("8610.00")
    assert _saldo_konta(conn, "402") == 1000000
    assert _saldo_konta(conn, "222") == 230000
    assert _saldo_konta(conn, _KONTO_ZALICZEK) == 0
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="210").sprawdz()
    zal_rej = conn.execute("SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (zal_id,)).fetchone()
    fv_rej = conn.execute("SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fv_id,)).fetchone()
    assert (Decimal(str(zal_rej[0])), Decimal(str(zal_rej[1]))) == (Decimal("3000.00"), Decimal("690.00"))
    assert (Decimal(str(fv_rej[0])), Decimal(str(fv_rej[1]))) == (Decimal("7000.00"), Decimal("1610.00"))


def test_zaliczka_z_czesciowym_odliczeniem_zgadza_222_z_rejestrem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: prawo częściowe, proporcja 0,5, zamówienie 10000,00 + 2300,00. Zaliczka 3000,00 + 690,00: nieodliczone
    345,00, odliczone 345,00. Końcowa 7000,00 + 1610,00: nieodliczone 805,00, odliczone 805,00. Dekret zaliczki: Wn 240 3345,00,
    Wn 222 345,00, Ma dostawca 3690,00. Dekret końcowej: Wn 402 7805,00, Wn 222 805,00, Ma dostawca 8610,00. Rozliczenie:
    Wn 402 3345,00, Ma 240 3345,00. Rejestr: K_43 345,00 i 805,00. Saldo 222 równa się sumie K_43, czyli 1150,00.
    Bez poprawki końcowa odejmowała zaliczkę i saldo 222 nie zgadzało się z rejestrem, więc test jest czerwony."""
    cfg, conn = spolka
    zal_id, wynik_zal, fv_id, wynik_fv = _rozlicz_zaliczke_pelna(
        cfg, conn, odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )
    assert _sumy_dekretu(conn, wynik_zal.dekret_id) == {
        (_KONTO_ZALICZEK, "Wn"): 334500,
        ("222", "Wn"): 34500,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 369000,
    }
    assert _sumy_dekretu(conn, wynik_fv.dekret_id) == {
        ("402", "Wn"): 780500,
        ("222", "Wn"): 80500,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 861000,
    }
    k43 = [
        conn.execute("SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (i,)).fetchone()[0]
        for i in (zal_id, fv_id)
    ]
    assert [Decimal(str(x)) for x in k43] == [Decimal("345.00"), Decimal("805.00")]
    # Saldo 222 po wszystkich dekretach, czyli Wn minus Ma, musi zgadzać się z sumą K_43 z rejestru.
    assert _saldo_konta(conn, "222") == 115000
    assert _saldo_konta(conn, "402") == 1115000
    assert _saldo_konta(conn, _KONTO_ZALICZEK) == 0
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="210").sprawdz()


def test_zaliczka_7000_i_koncowa_3000_ksieguje_te_same_konta(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: ta sama para kwot zamieniona: zaliczka 7000,00 + 1610,00, końcowa 3000,00 + 690,00. Koszt łącznie
    10000,00, 222 łącznie 2300,00, konto zaliczek 0,00. Końcowa niesie 3690,00, zaliczka 8610,00 pozostaje do zapłaty.
    Bez poprawki końcowa odmawiała (zaliczki większe od faktury), więc test jest czerwony."""
    cfg, conn = spolka
    zal_id, wynik_zal, fv_id, wynik_fv = _rozlicz_zaliczke_pelna(
        cfg,
        conn,
        zal_netto="7000.00",
        zal_vat="1610.00",
        zal_brutto="8610.00",
        netto="3000.00",
        vat="690.00",
        brutto="3690.00",
    )
    assert _sumy_dekretu(conn, wynik_fv.dekret_id) == {
        ("402", "Wn"): 300000,
        ("222", "Wn"): 69000,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 369000,
    }
    assert _saldo_konta(conn, "402") == 1000000
    assert _saldo_konta(conn, "222") == 230000
    assert _saldo_konta(conn, _KONTO_ZALICZEK) == 0
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik_zal.rozrachunek_id).pozostalo == Decimal("8610.00")
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik_fv.rozrachunek_id).pozostalo == Decimal("3690.00")
    zal_rej = conn.execute("SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (zal_id,)).fetchone()
    fv_rej = conn.execute("SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fv_id,)).fetchone()
    assert (Decimal(str(zal_rej[0])), Decimal(str(zal_rej[1]))) == (Decimal("7000.00"), Decimal("1610.00"))
    assert (Decimal(str(fv_rej[0])), Decimal(str(fv_rej[1]))) == (Decimal("3000.00"), Decimal("690.00"))
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="210").sprawdz()


def test_zaplata_zaliczki_zamyka_jej_rozrachunek_a_koncowa_zostaje_do_zaplaty(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: po fakturze końcowej rozrachunek zaliczki nadal wynosi 3690,00, bo rozliczenie go nie zdejmuje.
    Zapłata zaliczki zamyka go do zera, a końcowa 8610,00 zostaje do zapłaty, więc łączny dług to 8610,00.
    Bez poprawki rozliczenie zdejmowało rozrachunek zaliczki już w fakturze końcowej, więc test jest czerwony."""
    cfg, conn = spolka
    _zal_id, wynik_zal, _fv_id, wynik_fv = _rozlicz_zaliczke_pelna(cfg, conn)
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik_zal.rozrachunek_id).pozostalo == Decimal("3690.00")
    zaplata = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("zaplata_dostawcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(
            netto=Decimal("3000.00"), vat=Decimal("690.00"), brutto=Decimal("3690.00"), vat_panstwa=Decimal("0.00")
        ),
        data_operacji=_ZAPLATA,
        data_zaksiegowania=_ZAPLATA,
        opis="Zapłata zaliczki ZAL",
        nip=_NIP_ODBIORCY,
    )
    zapis_zaplaty = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
        (zaplata.dekret_id, _KONTO_DOSTAWCY_ZAKUP),
    ).fetchone()[0]
    ksiegi_rozrachunki.rozlicz(conn, rozrachunek_id=wynik_zal.rozrachunek_id, zapis_id=zapis_zaplaty, kwota=None)
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik_zal.rozrachunek_id).rozliczony
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik_fv.rozrachunek_id).pozostalo == Decimal("8610.00")
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="210").sprawdz()


def test_zaliczka_i_koncowa_z_roznymi_proporcjami_licza_sie_swoimi(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: zaliczka w proporcji 0,5, końcowa w 0,8 (art. 90 ust. 4 ustawy o VAT: proporcja zmienia się co rok).
    Zaliczka: VAT 690,00, nieodliczone 345,00, odliczone 345,00. Końcowa: VAT 1610,00, odliczone 1288,00 (1610 x 0,8),
    nieodliczone 322,00. Dekret zaliczki: Wn 240 3345,00, Wn 222 345,00, Ma dostawca 3690,00. Dekret końcowej:
    Wn 402 7322,00, Wn 222 1288,00, Ma dostawca 8610,00. Rozliczenie: Wn 402 3345,00, Ma 240 3345,00. Koszt łącznie
    10667,00 (10000 + 345 + 322), 222 łącznie 1633,00 (345 + 1288), saldo 240 0,00. Rejestr K_43: 345,00 i 1288,00.
    Bez poprawki odmowa „innego prawa do odliczenia”, więc test jest czerwony."""
    cfg, conn = spolka
    zal_id, wynik_zal, fv_id, wynik_fv = _rozlicz_zaliczke_pelna(
        cfg,
        conn,
        odliczenie="czesciowe",
        proporcja=Decimal("0.5"),
        proporcja_koncowa=Decimal("0.8"),
        podstawa_czesciowego="art90",
    )
    assert _sumy_dekretu(conn, wynik_zal.dekret_id) == {
        (_KONTO_ZALICZEK, "Wn"): 334500,
        ("222", "Wn"): 34500,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 369000,
    }
    assert _sumy_dekretu(conn, wynik_fv.dekret_id) == {
        ("402", "Wn"): 732200,
        ("222", "Wn"): 128800,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 861000,
    }
    assert _saldo_konta(conn, "402") == 1066700
    assert _saldo_konta(conn, "222") == 163300
    assert _saldo_konta(conn, _KONTO_ZALICZEK) == 0
    k43 = [
        conn.execute("SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (i,)).fetchone()[0]
        for i in (zal_id, fv_id)
    ]
    assert [Decimal(str(x)) for x in k43] == [Decimal("345.00"), Decimal("1288.00")]
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="210").sprawdz()


def test_zaliczka_i_koncowa_bez_odliczenia_daja_koszt_12300_bez_222(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: VAT niepodlegający odliczeniu (prawo `brak`). Zaliczka 3000,00 + 690,00 i końcowa 7000,00 + 1610,00:
    cały VAT jest ceną nabycia. Zaliczka: Wn 240 3690,00, Ma dostawca 3690,00. Końcowa: Wn 402 8610,00, Ma dostawca 8610,00.
    Rozliczenie: Wn 402 3690,00, Ma 240 3690,00. Koszt łącznie 12300,00 (10000 + 2300), 222 zero, saldo konta zaliczek 0,00.
    Bez poprawki odmowa albo VAT poza kosztem, więc test jest czerwony."""
    cfg, conn = spolka
    _zal_id, wynik_zal, _fv_id, wynik_fv = _rozlicz_zaliczke_pelna(cfg, conn, odliczenie="brak")
    assert _sumy_dekretu(conn, wynik_zal.dekret_id) == {
        (_KONTO_ZALICZEK, "Wn"): 369000,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 369000,
    }
    assert _sumy_dekretu(conn, wynik_fv.dekret_id) == {
        ("402", "Wn"): 861000,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 861000,
    }
    assert _saldo_konta(conn, "402") == 1230000
    assert _saldo_konta(conn, "222") == 0
    assert _saldo_konta(conn, _KONTO_ZALICZEK) == 0
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="210").sprawdz()


def test_powtorzona_zaliczka_na_liscie_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: `--zaliczka 5 --zaliczka 5` rozliczałoby tę samą zaliczkę dwa razy: konto zaliczek zeszłoby poniżej zera,
    a VAT z 222 zostanął odjęty dwukrotnie. Zaliczka 3000,00 + 690,00, końcowa 7000,00 + 1610,00 podana dwa razy:
    odmowa przed zapisem, zero nowych dekretów i wierszy rejestru. Bez poprawki dekrety by powstały, więc test jest czerwony."""
    cfg, conn = spolka
    zal_id, _wynik_zal = _zaliczka_zakupu(cfg, conn, netto="3000.00", vat="690.00", brutto="3690.00")
    fv_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-2", numer="FZ 8/2027", netto="7000.00", vat="1610.00", brutto="8610.00"
    )
    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("powtórzona zaliczka"),
            faktura_id=fv_id,
            konto_kosztu="402",
            konto_zaliczek=None,
            zaliczki=(zal_id, zal_id),
            termin=_TERMIN,
            odliczenie="pelne",
            proporcja=None,
            srodek_trwaly=False,
        )
    assert blad.value.kod == "ksiegi.zaliczka_powtorzona"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 1


def test_zwykla_faktura_z_decyzja_nie_rozlicza_ksieguje_sie_a_zaliczka_zostaje_otwarta(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: dostawca ma otwartą zaliczkę 1230,00 brutto, a zwykła faktura 615,00 brutto (500,00 + 115,00) dotyczy
    innej dostawy. Z decyzją „nie rozlicza zaliczek” dekret powstaje: Wn 402 500,00, Wn 222 115,00, Ma dostawca 615,00.
    Zaliczka zostaje otwarta: rozrachunek 1230,00 i żadnego wiersza rozliczenia. Bez poprawki odmowa
    ksiegi.zaliczka_nierozliczona_niewskazana, więc test jest czerwony."""
    cfg, conn = spolka
    zal_id, wynik_zal = _zaliczka_zakupu(cfg, conn)
    fv_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-3", numer="FZ 9/2027", netto="500.00", vat="115.00", brutto="615.00"
    )
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zwykła faktura z decyzją"),
        faktura_id=fv_id,
        konto_kosztu="402",
        konto_zaliczek=None,
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        nie_rozlicza_zaliczek=True,
    )
    assert _sumy_dekretu(conn, wynik.dekret_id) == {
        ("402", "Wn"): 50000,
        ("222", "Wn"): 11500,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 61500,
    }
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik_zal.rozrachunek_id).pozostalo == Decimal("1230.00")
    assert conn.execute(
        "SELECT rozliczona_przez_faktura_id FROM zaliczka_zakupu WHERE faktura_zakupu_id = ?", (zal_id,)
    ).fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 2


def test_decyzja_nie_rozlicza_razem_z_zaliczka_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: decyzja „nie rozlicza” i wskazana zaliczka się wykluczają, więc odmowa przed zapisem: zero nowych
    dekretów i wierszy rejestru. Bez nowej odmowy kod by się nie zgadzał, więc test jest czerwony."""
    cfg, conn = spolka
    zal_id, _wynik_zal = _zaliczka_zakupu(cfg, conn)
    fv_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-2", numer="FZ 8/2027", netto="1500.00", vat="345.00", brutto="1845.00"
    )
    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("decyzja razem z zaliczką"),
            faktura_id=fv_id,
            konto_kosztu="402",
            konto_zaliczek=None,
            zaliczki=(zal_id,),
            nie_rozlicza_zaliczek=True,
            termin=_TERMIN,
            odliczenie="pelne",
            proporcja=None,
            srodek_trwaly=False,
        )
    assert blad.value.kod == "ksiegi.zaliczka_decyzja_sprzeczna"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 1


def test_reczny_dekret_korekty_odmawia_zamiast_sprzedazy_na_pelne_kwoty(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Korekta (seria FK) niesie storno pierwotnej. Ręczne „Zadekretuj” nie odtwarza storna, więc zamiast sprzedaży
    krajowej na pełne kwoty korekty odmawia kodem ksiegi.korekta_bez_storna_w_torze i nic nie zapisuje.
    Bez poprawki dekret powstaje, więc test jest czerwony."""
    cfg, conn = spolka
    pierwotna_id = _wstaw_fakture_sprzedazy(conn)
    # FV/2027/1 zajmuje pierwotna (UNIQUE seria, rok, nr_w_roku), więc korekta wchodzi jako FV/2027/2,
    # a UPDATE nadaje jej seryjny numer FK/2027/1.
    korekta_id = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2")
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', numer = 'FK/2027/1', nr_w_roku = 1, "
        "koryguje_fakture_id = ?, typ_korekty = 1 WHERE id = ?",
        (pierwotna_id, korekta_id),
    )
    conn.commit()
    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy("korekta bez storna"),
            faktura_id=korekta_id,
            termin=_TERMIN,
        )
    assert blad.value.kod == "ksiegi.korekta_bez_storna_w_torze"
    assert "faktury dokoncz-ksiegowanie" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def test_faktura_oss_zadekretowana_recznie_niesie_vat_panstwa_na_220(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura OSS: netto 100,00, VAT 0,00, brutto 123,00. Brutto = netto + vat + VAT państwa, więc VAT państwa
    konsumenta to 23,00 (konto 220, rozrachunki publicznoprawne, nie 225 ZUS). Ręczne „Zadekretuj” ma go przekazać do
    dekretu: Wn 200 123,00, Ma 700 100,00, Ma 220 23,00. Bez poprawki dekret nie zgadza się z brutto i odmawia, więc test jest czerwony."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn, netto="100.00", vat="0.00", brutto="123.00")
    wynik = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy("OSS"), faktura_id=faktura_id, termin=_TERMIN
    )
    assert _sumy_dekretu(conn, wynik.dekret_id) == {
        (_KONTO_ODBIORCY, "Wn"): 12300,
        ("700", "Ma"): 10000,
        ("220", "Ma"): 2300,
    }


def test_dzien_wykonania_w_zamknietym_okresie_odmawia_a_decyzja_ksieguje_data_wystawienia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: faktura w złotych wykonana 20.12.2027 (okres 2027 zamknięty), wystawiona 05.01.2028 (okres 2028 otwarty).
    Bez decyzji odmowa kodem ksiegi.okres_wykonania_zamkniety i zero dekretów. Z decyzją `w_biezacym_okresie` dekret
    idzie datą wystawienia 05.01.2028: Wn 402 1000,00, Wn 222 230,00, Ma dostawca 1230,00. Bez poprawki dekret wychodzi
    na dacie wykonania (albo odmawia innym kodem), więc test jest czerwony."""
    cfg, conn = spolka
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamkniecie"), okres_id=okres.id)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres 2028"), nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31)
    )
    fv_id = _wstaw_fakture_zakupu(conn)
    conn.execute(
        "UPDATE faktura_zakupu SET data_wystawienia = ?, data_wykonania = ? WHERE id = ?",
        ("2028-01-05", "2027-12-20", fv_id),
    )
    conn.commit()
    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("dzień wykonania bez decyzji"),
            faktura_id=fv_id,
            konto_kosztu="402",
            konto_zaliczek=None,
            termin=date(2028, 2, 10),
            odliczenie="pelne",
            proporcja=None,
            srodek_trwaly=False,
        )
    assert blad.value.kod == "ksiegi.okres_wykonania_zamkniety"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dzień wykonania z decyzją"),
        faktura_id=fv_id,
        konto_kosztu="402",
        konto_zaliczek=None,
        termin=date(2028, 2, 10),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        w_biezacym_okresie=True,
    )
    assert conn.execute("SELECT data_operacji FROM dekret WHERE id = ?", (wynik.dekret_id,)).fetchone()[0] == "2028-01-05"
    assert _sumy_dekretu(conn, wynik.dekret_id) == {
        ("402", "Wn"): 100000,
        ("222", "Wn"): 23000,
        (_KONTO_DOSTAWCY_ZAKUP, "Ma"): 123000,
    }


def test_faktura_koncowa_bez_wskazania_zaliczki_odmawia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: dostawca ma nierozliczoną zaliczkę 1230,00 brutto. Faktura końcowa 1845,00 bez jej wskazania
    nie zdjęłaby zaliczki z konta zaliczek, więc odmawia kodem ksiegi.zaliczka_nierozliczona_niewskazana. Zero nowych
    dekretów. Bez poprawki dekret powstaje, więc test jest czerwony."""
    cfg, conn = spolka
    _zaliczka_zakupu(cfg, conn)
    fv_id = _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-2", numer="FZ 8/2027", netto="1500.00", vat="345.00", brutto="1845.00")
    with pytest.raises(KsiegiError) as blad:
        _zadekretuj_zakup_pelny(cfg, conn, fv_id)
    assert blad.value.kod == "ksiegi.zaliczka_nierozliczona_niewskazana"
    assert "--zaliczka" in str(blad.value)
    assert "--nie-rozlicza-zaliczek" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1


def _status_dekretu(conn: sqlite3.Connection, dekret_id: int) -> str:
    return str(conn.execute("SELECT status FROM dekret WHERE id = ?", (dekret_id,)).fetchone()[0])


def test_storno_zaliczki_i_jej_rozliczenia_odmawia_ze_wskazaniem_faktury_koncowej(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: storno dekretu zaliczki rozliczonej albo dekretu rozliczenia odmawia przed zapisem kodem
    ksiegi.zaliczka_storno_odmowa i wskazuje storno faktury końcowej, które cofa rozliczenie w jednej transakcji.
    Nic nie zapisuje: zostają trzy dekrety i zaliczka rozliczona. Bez wskazania storno zaliczki zdjąłoby dekret bez
    cofnięcia rozliczenia, a użytkownik nie wiedziałby, co zrobić."""
    cfg, conn = spolka
    zal_id, wynik_zal, _fv_id, wynik_fv = _rozlicz_zaliczke_pelna(cfg, conn)
    rozliczenie_id = conn.execute(
        "SELECT dekret_rozliczenia_id FROM zaliczka_zakupu WHERE faktura_zakupu_id = ?", (zal_id,)
    ).fetchone()[0]
    for dekret_id in (wynik_zal.dekret_id, rozliczenie_id):
        with pytest.raises(KsiegiError) as blad:
            uslugi_ksiegi.stornuj_dekret(
                conn,
                kontekst=kontekst_testowy("korekta"),
                dekret_id=dekret_id,
                data_zaksiegowania=_SPRZEDAZ,
                opis="test storna zaliczki",
            )
        assert blad.value.kod == "ksiegi.zaliczka_storno_odmowa"
        assert f"faktury końcowej {wynik_fv.dekret_id}" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 3
    assert conn.execute(
        "SELECT rozliczona_przez_faktura_id FROM zaliczka_zakupu WHERE faktura_zakupu_id = ?", (zal_id,)
    ).fetchone()[0] is not None


def test_storno_faktury_koncowej_zwalnia_zaliczke_i_pozwala_zadekretowac_ponownie(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: storno dekretu faktury końcowej cofa rozliczenie zaliczki i stornuje dekrety rozliczeń w jednej
    transakcji. Zaliczka wraca do otwartych (trzy kolumny zerowe), a faktura końcowa daje się zadekretować ponownie
    z tą samą zaliczką. Kwoty jak w helperze: zaliczka 3000,00 + 690,00, końcowa 7000,00 + 1610,00. Bez poprawki
    storno odmawia, więc test jest czerwony."""
    cfg, conn = spolka
    zal_id, wynik_zal, fv_id, wynik_fv = _rozlicz_zaliczke_pelna(cfg, conn)
    rozliczenie_id = conn.execute(
        "SELECT dekret_rozliczenia_id FROM zaliczka_zakupu WHERE faktura_zakupu_id = ?", (zal_id,)
    ).fetchone()[0]

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno faktury końcowej"),
        dekret_id=wynik_fv.dekret_id,
        data_zaksiegowania=_SPRZEDAZ,
        opis="Storno faktury końcowej",
    )

    po_stornie = conn.execute(
        "SELECT rozliczona_przez_faktura_id, dekret_faktury_koncowej_id, dekret_rozliczenia_id "
        "FROM zaliczka_zakupu WHERE faktura_zakupu_id = ?",
        (zal_id,),
    ).fetchone()
    assert tuple(po_stornie) == (None, None, None)
    assert _status_dekretu(conn, rozliczenie_id) == "stornowany"
    assert _status_dekretu(conn, wynik_fv.dekret_id) == "stornowany"
    assert _status_dekretu(conn, wynik_zal.dekret_id) == "zatwierdzony"

    ponownie = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("ponowne zadekretowanie faktury końcowej"),
        faktura_id=fv_id,
        konto_kosztu="402",
        konto_zaliczek=None,
        zaliczki=(zal_id,),
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        podstawa_czesciowego=None,
    )
    assert ponownie.dekret_id != wynik_fv.dekret_id
    assert conn.execute(
        "SELECT rozliczona_przez_faktura_id FROM zaliczka_zakupu WHERE faktura_zakupu_id = ?", (zal_id,)
    ).fetchone()[0] == fv_id


def test_zaliczka_po_cofnieciu_rozliczenia_stornuje_sie_zwykla_droga(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#11: po stornie faktury końcowej zaliczka nie ma rozliczenia, więc jej dekret stornuje się jak każdy inny.
    Bez poprawki pierwsze storno odmawia, bo faktura jest rozliczona, więc test jest czerwony."""
    cfg, conn = spolka
    _zal_id, wynik_zal, _fv_id, wynik_fv = _rozlicz_zaliczke_pelna(cfg, conn)
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno faktury końcowej"),
        dekret_id=wynik_fv.dekret_id,
        data_zaksiegowania=_SPRZEDAZ,
        opis="Storno faktury końcowej",
    )

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno zaliczki"),
        dekret_id=wynik_zal.dekret_id,
        data_zaksiegowania=_SPRZEDAZ,
        opis="Storno zaliczki",
    )
    assert _status_dekretu(conn, wynik_zal.dekret_id) == "stornowany"


def test_storno_zywa_droga_domyka_rozrachunek_dostawcy(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#10: storno przez `uslugi.ksiegi.stornuj_dekret` (CLI, okno, strona) domyka rozrachunek, który dekret
    otworzył. Netto 1000,00, VAT 230,00, brutto 1230,00: rozrachunek dostawcy otwarty na 1230,00. Po stornie
    pozostało 0,00, a zgodność rozrachunków z księgą przechodzi. Bez poprawki storno zostawia
    rozrachunek na 1230,00 i kontrola pada."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    wynik = _zadekretuj_zakup_pelny(cfg, conn, faktura_id)
    assert wynik.rozrachunek_id is not None
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik.rozrachunek_id).pozostalo == Decimal("1230.00")

    _storno_zakupu(cfg, conn, faktura_id)

    assert ksiegi_rozrachunki.rozrachunek(conn, wynik.rozrachunek_id).rozliczony
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="210").sprawdz()


def test_storno_odmawia_gdy_rozrachunek_dostawcy_rozliczony_zaplata(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """C195#10: rozrachunek rozliczony zapłatą nie ma jak wrócić, więc storno odmawia przed zapisem.
    Netto 1000,00, VAT 230,00, brutto 1230,00; zapłata 1230,00 zdejmuje rozrachunek do zera. Bez poprawki
    storno przechodzi i zostawia zapłatę bez pokrycia w rozrachunku, więc test jest czerwony."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    wynik = _zadekretuj_zakup_pelny(cfg, conn, faktura_id)
    assert wynik.rozrachunek_id is not None
    zaplata = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("zaplata_dostawcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(
            netto=Decimal("1000.00"), vat=Decimal("230.00"), brutto=Decimal("1230.00"), vat_panstwa=Decimal("0.00")
        ),
        data_operacji=_ZAPLATA,
        data_zaksiegowania=_ZAPLATA,
        opis="Zapłata FZ 7/2027",
        nip=_NIP_ODBIORCY,
    )
    zapis_zaplaty = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
        (zaplata.dekret_id, f"210.{_NIP_ODBIORCY}"),
    ).fetchone()[0]
    ksiegi_rozrachunki.rozlicz(
        conn, rozrachunek_id=wynik.rozrachunek_id, zapis_id=zapis_zaplaty, kwota=None
    )
    assert ksiegi_rozrachunki.rozrachunek(conn, wynik.rozrachunek_id).rozliczony

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.stornuj_dekret(
            conn,
            kontekst=kontekst_testowy("korekta"),
            dekret_id=wynik.dekret_id,
            data_zaksiegowania=date(2027, 3, 25),
            opis="Storno FZ 7/2027",
        )
    assert blad.value.kod == "ksiegi.rozrachunek_rozliczony"
    assert conn.execute("SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL").fetchone()[0] == 0


# --- G-1: wycofanie wiersza rejestru VAT zakupu po stornie dekretu -----------------------------------------------
#
# Kwoty liczone ręcznie: faktura netto 1 000,00, VAT 230,00, brutto 1 230,00, prawo pełne, więc K_42 = 1 000,00,
# K_43 = 230,00. Dwie takie faktury w marcu 2027 dają VAT w okresie 460,00 zł.


def _wycofaj_vat(cfg: Konfiguracja, conn: sqlite3.Connection, dekret_id: int) -> int:
    wiersz_id, _eksport = ksiegi_dokumenty.wycofaj_wiersz_vat_zakupu_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("wycofanie wiersza VAT"), dekret_id=dekret_id
    )
    return wiersz_id


def _stornuj(conn: sqlite3.Connection, dekret_id: int) -> None:
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("korekta"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 3, 25),
        opis="Storno FZ 7/2027",
    )


def _wiersze_vat(conn: sqlite3.Connection, faktura_id: int) -> int:
    return int(
        conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)).fetchone()[0]
    )


def _vat_w_okresie(conn: sqlite3.Connection, okres: str) -> Decimal:
    """Suma K_43 wierszy rejestru zakupu za okres, czytana z bazy (bez funkcji, którą testujemy)."""
    suma = Decimal("0")
    for (k_43,) in conn.execute("SELECT k_43 FROM rejestr_vat_zakup WHERE okres = ?", (okres,)).fetchall():
        if k_43 is not None:
            suma += Decimal(k_43)
    return suma


def test_samo_storno_zostawia_blokade_a_wycofanie_wiersza_ja_zdejmuje(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """G-1. Dwie faktury po 1 230,00 zł zadekretowane przez pomyłkę podwójnie, werdykt `duplikat`. Storno jednego
    dekretu nie zdejmuje blokady: jego wiersz VAT zostaje, więc w marcu VAT to 460,00 zł. Dopiero wycofanie wiersza
    zdejmuje blokadę i zostawia 230,00 zł."""
    cfg, conn = spolka
    fa = _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-G1-A", numer="FZ 9/2027")
    fb = _wstaw_fakture_zakupu(conn, nr_ksef="KSEF-G1-B", numer="FZ 9/2027")
    dok_a, dok_b = (
        int(conn.execute("SELECT id FROM dokument WHERE encja_typ = 'faktura_zakupu' AND encja_id = ?", (f,)).fetchone()[0])
        for f in (fa, fb)
    )
    for dok in (dok_a, dok_b):
        conn.execute(
            "UPDATE dokument SET kontrahent_nip = ?, data_dokumentu = ? WHERE id = ?",
            (_NIP_ODBIORCY, _SPRZEDAZ.isoformat(), dok),
        )
    conn.commit()
    dek_a = _dekret_zakupu(cfg, conn, fa, odliczenie="pelne", proporcja=None).dekret_id
    _dekret_zakupu(cfg, conn, fb, odliczenie="pelne", proporcja=None)
    uslugi_dokumenty.oznacz_duplikat(conn, dok_a, dok_b, kontekst=kontekst_testowy("werdykt duplikat"))
    assert len(uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres="2027-03")) == 1
    assert _vat_w_okresie(conn, "2027-03") == Decimal("460.00")

    _stornuj(conn, dek_a)

    assert len(uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres="2027-03")) == 1
    assert _wiersze_vat(conn, fa) == 1
    assert _vat_w_okresie(conn, "2027-03") == Decimal("460.00")

    _wycofaj_vat(cfg, conn, dek_a)

    assert uslugi_dokumenty.nierozstrzygniete_duplikaty_okresu(conn, okres="2027-03") == []
    assert _wiersze_vat(conn, fa) == 0
    assert _vat_w_okresie(conn, "2027-03") == Decimal("230.00")


def test_wycofanie_zapisuje_tresc_wiersza_w_dzienniku_i_eksport_bez_niego(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """G-1. Treść wiersza sprzed usunięcia idzie do dziennika (`dane_przed`), a eksport rejestru za rok nie zawiera
    już faktury."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, numer="FZ 11/2027")
    dekret = _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _stornuj(conn, dekret.dekret_id)
    wiersz_id = _wycofaj_vat(cfg, conn, dekret.dekret_id)

    assert _wiersze_vat(conn, faktura_id) == 0
    slad = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_zakup_wycofany'"
    ).fetchall()
    assert len(slad) == 1
    tresc = json.loads(slad[0][0])
    assert tresc["id"] == wiersz_id
    assert tresc["faktura_zakupu_id"] == faktura_id
    assert tresc["okres"] == "2027-03"
    assert tresc["prawo_do_odliczenia"] == "pelne"
    assert tresc["k_43"] == "230.00"
    eksport = (cfg.sciezka("eksport") / "rejestr-vat-zakup-2027.csv").read_text(encoding="utf-8")
    assert len(eksport.splitlines()) == 1, "plik ma zostać sam nagłówek: jedyny wiersz wycofany"


def test_wycofanie_bez_storna_odmawia_i_nic_nie_zmienia(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    dekret = _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)

    with pytest.raises(KsiegiError) as blad:
        _wycofaj_vat(cfg, conn, dekret.dekret_id)

    assert blad.value.kod == "ksiegi.wycofanie_vat_bez_storna"
    assert _wiersze_vat(conn, faktura_id) == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_zakup_wycofany'"
    ).fetchone()[0] == 0


def test_wycofanie_odmawia_gdy_faktura_ma_czynny_dekret(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """G-1. Po stornie zadekretowano fakturę ponownie (czynny dekret z częściowym odliczeniem). Wycofanie
    stornowanego dekretu odmawia, bo faktura ma czynny dekret, a wiersz VAT zostaje."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn, netto="10000.00", vat="2300.00", brutto="12300.00")
    pierwszy = _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _stornuj(conn, pierwszy.dekret_id)
    _dekret_zakupu(
        cfg, conn, faktura_id, odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )

    with pytest.raises(KsiegiError) as blad:
        _wycofaj_vat(cfg, conn, pierwszy.dekret_id)

    assert blad.value.kod == "ksiegi.wycofanie_vat_dekret_czynny"
    assert _wiersze_vat(conn, faktura_id) == 1


def test_wycofanie_odmawia_gdy_jpk_za_okres_zlozony(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """G-1. JPK_V7M za marzec przyjęty przez urząd: wiersz się nie usuwa, a odmowa idzie przed zapisem."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    dekret = _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _stornuj(conn, dekret.dekret_id)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('inny', 'JPK_V7M', '2027-03', '2027-04-25', 'przyjete', 'recznie')"
    )
    conn.commit()

    with pytest.raises(VatJpkError) as blad:
        _wycofaj_vat(cfg, conn, dekret.dekret_id)

    assert blad.value.kod == "rejestr_vat.wiersz_nie_do_poprawy"
    assert _wiersze_vat(conn, faktura_id) == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_zakup_wycofany'"
    ).fetchone()[0] == 0


def test_ponowne_zadekretowanie_po_wycofaniu_tworzy_wiersz_od_nowa(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """G-1. Po wycofaniu zwykłe ponowne zadekretowanie (ten sam `zadekretuj_fakture_zakupu`) zakłada wiersz od nowa,
    z prawem z nowego dekretu, a VAT w okresie wraca do 230,00 zł."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    dekret = _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)
    _stornuj(conn, dekret.dekret_id)
    _wycofaj_vat(cfg, conn, dekret.dekret_id)
    assert _wiersze_vat(conn, faktura_id) == 0

    nowy = _dekret_zakupu(cfg, conn, faktura_id, odliczenie="pelne", proporcja=None)

    assert nowy.dekret_id != dekret.dekret_id
    assert _wiersze_vat(conn, faktura_id) == 1
    assert _vat_w_okresie(conn, "2027-03") == Decimal("230.00")


def _saldo_konta_grosze(conn: sqlite3.Connection, konto: str) -> int:
    """Wn minus Ma konta syntetycznego w groszach, z zapisów (nie z rozrachunków)."""
    return int(
        conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN strona = 'Wn' THEN kwota_grosze ELSE -kwota_grosze END), 0) "
            "FROM zapis WHERE konto_numer = ?",
            (konto,),
        ).fetchone()[0]
    )


def test_domkniecie_po_cofnieciu_uzywa_tej_samej_wplaty(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura sprzedaży brutto 1230,00 zł (netto 1000,00, VAT 230,00) i wpłata z wyciągu 1230,00 zł.
    Pierwsze domknięcie: dekret wpłaty na 1230,00 zł i rozliczenie. `ksiegi rozrachunki cofnij` zdejmuje tylko powiązanie,
    zapisy zostają. Drugie domknięcie ma użyć tego samego zapisu: saldo konta 130 zostaje 1230,00 zł co do grosza,
    a liczba dekretów się nie zmienia. Bez poprawki drugie domknięcie księguje wpłatę drugi raz: saldo 2460,00 zł,
    o jeden dekret więcej.
    """
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)

    pierwszy = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())
    assert len(pierwszy.domkniete) == 1
    assert _saldo_konta_grosze(conn, "130") == 123000
    dekrety_po_pierwszym = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=pierwszy.domkniete[0].rozliczenie_id)
    drugi = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert len(drugi.domkniete) == 1
    assert drugi.pominiete == ()
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_po_pierwszym
    assert _saldo_konta_grosze(conn, "130") == 123000
    assert ksiegi_rozrachunki.pozycje_wyciagu_bez_rozliczenia(conn) == []


def test_rozdzielona_wplata_domyka_kazda_fakture_osobno(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wpłata 1230,00 zł z wyciągu rozdzielona na dwie faktury sprzedaży: FV/2027/1 brutto
    1000,00 zł (przydział 100000 gr) i FV/2027/2 brutto 230,00 zł (przydział 23000 gr). Pozycja ma FK NULL.
    Bez poprawki domknięcie nie widzi pozycji: 0 domkniętych, bez dekretów wpłat, dekrety to same dwie faktury.
    Po poprawce: dwa domknięcia, po jednym rozliczeniu na fakturę, cztery dekrety (dwie faktury i dwie wpłaty).
    """
    cfg, conn = spolka
    _wstaw_rachunek_wyciagu_pln(conn)
    faktura_a = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1", netto="813.01", vat="186.99", brutto="1000.00")
    faktura_b = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2", netto="186.99", vat="43.01", brutto="230.00")
    for faktura_id in (faktura_a, faktura_b):
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
        )
    cur = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, pewnosc_dopasowania
        ) VALUES ('PL61109010140000071219812874', ?, '1230.00', 'Zapłata FV/2027/1 i FV/2027/2',
                  'wyciag.mt940', 'mt940', 'hash-podzial-4', 'pewne')
        """,
        (_ZAPLATA.isoformat(),),
    )
    pozycja_id = int(cur.lastrowid or 0)
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, 100000)",
        (pozycja_id, faktura_a),
    )
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, 23000)",
        (pozycja_id, faktura_b),
    )
    conn.commit()

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert sorted(d.faktura_id for d in wynik.domkniete) == sorted([faktura_a, faktura_b])
    assert [d.kwota for d in wynik.domkniete] == [Decimal("1000.00"), Decimal("230.00")]
    assert wynik.pominiete == ()
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 4
    assert ksiegi_rozrachunki.pozycje_wyciagu_bez_rozliczenia(conn) == []
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_KONIEC, konto_syntetyczne="200").sprawdz()


def test_cofniecie_przypisania_odmawia_przy_czynnym_dekrecie_do_storna(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wpłata 1230,00 zł zdjęła dług faktury dekretem na konto 130. Po cofnięciu rozliczenia
    dekret nadal jest czynny, więc cofnięcie przypisania odmawia i nic nie zmienia. Po stornie dekretu cofnięcie przechodzi,
    a ponowne przypisanie i domknięcie księgują wpłatę raz: saldo konta 130 równa się kwocie wyciągu.
    Bez poprawki cofnięcie przechodziło przy czynnym dekrecie, a ponowne domknięcie księgowało drugi raz: saldo 2460,00 zł.
    """
    cfg, conn = spolka
    _wstaw_rachunek_wyciagu_pln(conn)
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    pierwszy = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())
    dekret_id = pierwszy.domkniete[0].dekret_id
    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=pierwszy.domkniete[0].rozliczenie_id)

    with pytest.raises(BankError) as blad:
        bank_dopasowanie.cofnij_przypisanie(conn, pozycja_id)

    assert blad.value.kod == "bank.cofniecie_dekret_czynny"
    assert f"storno dekretu {dekret_id}" in str(blad.value)
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == (
        faktura_id
    )
    assert _saldo_konta_grosze(conn, "130") == 123000

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 3, 25),
        opis="Storno wpłaty z wyciągu",
    )
    assert _saldo_konta_grosze(conn, "130") == 0

    bank_dopasowanie.cofnij_przypisanie(conn, pozycja_id)
    bank_dopasowanie.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")
    ponownie = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert len(ponownie.domkniete) == 1
    assert ponownie.pominiete == ()
    assert _saldo_konta_grosze(conn, "130") == 123000


def test_domkniecie_pomija_pozycje_z_czynnym_dekretem_innej_faktury(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Dekret wpłaty zdjął dług faktury A, a pozycja została wskazana na fakturę B bez
    cofnięcia dekretu (stan sprzed poprawki). Domknięcie nie księguje drugiego dekretu pod B: pomija pozycję z
    poleceniem storna dekretu A. Dług B i saldo konta 130 zostają bez zmian.
    """
    cfg, conn = spolka
    faktura_a = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1")
    faktura_b = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2")
    for faktura_id in (faktura_a, faktura_b):
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
        )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_a)
    pierwszy = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())
    dekret_id = pierwszy.domkniete[0].dekret_id
    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=pierwszy.domkniete[0].rozliczenie_id)
    conn.execute("UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ? WHERE id = ?", (faktura_b, pozycja_id))
    conn.commit()

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert wynik.domkniete == ()
    assert [p.pozycja_id for p in wynik.pominiete] == [pozycja_id]
    assert f"storno dekretu {dekret_id}" in wynik.pominiete[0].powod
    assert _saldo_konta_grosze(conn, "130") == 123000
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_dekret_wplaty").fetchone()[0] == 1


def test_reczne_rozliczenie_wplaty_rozdzielonej_ksieguje_tylko_reszte(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wpłata 1230,00 zł rozdzielona na fakturę 1230,00 zł (przydział 123000 gr). Ręcznie
    rozliczono 123,00 zł tej wpłaty na rozrachunku faktury (`ksiegi rozrachunki rozlicz` z `wyciag_pozycja_id`). Domknięcie
    księguje tylko resztę przydziału: 1107,00 zł. Saldo konta 130 to 123,00 zł ręcznie plus 1107,00 zł z domknięcia,
    czyli 1230,00 zł co do grosza. Bez poprawki domknięcie księgowało 1230,00 zł drugi raz: saldo 1353,00 zł.
    """
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    rozrachunek_id = conn.execute(
        """
        SELECT r.id
          FROM rozrachunek AS r
          JOIN zapis AS z ON z.id = r.zapis_id
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN dokument AS dok ON dok.id = d.dokument_id
         WHERE dok.encja_typ = 'faktura_sprzedazy' AND dok.encja_id = ?
        """,
        (faktura_id,),
    ).fetchone()[0]
    cur = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, pewnosc_dopasowania
        ) VALUES ('PL61109010140000071219812874', ?, '1230.00', 'Zapłata FV/2027/1',
                  'wyciag.mt940', 'mt940', 'hash-reczne-3', 'pewne')
        """,
        (_ZAPLATA.isoformat(),),
    )
    pozycja_id = int(cur.lastrowid or 0)
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, 123000)",
        (pozycja_id, faktura_id),
    )
    conn.commit()
    wplata = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("wplata_od_odbiorcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(netto=Decimal("0.00"), vat=Decimal("0.00"), brutto=Decimal("123.00")),
        data_operacji=_ZAPLATA,
        data_zaksiegowania=_ZAPLATA,
        opis="Wpłata ręczna za FV/2027/1",
        nip=_NIP_ODBIORCY,
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=wplata.zapis_rozrachunkowy_id,
        kwota=Decimal("123.00"),
        wyciag_pozycja_id=pozycja_id,
        waluta_pozycji="PLN",
    )

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert [d.pozycja_id for d in wynik.domkniete] == [pozycja_id]
    assert [d.kwota for d in wynik.domkniete] == [Decimal("1107.00")]
    assert wynik.pominiete == ()
    assert _saldo_konta_grosze(conn, "130") == 123000
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).pozostalo == 0
    assert ksiegi_rozrachunki.pozycje_wyciagu_bez_rozliczenia(conn) == []


def test_przydzial_zmieniony_po_zaksiegowaniu_odmawia_bez_nowego_dekretu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wpłata 1000,00 zł rozdzielona przydziałem 1000,00 zł na fakturę 1230,00 zł (brutto),
    więc na fakturze zostaje 230,00 zł. Pierwsze domknięcie księguje 1000,00 zł (dekret wpłaty), a rozrachunek ma
    jeszcze 230,00 zł. Po cofnięciu rozliczenia dekret zostaje czynny, a dług wraca na rozrachunek. Przydział zmieniony
    wtedy na 800,00 zł to już inna kwota niż ta, którą dekret zdjął. Domknięcie odmawia w gałęzi „innej kwoty”: pozycja w `pominiete` z poleceniem storna tego dekretu, zero
    nowych dekretów, saldo konta 130 bez zmian. Pozycję wstawiam bez `faktura_sprzedazy_id`, bo rozdzielona
    wpłata ma przydział w `wyciag_pozycja_przypisanie`.
    """
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    cur = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, pewnosc_dopasowania
        ) VALUES ('PL61109010140000071219812874', ?, '1000.00', 'Zapłata FV/2027/1',
                  'wyciag.mt940', 'mt940', 'hash-przydzial-e2', 'pewne')
        """,
        (_ZAPLATA.isoformat(),),
    )
    pozycja_id = int(cur.lastrowid or 0)
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, 100000)",
        (pozycja_id, faktura_id),
    )
    conn.commit()
    pierwszy = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())
    assert [d.kwota for d in pierwszy.domkniete] == [Decimal("1000.00")]
    dekret_id = pierwszy.domkniete[0].dekret_id
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
    assert _saldo_konta_grosze(conn, "130") == 100000

    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=pierwszy.domkniete[0].rozliczenie_id)
    conn.execute(
        "UPDATE wyciag_pozycja_przypisanie SET kwota_grosze = 80000 WHERE pozycja_id = ?", (pozycja_id,)
    )
    conn.commit()
    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert wynik.domkniete == ()
    assert [p.pozycja_id for p in wynik.pominiete] == [pozycja_id]
    assert f"Najpierw storno dekretu {dekret_id}" in wynik.pominiete[0].powod
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_dekret_wplaty").fetchone()[0] == 1
    assert _saldo_konta_grosze(conn, "130") == 100000


def test_zaliczka_odmawia_pozycji_przypisanej_do_faktury(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wpłata 1230,00 zł przypisana do faktury sprzedaży nie może być jednocześnie ruchem
    zaliczki: oba księgowania zabrałyby ją naraz. Zapis zaliczki odmawia przed dekretem, więc nie powstaje ani dekret,
    ani ruch zaliczki. Bez poprawki odmowa pada dopiero przy szukaniu korzenia zaliczki, innym kodem.
    """
    cfg, conn = spolka
    _wstaw_rachunek_wyciagu_pln(conn)
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg, conn, kontekst=kontekst_testowy(), pozycja_id=pozycja_id, faktura_id=faktura_id
        )

    assert blad.value.kod == "ksiegi.pozycja_przypisana"
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_ruch_wyciagu").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_powiazanie_domkniecia_pamieta_kwote_rozliczona_nie_dekretu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Rozrachunek faktury 1230,00 zł zdjęto wcześniej ręcznie 500,00 zł (rozliczenie bez
    `wyciag_pozycja_id`), więc wpłata 1230,00 zł z wyciągu zdejmuje z niego tylko 730,00 zł. Powiązanie w
    `wyciag_pozycja_dekret_wplaty` ma kwotę rozliczoną 730,00 zł, a nie kwotę dekretu 1230,00 zł. Bez poprawki
    powiązanie zapisuje 1230,00 zł, czyli kwotę, której rozrachunek już nie ma do zdjęcia.
    """
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    rozrachunek_id = conn.execute(
        """
        SELECT r.id
          FROM rozrachunek AS r
          JOIN zapis AS z ON z.id = r.zapis_id
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN dokument AS dok ON dok.id = d.dokument_id
         WHERE dok.encja_typ = 'faktura_sprzedazy' AND dok.encja_id = ?
        """,
        (faktura_id,),
    ).fetchone()[0]
    wplata_reczna = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("wplata_od_odbiorcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(netto=Decimal("0.00"), vat=Decimal("0.00"), brutto=Decimal("500.00")),
        data_operacji=_ZAPLATA,
        data_zaksiegowania=_ZAPLATA,
        opis="Wpłata ręczna 500,00 zł",
        nip=_NIP_ODBIORCY,
    )
    ksiegi_rozrachunki.rozlicz(
        conn, rozrachunek_id=rozrachunek_id, zapis_id=wplata_reczna.zapis_rozrachunkowy_id, kwota=Decimal("500.00")
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert [d.pozycja_id for d in wynik.domkniete] == [pozycja_id]
    assert [d.rozliczenie_id for d in wynik.domkniete] == [
        conn.execute("SELECT id FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ?", (pozycja_id,)).fetchone()[0]
    ]
    assert conn.execute(
        "SELECT kwota_grosze FROM wyciag_pozycja_dekret_wplaty WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 73000
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).pozostalo == 0


def test_rozliczenie_pozniejszej_pozycji_nie_zamyka_faktury_na_dzien_kontrolny(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura walutowa 1230,00 (zapis w złotych 1230,00 zł). Dwie wpłaty z rachunku w złotych:
    1 marca 500,00 zł i 20 marca 730,00 zł, każda zdjęta w księgach własną pozycją. Na dzień 5 marca zostaje
    należność z uwagą (1230,00 zł), bo wpłata z 20 marca jeszcze nie istnieje. Bez poprawki rozliczenie z 20 marca
    domykało rozrachunek także na 5 marca, więc faktura wyglądała na opłaconą (reszta None).
    """
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    conn.execute("UPDATE faktura_sprzedazy SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
        "waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL61109010140000071219812874', NULL, 'PLN', 'recznie', 1, 0)"
    )
    conn.commit()
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_a = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id, kwota="500.00")
    pozycja_b = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id, kwota="730.00")
    conn.execute("UPDATE wyciag_pozycja SET data_waluty = '2027-03-01' WHERE id = ?", (pozycja_a,))
    conn.commit()
    # Jeden zapis rozlicza dany rozrachunek najwyżej raz (UNIQUE), więc każda wpłata ma własny dekret.
    wplata_a, wplata_b = (
        ksiegi_dekretacja.zadekretuj(
            conn,
            wzor=ksiegi_dekretacja.schemat("wplata_od_odbiorcy"),
            kwoty=ksiegi_dekretacja.KwotyDokumentu(netto=Decimal("0.00"), vat=Decimal("0.00"), brutto=kwota),
            data_operacji=_ZAPLATA,
            data_zaksiegowania=_ZAPLATA,
            opis=f"Wpłata {kwota} zł za FV/2027/1",
            nip=_NIP_ODBIORCY,
        )
        for kwota in (Decimal("500.00"), Decimal("730.00"))
    )
    rozrachunek_id = conn.execute(
        """
        SELECT r.id
          FROM rozrachunek AS r
          JOIN zapis AS z ON z.id = r.zapis_id
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN dokument AS dok ON dok.id = d.dokument_id
         WHERE dok.encja_typ = 'faktura_sprzedazy' AND dok.encja_id = ?
        """,
        (faktura_id,),
    ).fetchone()[0]
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=wplata_a.zapis_rozrachunkowy_id,
        kwota=Decimal("500.00"),
        wyciag_pozycja_id=pozycja_a,
        waluta_pozycji="PLN",
    )
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=rozrachunek_id,
        zapis_id=wplata_b.zapis_rozrachunkowy_id,
        kwota=Decimal("730.00"),
        wyciag_pozycja_id=pozycja_b,
        waluta_pozycji="PLN",
    )
    conn.row_factory = sqlite3.Row
    faktura = conn.execute("SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()

    reszta, uwaga = bank_rozrachunki.reszta_do_zaplaty(conn, faktura, date(2027, 3, 5))

    assert reszta == Decimal("1230.00")
    assert uwaga is not None and f"pozycja {pozycja_a}" in uwaga


# ---------------------------------------------------------------------
# Waluta rachunku pozycji wyciągu: kwota z rachunku w walucie obcej nie idzie do dekretu w złotych
# ---------------------------------------------------------------------

_IBAN_PLN_TESTOWY = "PL61109010140000071219812874"
_IBAN_EUR_TESTOWY = "DE89370400440532013000"


def _rachunek_w_kartotece(conn: sqlite3.Connection, *, iban: str, waluta: str) -> None:
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
        "waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', ?, NULL, ?, 'recznie', 1, 0)",
        (iban, waluta),
    )
    conn.commit()


def _pozycja_z_rachunku(
    conn: sqlite3.Connection,
    *,
    iban: str,
    kwota: str,
    hash_pozycji: str,
    faktura_sprzedazy_id: int | None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, faktura_sprzedazy_id, pewnosc_dopasowania
        ) VALUES (?, ?, ?, 'Zapłata z rachunku', 'wyciag.mt940', 'mt940', ?, ?, 'pewne')
        """,
        (iban, _ZAPLATA.isoformat(), kwota, hash_pozycji, faktura_sprzedazy_id),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def _rozrachunek_faktury_sprzedazy(conn: sqlite3.Connection, faktura_id: int) -> int:
    return int(
        conn.execute(
            """
            SELECT r.id
              FROM rozrachunek AS r
              JOIN zapis AS z ON z.id = r.zapis_id
              JOIN dekret AS d ON d.id = z.dekret_id
              JOIN dokument AS dok ON dok.id = d.dokument_id
             WHERE dok.encja_typ = 'faktura_sprzedazy' AND dok.encja_id = ?
            """,
            (faktura_id,),
        ).fetchone()[0]
    )


def test_zaplata_z_rachunku_eur_nie_tworzy_dekretu_a_zlotowa_obok_sie_domyka(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Dwie faktury sprzedaży w złotych, każda zadekretowana: FV/2027/1 brutto 1000,00 zł
    (netto 813,01, VAT 186,99) i FV/2027/2 brutto 230,00 zł (netto 186,99, VAT 43,01). Z rachunku w EUR przychodzi
    1000,00 EUR dopasowane do FV/2027/1, a z rachunku w PLN 230,00 zł dopasowane do FV/2027/2.

    Ręcznie: 1000,00 EUR nie jest 1000,00 zł, a program nie przelicza kursu. Pozycja w EUR nie tworzy więc dekretu
    wpłaty i nie zdejmuje długu; pozycja w złotych domyka się obok niej. Oczekiwane: 2 dekrety przed domknięciem,
    3 po (dwie faktury i wpłata 230,00 zł); jedno rozliczenie, przy pozycji w złotych; pozycja w EUR zostaje bez
    rozliczenia z powodem, a rozrachunek FV/2027/1 ma wciąż 1000,00 zł. Bez poprawki dekret wpłaty na 1000,00 zł
    zdejmuje dług w złotych, a dekretów jest 4.
    """
    cfg, conn = spolka
    faktura_eur = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1", netto="813.01", vat="186.99", brutto="1000.00")
    faktura_pln = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2", netto="186.99", vat="43.01", brutto="230.00")
    for faktura_id in (faktura_eur, faktura_pln):
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
        )
    _rachunek_w_kartotece(conn, iban=_IBAN_EUR_TESTOWY, waluta="EUR")
    _rachunek_w_kartotece(conn, iban=_IBAN_PLN_TESTOWY, waluta="PLN")
    pozycja_eur = _pozycja_z_rachunku(
        conn, iban=_IBAN_EUR_TESTOWY, kwota="1000.00", hash_pozycji="hash-eur-1", faktura_sprzedazy_id=faktura_eur
    )
    pozycja_pln = _pozycja_z_rachunku(
        conn, iban=_IBAN_PLN_TESTOWY, kwota="230.00", hash_pozycji="hash-pln-2", faktura_sprzedazy_id=faktura_pln
    )
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 2

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert [d.pozycja_id for d in wynik.domkniete] == [pozycja_pln]
    assert [p.pozycja_id for p in wynik.pominiete] == [pozycja_eur]
    assert "w walucie obcej (EUR)" in wynik.pominiete[0].powod
    assert "1000.00 EUR" in wynik.pominiete[0].powod
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == 1
    assert conn.execute("SELECT wyciag_pozycja_id FROM rozliczenie_rozrachunku").fetchone()[0] == pozycja_pln
    assert [p.pozycja_id for p in ksiegi_rozrachunki.pozycje_wyciagu_bez_rozliczenia(conn)] == [pozycja_eur]
    rozrachunek_eur = _rozrachunek_faktury_sprzedazy(conn, faktura_eur)
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_eur).pozostalo == Decimal("1000.00")


def test_ponowne_domkniecie_po_zmianie_waluty_rachunku_odmawia_bez_dekretu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Ponowne domknięcie po `ksiegi rozrachunki cofnij` idzie inną drogą niż pierwsze: zdejmuje zapis wpłaty, który
    już istnieje, bez nowego dekretu. Wpłatę 1230,00 zł domknięto z rachunku w złotych, rozliczenie cofnięto, a rachunek
    w kartotece zmieniono na EUR. Ręcznie: ta sama pozycja jest teraz z rachunku w walucie obcej, więc nie zdejmuje długu.
    Oczekiwane: drugie domknięcie nic nie domyka, nie dodaje dekretu i zostawia pozycję z powodem. Bez poprawki
    zdjęłoby 1230,00 z zapisu wpłaty i liczba dekretów by się nie zmieniła, ale dług zszedłby kwotą z waluty obcej.
    """
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    _rachunek_w_kartotece(conn, iban=_IBAN_PLN_TESTOWY, waluta="PLN")
    pozycja_id = _pozycja_z_rachunku(
        conn, iban=_IBAN_PLN_TESTOWY, kwota="1230.00", hash_pozycji="hash-ponowne-1", faktura_sprzedazy_id=faktura_id
    )

    pierwsze = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())
    assert [d.pozycja_id for d in pierwsze.domkniete] == [pozycja_id]
    dekrety_po_pierwszym = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=pierwsze.domkniete[0].rozliczenie_id)
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'EUR' WHERE iban = ?", (_IBAN_PLN_TESTOWY,))
    conn.commit()
    drugie = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert drugie.domkniete == ()
    assert [p.pozycja_id for p in drugie.pominiete] == [pozycja_id]
    assert "w walucie obcej (EUR)" in drugie.pominiete[0].powod
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_po_pierwszym
    assert [p.pozycja_id for p in ksiegi_rozrachunki.pozycje_wyciagu_bez_rozliczenia(conn)] == [pozycja_id]


def test_rozdzielona_wplata_z_rachunku_eur_odmawia_kazdego_przydzialu(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Wpłata 1230,00 EUR z rachunku w EUR, rozdzielona na FV/2027/1 (przydział 1000,00) i FV/2027/2 (przydział 230,00).
    Każdy przydział jest osobną robotą domknięcia, więc każdy odmawia z powodem: dwa wpisy na tę samą pozycję i bez
    dekretu. Ręcznie: 1000,00 EUR i 230,00 EUR nie są złotówkami. Bez poprawki powstałyby dwa dekrety wpłat w złotych,
    czyli 4 dekrety zamiast 2.
    """
    cfg, conn = spolka
    faktura_a = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/1", netto="813.01", vat="186.99", brutto="1000.00")
    faktura_b = _wstaw_fakture_sprzedazy(conn, numer="FV/2027/2", netto="186.99", vat="43.01", brutto="230.00")
    for faktura_id in (faktura_a, faktura_b):
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
        )
    _rachunek_w_kartotece(conn, iban=_IBAN_EUR_TESTOWY, waluta="EUR")
    pozycja_id = _pozycja_z_rachunku(
        conn, iban=_IBAN_EUR_TESTOWY, kwota="1230.00", hash_pozycji="hash-podzial-eur", faktura_sprzedazy_id=None
    )
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, 100000)",
        (pozycja_id, faktura_a),
    )
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, 23000)",
        (pozycja_id, faktura_b),
    )
    conn.commit()

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert wynik.domkniete == ()
    assert len(wynik.pominiete) == 2
    assert {p.pozycja_id for p in wynik.pominiete} == {pozycja_id}
    assert all("w walucie obcej (EUR)" in p.powod for p in wynik.pominiete)
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == 0


def test_faktura_w_eur_z_rachunku_eur_nie_idzie_do_domkniecia_jako_zlote(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Faktura sprzedaży w EUR (1230,00 EUR) zapłacona z rachunku w EUR. Bank przypisuje w tej samej walucie, a odmawia
    tylko faktury w złotych z rachunku w obcej walucie (`bank.waluta_nie_zgadza`), więc taka pozycja dociera do domknięcia.
    Rozrachunek tej faktury jest w złotych po kursie z dnia wystawienia. Bez poprawki domknięcie zdjęłoby z niego
    1230,00 zł na podstawie kwoty w euro. Oczekiwane: pozycja pominięta z powodem, bez nowego dekretu.
    """
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    conn.execute("UPDATE faktura_sprzedazy SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
    conn.commit()
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    _rachunek_w_kartotece(conn, iban=_IBAN_EUR_TESTOWY, waluta="EUR")
    pozycja_id = _pozycja_z_rachunku(
        conn, iban=_IBAN_EUR_TESTOWY, kwota="1230.00", hash_pozycji="hash-eur-faktura", faktura_sprzedazy_id=faktura_id
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy())

    assert wynik.domkniete == ()
    assert [p.pozycja_id for p in wynik.pominiete] == [pozycja_id]
    assert "w walucie obcej (EUR)" in wynik.pominiete[0].powod
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert [p.pozycja_id for p in ksiegi_rozrachunki.pozycje_wyciagu_bez_rozliczenia(conn)] == [pozycja_id]


def test_stary_zakup_p6_w_zamknietym_okresie_odmawia_bez_utrwalenia(
    spolka: tuple[Konfiguracja, sqlite3.Connection], tmp_path: Path
) -> None:
    """Dopisek 2: stary zakup z KSeF bez daty wykonania w kolumnie. P_6 w pliku XML (2027-12-20) wskazuje okres 2027
    zamknięty, a wystawienie 05.01.2028 jest w otwartym 2028. Bez `w_biezacym_okresie` odmowa kodem
    `ksiegi.okres_wykonania_zamkniety`. Odmowa nie zostawia daty w kolumnie ani wpisu dziennika, bo utrwalenie idzie
    w tej samej transakcji co dekret. Bez poprawki (utrwalenie przed kontrolą) kolumna zostaje wypełniona: test jest czerwony."""
    cfg, conn = spolka
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamkniecie"), okres_id=okres.id)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres 2028"), nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31)
    )
    fv_id = _wstaw_fakture_zakupu(conn)
    conn.execute(
        "UPDATE faktura_zakupu SET data_wystawienia = ?, data_wykonania = NULL, sciezka_xml = ? WHERE id = ?",
        ("2028-01-05", str(_plik_p6(tmp_path, "2027-12-20")), fv_id),
    )
    conn.commit()

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("dzień wykonania z XML bez decyzji"),
            faktura_id=fv_id,
            konto_kosztu="402",
            konto_zaliczek=None,
            termin=date(2028, 2, 10),
            odliczenie="pelne",
            proporcja=None,
            srodek_trwaly=False,
        )
    assert blad.value.kod == "ksiegi.okres_wykonania_zamkniety"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT data_wykonania FROM faktura_zakupu WHERE id = ?", (fv_id,)).fetchone()[0] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_data_wykonania_z_xml'"
    ).fetchone()[0] == 0


def _plik_p6(katalog: Path, p6: str) -> Path:
    """Plik FA(3) z `P_6` jak z pobierania KSeF. Nazwa unikalna, bo test nie ma innego pliku zakupu."""
    sciezka = katalog / f"p6-{p6}.xml"
    sciezka.write_text(f'<Faktura xmlns="{_NS["f"]}"><Fa><P_6>{p6}</P_6></Fa></Faktura>', encoding="utf-8")
    return sciezka


def test_stary_zakup_p6_w_marcu_blokuje_zamkniecie_okresu_i_miesiaca(
    spolka: tuple[Konfiguracja, sqlite3.Connection], tmp_path: Path
) -> None:
    """Punkt 3 dopisku: stary zakup z KSeF bez daty wykonania w kolumnie, wystawiony 2.04.2027, P_6 w XML 30.03.2027.
    Lista zakupów podaje dzień wykonania z XML (marzec), więc dzień operacji to 30.03.2027 i leży w otwartym marcu.
    Zamknięcie okresu 2027 odmawia i wymienia numer faktury, a przegląd marca zgłasza ją jako niezaksięgowaną.
    Bez poprawki dzień operacji to 2.04.2027 (kwiecień), zamknięcie przechodzi cicho i test jest czerwony."""
    cfg, conn = spolka
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    okres = uslugi_ksiegi.okresy(conn)[0]
    fv_id = _wstaw_fakture_zakupu(conn)
    conn.execute(
        "UPDATE faktura_zakupu SET data_wystawienia = ?, data_wykonania = NULL, sciezka_xml = ? WHERE id = ?",
        ("2027-04-02", str(_plik_p6(tmp_path, "2027-03-30")), fv_id),
    )
    conn.commit()

    zakup = next(w for w in ksef_widok.faktury_zakupu_roku(conn, 2027) if w.id == fv_id)
    assert zakup.data_wykonania == "2027-03-30"
    assert ksef_widok.data_ksiegowa_zakupu(conn, zakup) == date(2027, 3, 30)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamkniecie"), okres_id=okres.id)
    assert blad.value.kod == "ksiegi.okres_faktury_zakupu_niezaksiegowane"
    assert "FZ 7/2027" in str(blad.value)

    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, "2027-03")
    assert any(p.kod == "zakup_niezaksiegowany" and p.numer_dokumentu == "FZ 7/2027" for p in stan.problemy)


@pytest.mark.parametrize("odliczenie", ["brak", "pelne"])
def test_dekret_starego_zakupu_bez_pliku_xml_przechodzi_tylko_bez_odliczenia(
    spolka: tuple[Konfiguracja, sqlite3.Connection], tmp_path: Path, odliczenie: str
) -> None:
    """Stary zakup z KSeF bez daty wykonania i bez pliku XML. Przy prawie `brak` wiersz nie wchodzi do JPK, więc dekret
    powstaje dniem wystawienia 10.03.2027. Przy pełnym prawie plik jest potrzebny: odmowa bez dekretu."""
    cfg, conn = spolka
    fv_id = _wstaw_fakture_zakupu(conn)
    conn.execute(
        "UPDATE faktura_zakupu SET data_wystawienia = '2027-03-10', data_wykonania = NULL, sciezka_xml = ? WHERE id = ?",
        (str(tmp_path / "zniknal.xml"), fv_id),
    )
    conn.commit()

    def zadekretuj() -> ksiegi_dokumenty.WynikDekretacjiZakupu:
        return ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            cfg,
            conn,
            kontekst=kontekst_testowy("dekret bez pliku XML"),
            faktura_id=fv_id,
            konto_kosztu="402",
            termin=_TERMIN,
            odliczenie=odliczenie,
            proporcja=None,
            srodek_trwaly=False,
        )

    if odliczenie == "pelne":
        with pytest.raises(VatJpkError) as blad:
            zadekretuj()
        assert blad.value.kod == "faktury.zakup_bez_xml"
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
        return
    wynik = zadekretuj()
    dzien = conn.execute("SELECT data_operacji FROM dekret WHERE id = ?", (wynik.dekret_id,)).fetchone()[0]
    assert dzien == "2027-03-10"


def test_dekret_zakupu_w_zlozonym_okresie_vat_niesie_zdanie_i_przechodzi(
    spolka: tuple[Konfiguracja, sqlite3.Connection], tmp_path: Path
) -> None:
    """Punkt 7 dopisku: stary zakup z KSeF, P_6 w XML 5.03.2027 (piątek), wystawienie 10.03.2027 (środa). Okres VAT to
    max(wpływ, wykonanie), czyli marzec 2027. JPK_V7M za marzec jest złożony (ręczne złożenie, kanał `inny`), więc
    dekret przechodzi, a wynik niesie zdanie o okresie. Bez poprawki pole `informacja` nie istnieje albo jest puste:
    test jest czerwony."""
    cfg, conn = spolka
    fv_id = _wstaw_fakture_zakupu(conn)
    conn.execute(
        "UPDATE faktura_zakupu SET data_wystawienia = ?, data_wykonania = NULL, sciezka_xml = ? WHERE id = ?",
        ("2027-03-10", str(_plik_p6(tmp_path, "2027-03-05")), fv_id),
    )
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2027-03', '2027-04-20', 'przyjete', 'recznie')"
    )
    conn.commit()

    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekret w złożonym okresie VAT"),
        faktura_id=fv_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )

    assert wynik.dekret_id is not None
    assert wynik.informacja is not None
    assert "2027-03" in wynik.informacja
    assert "jpk v7m --okres 2027-03" in wynik.informacja


def test_niezaksiegowane_w_ksiegach_ida_po_indeksie_dokumentu(spolka):
    """Lista faktur bez dekretu w księgach czyta `dekret` po `dokument_id` przez `idx_dekret_dokument`:
    bez skanu tabeli i bez indeksu zakładanego przez planistę w trakcie zapytania.

    Na starym kodzie indeksu nie ma, więc plan zawiera `SCAN` albo `AUTOMATIC` i asercje padają."""
    _cfg, conn = spolka
    plan = " | ".join(
        w[3]
        for w in conn.execute(
            "EXPLAIN QUERY PLAN " + ksiegi_dokumenty._ZAPYTANIE_NIEZAKSIEGOWANE_W_KSIEGACH
        ).fetchall()
    )

    assert "idx_dekret_dokument" in plan
    assert "AUTOMATIC" not in plan


# ---------------------------------------------------------------------
# Korekta zakupu w walucie obcej: kurs faktury pierwotnej (art. 31b ust. 1 ustawy o VAT)
# ---------------------------------------------------------------------

_NR_KSEF_FZ_EUR = "KSEF-FZ-EUR"
_NR_KSEF_KOR_EUR = "KSEF-KOR-EUR"


def _xml_korekty_zakupu_kor(conn: sqlite3.Connection, nazwa: str, nr_ksef_oryginalu: str) -> str:
    """XML korekty FA(3) z `RodzajFaktury` KOR i numerem KSeF korygowanej: tyle, ile czyta `korygowane_zakupu_z_xml`."""
    katalog = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    sciezka = katalog / f"{nazwa}.xml"
    sciezka.write_text(
        f'<Faktura xmlns="{_NS["f"]}"><Fa><RodzajFaktury>KOR</RodzajFaktury>'
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "<Adnotacje><P_16>2</P_16></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _wstaw_korekte_walutowa(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str,
    numer: str,
    netto: str,
    vat: str,
    brutto: str,
    data: str,
    korygowana: str,
    kurs_nbp: str,
    tabela_nbp: str,
) -> int:
    """Korekta KSeF w EUR, wprowadzona jak przez pobranie: rodzaj KOR, XML z numerem oryginału, własny kurs korekty."""
    faktura_id = _wstaw_fakture_zakupu(
        conn, nr_ksef=nr_ksef, numer=numer, waluta="EUR", netto=netto, vat=vat, brutto=brutto
    )
    conn.execute(
        "UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', sciezka_xml = ?, data_wystawienia = ?, "
        "data_przyjecia_ksef = ?, data_nadania_numeru = ?, data_trwalego_zapisu = ?, kurs_nbp = ?, tabela_nbp = ? "
        "WHERE id = ?",
        (
            _xml_korekty_zakupu_kor(conn, nr_ksef, korygowana),
            data, data, data, data, kurs_nbp, tabela_nbp, faktura_id,
        ),
    )
    conn.commit()
    return faktura_id


def _suma_rejestru_zakupu(conn: sqlite3.Connection, kolumna: str) -> Decimal:
    return sum((Decimal(str(w[0])) for w in conn.execute(f"SELECT {kolumna} FROM rejestr_vat_zakup")), Decimal("0"))


def test_korekta_walutowa_idzie_po_kursie_faktury_pierwotnej(
    spolka: tuple[Konfiguracja, sqlite3.Connection], tmp_path: Path
) -> None:
    """Faktura 100 EUR netto i 23 EUR VAT z 10.03.2027, kurs 4,3100. Korekta -100 EUR i -23 EUR z 24.03.2027 ma własny
    kurs 4,5000, którego przy korekcie nie wolno użyć: rozliczenie idzie po kursie faktury pierwotnej.
    Ręcznie: 100,00 x 4,3100 = 431,00 zł; 23,00 x 4,3100 = 99,13 zł. Korekta: -431,00 zł netto i -99,13 zł VAT.
    Po obu dekretach konta 402, 222 i 210 mają saldo 0, a sumy K_42 i K_43 w rejestrze są 0,00. Bez poprawki
    korekta idzie po 4,5000: -450,00 i -103,50, więc na koncie kosztu zostaje -19,00 zł."""
    cfg, conn = spolka
    fz = _wstaw_fakture_zakupu(
        conn, nr_ksef=_NR_KSEF_FZ_EUR, numer="FZ 9/2027", waluta="EUR", netto="100.00", vat="23.00", brutto="123.00"
    )
    _zapisz_kurs_faktury(conn, fz, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")
    _dekret_zakupu_w_eur(cfg, conn, fz)
    kor = _wstaw_korekte_walutowa(
        conn, nr_ksef=_NR_KSEF_KOR_EUR, numer="FK 9/2027", netto="-100.00", vat="-23.00", brutto="-123.00",
        data="2027-03-24", korygowana=_NR_KSEF_FZ_EUR, kurs_nbp="4,5000", tabela_nbp="062/A/NBP/2027",
    )

    _dekret_zakupu_w_eur(cfg, conn, kor)

    assert _saldo_konta_grosze(conn, "402") == 0
    assert _saldo_konta_grosze(conn, "222") == 0
    assert _saldo_konta_grosze(conn, "210") == 0
    assert _suma_rejestru_zakupu(conn, "k_42") == Decimal("0")
    assert _suma_rejestru_zakupu(conn, "k_43") == Decimal("0")
    k_korekty = conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (kor,)
    ).fetchone()
    assert (Decimal(str(k_korekty[0])), Decimal(str(k_korekty[1]))) == (Decimal("-431.00"), Decimal("-99.13"))


def test_korekta_walutowa_w_spolce_zachowuje_kurs_dekretu_oryginalu_w_rejestrze(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Oryginał 100 EUR + 23 EUR jest zadekretowany po kursie 4,3100. Po zadekretowaniu w fakturze pierwotnej stoi kurs
    `kurs_nbp` 4,2000, a korekta -100 EUR i -23 EUR ma wejść po kursie dekretu oryginału (art. 31b ust. 1 ustawy o VAT).
    Asercje sięgają do wiersza korekty w `faktura_zakupu`: `netto_pln` -431,00 zł, `kurs_nbp` 4,3100, `oryginal_kurs_vat`
    4,3100, a rejestr VAT ma K_42 -431,00 zł i K_43 -99,13 zł.
    Ręcznie: 100,00 x 4,3100 = 431,00 zł; 23,00 x 4,3100 = 99,13 zł.
    Bez poprawki rejestru (`_zapisz_kurs_korekty_przed_rejestrem` przelicza korektę, gdy nie ma wiersza rejestru ani
    żywego dekretu) wiersz korekty dostaje kurs faktury 4,2000: `netto_pln` -420,00 zł, `kurs_nbp` 4,2000, a asercja
    na `netto_pln` pada. Same kwoty K_42 i K_43 z dekretu nie odróżniają tych dwóch wersji."""
    cfg, conn = spolka
    fz = _wstaw_fakture_zakupu(
        conn, nr_ksef=_NR_KSEF_FZ_EUR, numer="FZ 9/2027", waluta="EUR", netto="100.00", vat="23.00", brutto="123.00"
    )
    _zapisz_kurs_faktury(conn, fz, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")
    _dekret_zakupu_w_eur(cfg, conn, fz)
    conn.execute("UPDATE faktura_zakupu SET kurs_nbp = '4.2000' WHERE id = ?", (fz,))
    conn.commit()
    kor = _wstaw_korekte_walutowa(
        conn, nr_ksef=_NR_KSEF_KOR_EUR, numer="FK 9/2027", netto="-100.00", vat="-23.00", brutto="-123.00",
        data="2027-03-24", korygowana=_NR_KSEF_FZ_EUR, kurs_nbp="4,5000", tabela_nbp="062/A/NBP/2027",
    )

    _dekret_zakupu_w_eur(cfg, conn, kor)

    netto_pln, kurs_nbp, oryginal_kurs_vat = conn.execute(
        "SELECT netto_pln, kurs_nbp, oryginal_kurs_vat FROM faktura_zakupu WHERE id = ?", (kor,)
    ).fetchone()
    assert (Decimal(str(netto_pln)), Decimal(str(kurs_nbp)), Decimal(str(oryginal_kurs_vat))) == (
        Decimal("-431.00"), Decimal("4.3100"), Decimal("4.3100"),
    )
    k_korekty = conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (kor,)
    ).fetchone()
    assert (Decimal(str(k_korekty[0])), Decimal(str(k_korekty[1]))) == (Decimal("-431.00"), Decimal("-99.13"))


def test_korekta_walutowa_oryginal_spoza_programu_idzie_po_kursie_wpisanym_przez_czlowieka(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Korekta -100 EUR netto i -23 EUR VAT z 24.03.2027, oryginal (`_NR_KSEF_FZ_EUR`) spoza programu, kurs 4,5000
    w korekcie. Bez wpisu człowieka odmowa `ksiegi.korekta_waluta_bez_oryginalu` i zero nowych dekretów. Po wpisie kursu
    oryginału 4,3100 z tabeli 173/A/NBP/2027 dekret idzie po nim. Ręcznie: 100,00 x 4,3100 = 431,00 zł; 23,00 x 4,3100
    = 99,13 zł. Rejestr VAT: K_42 = -431,00, K_43 = -99,13."""
    cfg, conn = spolka
    kor = _wstaw_korekte_walutowa(
        conn, nr_ksef=_NR_KSEF_KOR_EUR, numer="FK 9/2027", netto="-100.00", vat="-23.00", brutto="-123.00",
        data="2027-03-24", korygowana=_NR_KSEF_FZ_EUR, kurs_nbp="4,5000", tabela_nbp="062/A/NBP/2027",
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        _dekret_zakupu_w_eur(cfg, conn, kor)
    assert blad.value.kod == "ksiegi.korekta_waluta_bez_oryginalu"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed

    uslugi_kursy.zapisz_kurs_oryginalu_korekty(
        conn, kor, kontekst=kontekst_testowy("kurs oryginalu korekty"), kurs_pit=Decimal("4.3000"),
        tabela_pit="173/A/NBP/2027", kurs_vat=Decimal("4.3100"), tabela_vat="173/A/NBP/2027",
        data_kursu=date(2027, 3, 9),
    )
    _dekret_zakupu_w_eur(cfg, conn, kor)

    k_korekty = conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (kor,)
    ).fetchone()
    assert (Decimal(str(k_korekty[0])), Decimal(str(k_korekty[1]))) == (Decimal("-431.00"), Decimal("-99.13"))
    # Dekret spółki: netto i VAT po kursie VAT (4,3100), a `dekret_kurs_waluty` niesie kurs VAT. Kurs PIT 4,3000
    # w dekrecie byłby błędem: netto ma tu kurs VAT, bo spółka nie liczy kosztu PIT.
    kursy = conn.execute(
        "SELECT k.kurs, k.zrodlo FROM dekret_kurs_waluty AS k JOIN dekret AS d ON d.id = k.dekret_id "
        "JOIN dokument AS dok ON dok.id = d.dokument_id WHERE dok.encja_id = ?",
        (kor,),
    ).fetchall()
    assert kursy and all(Decimal(str(kurs)) == Decimal("4.3100") and zrodlo == "faktura" for kurs, zrodlo in kursy)
    # Zapisy w groszach ze znakiem (`zapis.kwota_grosze`). Konto kosztu zakupu zaczyna się od 4 i nosi netto korekty.
    netto_grosze = conn.execute(
        "SELECT COALESCE(SUM(z.kwota_grosze), 0) FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
        "JOIN dokument AS dok ON dok.id = d.dokument_id "
        "WHERE dok.encja_id = ? AND dok.encja_typ = 'faktura_zakupu' AND z.konto_numer LIKE '4%'",
        (kor,),
    ).fetchone()[0]
    assert netto_grosze == -43100


def test_korekta_walutowa_bez_oryginalu_w_programie_odmawia_przed_dekretem(
    spolka: tuple[Konfiguracja, sqlite3.Connection],
) -> None:
    """Oryginał 100 EUR + 23 EUR jest w programie, ale bez dekretu, więc kursu nie ma skąd wziąć. Korekta -100 EUR
    i -23 EUR z własnym kursem 4,5000 nie może wejść po tym kursie. Oczekiwane: odmowa `ksiegi.korekta_waluta_bez_oryginalu`,
    dekret KOR nie powstaje i liczba dekretów się nie zmienia."""
    cfg, conn = spolka
    fz = _wstaw_fakture_zakupu(
        conn, nr_ksef=_NR_KSEF_FZ_EUR, numer="FZ 9/2027", waluta="EUR", netto="100.00", vat="23.00", brutto="123.00"
    )
    _zapisz_kurs_faktury(conn, fz, kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2027")
    kor = _wstaw_korekte_walutowa(
        conn, nr_ksef=_NR_KSEF_KOR_EUR, numer="FK 9/2027", netto="-100.00", vat="-23.00", brutto="-123.00",
        data="2027-03-24", korygowana=_NR_KSEF_FZ_EUR, kurs_nbp="4,5000", tabela_nbp="062/A/NBP/2027",
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        _dekret_zakupu_w_eur(cfg, conn, kor)

    assert blad.value.kod == "ksiegi.korekta_waluta_bez_oryginalu"
    # Komunikat podaje numer faktury pierwotnej, a nie instrukcję dla programisty ("podaj jej numer").
    assert "zadekretuj fakturę pierwotną FZ 9/2027" in str(blad.value)
    assert "podaj jej numer" not in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
