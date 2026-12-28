"""Testy `uslugi.wezwania`: bramka odmów przed zapisem, wystawienie PDF
z wpisem `wezwanie_wystawiono` w dzienniku zdarzeń i zatwierdzony kurs
rekompensaty. Fakturę zasiewa się jak `faktury.wystaw` zostawia ją:
wiersz w bazie, plik FA(3) na dysku i wiersze pozycji, żeby
`odtworz_z_bazy` miał z czego czytać."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury import wezwanie as dokument_wezwania
from eliczydlo.faktury.model import DaneFaktury, DaneKorekty, KursNbp, Podmiot, PozycjaFaktury
from eliczydlo.faktury.odtworz import buduj_fa3, odtworz_z_bazy
from eliczydlo.ksiegi import dekretacja, dziennik, osoba, plan_kont
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import rozrachunki as rozr
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import wezwania
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

NA_DZIEN = date(2026, 7, 19)
TERMIN = date(2026, 6, 29)


def _wystaw(*args, **kwargs):
    """Wystawienie z potwierdzonymi założeniami wezwania.
    Odmowę bez potwierdzenia sprawdza osobny test."""
    kwargs.setdefault("zalozenia_potwierdzone", True)
    return wezwania.wystaw(*args, **kwargs)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {
                "kod_urzedu_skarbowego": "2213",
                "nip_pracodawcow": ["9999999999"],
            },
            "jpk": {"kwota_przychodu_2024": "1000"},
            "sciezki": {"baza_danych": "dane/k.db", "eksport": "dane/eksport", "biezace": "biezace"},
        },
    )


_SPRZEDAWCA = Podmiot(
    nip=NIP_TESTOWY,
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_NABYWCA = Podmiot(
    nip="1111111111",
    nazwa="Gmina Testowa",
    adres_l1="ul. Urzędowa 5",
    adres_l2="00-002 Testowo",
)
_WYTWORZENIE = datetime(2026, 8, 25, 12, 0, 0)


def _zasiej_fakture(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    numer: str = "FV/2026/7/1",
    status: str = "przyjeta",
    z_terminem: bool = True,
    termin: date = TERMIN,
    data_wystawienia: date = date(2026, 6, 10),
    brutto: str = "1000.00",
    nabywca: Podmiot = _NABYWCA,
    iban: str | None = "PL61109010140000071219812874",
    korekta: DaneKorekty | None = None,
) -> int:
    if korekta is None:
        pozycje = (
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="szt",
                cena_netto=Decimal(brutto), stawka_vat="zw",
            ),
        )
    else:
        # Faktura korygująca: wiersz stanu przed korektą i wiersz po korekcie.
        pozycje = (
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="szt",
                cena_netto=Decimal("1000.00"), stawka_vat="zw", stan_przed=True,
            ),
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="szt",
                cena_netto=Decimal("800.00"), stawka_vat="zw",
            ),
        )
    dane = DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_wystawienia,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=nabywca,
        tryb_vat="zwolniony_113",
        pozycje=pozycje,
        termin_platnosci=termin if z_terminem else None,
        korekta=korekta,
    )
    sciezka_xml = tmp_path / f"{numer.replace('/', '_')}.xml"
    sciezka_xml.write_bytes(buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE))
    nr_w_roku = int(
        conn.execute(
            "SELECT COALESCE(MAX(nr_w_roku), 0) + 1 FROM faktura_sprzedazy WHERE rok = 2026"
        ).fetchone()[0]
    )
    kursor = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, sprzedawca_nip,
            nabywca_nip, nabywca_nazwa, nabywca_adres, nabywca_kod_kraju, nabywca_rodzaj_id, tryb_vat, netto, vat,
            brutto, status, sciezka_xml, rachunek_bankowy_iban
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            numer, 2026, nr_w_roku, data_wystawienia.isoformat(), NIP_TESTOWY, nabywca.nip,
            nabywca.nazwa, f"{nabywca.adres_l1}, {nabywca.adres_l2}", nabywca.kod_kraju, nabywca.rodzaj_id,
            "zwolniony_113",
            brutto, "0.00", brutto, status, str(sciezka_xml), iban,
        ),
    )
    faktura_id = int(kursor.lastrowid or 0)
    for lp, pozycja in enumerate(pozycje, start=1):
        wartosc = str(pozycja.cena_netto * (-1 if pozycja.stan_przed else 1))
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15
            ) VALUES (?, ?, 'Usługa', '1', 'szt', ?, ?, 'zw', '0.00', ?, 0)
            """,
            (faktura_id, lp, str(pozycja.cena_netto), wartosc, wartosc),
        )
    conn.commit()
    return faktura_id



_KONTRAHENT_UE = Podmiot(
    nip="123456789", nazwa="Kontrahent GmbH", adres_l1="Berliner Str. 1", adres_l2="10115 Berlin",
    kod_kraju="DE", rodzaj_id="vat_ue",
)


def _zasiej_fakture_eur(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    brutto: str,
    termin: date = TERMIN,
    data_wystawienia: date = date(2026, 6, 10),
) -> int:
    """Faktura sprzedaży w EUR, w trybie VAT: dostawa towaru do nabywcy z numerem VAT UE (DE), stawka 0 WDT,
    kurs NBP 4,3100 z tabeli 173/A/NBP/2026 (VAT i PIT). Zapisana jak `wystaw`: XML i wiersz bazy zgadzają się
    co do waluty, kursów i kraju nabywcy, więc odtworzenie faktury nie odmawia przed sprawdzeniem wezwania.
    Wartość 0 WDT: VAT 0,00, netto i brutto równe kwocie z argumentu."""
    kurs = KursNbp(waluta="EUR", kurs=Decimal("4.3100"), tabela="173/A/NBP/2026", data_publikacji=date(2026, 6, 9))
    dane = DaneFaktury(
        jst=False, gv=False,
        numer=f"FV/2026/EUR/{brutto}",
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_wystawienia,
        miejsce_wystawienia="Testowo",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_KONTRAHENT_UE,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Dostawa towaru", ilosc=Decimal("1"), jm="szt",
                cena_netto=Decimal(brutto), stawka_vat="0 WDT",
            ),
        ),
        termin_platnosci=termin,
        waluta="EUR",
        kurs=kurs,
        kurs_pit=kurs,
    )
    sciezka_xml = tmp_path / f"FV_EUR_{brutto}.xml"
    sciezka_xml.write_bytes(buduj_fa3(dane, data_wytworzenia=_WYTWORZENIE))
    nr_w_roku = int(
        conn.execute("SELECT COALESCE(MAX(nr_w_roku), 0) + 1 FROM faktura_sprzedazy WHERE rok = 2026").fetchone()[0]
    )
    kursor = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, sprzedawca_nip,
            nabywca_nip, nabywca_nazwa, nabywca_adres, nabywca_kod_kraju, nabywca_rodzaj_id, tryb_vat,
            netto, vat, brutto, status, sciezka_xml, rachunek_bankowy_iban,
            waluta, kurs_nbp, tabela_nbp, data_publikacji_kursu, kurs_pit_nbp, tabela_pit_nbp, data_publikacji_pit_kursu
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            dane.numer, 2026, nr_w_roku, data_wystawienia.isoformat(), NIP_TESTOWY,
            _KONTRAHENT_UE.nip, _KONTRAHENT_UE.nazwa, "Berliner Str. 1, 10115 Berlin", "DE", "vat_ue", "vat",
            brutto, "0.00", brutto, "przyjeta", str(sciezka_xml), "PL61109010140000071219812874",
            "EUR", "4.3100", "173/A/NBP/2026", "2026-06-09", "4.3100", "173/A/NBP/2026", "2026-06-09",
        ),
    )
    faktura_id = int(kursor.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15
        ) VALUES (?, 1, 'Dostawa towaru', '1', 'szt', ?, ?, '0 WDT', '0.00', ?, 0)
        """,
        (faktura_id, brutto, brutto, brutto),
    )
    conn.commit()
    return faktura_id

def test_przygotuj_liczy_odsetki_przez_okna_obwieszczen_i_prog_rekompensaty(
    conn, cfg, tmp_path
):
    faktura_id = _zasiej_fakture(conn, tmp_path)

    propozycja = wezwania.przygotuj(
        cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy()
    )

    assert propozycja.numer == "FV/2026/7/1"
    assert propozycja.zaleglosc == Decimal("1000.00")
    assert propozycja.termin_platnosci == TERMIN
    assert propozycja.dzien_pobrania_kursu == date(2026, 6, 1)
    assert propozycja.rekompensata_euro == Decimal("40")
    # 1000 * 14% * 1 / 365 = 0,38; 1000 * 13,75% * 19 / 365 = 7,16.
    assert [(o.dni, o.stopa, o.kwota) for o in propozycja.odsetki.okresy] == [
        (1, Decimal("0.14"), Decimal("0.38")),
        (19, Decimal("0.1375"), Decimal("7.16")),
    ]
    assert propozycja.odsetki.suma == Decimal("7.54")


def test_przygotuj_odmawia_przed_terminem_i_przyszlego_dnia(conn, cfg, tmp_path):
    faktura_id = _zasiej_fakture(conn, tmp_path)

    with pytest.raises(FakturyError, match="nie jest jeszcze po terminie"):
        wezwania.przygotuj(
            cfg, conn, faktura_id, TERMIN, kontekst=kontekst_testowy()
        )
    with pytest.raises(NieprawidloweDaneError, match="przyszłości"):
        wezwania.przygotuj(
            cfg, conn, faktura_id, date(2030, 1, 1), kontekst=kontekst_testowy()
        )


def test_przygotuj_odmawia_dla_szkicu(conn, cfg, tmp_path):
    faktura_id = _zasiej_fakture(conn, tmp_path, status="robocza")

    with pytest.raises(FakturyError, match="robocza"):
        wezwania.przygotuj(
            cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy()
        )


def test_przygotuj_odmawia_dla_oplaconej_faktury(conn, cfg, tmp_path):
    """Opłacona = ma pozycję wyciągu przypiętą przez dopasowanie —
    ten sam predykat co raport rozrachunków."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, faktura_sprzedazy_id
        ) VALUES ('PL61', '2026-07-05', '1000.00', 'zapłata', 'w.mt940',
                  'mt940', 'hash-1', ?)
        """,
        (faktura_id,),
    )
    conn.commit()

    with pytest.raises(FakturyError, match="wpłatę"):
        wezwania.przygotuj(
            cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy()
        )


def test_przygotuj_odmawia_dla_faktury_oplaconej_wplata_rozdzielona(conn, cfg, tmp_path):
    """Wpłata 1000,00 zł z wyciągu rozdzielona przydziałem 1000,00 zł na fakturę 1000,00 zł.
    FK `wyciag_pozycja.faktura_sprzedazy_id` jest NULL, więc odmowa idzie tylko przez przydział:
    zaległość po wpłacie wynosi 1000,00 - 1000,00 = 0, wezwanie nie powstaje."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    pozycja_id = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji
        ) VALUES ('PL61', '2026-07-05', '1000.00', 'zapłata rozdzielona', 'w.mt940',
                  'mt940', 'hash-rozdzial')
        """
    ).lastrowid
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) "
        "VALUES (?, ?, 100000)",
        (pozycja_id, faktura_id),
    )
    conn.commit()

    with pytest.raises(FakturyError) as blad:
        wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())
    assert blad.value.kod == "wezwanie.oplacona"


def test_przygotuj_odmawia_gdy_zaplata_jest_poza_wyciagiem(conn, cfg, tmp_path):
    """Zapłata gotówką z ewidencji metody kasowej nie ma wiersza w wyciągu, a wezwanie byłoby nieprawdziwe."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2026-07-05', '1000.00')",
        (faktura_id,),
    )
    conn.commit()

    with pytest.raises(FakturyError) as blad:
        wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())
    assert blad.value.kod == "wezwanie.oplacona"


def test_przygotuj_odmawia_gdy_zaplata_rozliczona_w_ksiegach_spolki(conn, cfg, tmp_path):
    """Spółka: faktura zadekretowana, a zapłata gotówką rozliczona w księgach (rozliczenie_rozrachunku).
    Nie ma wiersza w wyciągu ani metody kasowej, więc tylko ta gałąź UNION odmawia. Ręcznie: faktura
    1000,00 zł, zapłata 1000,00 zł gotówką, rozrachunek zdjęty do zera. Wezwanie na 1000,00 zł byłoby nieprawdziwe."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, kwota_brutto, sciezka, "
        "zrodlo, encja_typ, encja_id) VALUES ('faktura_sprzedazy', 'FV/2026/7/1', '1111111111', '2026-06-10', "
        "'1000.00', 'faktury/FV_2026_7_1.xml', 'wystawienie', 'faktura_sprzedazy', ?)",
        (faktura_id,),
    )
    conn.commit()
    plan_kont.zasiej_plan_kont(conn, obowiazuje_od=date(2026, 1, 1))
    ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    konto = rozr.zapewnij_konto_rozrachunkowe(
        conn, nip="1111111111", obowiazuje_od=date(2026, 1, 1), konto_syntetyczne="200"
    )
    dokument_id = conn.execute(
        "SELECT id FROM dokument WHERE encja_typ = 'faktura_sprzedazy' AND encja_id = ?", (faktura_id,)
    ).fetchone()[0]
    sprzedaz_id = dziennik.zaksieguj(
        conn,
        data_operacji=date(2026, 6, 10),
        data_zaksiegowania=date(2026, 6, 10),
        opis="Sprzedaż FV/2026/7/1",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal("1000.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
        ],
        dokument_id=dokument_id,
    )
    zapis_faktury = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (sprzedaz_id, konto)
    ).fetchone()[0]
    rozrachunek_id = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=TERMIN)
    wplata_id = dziennik.zaksieguj(
        conn,
        data_operacji=date(2026, 6, 30),
        data_zaksiegowania=date(2026, 6, 30),
        opis="Zapłata gotówką",
        pozycje=[
            PozycjaDekretu("100", "Wn", Decimal("1000.00")),
            PozycjaDekretu(konto, "Ma", Decimal("1000.00")),
        ],
    )
    zapis_wplaty = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (wplata_id, konto)
    ).fetchone()[0]
    rozr.rozlicz(conn, rozrachunek_id=rozrachunek_id, zapis_id=zapis_wplaty)
    conn.commit()

    with pytest.raises(FakturyError) as blad:
        wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())
    assert blad.value.kod == "wezwanie.oplacona"

    with pytest.raises(FakturyError) as blad_wystaw:
        _wystaw(cfg, conn, faktura_id, na_dzien=NA_DZIEN, dzien_wystawienia=NA_DZIEN, kontekst=kontekst_testowy())
    assert blad_wystaw.value.kod == "wezwanie.oplacona"


def _zasiej_ksiegi(conn: sqlite3.Connection, faktura_id: int) -> tuple[str, int]:
    """Dokument faktury, plan kont, okres, osoba odpowiedzialna i konto rozrachunkowe kontrahenta.
    Zwraca (konto rozrachunkowe, identyfikator dokumentu)."""
    conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, kwota_brutto, sciezka, "
        "zrodlo, encja_typ, encja_id) VALUES ('faktura_sprzedazy', 'FV/2026/7/1', '1111111111', '2026-06-10', "
        "'1000.00', 'faktury/FV_2026_7_1.xml', 'wystawienie', 'faktura_sprzedazy', ?)",
        (faktura_id,),
    )
    conn.commit()
    plan_kont.zasiej_plan_kont(conn, obowiazuje_od=date(2026, 1, 1))
    ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    konto = rozr.zapewnij_konto_rozrachunkowe(
        conn, nip="1111111111", obowiazuje_od=date(2026, 1, 1), konto_syntetyczne="200"
    )
    dokument_id = conn.execute(
        "SELECT id FROM dokument WHERE encja_typ = 'faktura_sprzedazy' AND encja_id = ?", (faktura_id,)
    ).fetchone()[0]
    conn.commit()
    return konto, dokument_id


def _zaksieguj_sprzedaz(
    conn: sqlite3.Connection, *, konto: str, dokument_id: int, kwota: Decimal
) -> tuple[int, int]:
    """Dekret sprzedaży (Wn konto rozrachunkowe, Ma 700) i jego otwarty rozrachunek.
    Zwraca (identyfikator dekretu, identyfikator rozrachunku)."""
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=date(2026, 6, 10),
        data_zaksiegowania=date(2026, 6, 10),
        opis="Sprzedaż FV/2026/7/1",
        pozycje=[
            PozycjaDekretu(konto, "Wn", kwota),
            PozycjaDekretu("700", "Ma", kwota),
        ],
        dokument_id=dokument_id,
    )
    zapis_faktury = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (dekret_id, konto)
    ).fetchone()[0]
    rozrachunek_id = rozr.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=TERMIN)
    conn.commit()
    return dekret_id, rozrachunek_id


def _zasiej_roz_z_zaliczka(conn: sqlite3.Connection, tmp_path: Path) -> tuple[int, str, int]:
    """Faktura ROZ: rozrachunek sprzedaży 10 000,00 zł (7 000,00 zł reszty i 3 000,00 zł zaliczki),
    zdjęty 3 000,00 zł dekretem rozliczenia zaliczek. Brutto faktury w bazie to reszta do zapłaty.
    Zwraca (identyfikator faktury, konto rozrachunkowe, identyfikator rozrachunku)."""
    faktura_id = _zasiej_fakture(conn, tmp_path, brutto="7000.00")
    konto, dokument_id = _zasiej_ksiegi(conn, faktura_id)
    _, rozrachunek_id = _zaksieguj_sprzedaz(
        conn, konto=konto, dokument_id=dokument_id, kwota=Decimal("10000.00")
    )
    rozliczenie_id = dziennik.zaksieguj(
        conn,
        data_operacji=date(2026, 6, 10),
        data_zaksiegowania=date(2026, 6, 10),
        opis="Rozliczenie zaliczek w fakturze FV/2026/7/1",
        pozycje=[
            PozycjaDekretu("201", "Wn", Decimal("3000.00")),
            PozycjaDekretu(konto, "Ma", Decimal("3000.00")),
        ],
    )
    zapis_rozliczenia = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (rozliczenie_id, konto)
    ).fetchone()[0]
    rozr.rozlicz(
        conn, rozrachunek_id=rozrachunek_id, zapis_id=zapis_rozliczenia, kwota=Decimal("3000.00")
    )
    conn.execute(
        "INSERT INTO dekret_pomocniczy_faktury (dekret_id, faktura_id, rola) "
        "VALUES (?, ?, 'rozliczenie_zaliczek')",
        (rozliczenie_id, faktura_id),
    )
    conn.commit()
    return faktura_id, konto, rozrachunek_id


def test_przygotuj_roz_z_zaliczka_daje_wezwanie_na_reszte(conn, cfg, tmp_path):
    """Rozliczenie zaliczek w fakturze ROZ nie jest zapłatą: zaliczka 3 000,00 zł jest częścią faktury,
    a zapłaty reszty nie ma. Wezwanie na 7 000,00 zł, nie odmowa."""
    faktura_id, _, _ = _zasiej_roz_z_zaliczka(conn, tmp_path)

    propozycja = wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())

    assert propozycja.zaleglosc == Decimal("7000.00")


def test_przygotuj_roz_odmawia_gdy_reszta_zaplacona_gotowka(conn, cfg, tmp_path):
    """Gotówka za resztę faktury ROZ zdejmuje rozrachunek zapisem spoza faktury, więc wezwanie byłoby
    nieprawdziwe. Ręcznie: 7 000,00 zł gotówką zdjęte z rozrachunku 7 000,00 zł."""
    faktura_id, konto, rozrachunek_id = _zasiej_roz_z_zaliczka(conn, tmp_path)
    wplata_id = dziennik.zaksieguj(
        conn,
        data_operacji=date(2026, 6, 30),
        data_zaksiegowania=date(2026, 6, 30),
        opis="Zapłata gotówką reszty",
        pozycje=[
            PozycjaDekretu("100", "Wn", Decimal("7000.00")),
            PozycjaDekretu(konto, "Ma", Decimal("7000.00")),
        ],
    )
    zapis_wplaty = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (wplata_id, konto)
    ).fetchone()[0]
    rozr.rozlicz(conn, rozrachunek_id=rozrachunek_id, zapis_id=zapis_wplaty)
    conn.commit()

    with pytest.raises(FakturyError) as blad:
        wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())
    assert blad.value.kod == "wezwanie.oplacona"


def test_przygotuj_po_stornie_i_ponownym_dekrecie_daje_wezwanie(conn, cfg, tmp_path):
    """Storno dekretu domyka stary rozrachunek swoim zapisem, a ponowne zadekretowanie otwiera nowy.
    Żadnej zapłaty nie ma, więc wezwanie na 1 000,00 zł. Odmowa wynikałaby ze stornowanego dekretu."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    konto, dokument_id = _zasiej_ksiegi(conn, faktura_id)
    pierwszy_dekret, _ = _zaksieguj_sprzedaz(
        conn, konto=konto, dokument_id=dokument_id, kwota=Decimal("1000.00")
    )
    dekretacja.stornuj_dekret(
        conn,
        dekret_id=pierwszy_dekret,
        data_zaksiegowania=date(2026, 6, 20),
        opis="Storno sprzedaży FV/2026/7/1",
    )
    conn.commit()
    _zaksieguj_sprzedaz(conn, konto=konto, dokument_id=dokument_id, kwota=Decimal("1000.00"))

    propozycja = wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())

    assert propozycja.zaleglosc == Decimal("1000.00")


def test_przygotuj_odmawia_bez_terminu_w_dokumencie(conn, cfg, tmp_path):
    faktura_id = _zasiej_fakture(conn, tmp_path, z_terminem=False)

    with pytest.raises(FakturyError, match="terminu płatności"):
        wezwania.przygotuj(
            cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy()
        )


def test_przygotuj_odmawia_bez_rachunku_do_zaplaty(conn, cfg, tmp_path):
    faktura_id = _zasiej_fakture(conn, tmp_path, iban=None)

    with pytest.raises(FakturyError, match="rachunku"):
        wezwania.przygotuj(
            cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy()
        )


def test_rachunek_z_faktury_a_bez_niej_z_kartoteki(conn, cfg, tmp_path):
    """Snapshot faktury wygrywa z kartoteką; faktura bez zapisanego
    rachunku bierze rachunek domyślny z kartoteki (wezwanie jest nowym
    dokumentem wierzyciela, nie przedrukiem)."""
    # Rachunek domyślny w kartotece istnieje już przed pierwszym `przygotuj`: test sprawdza pierwszeństwo
    # snapshotu nad kartoteką, a nie samo to, że kartoteka jest pusta.
    conn.execute(
        """
        INSERT INTO rachunek_bankowy (
            wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban,
            nazwa_banku, waluta, zrodlo, aktywny, domyslny
        ) VALUES ('wlasny', ?, 'Testowa', 'PL22111111111111111111111111',
                  'Bank Kartoteki', 'PLN', 'recznie', 1, 1)
        """,
        (NIP_TESTOWY,),
    )
    conn.commit()
    z_faktury = _zasiej_fakture(conn, tmp_path, iban="PL11111111111111111111111111")
    propozycja = wezwania.przygotuj(
        cfg, conn, z_faktury, NA_DZIEN, kontekst=kontekst_testowy()
    )
    assert propozycja.rachunek == "PL11111111111111111111111111"

    z_kartoteki = _zasiej_fakture(
        conn, tmp_path, numer="FV/2026/7/2", iban=None
    )
    propozycja2 = wezwania.przygotuj(
        cfg, conn, z_kartoteki, NA_DZIEN, kontekst=kontekst_testowy()
    )
    assert propozycja2.rachunek == "PL22111111111111111111111111"


def test_wystaw_zapisuje_pdf_i_wpis_dziennika_bez_rekompensaty(conn, cfg, tmp_path):
    faktura_id = _zasiej_fakture(conn, tmp_path)
    przed = int(
        conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'wezwanie_wystawiono'"
        ).fetchone()[0]
    )

    wynik = _wystaw(
        cfg,
        conn,
        faktura_id,
        na_dzien=NA_DZIEN,
        dzien_wystawienia=NA_DZIEN,
        kontekst=kontekst_testowy(),
    )

    assert wynik.sciezka.is_file()
    assert wynik.sciezka.read_bytes().startswith(b"%PDF-")
    assert wynik.zaleglosc == Decimal("1000.00")
    assert wynik.odsetki == Decimal("7.54")
    assert wynik.rekompensata is None
    assert wynik.razem == Decimal("1007.54")
    assert wynik.termin_zaplaty == NA_DZIEN + timedelta(days=7)
    assert wynik.sciezka == cfg.sciezka("biezace") / "2026" / "wezwania" / (
        "FV_2026_7_1-wezwanie-2026-07-19.pdf"
    )
    po = int(
        conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'wezwanie_wystawiono'"
        ).fetchone()[0]
    )
    assert po == przed + 1


def test_wystaw_niesie_strony_numer_i_rachunek_do_dokumentu(conn, cfg, tmp_path, monkeypatch):
    """Wezwanie ma wierzyciela i dłużnika na swoich miejscach, numer faktury i rachunek z faktury.
    PDF rysuje dokładnie bloki z `bloki_wezwania(dane)` (`zbuduj_pdf`), a w venv nie ma czytnika tekstu PDF,
    więc napisy czytamy z bloków przechwyconego `DaneWezwania`. Zamiana wierzyciela z dłużnikiem albo zły
    rachunek w budowie `DaneWezwania` zmienia te napisy i test jest czerwony."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    przekazane: list[dokument_wezwania.DaneWezwania] = []
    zbuduj = dokument_wezwania.zbuduj_pdf

    def przechwyc(dane, sciezka):
        przekazane.append(dane)
        return zbuduj(dane, sciezka)

    monkeypatch.setattr(dokument_wezwania, "zbuduj_pdf", przechwyc)

    _wystaw(
        cfg,
        conn,
        faktura_id,
        na_dzien=NA_DZIEN,
        dzien_wystawienia=NA_DZIEN,
        kontekst=kontekst_testowy(),
    )

    (dane,) = przekazane
    teksty = [blok.tekst for blok in dokument_wezwania.bloki_wezwania(dane) if blok.rodzaj == "akapit"]
    i = teksty.index("Dłużnik:")
    assert teksty[i - 3 : i] == [
        "kowalski.example Jan Kowalski",
        f"NIP {NIP_TESTOWY}",
        "ul. Testowa 1, 00-001 Warszawa",
    ]
    assert teksty[i + 1 : i + 4] == ["Gmina Testowa", "NIP 1111111111", "ul. Urzędowa 5, 00-002 Testowo"]
    assert any(t.startswith("Faktura FV/2026/7/1 z dnia 2026-06-10 ") for t in teksty)
    k = next(n for n, t in enumerate(teksty) if t.startswith("Zapłaty zaległości"))
    assert teksty[k + 1] == "PL61109010140000071219812874"


def test_wystaw_z_rekompensata_wymaga_zatwierdzonego_kursu(conn, cfg, tmp_path):
    """Kurs bez tabeli albo bez dnia publikacji nie da się sprawdzić
    względem tabel NBP — odmowa PRZED liczeniem i przed zapisem."""
    faktura_id = _zasiej_fakture(conn, tmp_path)

    with pytest.raises(NieprawidloweDaneError, match="kursu euro"):
        _wystaw(
            cfg, conn, faktura_id, na_dzien=NA_DZIEN, z_rekompensata=True,
            kurs_tekst="", tabela="103/A/NBP/2026", data_kursu_tekst="2026-05-29",
            kontekst=kontekst_testowy(),
        )
    with pytest.raises(NieprawidloweDaneError, match="tabeli NBP"):
        _wystaw(
            cfg, conn, faktura_id, na_dzien=NA_DZIEN, z_rekompensata=True,
            kurs_tekst="4,2322", tabela="", data_kursu_tekst="2026-05-29",
            kontekst=kontekst_testowy(),
        )
    with pytest.raises(NieprawidloweDaneError, match="RRRR-MM-DD"):
        _wystaw(
            cfg, conn, faktura_id, na_dzien=NA_DZIEN, z_rekompensata=True,
            kurs_tekst="4,2322", tabela="103/A/NBP/2026", data_kursu_tekst="30.06.2026",
            kontekst=kontekst_testowy(),
        )
    with pytest.raises(NieprawidloweDaneError, match="nie jest dodatni"):
        _wystaw(
            cfg, conn, faktura_id, na_dzien=NA_DZIEN, z_rekompensata=True,
            kurs_tekst="0,00", tabela="103/A/NBP/2026", data_kursu_tekst="2026-05-29",
            kontekst=kontekst_testowy(),
        )


def test_wystaw_z_rekompensata_przelicza_euro_na_zl_i_wpisuje_kurs_do_dziennika(
    conn, cfg, tmp_path
):
    faktura_id = _zasiej_fakture(conn, tmp_path)

    wynik = _wystaw(
        cfg,
        conn,
        faktura_id,
        na_dzien=NA_DZIEN,
        z_rekompensata=True,
        kurs_tekst="4,2322",
        tabela="103/A/NBP/2026",
        data_kursu_tekst="2026-05-29",
        kontekst=kontekst_testowy(),
    )

    assert wynik.rekompensata == Decimal("169.29")
    assert wynik.razem == Decimal("1176.83")
    assert wynik.kurs == "4,2322"
    assert wynik.kurs_tabela == "103/A/NBP/2026"
    assert wynik.kurs_dzien == date(2026, 5, 29)
    wpis = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'wezwanie_wystawiono' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert '"kurs_tabela": "103/A/NBP/2026"' in wpis
    assert '"kurs": "4.2322"' in wpis


def test_wystaw_odmowa_nie_zostawia_sladu(conn, cfg, tmp_path):
    """Reguła twarda 8: wszystkie odmowy stoją PRZED transakcją i zapisem,
    więc odmówione wystawienie nie zostawia ani pliku, ani wpisu."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    zmiany_przed = conn.total_changes
    wpisow_przed = int(
        conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]
    )

    with pytest.raises(FakturyError):
        _wystaw(
            cfg, conn, faktura_id, na_dzien=TERMIN, kontekst=kontekst_testowy()
        )

    assert conn.total_changes == zmiany_przed
    assert (
        int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])
        == wpisow_przed
    )


def test_opis_wyniku_mowi_co_zapisano(conn, cfg, tmp_path):
    faktura_id = _zasiej_fakture(conn, tmp_path)
    wynik = _wystaw(
        cfg, conn, faktura_id, na_dzien=NA_DZIEN, kontekst=kontekst_testowy()
    )

    opis = wezwania.opis_wyniku(wynik)

    assert "FV/2026/7/1" in opis
    assert "wezwanie_wystawiono" in opis
    assert str(wynik.sciezka) in opis


def test_odsetki_od_dnia_po_terminie_termin_10_03_zaplata_11_03_daje_jeden_dzien(
    conn, cfg, tmp_path
):
    """Termin 10.03, naliczenie 11.03: wymagalność to 11.03 (art. 7 ust. 1),
    więc jeden dzień odsetek w oknie 14% (1.01-30.06.2026):
    1000 * 14% * 1 / 365 = 0,38. Kurs z ostatniego dnia roboczego lutego,
    czyli pobranie na 1.03."""
    faktura_id = _zasiej_fakture(
        conn, tmp_path, termin=date(2026, 3, 10), data_wystawienia=date(2026, 2, 24)
    )

    propozycja = wezwania.przygotuj(
        cfg, conn, faktura_id, date(2026, 3, 11), kontekst=kontekst_testowy()
    )

    assert propozycja.odsetki.od == date(2026, 3, 11)
    assert propozycja.odsetki.dni == 1
    assert [(o.od, o.do, o.stopa, o.kwota) for o in propozycja.odsetki.okresy] == [
        (date(2026, 3, 11), date(2026, 3, 11), Decimal("0.14"), Decimal("0.38")),
    ]
    assert propozycja.odsetki.suma == Decimal("0.38")
    assert propozycja.dzien_pobrania_kursu == date(2026, 3, 1)


def test_odsetki_przez_granice_okien_i_kurs_z_miesiaca_wymagalnosci(conn, cfg, tmp_path):
    """Termin 30.06, naliczenie 1.07: jedyny dzień odsetek to 1.07, już w oknie
    13,75%. Wersja liczona od terminu dałaby dwa okresy i kurs z 1.06, więc
    ten przypadek trzyma obie mutacje naraz."""
    faktura_id = _zasiej_fakture(
        conn, tmp_path, termin=date(2026, 6, 30), data_wystawienia=date(2026, 6, 16)
    )

    propozycja = wezwania.przygotuj(
        cfg, conn, faktura_id, date(2026, 7, 1), kontekst=kontekst_testowy()
    )

    assert propozycja.odsetki.od == date(2026, 7, 1)
    assert [(o.od, o.do, o.dni, o.stopa, o.kwota) for o in propozycja.odsetki.okresy] == [
        (date(2026, 7, 1), date(2026, 7, 1), 1, Decimal("0.1375"), Decimal("0.38")),
    ]
    assert propozycja.dzien_pobrania_kursu == date(2026, 7, 1)


def _nabywca_bez_nip_w_xml(conn: sqlite3.Connection, faktura_id: int, zamiennik: str) -> None:
    """Podmienia NIP nabywcy w pliku XML faktury z bazy. Baza zostaje bez zmian
    (`nabywca_nip` nadal 1111111111), więc odmowa nie może się oprzeć na kolumnie
    z bazy, tylko na dokumencie."""
    sciezka = Path(
        conn.execute(
            "SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()[0]
    )
    xml = sciezka.read_text(encoding="utf-8")
    assert xml.count(f"<NIP>{_NABYWCA.nip}</NIP>") == 1
    sciezka.write_text(
        xml.replace(f"<NIP>{_NABYWCA.nip}</NIP>", zamiennik), encoding="utf-8"
    )


@pytest.mark.parametrize("zamiennik", ["<BrakID>1</BrakID>", "<NIP>   </NIP>"])
def test_nabywca_bez_nip_dostaje_odmowe_przed_zapisem(conn, cfg, tmp_path, zamiennik):
    """FA(3) nabywcy bez NIP niesie `BrakID` zamiast `NIP`. Odmowa `brak_nip`
    musi przyjść z dokumentu, nie z kolumny w bazie, i nie może zostawić ani
    pliku, ani wpisu, ani zmiany w bazie."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    _nabywca_bez_nip_w_xml(conn, faktura_id, zamiennik)
    zmiany_przed = conn.total_changes
    wpisow_przed = int(
        conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]
    )

    with pytest.raises(FakturyError) as przygotowanie:
        wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())
    assert przygotowanie.value.kod == "wezwanie.brak_nip"

    with pytest.raises(FakturyError) as wystawienie:
        _wystaw(
            cfg, conn, faktura_id, na_dzien=NA_DZIEN, kontekst=kontekst_testowy()
        )
    assert wystawienie.value.kod == "wezwanie.brak_nip"

    assert not wezwania.sciezka_pliku(cfg, "FV/2026/7/1", date.today()).exists()
    assert conn.total_changes == zmiany_przed
    assert (
        int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])
        == wpisow_przed
    )


def test_nabywca_z_vat_ue_po_terminie_dostaje_odmowe_przed_zapisem(conn, cfg, tmp_path):
    """Faktura 2000,00 zł po terminie dla nabywcy z numerem VAT UE (DE, 123456789), bez polskiego NIP.
    Program nie czyta zagranicznego identyfikatora, więc nie stwierdzi statusu przedsiębiorcy i wezwania nie wystawi.
    Ręcznie: termin 16.11.2026, naliczenie 26.12.2026, zaległość 2000,00 zł. Odmowa `brak_nip` przed PDF
    i przed wpisem w dzienniku zdarzeń."""
    faktura_id = _zasiej_fakture(
        conn, tmp_path, brutto="2000.00", termin=date(2026, 11, 16), nabywca=_KONTRAHENT_UE
    )
    dzien = date(2026, 12, 26)
    zmiany_przed = conn.total_changes
    wpisow_przed = int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])

    with pytest.raises(FakturyError) as przygotowanie:
        wezwania.przygotuj(cfg, conn, faktura_id, dzien, kontekst=kontekst_testowy())
    assert przygotowanie.value.kod == "wezwanie.brak_nip"

    with pytest.raises(FakturyError) as wystawienie:
        _wystaw(cfg, conn, faktura_id, na_dzien=dzien, kontekst=kontekst_testowy())
    assert wystawienie.value.kod == "wezwanie.brak_nip"

    assert not wezwania.sciezka_pliku(cfg, "FV/2026/7/1", date.today()).exists()
    assert conn.total_changes == zmiany_przed
    assert int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]) == wpisow_przed


def test_wezwanie_z_polskim_nip_po_terminie_liczy_odsetki_i_rekompensate(conn, cfg, tmp_path):
    """Faktura 2460,00 zł, polski NIP, termin 16.11.2026, naliczenie 26.12.2026.
    Ręcznie: wymagalność od 17.11.2026, dni od 17.11 do 26.12 włącznie: 14 + 26 = 40.
    Stopa od 1.07.2026 to 13,75%: 2460 * 0,1375 * 40 / 365 = 37,0684, czyli 37,07 zł.
    Rekompensata 40 euro bez zmian."""
    faktura_id = _zasiej_fakture(conn, tmp_path, brutto="2460.00", termin=date(2026, 11, 16))

    propozycja = wezwania.przygotuj(cfg, conn, faktura_id, date(2026, 12, 26), kontekst=kontekst_testowy())

    assert propozycja.zaleglosc == Decimal("2460.00")
    assert propozycja.rekompensata_euro == Decimal("40")
    assert propozycja.odsetki.suma == Decimal("37.07")


def _zasiej_korekte(conn: sqlite3.Connection, tmp_path: Path, faktura_id: int, status: str) -> int:
    """Korekta FK do `faktura_id` w podanym statusie, z prawdziwym XML korekty
    (RodzajFaktury=KOR). Zwykły XML FA dałby `dane.korekta` puste i odmowa
    `wezwanie.korekta` nie miałaby czego sprawdzać. Schemat (migracja 0041)
    wymaga dla serii FK i `koryguje_fakture_id`, i `typ_korekty`."""
    korekta_id = _zasiej_fakture(
        conn,
        tmp_path,
        numer="FK/2026/7/1",
        status=status,
        brutto="-200.00",
        korekta=DaneKorekty(
            przyczyna="Obniżenie ceny usługi",
            typ=1,
            data_wystawienia_korygowanej=date(2026, 6, 10),
            numer_korygowanej="FV/2026/7/1",
            nr_ksef_korygowanej="NRKSEF-TESTOWY-1",
            # Brutto faktury korygowanej (zw, 1000,00 zł), tak jak zaległość w tym teście.
            kwota_przed=Decimal("1000.00"),
        ),
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', koryguje_fakture_id = ?, typ_korekty = 1 "
        "WHERE id = ?",
        (faktura_id, korekta_id),
    )
    conn.commit()
    return korekta_id


@pytest.mark.parametrize("status_korekty", ["wyslana", "przyjeta", "offline"])
def test_korekta_w_obrocie_blokuje_wezwanie_przed_zapisem(conn, cfg, tmp_path, status_korekty):
    """Korekta w obrocie zmienia zaległość, a program jej
    nie przelicza, więc kwota z faktury pierwotnej byłaby nieprawdziwa.
    Odmowa idzie przed jakimkolwiek zapisem."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    _zasiej_korekte(conn, tmp_path, faktura_id, status_korekty)
    wpisow_przed = int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])

    with pytest.raises(FakturyError) as przygotowanie:
        wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())
    assert przygotowanie.value.kod == "wezwanie.skorygowana"

    with pytest.raises(FakturyError) as wystawienie:
        _wystaw(cfg, conn, faktura_id, na_dzien=NA_DZIEN, kontekst=kontekst_testowy())
    assert wystawienie.value.kod == "wezwanie.skorygowana"

    assert (
        int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])
        == wpisow_przed
    )


def test_korekta_poza_obrotem_nie_blokuje_wezwania(conn, cfg, tmp_path):
    """Szkic korekty nie wyszedł do nabywcy, więc zaległość się nie zmieniła."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    _zasiej_korekte(conn, tmp_path, faktura_id, "robocza")

    propozycja = wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())

    assert propozycja.zaleglosc == Decimal("1000.00")


def test_wezwanie_nie_powstaje_dla_faktury_korygujacej(conn, cfg, tmp_path):
    """Faktura korygująca (XML RodzajFaktury=KOR) nie dostaje wezwania: jej
    zaległość to różnica, a wezwanie liczy się dla faktury podstawowej.
    Odmowa idzie przed zapisem, także przez wystawienie."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    korekta_id = _zasiej_korekte(conn, tmp_path, faktura_id, "przyjeta")
    assert odtworz_z_bazy(conn, korekta_id).korekta is not None
    wpisow_przed = int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])

    with pytest.raises(FakturyError) as przygotowanie:
        wezwania.przygotuj(cfg, conn, korekta_id, NA_DZIEN, kontekst=kontekst_testowy())
    assert przygotowanie.value.kod == "wezwanie.korekta"

    with pytest.raises(FakturyError) as wystawienie:
        _wystaw(cfg, conn, korekta_id, na_dzien=NA_DZIEN, kontekst=kontekst_testowy())
    assert wystawienie.value.kod == "wezwanie.korekta"

    assert (
        int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])
        == wpisow_przed
    )


def test_data_publikacji_kursu_musi_byc_dniem_z_art_10_ust_1a(conn, cfg, tmp_path):
    """Termin 29.06 daje wymagalność 30.06, więc kurs
    z ostatniego dnia roboczego maja, czyli 29.05.2026 (pt). Inna data
    publikacji to odmowa, która podaje dzień właściwy."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    wpisow_przed = int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])

    with pytest.raises(NieprawidloweDaneError, match="2026-05-29"):
        _wystaw(
            cfg, conn, faktura_id, na_dzien=NA_DZIEN, z_rekompensata=True,
            kurs_tekst="4,2322", tabela="103/A/NBP/2026", data_kursu_tekst="2026-05-28",
            kontekst=kontekst_testowy(),
        )

    assert (
        int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])
        == wpisow_przed
    )
    assert not wezwania.sciezka_pliku(cfg, "FV/2026/7/1", date.today()).exists()


def _numer_faktury(conn, faktura_id: int) -> str:
    """Numer faktury z bazy: `sciezka_pliku` bierze go stąd, więc sprawdzenie braku PDF dotyczy właściwego pliku."""
    return str(conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0])


def test_przygotuj_i_wystaw_odmawiaja_wezwania_w_walucie_obcej(conn, cfg, tmp_path):
    """Faktura 1000,00 EUR po terminie, bez wpłat. Wezwanie żądałoby 1000,00 zł za kwotę w euro, a program nie
    przelicza kwoty w walucie obcej w wezwaniu. Ręcznie: bez kursu nie ma kwoty w złotych, więc odmowa przed PDF
    i przed wpisem w dzienniku zdarzeń. Dotyczy wezwania od każdej firmy, JDG i spółki z o.o., bo to faktura sprzedaży."""
    faktura_id = _zasiej_fakture_eur(conn, tmp_path, brutto="1000.00")
    wpisow_przed = int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])

    with pytest.raises(FakturyError) as przygotowanie:
        wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())
    assert przygotowanie.value.kod == "wezwanie.waluta"

    with pytest.raises(FakturyError) as wystawienie:
        _wystaw(cfg, conn, faktura_id, na_dzien=NA_DZIEN, dzien_wystawienia=NA_DZIEN, kontekst=kontekst_testowy())
    assert wystawienie.value.kod == "wezwanie.waluta"

    assert not wezwania.sciezka_pliku(cfg, _numer_faktury(conn, faktura_id), NA_DZIEN).exists()
    assert int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]) == wpisow_przed


def test_wezwanie_w_walucie_2000_eur_po_terminie_odmawia_zamiast_pdf_na_zlote(conn, cfg, tmp_path):
    """2000,00 EUR, termin 16.11.2026, naliczenie 26.12.2026. Dziś powstaje PDF na 2 200,14 zł, czyli kwota w euro
    traktowana jak złotówki z odsetkami. Oczekiwane: odmowa `wezwanie.waluta` przed PDF i wpisem."""
    faktura_id = _zasiej_fakture_eur(conn, tmp_path, brutto="2000.00", termin=date(2026, 11, 16))
    dzien = date(2026, 12, 26)
    wpisow_przed = int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])

    with pytest.raises(FakturyError) as blad:
        wezwania.przygotuj(cfg, conn, faktura_id, dzien, kontekst=kontekst_testowy())
    assert blad.value.kod == "wezwanie.waluta"
    with pytest.raises(FakturyError) as wystawienie:
        _wystaw(cfg, conn, faktura_id, na_dzien=dzien, dzien_wystawienia=dzien, kontekst=kontekst_testowy())
    assert wystawienie.value.kod == "wezwanie.waluta"
    assert not wezwania.sciezka_pliku(cfg, _numer_faktury(conn, faktura_id), dzien).exists()
    assert int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]) == wpisow_przed


@pytest.mark.parametrize("brutto", ["10000.00", "1000.00"])
def test_wezwanie_w_walucie_po_terminie_odmawia_dla_kwot_eur(conn, cfg, tmp_path, brutto):
    """Faktura w EUR po terminie, bez wpłat: 10000 EUR i 1000 EUR. Dziś obie dają PDF z żądaniem w złotych
    (kwota w euro jako złotówki). Oczekiwane: odmowa `wezwanie.waluta`, bez PDF i bez wpisu w dzienniku."""
    faktura_id = _zasiej_fakture_eur(conn, tmp_path, brutto=brutto)
    wpisow_przed = int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])

    with pytest.raises(FakturyError) as przygotowanie:
        wezwania.przygotuj(cfg, conn, faktura_id, NA_DZIEN, kontekst=kontekst_testowy())
    assert przygotowanie.value.kod == "wezwanie.waluta"
    with pytest.raises(FakturyError) as blad:
        _wystaw(cfg, conn, faktura_id, na_dzien=NA_DZIEN, dzien_wystawienia=NA_DZIEN, kontekst=kontekst_testowy())
    assert blad.value.kod == "wezwanie.waluta"
    assert not wezwania.sciezka_pliku(cfg, _numer_faktury(conn, faktura_id), NA_DZIEN).exists()
    assert int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]) == wpisow_przed


def test_wystaw_bez_potwierdzenia_zalozen_odmawia_przed_zapisem(conn, cfg, tmp_path):
    """Założenia (przedsiębiorca, nie podmiot publiczny,
    świadczenie spełnione) potwierdza człowiek przy każdym wystawieniu."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    wpisow_przed = int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])

    with pytest.raises(NieprawidloweDaneError, match="potwierdzenia założeń"):
        wezwania.wystaw(
            cfg, conn, faktura_id, na_dzien=NA_DZIEN, kontekst=kontekst_testowy()
        )

    assert (
        int(conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0])
        == wpisow_przed
    )


def test_drugie_wystawienie_tego_samego_dnia_nie_nadpisuje_pliku(conn, cfg, tmp_path):
    """Plik wezwania mógł wyjść do dłużnika, więc drugie wystawienie za tę samą fakturę
    tego samego dnia zapisuje się obok pierwszego, z przyrostkiem `-2`. Pierwszy dokument
    i jego wpis w dzienniku zostają bez zmian.

    Przed poprawką drugie wywołanie rzuca `NieprawidloweDaneError` (asercja `_wystaw` bez `pytest.raises`
    pada na tej odmowie). Po poprawce: `drugi.sciezka` kończy się na `-2.pdf`, bajty pierwszego
    pliku są te same, a wpisów `wezwanie_wystawiono` jest o jeden więcej."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    pierwszy = _wystaw(
        cfg, conn, faktura_id, na_dzien=NA_DZIEN, dzien_wystawienia=NA_DZIEN,
        kontekst=kontekst_testowy(),
    )
    bajty = pierwszy.sciezka.read_bytes()
    zapis = "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'wezwanie_wystawiono'"
    wpisow = int(conn.execute(zapis).fetchone()[0])

    drugi = _wystaw(
        cfg, conn, faktura_id, na_dzien=NA_DZIEN, dzien_wystawienia=NA_DZIEN,
        kontekst=kontekst_testowy(),
    )

    assert drugi.sciezka.name.endswith("-2.pdf")
    assert drugi.sciezka != pierwszy.sciezka
    assert pierwszy.sciezka.read_bytes() == bajty
    assert int(conn.execute(zapis).fetchone()[0]) == wpisow + 1


def test_drugie_wystawienie_w_tej_samej_transakcji_dostaje_wolna_nazwe(conn, cfg, tmp_path):
    """Oba wystawienia w jednym `with transakcja(conn)`: pierwszy plik czeka jeszcze w `plik_oczekujacy`
    i nie ma go na dysku, więc sprawdzenie samego dysku go nie widzi.

    Przed poprawką drugie wystawienie dostaje tę samą ścieżkę, a po zatwierdzeniu bajty drugiego pliku
    zastępują pierwszy (asercja `pierwszy.sciezka != drugi.sciezka` pada). Po poprawce: dwie ścieżki,
    druga kończy się `-2.pdf`, a sha256 pierwszego pliku zgadza się z wpisem jego wystawienia."""
    faktura_id = _zasiej_fakture(conn, tmp_path)
    with transakcja(conn):
        pierwszy = _wystaw(
            cfg, conn, faktura_id, na_dzien=NA_DZIEN, dzien_wystawienia=NA_DZIEN,
            kontekst=kontekst_testowy(),
        )
        assert not pierwszy.sciezka.exists()
        drugi = _wystaw(
            cfg, conn, faktura_id, na_dzien=NA_DZIEN, dzien_wystawienia=NA_DZIEN,
            kontekst=kontekst_testowy(),
        )

    assert pierwszy.sciezka != drugi.sciezka
    assert drugi.sciezka.name.endswith("-2.pdf")
    wpisy = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'wezwanie_wystawiono' ORDER BY id"
    ).fetchall()
    sha_pierwszego = json.loads(wpisy[0][0])["sha256_pdf"]
    assert hashlib.sha256(pierwszy.sciezka.read_bytes()).hexdigest() == sha_pierwszego
