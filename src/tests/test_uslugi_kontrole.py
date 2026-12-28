"""Testy `uslugi.kontrole` i ich przełożenia na pozycje skrzynki pracy.

Kontrole końca miesiąca są deterministycznymi regułami z podstawą
prawną, więc testy pilnują trzech rzeczy:

1. **Fakty** — `uslugi.kontrole` liczy z bazy i z rejestru reguł, nigdy
   z literału, i zwraca `None`/pustą listę tam, gdzie danych nie ma.
2. **Granice** — progi udziału dochodu (80/95/100 procent progu skali)
   testuje się na grosz przed, na równo i grosz po, tak jak prosi
   wymagania kontrolki 14; granica 90 dni ulgi dłużnika i wierzyciela
   dzień po dniu.
3. **Przełożenie na wiersz skrzynki** — pozycja mówi to, co fakt, w tym
   wprost to, czego program nie wie („nie prognozuje", „program
   nowelizacji nie śledzi"), i znika razem z powodem.
"""

from __future__ import annotations

import sqlite3
from dataclasses import fields
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.bledy import PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksiegi import dziennik, model as ksiegi_model, plan_kont, osoba
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import straty as podatki_straty
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import kontrole
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow

GRUDZIEN_2026 = date(2026, 12, 8)
LIPIEC_2026 = date(2026, 7, 8)
STYCZEN_2027 = date(2027, 1, 5)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path: Path, forma_prawna: str = "jdg") -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": forma_prawna},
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
        },
    )


@pytest.fixture
def cfg_jdg(tmp_path: Path) -> Konfiguracja:
    return _cfg(tmp_path, "jdg")


@pytest.fixture
def cfg_spolka(tmp_path: Path) -> Konfiguracja:
    return _cfg(tmp_path, "sp_zoo")


def _dodaj_wpis_dzialalnosci(conn: sqlite3.Connection, *, miesiac: str, kwota: str) -> None:
    """Przychód w torze KPiR — kwota trafia do kolumny 11 (art. 14)."""
    kpir_model.zaksieguj_przychod(
        conn,
        rok=int(miesiac[:4]),
        miesiac=miesiac,
        data_zdarzenia=date(int(miesiac[:4]), int(miesiac[5:7]), 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=["9999999999"],
    )
    conn.commit()


def _zasiej_remanent(conn: sqlite3.Connection, rok: int) -> None:
    """Remanent zerowy na 1. księgę roku — bez niego `zaksieguj_przychod`
    twardo odmawia."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 14), wartosc=Decimal("0")
    )


# --- kontrola 5: licznik offline24 ------------------------------------------


def _dodaj_fakture_sprzedazy_offline(
    conn: sqlite3.Connection,
    *,
    rok: int = 2026,
    status: str,
    tryb: str,
    offline_przypadek: str | None = None,
) -> None:
    nr = conn.execute(
        "SELECT COALESCE(MAX(nr_w_roku), 0) + 1 FROM faktura_sprzedazy WHERE rok = ?",
        (rok,),
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             nabywca_adres, netto, vat, brutto, status, tryb_wystawienia,
             offline_przypadek)
        VALUES (?, ?, ?, ?, '2222222222', 'Nabywca', 'ul. Testowa 1',
                '100.00', '23.00', '123.00', ?, ?, ?)
        """,
        (
            f"FV/{rok}/{nr}",
            rok,
            nr,
            f"{rok}-06-10",
            status,
            tryb,
            offline_przypadek,
        ),
    )
    conn.commit()


def test_faktury_offline24_liczy_wylacznie_tryb_offline(conn: sqlite3.Connection):
    _dodaj_fakture_sprzedazy_offline(conn, status="offline", tryb="offline")
    _dodaj_fakture_sprzedazy_offline(conn, status="przyjeta", tryb="offline")
    _dodaj_fakture_sprzedazy_offline(conn, status="przyjeta", tryb="online")

    fakty = kontrole.faktury_offline24(conn, rok=2026)

    assert fakty == kontrole.FakturyOffline24(
        rok=2026,
        wystawiono=2,
        niedoslane=1,
    )


def test_faktury_offline24_nie_liczy_faktur_z_przypadkiem_awaryjnym(
    conn: sqlite3.Connection,
):
    """Przypadek awaryjny (art. 106ne do 106nha ustawy o VAT) ma własny
    reżim dosyłki, więc taka faktura nie jest offline24: licznik jej nie
    liczy, a zdanie skrzynki mówi wtedy tylko o offline24."""
    _dodaj_fakture_sprzedazy_offline(
        conn, status="przyjeta", tryb="offline", offline_przypadek="awaria"
    )
    _dodaj_fakture_sprzedazy_offline(conn, status="offline", tryb="offline")

    fakty = kontrole.faktury_offline24(conn, rok=2026)

    assert fakty == kontrole.FakturyOffline24(
        rok=2026,
        wystawiono=1,
        niedoslane=1,
    )


def test_faktury_offline24_inny_rok_jest_pusty(conn: sqlite3.Connection):
    _dodaj_fakture_sprzedazy_offline(conn, rok=2025, status="offline", tryb="offline")

    fakty = kontrole.faktury_offline24(conn, rok=2026)

    assert fakty.wystawiono == 0
    assert fakty.niedoslane == 0


def test_faktury_offline24_nie_sumuja_faktur_ustrukturyzowanych(
    conn: sqlite3.Connection,
):
    """Kontrolka 5 nie porównuje sprzedaży z limitem 10 000 zł z art.
    145m ustawy o VAT: przepis liczy łączną wartość sprzedaży wraz z
    kwotą podatku udokumentowaną TYMI fakturami (papierowymi lub
    elektronicznymi), które podatnik wystawił w danym miesiącu poza
    KSeF, a program wystawia wyłącznie faktury ustrukturyzowane (tryb
    „online" i offline24). Faktura online po 11070 zł nie daje więc ani
    miesięcznych sum, ani „miesięcy ponad limit" — te pola nie
    istnieją."""
    _dodaj_fakture_sprzedazy_offline(conn, status="przyjeta", tryb="online")
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             nabywca_adres, netto, vat, brutto, status, tryb_wystawienia)
        VALUES ('FV/2026/2', 2026, 2, '2026-11-10', '2222222222', 'Nabywca',
                'ul. Testowa 1', '9000.00', '2070.00', '11070.00', 'przyjeta',
                'online')
        """
    )
    conn.commit()

    fakty = kontrole.faktury_offline24(conn, rok=2026)

    assert fakty.wystawiono == 0
    assert fakty.niedoslane == 0
    pola = {pole.name for pole in fields(kontrole.FakturyOffline24)}
    assert "sprzedaz_miesiecznie" not in pola
    assert "miesiace_ponad_limit" not in pola


# --- kontrola 6: stan prawny kar KSeF ----------------------------------------


def test_stan_prawny_kar_ksef_nie_ukrywa_niewiedzy():
    stan = kontrole.stan_prawny_kar_ksef(sprawdzono=date(2026, 12, 6))

    assert stan.termin == date(2028, 1, 1)
    assert "01.01.2028" in stan.zdanie
    assert "06.12.2026" in stan.zdanie
    assert "art. 106ni" in stan.zdanie
    # Zakres kary z art. 106ni ust. 1 w brzmieniu przepisu: dwa warianty
    # ZAMENNE (podatek wykazany albo należność ogółem), nie kumulacja.
    assert "100% kwoty podatku wykazanego" in stan.zdanie
    assert "18,7% kwoty należności ogółem" in stan.zdanie
    # Data wejścia w życie: art. 23 pkt 5 ustawy z 16.06.2023 r. (Dz.U. 2023
    # poz. 1598) w brzmieniu z art. 2 pkt 2 lit. b ustawy z 6.11.2026 r.
    # (Dz.U. 2026 poz. 1745). Przypis 23 t.j. VAT nie jest już źródłem daty.
    assert "przypis 23" not in stan.zdanie
    assert "Dz.U. 2023 poz. 1598" in stan.zdanie
    assert "Dz.U. 2026 poz. 1745" in stan.zdanie
    # Zdanie wprost każe nie ufać programowi: nowelizacji program nie
    # śledzi, więc nie może brzmieć jak pewnik.
    assert "nie śledzi" in stan.zdanie
    assert "sprawdź Dz.U." in stan.zdanie


# --- kontrole 12/13: rozrachunki 90 dni po terminie --------------------------

_START_OKRESU = date(2026, 1, 1)
_NIP_DOSTAWCY = "1122003017"


@pytest.fixture
def conn_ksiegi(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    plan_kont.zasiej_plan_kont(polaczenie, obowiazuje_od=_START_OKRESU)
    ksiegi_model.otworz_okres(
        polaczenie, nazwa="2026", data_od=_START_OKRESU, data_do=date(2026, 12, 31)
    )
    osoba.ustal(polaczenie, nazwa="Anna Testowa", od=_START_OKRESU)
    yield polaczenie
    polaczenie.close()


def _zapis_rozrachunkowy(
    conn: sqlite3.Connection,
    *,
    strona: str,
    nip: str = _NIP_DOSTAWCY,
    kwota: str = "500.00",
    data: date,
    obowiazuje_od: date = _START_OKRESU,
) -> int:
    konto = ksiegi_rozrachunki.zapewnij_konto_rozrachunkowe(
        conn, nip=nip, obowiazuje_od=obowiazuje_od
    )
    if strona == "Ma":
        pozycje = [
            PozycjaDekretu("402", "Wn", Decimal(kwota)),
            PozycjaDekretu(konto, "Ma", Decimal(kwota)),
        ]
    else:
        pozycje = [
            PozycjaDekretu(konto, "Wn", Decimal(kwota)),
            PozycjaDekretu("700", "Ma", Decimal(kwota)),
        ]
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=data,
        data_zaksiegowania=data,
        opis="Faktura testowa",
        pozycje=pozycje,
    )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
        (dekret_id, konto),
    ).fetchone()
    assert wiersz is not None
    return int(wiersz["id"])


def test_rozrachunki_po_terminie_granica_dziewiatej_dziesiatki(
    conn_ksiegi: sqlite3.Connection,
):
    """Dzień 90. po terminie to jeszcze dzień bez ulgi; ulga od dnia 91.
    Granica ma test dzień po dniu, bo przepisy (art. 26i ustawy o PIT,
    art. 89b ustawy o VAT) liczą „niezapłacona w terminie 90 dni"."""
    zobowiazanie = ksiegi_rozrachunki.otworz_rozrachunek(
        conn_ksiegi,
        zapis_id=_zapis_rozrachunkowy(
            conn_ksiegi, strona="Ma", data=date(2026, 3, 1)
        ),
        termin=date(2026, 3, 10),
    )
    naleznosc = ksiegi_rozrachunki.otworz_rozrachunek(
        conn_ksiegi,
        zapis_id=_zapis_rozrachunkowy(
            conn_ksiegi, strona="Wn", nip="9999999999", data=date(2026, 3, 2)
        ),
        termin=date(2026, 3, 10),
    )
    # 2026-03-10 + 90 dni = 2026-06-08: dzień dziewięćdziesiąty to jeszcze
    # dzień bez ulgi; ulga od dnia 91.
    assert kontrole.rozrachunki_po_terminie(conn_ksiegi, date(2026, 6, 8)) == []

    wynik = kontrole.rozrachunki_po_terminie(conn_ksiegi, date(2026, 6, 9))
    assert {r.id for r in wynik} == {zobowiazanie, naleznosc}
    assert all(r.rodzaj in ("zobowiazanie", "naleznosc") for r in wynik)


def test_rozrachunki_po_terminie_pomija_zamkniete_i_w_cczesci_liczy_reszte(
    conn_ksiegi: sqlite3.Connection,
):
    rid = ksiegi_rozrachunki.otworz_rozrachunek(
        conn_ksiegi,
        zapis_id=_zapis_rozrachunkowy(
            conn_ksiegi, strona="Ma", kwota="500.00", data=date(2026, 1, 5)
        ),
        termin=date(2026, 1, 10),
    )
    # Rozliczenie częściowe: 400 z 500 zdjęte, 100 zł zostaje otwarte.
    konto = ksiegi_rozrachunki.zapewnij_konto_rozrachunkowe(
        conn_ksiegi, nip=_NIP_DOSTAWCY, obowiazuje_od=_START_OKRESU
    )
    dekret_id = dziennik.zaksieguj(
        conn_ksiegi,
        data_operacji=date(2026, 2, 1),
        data_zaksiegowania=date(2026, 2, 1),
        opis="Częściowa wpłata",
        pozycje=[
            # Wpłata zobowiązania zdejmuje je stroną PRZECIWNĄ niż otwierający
            # zapis Ma: Wn na koncie rozrachunkowym, Ma bank.
            PozycjaDekretu(konto, "Wn", Decimal("400.00")),
            PozycjaDekretu("130", "Ma", Decimal("400.00")),
        ],
    )
    conn_ksiegi.row_factory = sqlite3.Row
    zapis_wplaty = conn_ksiegi.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
        (dekret_id, konto),
    ).fetchone()
    ksiegi_rozrachunki.rozlicz(
        conn_ksiegi, rozrachunek_id=rid, zapis_id=int(zapis_wplaty["id"])
    )
    # Rozrachunek zapłacony w całości, z tym samym dawnym terminem: bez `tylko_otwarte` wszedłby do pozycji.
    # Ręcznie: 300,00 zł zapłacone 300,00 zł, zostaje 0,00 zł, a 10.01.2026 to 151 dni przed 10.06.2026.
    rid_zamkniety = ksiegi_rozrachunki.otworz_rozrachunek(
        conn_ksiegi,
        zapis_id=_zapis_rozrachunkowy(
            conn_ksiegi, strona="Ma", kwota="300.00", data=date(2026, 1, 5)
        ),
        termin=date(2026, 1, 10),
    )
    dekret_zamkniety = dziennik.zaksieguj(
        conn_ksiegi,
        data_operacji=date(2026, 2, 1),
        data_zaksiegowania=date(2026, 2, 1),
        opis="Pełna wpłata",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal("300.00")),
            PozycjaDekretu("130", "Ma", Decimal("300.00")),
        ],
    )
    zapis_pelnej = conn_ksiegi.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
        (dekret_zamkniety, konto),
    ).fetchone()
    ksiegi_rozrachunki.rozlicz(
        conn_ksiegi, rozrachunek_id=rid_zamkniety, zapis_id=int(zapis_pelnej["id"])
    )

    wynik = kontrole.rozrachunki_po_terminie(conn_ksiegi, date(2026, 6, 10))
    assert len(wynik) == 1
    assert wynik[0].pozostalo == Decimal("100.00")


def test_rozrachunki_po_terminie_puste_w_torze_kpir(cfg_jdg: Konfiguracja, conn_ksiegi: sqlite3.Connection):
    """Tor KPiR nie ma rozrachunków: JDG nie dostaje pozycji o długach, choć baza ksiąg ma przeterminowany
    rozrachunek (ten sam, który daje pozycję spółce). Program nie wymyśla 90 dni z toru KPiR.
    Bez strażnika toru pozycja by się pojawiła, bo dane są."""
    rid = ksiegi_rozrachunki.otworz_rozrachunek(
        conn_ksiegi,
        zapis_id=_zapis_rozrachunkowy(conn_ksiegi, strona="Ma", data=date(2026, 1, 5)),
        termin=date(2026, 1, 10),
    )
    assert [r.id for r in kontrole.rozrachunki_po_terminie(conn_ksiegi, date(2026, 6, 10))] == [rid]

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn_ksiegi, dzisiaj=date(2026, 6, 10))
    # Ulga CIT (dluznik-90) i korekta VAT z tego samego rozrachunku (vat-dluznik-90) to dwie pozycje; obie odcina tor.
    assert not any(
        i.startswith(("kontrola:dluznik-90:", "kontrola:vat-dluznik-90:")) for i in _identyfikatory(wynik)
    )


# --- kontrola 14: próg skali --------------------------------------------------


@pytest.mark.parametrize(
    ("dochod", "oczekiwany"),
    [
        ("0.00", "brak"),
        ("95999.99", "brak"),  # grosz przed 80%
        ("96000.00", "ostrzezenie"),  # równo 80%
        ("113999.99", "ostrzezenie"),
        ("114000.00", "pilne"),  # równo 95%
        ("119999.99", "pilne"),
        ("120000.00", "pilne"),  # równo progu: 32% jeszcze nie obowiązuje
        ("120000.01", "przekroczony"),  # grosz po progu
    ],
)
def test_stan_progu_skali_granice_na_grosz(dochod: str, oczekiwany: str):
    assert kontrole.stan_progu_skali(Decimal(dochod), Decimal("120000.00")) == oczekiwany


def test_stan_progu_skali_zly_prog_daje_brak():
    assert kontrole.stan_progu_skali(Decimal("5000.00"), Decimal("0.00")) == "brak"


def test_prog_skali_poza_skala_daje_none(conn: sqlite3.Connection):
    """Profil liniowy: kontrolka progu skali nie istnieje, bo próg skali
    liniowego nie dotyczy. Bez profilu `prog_skali` odmawia, nie zgaduje formy."""
    oznacz_profil_vat(conn)
    assert (
        kontrole.prog_skali(
            conn, dzisiaj=GRUDZIEN_2026, miesiac_startowy="2026-01"
        )
        is None
    )


@pytest.fixture
def conn_skala(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "skala.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    podatki_profil.zapisz(
        polaczenie,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 1, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def test_prog_skali_liczy_z_kpir_i_znajduje_miesiac_przekroczenia(
    conn_skala: sqlite3.Connection,
):
    """Dochód 130 000 zł narastająco: próg 120 000 zł przekroczony, a
    miesiąc przekroczenia program WYZNACZA z księgi (pierwszy miesiąc,
    w którym dochód narastająco był ponad próg), nie z prognozy."""
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-06", kwota="115000.00")
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-07", kwota="15000.00")

    prog = kontrole.prog_skali(
        conn_skala, dzisiaj=date(2026, 7, 20), miesiac_startowy="2026-01"
    )

    assert prog is not None
    assert prog.miesiac_przekroczenia == "2026-07"
    assert prog.dochod_po_stracie_narastajaco == Decimal("130000.00")
    assert prog.pozostalo == Decimal("0.00")


def test_prog_skali_start_sprzed_kartoteki_przeglada_tylko_rok_docelowy(
    conn_skala: sqlite3.Connection,
):
    """Działalność od 2019 r., kartoteka od 1.01.2026 (`conn_skala`). Dochód 2026: 115 000 zł do
    czerwca, a po lipcu 115 000 + 15 000 = 130 000 zł, więc przekroczenie w 07.2026. Przegląd od 03.2019
    wchodził w miesiące bez kartoteki (`brak_profilu`) i zamiast pozycji rzucał błąd."""
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-06", kwota="115000.00")
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-07", kwota="15000.00")

    prog = kontrole.prog_skali(
        conn_skala, dzisiaj=date(2026, 7, 20), miesiac_startowy="2019-03"
    )

    assert prog is not None
    assert prog.miesiac_przekroczenia == "2026-07"
    assert prog.dochod_po_stracie_narastajaco == Decimal("130000.00")


def test_prog_skali_przy_kwartalnych_zaliczkach_bierze_date_startu(conn_skala: sqlite3.Connection):
    """Kwartalne zaliczki wymagają roku rozpoczęcia działalności. Kontrola dostaje datę z configu
    (`od_dzialalnosci`), więc nie odmawia. Dochód 130 000 zł narastająco, przekroczenie w lipcu, jak wyżej."""
    conn_skala.execute("UPDATE profil_podatkowy SET zaliczki_sposob = 'kwartalne', wczesniejsza_dzialalnosc = 0")
    conn_skala.commit()
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-06", kwota="115000.00")
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-07", kwota="15000.00")

    prog = kontrole.prog_skali(
        conn_skala,
        dzisiaj=date(2026, 7, 20),
        miesiac_startowy="2026-01",
        od_dzialalnosci=date(2026, 1, 1),
    )

    assert prog is not None
    assert prog.miesiac_przekroczenia == "2026-07"
    assert prog.dochod_po_stracie_narastajaco == Decimal("130000.00")


def test_prog_skali_liczy_od_podstawy_po_odliczeniu_straty(conn_skala: sqlite3.Connection):
    """Dochód 2026 przed stratą: 130 000 zł. Strata z 2024 r. 100 000 zł, odliczona w 2026 r. 50 000 zł (50 % straty,
    art. 9 ust. 3 pkt 1 ustawy o PIT). Ręcznie: podstawa 130 000 − 50 000 = 80 000 zł, czyli 40 000 zł poniżej progu
    120 000 zł, więc przekroczenia nie ma. Bez odliczenia próg przekroczyłby się w czerwcu, bo 130 000 zł > 120 000 zł."""
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-06", kwota="130000.00")
    strata_id = podatki_straty.wstaw_strate(
        conn_skala,
        rok_powstania=2024,
        kwota=Decimal("100000.00"),
        pochodzenie="reczne",
        odliczono_przed_programem=Decimal("0.00"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )
    podatki_straty.wstaw_odliczenie(
        conn_skala, strata_id=strata_id, rok=2026, kwota=Decimal("50000.00"), jednorazowe=False
    )

    prog = kontrole.prog_skali(conn_skala, dzisiaj=date(2026, 12, 20), miesiac_startowy="2026-01")

    assert prog is not None
    assert prog.dochod_po_stracie_narastajaco == Decimal("80000.00")
    assert prog.pozostalo == Decimal("40000.00")
    assert prog.miesiac_przekroczenia is None


def test_prog_skali_nie_przekrojony_nie_zna_miesiaca(conn_skala: sqlite3.Connection):
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-06", kwota="96000.00")

    prog = kontrole.prog_skali(
        conn_skala, dzisiaj=date(2026, 6, 20), miesiac_startowy="2026-01"
    )

    assert prog is not None
    assert prog.miesiac_przekroczenia is None
    assert prog.pozostalo == Decimal("24000.00")


def test_prog_skali_przeglada_miesiace_jednym_przebiegiem(
    conn_skala: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """Przychód 50 000 zł w styczniu, lutym i marcu: 150 000 zł narastająco w marcu, próg 120 000 zł, więc miesiąc
    przekroczenia to 2026-03. Silnik liczy zaliczkę raz, a dochód każdego miesiąca bierze z tego jednego przebiegu.
    Kod sprzed poprawki: cztery wywołania (pełny przebieg i przebiegi od stycznia do stycznia, lutego i marca),
    więc asercja na liczbę wywołań pada."""
    wywolania: list[tuple[str, str]] = []
    oryginal = podatki_deklaracja.wylicz_narastajaco

    def liczony(conn, miesiac_startowy, miesiac_docelowy, **kwargs):
        wywolania.append((miesiac_startowy, miesiac_docelowy))
        return oryginal(conn, miesiac_startowy, miesiac_docelowy, **kwargs)

    monkeypatch.setattr(podatki_deklaracja, "wylicz_narastajaco", liczony)
    for miesiac in ("2026-01", "2026-02", "2026-03"):
        _dodaj_wpis_dzialalnosci(conn_skala, miesiac=miesiac, kwota="50000.00")

    prog = kontrole.prog_skali(conn_skala, dzisiaj=date(2026, 7, 20), miesiac_startowy="2026-01")

    assert prog is not None
    assert prog.miesiac_przekroczenia == "2026-03"
    assert len(wywolania) == 1


def test_prog_skali_liczy_od_dochodu_po_odliczeniu_straty(
    conn_skala: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """Dochód 130 000 zł narastająco minus odliczona strata 50 000 zł za 2026 r. = podstawa 80 000 zł.
    Próg 120 000 zł nie jest przekroczony, więc miesiąca przekroczenia nie ma, a do progu zostaje 40 000 zł
    (120 000 − 80 000). Przed poprawką próg liczono z dochodu sprzed straty: przekroczenie w lipcu i zero zostało."""
    monkeypatch.setattr(podatki_straty, "suma_odliczen_roku", lambda conn, rok: Decimal("50000.00"))
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-06", kwota="115000.00")
    _dodaj_wpis_dzialalnosci(conn_skala, miesiac="2026-07", kwota="15000.00")

    prog = kontrole.prog_skali(
        conn_skala, dzisiaj=date(2026, 7, 20), miesiac_startowy="2026-01"
    )

    assert prog is not None
    assert prog.dochod_po_stracie_narastajaco == Decimal("80000.00")
    assert prog.miesiac_przekroczenia is None
    assert prog.pozostalo == Decimal("40000.00")


# --- kontrolka 17: termin wyboru formy ----------------------------------------


@pytest.mark.parametrize(
    ("miesiac_pierwszego_przychodu", "oczekiwany"),
    [
        # Listopad -> 20. dzień miesiąca następującego (art. 9a ust. 2).
        ("2026-11", date(2026, 12, 20)),
        # Grudzień -> koniec roku podatkowego, NIE 20.12.
        ("2026-12", date(2026, 12, 31)),
        # Styczeń -> 20. dnia miesiąca następującego; 20.02.2027 to
        # sobota, ale przesunięcie robi wołający, nie ta funkcja.
        ("2027-01", date(2027, 2, 20)),
    ],
)
def test_termin_wyboru_formy_opodatkowania(
    miesiac_pierwszego_przychodu: str, oczekiwany: date
):
    assert (
        kontrole.termin_wyboru_formy_opodatkowania(miesiac_pierwszego_przychodu)
        == oczekiwany
    )


def test_przesuniecie_terminu_formy_na_dzien_roboczy():
    """Dni wolne z art. 12 § 5 Ordynacji: 20.02.2027 (sobota) -> 22.02.2027,
    20.12.2026 (niedziela) -> 21.12.2026, 31.12.2026 (czwartek) bez zmiany."""
    assert date(2027, 2, 20).weekday() == 5
    assert date(2026, 12, 20).weekday() == 6
    assert terminarz_model.przesun_na_dzien_roboczy(date(2027, 2, 20)) == date(
        2027, 2, 22
    )
    assert terminarz_model.przesun_na_dzien_roboczy(date(2026, 12, 20)) == date(
        2026, 12, 21
    )
    assert terminarz_model.przesun_na_dzien_roboczy(date(2026, 12, 31)) == date(
        2026, 12, 31
    )


def test_miesiac_pierwszego_przychodu_bierze_najwczesniejszy_z_ksieg(
    conn: sqlite3.Connection,
):
    """Najwcześniejszy miesiąc z dodatnią kolumną 11 KPiR — ta sama
    tabela, którą czyta silnik zaliczek."""
    _zasiej_remanent(conn, 2026)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-11", kwota="5000.00")
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-12", kwota="3000.00")

    assert kontrole.miesiac_pierwszego_przychodu(conn, rok=2026) == "2026-11"


def test_miesiac_pierwszego_przychodu_bez_przychodu_zwraca_brak(
    conn: sqlite3.Connection,
):
    """Zero przychodu w księgach roku = brak miesiąca: kontrolka potem
    milczy, bo terminu z art. 9a ust. 2 nie da się wyznaczyć."""
    assert kontrole.miesiac_pierwszego_przychodu(conn, rok=2026) is None


# --- kontrolka 23: kartoteka CIT ----------------------------------------------


def test_profil_cit_brak_daje_powod(conn: sqlite3.Connection):
    pokrywa, powod = kontrole.profil_cit_pokrywa_rok(conn, rok=2027)

    assert pokrywa is False
    assert powod is not None and "1 stycznia 2027" in powod


def test_profil_cit_pokrywajacy_rok_daje_prawde(conn: sqlite3.Connection):
    ksiegi_model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )

    pokrywa, powod = kontrole.profil_cit_pokrywa_rok(conn, rok=2027)

    assert pokrywa is True
    assert powod is None


def test_profil_cit_wygasajacy_w_pol_roku_daje_brak_pokrycia(conn: sqlite3.Connection):
    """Kartoteka zamknięta w połowie roku (obowiazuje_do ustawione) i bez
    następcy — stan osiągalny ręcznie, więc kontrola go rozpoznaje i
    raportuje PIERWSZY miesiąc bez pokrycia."""
    ksiegi_model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )
    conn.execute(
        "UPDATE profil_cit SET obowiazuje_do = '2027-06-30' "
        "WHERE obowiazuje_od = '2027-01-01'"
    )
    conn.commit()

    pokrywa, powod = kontrole.profil_cit_pokrywa_rok(conn, rok=2027)

    assert pokrywa is False
    assert powod is not None and "1 lipca 2027" in powod


# --- przełożenie na pozycje skrzynki -----------------------------------------


def test_status_malego_z_roku_poprzedniego_nie_pokrywa_roku_nastepnego(conn: sqlite3.Connection):
    """Kartoteka od 2026-01-01 ze statusem małego podatnika jest kompletna, ale status nie jest
    potwierdzony na 2027: program nie wie, czy spółka nadal mieści się w progu. Kontrola pokazuje
    pierwszy dzień roku, w którym status z poprzedniego roku przestaje wystarczać."""
    ksiegi_model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )

    pokrywa, powod = kontrole.profil_cit_pokrywa_rok(conn, rok=2027)

    assert pokrywa is False
    assert powod == "status „mały podatnik” z kartoteki od 2026-01-01 nie jest potwierdzony na rok 2027"


def test_status_potwierdzony_nowa_kartoteka_na_rok_pokrywa_rok(conn: sqlite3.Connection):
    """Ten sam status, ale zapisany od 2027-01-01: kartoteka z 2026 zamyka się dzień wcześniej,
    a nowa potwierdza status na 2027, więc rok jest pokryty."""
    ksiegi_model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 wg sprawozdania",
    )

    assert kontrole.profil_cit_pokrywa_rok(conn, rok=2027) == (True, None)


def test_pozostaly_nie_wymaga_potwierdzenia_na_rok(conn: sqlite3.Connection):
    """Status poza 9% (pozostały) nie zależy od roku, więc kartoteka z 2026 pokrywa 2027."""
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="spółka poza progiem",
    )

    assert kontrole.profil_cit_pokrywa_rok(conn, rok=2027) == (True, None)


def test_status_pierwszego_roku_obrotowego_pokrywa_caly_rok_2027(conn: sqlite3.Connection):
    """Pierwszy rok spółki to okres 1.09.2026–31.12.2027, a rok podatkowy to okres obrotowy, nie rok kalendarzowy.
    Kartoteka od 1.09.2026 ze statusem małego podatnika potwierdza status na cały ten okres, więc 2027 jest pokryty."""
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 9, 1), data_do=date(2027, 12, 31))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2026, 9, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 wg sprawozdania",
    )

    assert kontrole.profil_cit_pokrywa_rok(conn, rok=2027) == (True, None)


def test_status_okresu_od_1_lipca_2026_nie_pokrywa_lipca_2027(conn: sqlite3.Connection):
    """Okres 1.07.2026–30.06.2027 potwierdza status tylko do końca tego okresu. Od 1.07.2027 nowy rok podatkowy
    potrzebuje własnej kartoteki, więc rok 2027 nie jest pokryty."""
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )

    pokrywa, powod = kontrole.profil_cit_pokrywa_rok(conn, rok=2027)

    assert pokrywa is False
    assert powod == "status „mały podatnik” z kartoteki od 2026-07-01 nie jest potwierdzony na rok 2027"


def test_status_okresu_od_1_lipca_2026_pokrywa_rok_gdy_kolejny_okres_ma_kartoteke(conn: sqlite3.Connection):
    """Nowy okres od 1.07.2027 z własną kartoteką ze statusem małego podatnika potwierdza status na 2027.
    Pierwsza połowa roku należy do poprzedniego okresu, druga do nowego."""
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30))
    ksiegi_model.otworz_okres(conn, nazwa="2027/2028", data_od=date(2027, 7, 1), data_do=date(2028, 6, 30))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 7, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 wg sprawozdania",
    )

    assert kontrole.profil_cit_pokrywa_rok(conn, rok=2027) == (True, None)


def _identyfikatory(wynik: skrzynka.Skrzynka) -> set[str]:
    return {p.identyfikator for p in wynik.pozycje}


def test_pakiet_ksef_2027_w_grudniu_z_licznikami_offline24(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    _dodaj_fakture_sprzedazy_offline(conn, status="offline", tryb="offline")
    _dodaj_fakture_sprzedazy_offline(conn, status="przyjeta", tryb="offline")
    _dodaj_fakture_sprzedazy_offline(conn, status="przyjeta", tryb="online")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)
    identyfikatory = _identyfikatory(wynik)

    assert "kontrola:offline24-koniec:2026" in identyfikatory
    assert "kontrola:kary-ksef:2028" not in identyfikatory
    assert "kontrola:ksef-w-tytule-przelewu:2027" in identyfikatory
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator == "kontrola:offline24-koniec:2026"
    )
    assert pozycja.kategoria == "Terminy"
    assert pozycja.termin == date(2026, 12, 31)
    # Fakty programu w zdaniu: dwie offline24, jedna bez dosyłki, limit
    # z art. 145m tylko w brzmieniu przepisu (program nie wystawia
    # faktur poza KSeF, więc porównania nie liczy), koniec wyjątku z
    # art. 145n i jawnie wypisana niewiedza o fakturach spoza programu.
    assert "wystawił 2" in pozycja.zdanie
    assert "1 wciąż bez" in pozycja.zdanie
    assert "145m ustawy o VAT" in pozycja.zdanie
    assert "10 000 zł" in pozycja.zdanie
    assert "udokumentowana TYMI fakturami" in pozycja.zdanie
    assert "145n" in pozycja.zdanie
    assert "kas rejestrujących i paragony z NIP" in pozycja.zdanie
    assert "program nie liczy" in pozycja.zdanie
    assert "program nie widzi" in pozycja.zdanie
    # Zdanie o fakturach dla osób fizycznych nie ma podstawy w akcie
    # (Dz.U. 2026 poz. 1263 o nich nie mówi w tym kontekście).
    assert "osób fizycznych" not in pozycja.zdanie
    # Zmiany KSeF nie dotyczą księgowości przyszłych lat: dwie pozycje to
    # kontrolki pakietu grudnia 2026, reszta pozycji to Terminy cykliczne.
    assert sum(1 for p in wynik.pozycje if p.zrodlo == "KSeF od 2027") == 2


def test_pakiet_ksef_2027_nie_twierdzi_o_przekroczeniu_limitu_145m(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Faktura ustrukturyzowana (online) ponad 10 000 zł nie daje
    twierdzenia o przekroczeniu limitu z art. 145m: przepis liczy tylko
    sprzedaż udokumentowaną fakturami papierowymi lub elektronicznymi
    poza KSeF, a takich faktur program nie wystawia i nie widzi."""
    _dodaj_fakture_sprzedazy_offline(conn, status="offline", tryb="offline")
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             nabywca_adres, netto, vat, brutto, status, tryb_wystawienia)
        VALUES ('FV/2026/2', 2026, 2, '2026-11-10', '2222222222', 'Nabywca',
                'ul. Testowa 1', '9000.00', '2070.00', '11070.00', 'przyjeta',
                'online')
        """
    )
    conn.commit()

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator == "kontrola:offline24-koniec:2026"
    )

    assert "przekroczyła limit" not in pozycja.zdanie
    assert "11.2026" not in pozycja.zdanie


def test_pakiet_ksef_2027_daty_bez_kopii_z_terminarza(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Te same trzy daty pakietu KSeF mają w Skrzynce jeden zestaw
    pozycji (źródło „KSeF od 2027"); kopia z Terminarza pokazywała je
    drugi raz — z uboższym zdaniem i naprawą odsyłającą do ekranu
    „Podatki i deklaracje", na którym tych terminów nie ma. Daty i tak
    zostają w Skrzynce (ogniwo 9 porównuje je z Pulpitem, który bierze
    je z `terminy_podmiotu`)."""
    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)

    # Terminy PAKIETU KSeF nie wracają przez Terminarz; 31.12 może mieć
    # własny, prawdziwy termin (spis z natury) i ten zostaje.
    tytuly_pakietu = (
        "Koniec wyjątku faktur poza KSeF (art. 145m ustawy o VAT)",
        "Kary za faktury poza KSeF (art. 106ni ustawy o VAT)",
        "Numer KSeF w tytule przelewu (art. 108g ustawy o VAT)",
    )
    for tytul in tytuly_pakietu:
        assert not any(
            p.zrodlo == "Terminarz" and p.tytul == tytul
            for p in wynik.pozycje
        ), tytul
    daty_ksef = {
        p.termin for p in wynik.pozycje if p.zrodlo == "KSeF od 2027"
    }
    assert daty_ksef == {date(2026, 12, 31), date(2027, 1, 1)}


def test_pakiet_ksef_poza_grudniem_nie_istnieje_kary_sa_w_grudniu_2027(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    oznacz_profil_vat(conn)
    wynik_lipiec = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=LIPIEC_2026)
    assert not any(
        i.startswith("kontrola:") for i in _identyfikatory(wynik_lipiec)
    )

    wynik_2027 = skrzynka.skrzynka_pracy(
        cfg_jdg, conn, dzisiaj=date(2027, 12, 10)
    )
    assert "kontrola:offline24-koniec:2027" not in _identyfikatory(wynik_2027)
    assert "kontrola:kary-ksef:2028" in _identyfikatory(wynik_2027)


def test_kary_ksef_od_2028_sa_w_grudniu_2027_a_nie_w_pakiecie_2026(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Art. 106ni ust. 1–3 i 5–7 wchodzi 1.01.2028 (Dz.U. 2026 poz. 1745), więc
    pozycja kar jest dopiero w grudniu 2027. W grudniu 2026 nie ma jej ani na
    Skrzynce, ani na Pulpicie (`terminy_podmiotu`)."""
    wynik_2026 = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)
    assert "kontrola:kary-ksef:2028" not in _identyfikatory(wynik_2026)
    assert not any(p.termin == date(2028, 1, 1) for p in wynik_2026.pozycje)
    assert not any(
        "Kary za faktury poza KSeF" in t.opis
        for t in skrzynka.terminy_podmiotu(cfg_jdg, conn, GRUDZIEN_2026)
    )

    wynik_2027 = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=date(2027, 12, 10))
    pozycja = next(
        p for p in wynik_2027.pozycje if p.identyfikator == "kontrola:kary-ksef:2028"
    )
    assert pozycja.termin == date(2028, 1, 1)
    assert "01.01.2028" in pozycja.tytul
    assert any(
        "Kary za faktury poza KSeF" in t.opis and t.data == date(2028, 1, 1)
        for t in skrzynka.terminy_podmiotu(cfg_jdg, conn, date(2027, 12, 10))
    )


def test_biala_lista_faktura_powyzej_progu_daje_pozycje(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto, sciezka_xml, status_walidacji_xsd)
        VALUES ('KSEF-1', 'FZ/1', '1122003017', 'Dostawca sp. z o.o.',
                ?, '2026-08-20', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z', 'PLN',
                '12295.08', '2747.92', '15043.00', 'x.xml', 'ok')
        """,
        (NIP_TESTOWY,),
    )
    conn.commit()
    identyfikator = f"kontrola:biala-lista:{int(kursor.lastrowid or 0)}"

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=LIPIEC_2026)
    assert identyfikator in _identyfikatory(wynik)

    pozycja = next(p for p in wynik.pozycje if p.identyfikator == identyfikator)
    assert pozycja.kategoria == "Do decyzji"
    assert "art. 22p ust. 1 ustawy o PIT" in pozycja.zdanie
    assert "art. 15d ustawy o CIT" in pozycja.zdanie
    assert "art. 117ba § 3 pkt 2 Ordynacji podatkowej" in pozycja.zdanie
    # Naprawa wołuje JEDNO polecenie z parsera CLI (`kontrahenci
    # sprawdz-rachunek`), nie własną wymyśloną akcję.
    assert pozycja.naprawa.startswith(
        "python -m eliczydlo kontrahenci sprawdz-rachunek --nip 1122003017"
    )

    # Potwierdzona weryfikacja zdejmuje pozycję (ta sama reguła co w
    # `kontrahenci do-zaplaty`).
    conn.execute(
        """
        INSERT INTO weryfikacja_rachunku
            (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia,
             przypisany, request_id, request_datetime, faktura_zakupu_id)
        VALUES ('1122003017', 'PL01200', '01200', '2026-07-01', 1,
                'req-1', '01-07-2026 09:00:00', ?)
        """,
        (int(kursor.lastrowid or 0),),
    )
    conn.commit()
    wynik2 = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=LIPIEC_2026)
    assert identyfikator not in _identyfikatory(wynik2)


def test_biala_lista_faktura_ponizej_progu_nie_daje_pozycji(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto, sciezka_xml, status_walidacji_xsd)
        VALUES ('KSEF-2', 'FZ/2', '1122003017', 'Dostawca sp. z o.o.',
                ?, '2026-08-20', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z', 'PLN',
                '11463.41', '2536.59', '14000.00', 'x.xml', 'ok')
        """,
        (NIP_TESTOWY,),
    )
    conn.commit()

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=LIPIEC_2026)

    assert not any(
        i.startswith("kontrola:biala-lista:") for i in _identyfikatory(wynik)
    )


def test_biala_lista_faktura_dokladnie_na_progu_nie_daje_pozycji(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Art. 22p ust. 1 ustawy o PIT mówi „przekraczającej 15 000 zł":
    dokładnie 15 000 zł progu nie przekracza, więc pozycji nie ma."""
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto, sciezka_xml, status_walidacji_xsd)
        VALUES ('KSEF-3', 'FZ/3', '1122003017', 'Dostawca sp. z o.o.',
                ?, '2026-08-20', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z', 'PLN',
                '12195.12', '2804.88', '15000.00', 'x.xml', 'ok')
        """,
        (NIP_TESTOWY,),
    )
    conn.commit()

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=LIPIEC_2026)

    assert not any(
        i.startswith("kontrola:biala-lista:") for i in _identyfikatory(wynik)
    )


def test_ulga_90_dni_tylko_dla_toru_ksieg(
    cfg_spolka: Konfiguracja,
    conn_ksiegi: sqlite3.Connection,
    cfg_jdg: Konfiguracja,
):
    rid = ksiegi_rozrachunki.otworz_rozrachunek(
        conn_ksiegi,
        zapis_id=_zapis_rozrachunkowy(
            conn_ksiegi, strona="Ma", data=date(2026, 1, 5)
        ),
        termin=date(2026, 1, 10),
    )

    wynik_spolka = skrzynka.skrzynka_pracy(
        cfg_spolka, conn_ksiegi, dzisiaj=date(2026, 6, 10)
    )
    d = next(p for p in wynik_spolka.pozycje if p.identyfikator == f"kontrola:dluznik-90:{rid}")
    assert d.kategoria == "Do decyzji"
    assert d.waga == "Wysoki"
    # Podstawa CIT, nie PIT: art. 26i ustawy o PIT dotyczy podatników PIT.
    assert "art. 18f ust. 1 pkt 2 ustawy o CIT" in d.zdanie
    assert "art. 25 ust. 19 pkt 2" in d.zdanie
    assert "art. 26i" not in d.zdanie
    assert "art. 89b ustawy o VAT" in d.zdanie
    # Dłużnik ZWIĘKSZA podstawę opodatkowania, nie koszty.
    assert "zwiększasz podstawę opodatkowania" in d.zdanie
    # Granica: decyzja i wyjątki po stronie człowieka, program nie każe.
    assert "po stronie właściciela" in d.zdanie

    # Ta sama baza ksiąg z przeterminowanym rozrachunkiem, ale JDG (tor KPiR): pozycji nie ma. Strażnik toru
    # odcina ją przed danymi, a dla spółki ten sam rozrachunek daje pozycję (asercja wyżej).
    wynik_kpir = skrzynka.skrzynka_pracy(cfg_jdg, conn_ksiegi, dzisiaj=date(2026, 6, 10))
    assert not any(
        i.startswith("kontrola:dluznik-90:") for i in _identyfikatory(wynik_kpir)
    )


def test_ulga_90_dni_wierzyciel_ma_wariant_z_doradca(
    cfg_spolka: Konfiguracja, conn_ksiegi: sqlite3.Connection
):
    rid = ksiegi_rozrachunki.otworz_rozrachunek(
        conn_ksiegi,
        zapis_id=_zapis_rozrachunkowy(
            conn_ksiegi, strona="Wn", nip="9999999999", data=date(2026, 1, 5)
        ),
        termin=date(2026, 1, 10),
    )

    wynik = skrzynka.skrzynka_pracy(
        cfg_spolka, conn_ksiegi, dzisiaj=date(2026, 6, 10)
    )
    w = next(p for p in wynik.pozycje if p.identyfikator == f"kontrola:wierzyciel-90:{rid}")
    assert w.kategoria == "Do decyzji"
    assert w.waga == "Średni"
    assert "art. 89a ustawy o VAT" in w.zdanie
    # Instytucje: wierzyciel OBNIŻA przychód albo podstawę (nie „zalicza
    # w koszty"), a dopisek o 1.01.2027 dotyczy ust. 3a (mały podatnik
    # kasowy), nie zasady 90 dni.
    assert "obniżyć podstawę opodatkowania" in w.zdanie
    assert "art. 18f ust. 1 pkt 1 ustawy o CIT" in w.zdanie
    assert "art. 89a ust. 3a" in w.zdanie
    assert "doradcą podatkowym" in w.zdanie
    assert "rekomendację" in w.naprawa


def test_ulga_cit_poza_dwoma_latami_zostaje_tylko_faktem_vat(cfg_spolka: Konfiguracja, tmp_path: Path):
    """Rozrachunek z 5.01.2023 (termin 10.01.2023): od końca roku wystawienia 2025 minęły 2 lata, więc
    ulga z art. 18f ust. 10 pkt 2 CIT nie czeka na wpis (kandydat nie powstaje). Dzień 10.06.2026 to 1247 dni
    po terminie, a fakt VAT (art. 89b) zostaje osobną pozycją."""
    # Plan kont i okres muszą obejmować 2023, a fixture `conn_ksiegi` ma je od 2026. Program nie zakłada
    # okresu ani planu za właściciela, więc test zakłada własną księgę z okresem 2023 i 2026.
    poczatek_2023 = date(2023, 1, 1)
    conn = db.polacz(tmp_path / "ksiegi-2023.db")
    try:
        db.migruj(conn)
        oznacz_podmiot(conn)
        plan_kont.zasiej_plan_kont(conn, obowiazuje_od=poczatek_2023)
        ksiegi_model.otworz_okres(
            conn, nazwa="2023", data_od=poczatek_2023, data_do=date(2023, 12, 31)
        )
        ksiegi_model.otworz_okres(
            conn, nazwa="2026", data_od=_START_OKRESU, data_do=date(2026, 12, 31)
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=poczatek_2023)
        rid = ksiegi_rozrachunki.otworz_rozrachunek(
            conn,
            zapis_id=_zapis_rozrachunkowy(
                conn, strona="Ma", data=date(2023, 1, 5), obowiazuje_od=poczatek_2023
            ),
            termin=date(2023, 1, 10),
        )
        wynik = skrzynka.skrzynka_pracy(cfg_spolka, conn, dzisiaj=date(2026, 6, 10))
    finally:
        conn.close()
    tytuly = [p.identyfikator for p in wynik.pozycje]
    assert f"kontrola:dluznik-90:{rid}" not in tytuly
    assert f"kontrola:vat-dluznik-90:{rid}" in tytuly


def test_ulga_cit_nie_dotyczy_ryczaltu_od_dochodow_spolek(
    cfg_spolka: Konfiguracja, conn_ksiegi: sqlite3.Connection
):
    """Spółka na ryczałcie od dochodów spółek (art. 18aa): ulga z art. 18f nie wchodzi do zeznania, więc
    pozycja CIT nie powstaje mimo rozrachunku 90 dni po terminie i w oknie dwóch lat. Fakt VAT zostaje."""
    uslugi_cit.ustal_profil(
        conn_ksiegi,
        kontekst=kontekst_testowy("profil ryczałtu"),
        obowiazuje_od=date(2020, 1, 1),
        status_podatnika="ryczalt",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test",
    )
    rid = ksiegi_rozrachunki.otworz_rozrachunek(
        conn_ksiegi,
        zapis_id=_zapis_rozrachunkowy(conn_ksiegi, strona="Ma", data=date(2026, 1, 5)),
        termin=date(2026, 1, 10),
    )
    wynik = skrzynka.skrzynka_pracy(cfg_spolka, conn_ksiegi, dzisiaj=date(2026, 6, 10))
    tytuly = [p.identyfikator for p in wynik.pozycje]
    assert f"kontrola:dluznik-90:{rid}" not in tytuly
    assert f"kontrola:vat-dluznik-90:{rid}" in tytuly


def test_prog_skali_pozycja_w_granicy_osiemdziesieciu_procent(
    cfg_jdg: Konfiguracja, tmp_path: Path
):
    """Grosz przed, równo i grosz po 80 procent progu: pozycja pojawia się
    dopiero przy równo 80 procent (test przez silnik na prawdziwym progu
    z rejestru reguł, nie przez zaślepkę)."""
    prog_i = Decimal("120000.00")
    for kwota, czy_ma_byc in (
        (Decimal("95999.99"), False),
        (Decimal("96000.00"), True),
    ):
        polaczenie = db.polacz(tmp_path / f"skala-{kwota}.db")
        db.migruj(polaczenie)
        oznacz_podmiot(polaczenie)
        zasiej_zbieg_tytulow(polaczenie)
        podatki_profil.zapisz(
            polaczenie,
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=None,
            forma_opodatkowania="skala",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
            adres_urzedu="ul. Marszałkowska 100/102",
        )
        kpir_model.zapisz_remanent_poczatkowy(
            polaczenie, rok=2026, data_spisu=date(2026, 1, 14), wartosc=Decimal("0")
        )
        _dodaj_wpis_dzialalnosci(polaczenie, miesiac="2026-07", kwota=str(kwota))

        wynik = skrzynka.skrzynka_pracy(
            cfg_jdg, polaczenie, dzisiaj=date(2026, 7, 20)
        )
        pozycje = [
            p
            for p in wynik.pozycje
            if p.identyfikator == "kontrola:prog-skali:2026"
        ]
        if czy_ma_byc:
            assert len(pozycje) == 1
            assert pozycje[0].waga == "Średni"
            assert pozycje[0].tytul == "Zbliżanie do progu skali podatkowej"
            assert f"do progu zostało {prog_i - kwota} zł" in pozycje[0].zdanie
            assert "decyzja programu, nie przepis" in pozycje[0].zdanie
            assert "nie prognozuje miesiąca przekroczenia" in pozycje[0].zdanie
        else:
            assert pozycje == []
        polaczenie.close()


def test_prog_skali_przekroczenie_pokazuje_miesiac_stawki_wyzszej(
    cfg_jdg: Konfiguracja, tmp_path: Path
):
    polaczenie = db.polacz(tmp_path / "skala-przekroczenie.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    podatki_profil.zapisz(
        polaczenie,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 1, 14), wartosc=Decimal("0")
    )
    _dodaj_wpis_dzialalnosci(polaczenie, miesiac="2026-06", kwota="115000.00")
    _dodaj_wpis_dzialalnosci(polaczenie, miesiac="2026-07", kwota="10000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, polaczenie, dzisiaj=date(2026, 7, 20))
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator == "kontrola:prog-skali:2026"
    )

    assert pozycja.tytul == "Próg skali podatkowej przekroczony"
    assert pozycja.waga == "Wysoki"
    assert "przekroczony w 07.2026" in pozycja.zdanie
    assert "stawką 32 procent" in pozycja.zdanie
    polaczenie.close()


def test_prog_skali_zmiana_formy_w_srodku_okresu_daje_brak_pozycji(
    cfg_jdg: Konfiguracja, tmp_path: Path
):
    """Liniowy do maja, skala od czerwca: silnik nie liczy okresu przez dwie
    formy i zgłasza `PodatkiError` (kod `forma_opodatkowania_nieobslugiwana`).
    Kontrola ma wtedy zwrócić brak pozycji; wcześniej łapała nieistniejący
    wyjątek i padała na `AttributeError`."""
    polaczenie = db.polacz(tmp_path / "zmiana-formy.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    podatki_profil.zapisz(
        polaczenie,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 5, 31),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    podatki_profil.zapisz(
        polaczenie,
        obowiazuje_od=date(2026, 6, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )

    wynik = kontrole.prog_skali(
        polaczenie,
        dzisiaj=date(2026, 7, 20),
        miesiac_startowy="2026-01",
        miesiac_docelowy="2026-07",
    )

    assert wynik is None
    polaczenie.close()


def test_forma_opodatkowania_pierwszy_przychod_w_listopadzie(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Pierwszy przychód w listopadzie 2026 -> termin ustawowy 20.12.2026,
    niedziela, więc 21.12 (art. 12 § 5 Ordynacji). Zdanie podaje miesiąc
    przychodu Z KSIĄG i przepis; „20.12 dla formy od stycznia" nie istnieje."""
    assert date(2026, 12, 20).weekday() == 6
    _zasiej_remanent(conn, 2026)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-11", kwota="5000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)
    pozycja = next(
        p
        for p in wynik.pozycje
        if p.identyfikator == "kontrola:forma-opodatkowania:2026"
    )

    assert pozycja.termin == date(2026, 12, 21)
    assert "listopada 2026 r." in pozycja.zdanie
    assert "20.12.2026" in pozycja.zdanie
    assert "przesunięty na 21.12.2026" in pozycja.zdanie
    assert "9a ust. 2 ustawy o PIT" in pozycja.zdanie
    # Ryczałt ma własną pozycję (art. 9 ust. 1 ustawy o ryczałcie), więc forma liniowa o nim nie mówi.
    assert "ryczałtu nie liczy" not in pozycja.zdanie


def test_forma_opodatkowania_w_dzien_przesunietego_terminu(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """21.12.2026: ustawowy 20.12 już minął (niedziela), ale termin
    EFEKTYWNY to dziś — pozycja jeszcze jest i mówi „Dziś"."""
    _zasiej_remanent(conn, 2026)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-11", kwota="5000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=date(2026, 12, 21))
    pozycja = next(
        p
        for p in wynik.pozycje
        if p.identyfikator == "kontrola:forma-opodatkowania:2026"
    )

    assert pozycja.termin == date(2026, 12, 21)
    assert pozycja.termin_tekst == "Dziś"


def test_forma_opodatkowania_dzien_po_przesunietym_terminie(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """22.12.2026: termin efektywny minął — pozycji nie ma."""
    _zasiej_remanent(conn, 2026)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-11", kwota="5000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=date(2026, 12, 22))

    assert not any(
        i.startswith("kontrola:forma-opodatkowania:") for i in _identyfikatory(wynik)
    )


def test_forma_opodatkowania_pierwszy_przychod_w_grudniu_do_konca_roku(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Pierwszy przychód w grudniu -> termin to koniec roku podatkowego
    (31.12.2026, czwartek, bez przesunięcia) — NIE 20.12."""
    assert date(2026, 12, 31).weekday() == 3
    _zasiej_remanent(conn, 2026)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-12", kwota="5000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)
    pozycja = next(
        p
        for p in wynik.pozycje
        if p.identyfikator == "kontrola:forma-opodatkowania:2026"
    )

    assert pozycja.termin == date(2026, 12, 31)
    assert "grudnia 2026 r." in pozycja.zdanie
    assert "31.12.2026" in pozycja.zdanie
    assert "przesunięty" not in pozycja.zdanie


def test_forma_opodatkowania_pierwszy_przychod_w_styczniu_daje_luty(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Pierwszy przychód w styczniu 2027 -> 20.02.2027; to sobota, więc
    22.02.2027 (art. 12 § 5 Ordynacji)."""
    assert date(2027, 2, 20).weekday() == 5
    _zasiej_remanent(conn, 2027)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2027-01", kwota="5000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=STYCZEN_2027)
    pozycja = next(
        p
        for p in wynik.pozycje
        if p.identyfikator == "kontrola:forma-opodatkowania:2027"
    )

    assert pozycja.termin == date(2027, 2, 22)
    assert "stycznia 2027 r." in pozycja.zdanie
    assert "20.02.2027" in pozycja.zdanie
    assert "przesunięty na 22.02.2027" in pozycja.zdanie


def test_forma_opodatkowania_nie_dotyczy_toru_ksieg(
    cfg_spolka: Konfiguracja, cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Spółka nie ma pozycji o formie opodatkowania: jej decyzją na rok
    następny jest kartoteka CIT, nie oświadczenie z art. 9a ustawy o PIT.

    Te same dane KPiR (przychód w listopadzie) daje JDG pozycję, więc brak pozycji dla spółki
    to skutek strażnika toru, a nie pustej bazy."""
    _zasiej_remanent(conn, 2026)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-11", kwota="5000.00")

    wynik_jdg = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)
    assert "kontrola:forma-opodatkowania:2026" in _identyfikatory(wynik_jdg)

    wynik = skrzynka.skrzynka_pracy(cfg_spolka, conn, dzisiaj=GRUDZIEN_2026)
    assert not any(
        i.startswith("kontrola:forma-opodatkowania:") for i in _identyfikatory(wynik)
    )


def test_profil_cit_poza_grudniem_nie_istnieje(
    cfg_spolka: Konfiguracja, conn: sqlite3.Connection
):
    """Kartoteka na rok następny to decyzja grudnia: w lipcu pozycji nie
    ma, żeby nie hałaślić miesiącami przed terminem."""
    wynik = skrzynka.skrzynka_pracy(cfg_spolka, conn, dzisiaj=LIPIEC_2026)

    assert not any(
        i.startswith("kontrola:profil-cit:") for i in _identyfikatory(wynik)
    )


def test_forma_opodatkowania_rozpoczecie_w_czerwcu_pokazuje_lipiec(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Pierwszy przychód w czerwcu -> termin 20.07.2026: pozycja istnieje
    też poza grudniem i styczniem, bo miesiąc przychodu bierze z ksiąg."""
    _zasiej_remanent(conn, 2026)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-06", kwota="5000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=LIPIEC_2026)
    pozycja = next(
        p
        for p in wynik.pozycje
        if p.identyfikator == "kontrola:forma-opodatkowania:2026"
    )

    assert pozycja.termin == date(2026, 7, 20)
    assert "czerwca 2026 r." in pozycja.zdanie


def test_forma_opodatkowania_bez_przychodu_w_ksiegach_milczy(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Bez miesiąca pierwszego przychodu z ksiąg terminu z art. 9a ust. 2
    nie da się wyznaczyć: pozycji nie ma (program nie zgaduje)."""
    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)

    assert not any(
        i.startswith("kontrola:forma-opodatkowania:") for i in _identyfikatory(wynik)
    )


def test_forma_opodatkowania_po_terminie_znika(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    """Pierwszy przychód w marcu -> termin 20.04.2026; w grudniu pozycji
    już nie ma, bo decyzja z tym terminem jest zamknięta."""
    _zasiej_remanent(conn, 2026)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-03", kwota="5000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)

    assert not any(
        i.startswith("kontrola:forma-opodatkowania:") for i in _identyfikatory(wynik)
    )


def test_profil_cit_grudzien_dla_sp_zoo_bez_kartoteki(
    cfg_spolka: Konfiguracja, conn: sqlite3.Connection
):
    wynik = skrzynka.skrzynka_pracy(cfg_spolka, conn, dzisiaj=GRUDZIEN_2026)
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator == "kontrola:profil-cit:2027"
    )

    assert pozycja.kategoria == "Do decyzji"
    assert "Brak kartoteki obowiązującej od 1 stycznia 2027." in pozycja.zdanie
    assert "art. 4a pkt 10 ustawy o CIT" in pozycja.zdanie
    # Pełny opis progu z art. 4a pkt 10: kurs z pierwszego dnia roboczego
    # października i zaokrąglenie do 1000 zł, przychód ze sprzedaży z VAT.
    assert "pierwszego dnia roboczego października" in pozycja.zdanie
    assert "do 1000 zł" in pozycja.zdanie
    assert "wraz z VAT" in pozycja.zdanie
    # Program NIE wybiera stawki za spółkę — pozycja to mówi wprost.
    assert "przyjmuje od człowieka" in pozycja.zdanie
    assert pozycja.naprawa.startswith(
        "python -m eliczydlo cit profil ustal --od 2027-01-01"
    )


def test_profil_cit_po_zapisie_kartoteki_znika(
    cfg_spolka: Konfiguracja, conn: sqlite3.Connection
):
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )

    wynik = skrzynka.skrzynka_pracy(cfg_spolka, conn, dzisiaj=GRUDZIEN_2026)

    assert "kontrola:profil-cit:2027" not in _identyfikatory(wynik)


def test_profil_cit_nie_dotyczy_toru_kpir(
    cfg_jdg: Konfiguracja, conn: sqlite3.Connection
):
    wynik = skrzynka.skrzynka_pracy(cfg_jdg, conn, dzisiaj=GRUDZIEN_2026)

    assert not any(
        i.startswith("kontrola:profil-cit:") for i in _identyfikatory(wynik)
    )


def test_kontrole_nie_mutuja_bazy(
    cfg_jdg: Konfiguracja,
    cfg_spolka: Konfiguracja,
    conn: sqlite3.Connection,
    conn_ksiegi: sqlite3.Connection,
):
    """Kontrolki są czystym odczytem: ani jednej zmiany w `total_changes` bazy po wyliczeniu skrzynki,
    dwukrotnie, na obu torach (kontrakt `skrzynka_pracy`: NIC nie mutuje). Każdy tor dostaje dane, na których
    kontrolka coś liczy (JDG: przychód KPiR, spółka: przeterminowany rozrachunek), a awaria źródła trafia do
    `bledy_zrodel`, więc test widzi ją, zamiast ją połknąć."""
    _zasiej_remanent(conn, 2026)
    _dodaj_wpis_dzialalnosci(conn, miesiac="2026-11", kwota="5000.00")
    rid = ksiegi_rozrachunki.otworz_rozrachunek(
        conn_ksiegi,
        zapis_id=_zapis_rozrachunkowy(conn_ksiegi, strona="Ma", data=date(2026, 1, 5)),
        termin=date(2026, 1, 10),
    )

    for cfg, polaczenie, pozycja in (
        (cfg_jdg, conn, "kontrola:forma-opodatkowania:2026"),
        (cfg_spolka, conn_ksiegi, f"kontrola:dluznik-90:{rid}"),
    ):
        przed = polaczenie.total_changes
        for dzisiaj in (GRUDZIEN_2026, LIPIEC_2026):
            wynik = skrzynka.skrzynka_pracy(cfg, polaczenie, dzisiaj=dzisiaj)
            assert wynik.bledy_zrodel == ()
        assert polaczenie.total_changes == przed
        assert pozycja in _identyfikatory(skrzynka.skrzynka_pracy(cfg, polaczenie, dzisiaj=GRUDZIEN_2026))


def _baza_bez_profilu(tmp_path: Path) -> sqlite3.Connection:
    """Firma z remanentem i zbiegiem tytułów, bez wiersza profilu podatkowego:
    program nie zna formy opodatkowania, więc każde liczenie zaliczki odmawia."""
    polaczenie = db.polacz(tmp_path / "bez-profilu.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    _zasiej_remanent(polaczenie, 2026)
    return polaczenie


def test_prog_skali_bez_profilu_odmawia_kodem(tmp_path: Path):
    polaczenie = _baza_bez_profilu(tmp_path)

    with pytest.raises(PodatkiError) as blad:
        kontrole.prog_skali(
            polaczenie,
            dzisiaj=date(2026, 7, 20),
            miesiac_startowy="2026-01",
            miesiac_docelowy="2026-07",
        )

    assert blad.value.kod == "podatki.brak_profilu"
    polaczenie.close()


def test_skrzynka_bez_profilu_pokazuje_prog_skali_jako_zablokowany(
    cfg_jdg: Konfiguracja, tmp_path: Path
):
    """Bez profilu skrzynka nie milczy o progu skali (ani nie pada): pozycja
    mówi, że próg nie jest oceniany, i podaje dzień, dla którego brakuje profilu."""
    polaczenie = _baza_bez_profilu(tmp_path)
    _dodaj_wpis_dzialalnosci(polaczenie, miesiac="2026-07", kwota="10000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, polaczenie, dzisiaj=date(2026, 7, 20))
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator == "kontrola:prog-skali:2026"
    )

    assert pozycja.kategoria == "Zablokowane"
    assert pozycja.waga == "Wysoki"
    assert pozycja.tytul == "Próg skali: brak profilu podatkowego"
    assert "Żaden profil podatkowy nie obejmuje dnia 2026-07-01" in pozycja.zdanie
    polaczenie.close()


def test_skrzynka_bez_profilu_termin_formy_bez_nazwy_formy(
    cfg_jdg: Konfiguracja, tmp_path: Path
):
    """Termin oświadczenia o formie (art. 9a ust. 2) zostaje, bo wynika z
    księgi, ale bez profilu pozycja nie podaje „obecnej formy”."""
    polaczenie = _baza_bez_profilu(tmp_path)
    _dodaj_wpis_dzialalnosci(polaczenie, miesiac="2026-11", kwota="5000.00")

    wynik = skrzynka.skrzynka_pracy(cfg_jdg, polaczenie, dzisiaj=GRUDZIEN_2026)
    pozycja = next(
        p
        for p in wynik.pozycje
        if p.identyfikator == "kontrola:forma-opodatkowania:2026"
    )

    assert pozycja.termin == date(2026, 12, 21)
    assert "Obecna forma" not in pozycja.zdanie
    polaczenie.close()


# --- rok podatkowy dla dni bez okresu w kartotece CIT na rok następny ---------


def test_rok_podatkowy_bez_okresow_to_rok_kalendarzowy(conn: sqlite3.Connection):
    assert podatki_cit.rok_podatkowy_dla_dnia(conn, date(2027, 6, 15)) == (
        date(2027, 1, 1),
        date(2027, 12, 31),
    )


def test_rok_podatkowy_po_okresie_2026_to_kolejny_rok_kalendarzowy(conn: sqlite3.Connection):
    ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))

    assert podatki_cit.rok_podatkowy_dla_dnia(conn, date(2027, 3, 1)) == (
        date(2027, 1, 1),
        date(2027, 12, 31),
    )


def test_rok_podatkowy_po_okresie_od_lipca_to_dwanascie_miesiecy_od_lipca(conn: sqlite3.Connection):
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30))

    assert podatki_cit.rok_podatkowy_dla_dnia(conn, date(2027, 6, 30)) == (
        date(2026, 7, 1),
        date(2027, 6, 30),
    )
    assert podatki_cit.rok_podatkowy_dla_dnia(conn, date(2027, 7, 1)) == (
        date(2027, 7, 1),
        date(2028, 6, 30),
    )
    assert podatki_cit.rok_podatkowy_dla_dnia(conn, date(2028, 6, 30)) == (
        date(2027, 7, 1),
        date(2028, 6, 30),
    )


def test_rok_podatkowy_w_okresie_dluzszym_niz_dwanascie_miesiecy_to_caly_okres(conn: sqlite3.Connection):
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 9, 1), data_do=date(2027, 12, 31))

    assert podatki_cit.rok_podatkowy_dla_dnia(conn, date(2027, 6, 1)) == (
        date(2026, 9, 1),
        date(2027, 12, 31),
    )


def test_rok_podatkowy_przed_pierwszym_okresem_nie_istnieje(conn: sqlite3.Connection):
    ksiegi_model.otworz_okres(conn, nazwa="2027/2028", data_od=date(2027, 7, 1), data_do=date(2028, 6, 30))

    assert podatki_cit.rok_podatkowy_dla_dnia(conn, date(2027, 1, 15)) is None


def test_profil_cit_bez_okresow_kartoteka_od_1_stycznia_pokrywa_rok(conn: sqlite3.Connection):
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )

    assert kontrole.profil_cit_pokrywa_rok(conn, rok=2027) == (True, None)


def test_profil_cit_okres_2026_kartoteka_od_1_stycznia_2027_zamyka_pozycje(conn: sqlite3.Connection):
    """Okres 2026 otwarty, kartoteka od 1.01.2027: rok 2027 nie ma okresu, więc przewidywany rok zaczyna się
    1.01.2027 i kartoteka go potwierdza."""
    ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )

    assert kontrole.profil_cit_pokrywa_rok(conn, rok=2027) == (True, None)


def test_profil_cit_okres_1_lipca_kartoteka_od_1_lipca_2027_potwierdza_nastepny_rok(conn: sqlite3.Connection):
    """Okres 1.07.2026–30.06.2027 bez otwartego następnego okresu: 1.07.2027 zaczyna przewidywany rok, a kartoteka
    od tego dnia go potwierdza. Pierwsza połowa 2027 należy do okresu 2026/2027, z kartoteką od 1.07.2026."""
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 wg sprawozdania",
    )
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 7, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 wg sprawozdania",
    )

    assert kontrole.profil_cit_pokrywa_rok(conn, rok=2027) == (True, None)


def test_profil_cit_okres_1_lipca_kartoteka_od_1_stycznia_2027_nie_potwierdza_lipca(conn: sqlite3.Connection):
    """Kartoteka od 1.01.2027 potwierdza tylko okres 2026/2027, w którym leży. Od 1.07.2027 przewidywany rok
    potrzebuje kartoteki z tego dnia."""
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 wg sprawozdania",
    )

    pokrywa, powod = kontrole.profil_cit_pokrywa_rok(conn, rok=2027)

    assert pokrywa is False
    assert powod == "status „mały podatnik” z kartoteki od 2027-01-01 nie jest potwierdzony na rok 2027"


def test_profil_cit_naprawa_podaje_poczatek_roku_podatkowego_z_brakiem(
    cfg_spolka: Konfiguracja, conn: sqlite3.Connection
):
    """Ten sam przypadek co wyżej przez skrzynkę: pierwszy brakujący dzień to 1.07.2027, więc polecenie
    zdjęcia pozycji ma `--od 2027-07-01`, a nie 1 stycznia (kartoteka od 1.01.2027 tu nie wystarcza)."""
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 6, 30))
    podatki_cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 wg sprawozdania",
    )

    wynik = skrzynka.skrzynka_pracy(cfg_spolka, conn, dzisiaj=GRUDZIEN_2026)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "kontrola:profil-cit:2027")

    assert pozycja.naprawa.startswith("python -m eliczydlo cit profil ustal --od 2027-07-01 ")
