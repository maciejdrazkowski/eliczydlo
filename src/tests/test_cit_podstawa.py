"""CIT: podstawa opodatkowania z obrotów okresu, bez podatku na koncie 870 (i jego
analityce) i bez przychodów spoza okresu.

Oczekiwane kwoty są policzone ręcznie, nie z kodu:

* stawka 9 %: limit roku 2 000 000 euro × kurs 4,2763 = 8 553 000 zł (zaokrąglenie
  do 1000 zł, jak w `test_cit_stawka_9.py`); przychód 8 000 000 zł mieści się w nim,
  9 000 000 zł już nie;
* podatek = dochód × 9 %, dochód = przychód − koszty wynikowe bez podatku na 870.

Rok 2027 jest kalendarzowy, rok 2026/2027 zaczyna się 1 lipca (rok obrotowy spółki).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

import httpx
import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba
from eliczydlo.kursy import nbp
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi.ksiegi import PozycjaBilansuOtwarcia, PozycjaDekretu
from tests.conftest import NIP_TESTOWY, kontekst_testowy, potwierdz_stawke_cit_testowo

_START_2027 = date(2027, 1, 1)
_KONIEC_2027 = date(2027, 12, 31)
_START_ROKU_OBROTOWEGO = date(2026, 7, 1)


def _zaloz(
    tmp_path: Path,
    *,
    start: date,
    okresy: tuple[tuple[str, date, date], ...],
):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=start,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    osoba.ustal(conn, nazwa="Anna Testowa", od=start)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=start)
    ids = {
        nazwa: uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa=nazwa, data_od=od, data_do=do
        )
        for nazwa, od, do in okresy
    }
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=start,
        uchwala_data=date(start.year - 1, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=next(iter(ids.values())),
        pozycje=[
            PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("20000.00")),
            PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("20000.00")),
        ],
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=start,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód poniżej limitu — protokół ZW nr 3/2026",
    )
    potwierdz_stawke_cit_testowo(conn)
    return cfg, conn, ids


def _zaksieguj(conn, data: date, opis: str, pozycje: list[PozycjaDekretu]) -> None:
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy(opis),
        data_operacji=data,
        data_zaksiegowania=data,
        opis=opis,
        pozycje=pozycje,
    )


def _sprzedaz(conn, data: date, kwota: Decimal) -> None:
    """Sprzedaż: należność 200 (Wn) i przychód 700 (Ma)."""
    _zaksieguj(
        conn,
        data,
        "Sprzedaż testowa",
        [
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=kwota),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=kwota),
        ],
    )


def _storno_sprzedazy(conn, data: date, kwota: Decimal) -> None:
    """Storno przychodu: 700 (Wn) i należność 200 (Ma)."""
    _zaksieguj(
        conn,
        data,
        "Storno sprzedaży testowe",
        [
            PozycjaDekretu(konto_numer="700", strona="Wn", kwota=kwota),
            PozycjaDekretu(konto_numer="200", strona="Ma", kwota=kwota),
        ],
    )


def _koszt(conn, data: date, kwota: Decimal) -> None:
    """Koszt zespołu 7: 730 (Wn) i zobowiązanie 210 (Ma)."""
    _zaksieguj(
        conn,
        data,
        "Koszt testowy",
        [
            PozycjaDekretu(konto_numer="730", strona="Wn", kwota=kwota),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=kwota),
        ],
    )


def _podatek_cit(conn, data: date, kwota: Decimal, konto: str = "870") -> None:
    """Zaliczka CIT zaksięgowana jako koszt: `konto` (Wn, domyślnie 870) i 223 (Ma)."""
    _zaksieguj(
        conn,
        data,
        "Podatek dochodowy testowy",
        [
            PozycjaDekretu(konto_numer=konto, strona="Wn", kwota=kwota),
            PozycjaDekretu(konto_numer="223", strona="Ma", kwota=kwota),
        ],
    )


@pytest.fixture
def spolka_2027(tmp_path: Path):
    cfg, conn, ids = _zaloz(
        tmp_path,
        start=_START_2027,
        okresy=(("2027", _START_2027, _KONIEC_2027),),
    )
    yield cfg, conn, ids["2027"]
    conn.close()


@pytest.fixture
def spolka_rok_obrotowy(tmp_path: Path):
    cfg, conn, ids = _zaloz(
        tmp_path,
        start=_START_ROKU_OBROTOWEGO,
        okresy=(
            ("2026/2027", date(2026, 7, 1), date(2027, 6, 30)),
            ("2027/2028", date(2027, 7, 1), date(2028, 6, 30)),
        ),
    )
    yield cfg, conn, ids
    conn.close()


def test_podatek_na_870_nie_obniza_dochodu_przed_zamknieciem_i_po_nim(spolka_2027) -> None:
    cfg, conn, okres_id = spolka_2027
    _sprzedaz(conn, date(2027, 2, 10), Decimal("100000"))
    _podatek_cit(conn, date(2027, 2, 28), Decimal("9000"))

    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.wynik_rachunkowy(conn, okres=okres, na_dzien=_KONIEC_2027) == Decimal(
        "100000"
    )
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert zaliczka.stawka == Decimal("0.09")
    assert zaliczka.podatek_narastajaco == Decimal("9000")

    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_id
    )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.wynik_rachunkowy(conn, okres=okres, na_dzien=_KONIEC_2027) == Decimal(
        "100000"
    )
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    assert ewidencja.podatek_nalezny == Decimal("9000")


def test_podatek_na_analityce_870_nie_obniza_dochodu(spolka_2027) -> None:
    """Analityka 870.1 to ten sam podatek. Zysk 100 000 zł, podatek 9 000 zł (100 000 × 9 %)
    zaksięgowany na 870.1 nie obniża dochodu ani przed zamknięciem, ani po nim. Bez
    wyłączenia analityki wynik wyszedłby 91 000 zł, a podatek 8 190 zł."""
    cfg, conn, okres_id = spolka_2027
    uslugi_ksiegi.dodaj_konto(
        conn,
        kontekst=kontekst_testowy("analityka podatku dochodowego"),
        numer="870.1",
        nazwa="Podatek dochodowy, rozliczenie",
        rodzaj="wynikowe",
        typ_salda="Wn",
        obowiazuje_od=_START_2027,
    )
    _sprzedaz(conn, date(2027, 2, 10), Decimal("100000"))
    _podatek_cit(conn, date(2027, 2, 28), Decimal("9000"), konto="870.1")

    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.wynik_rachunkowy(conn, okres=okres, na_dzien=_KONIEC_2027) == Decimal(
        "100000"
    )
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert zaliczka.podatek_narastajaco == Decimal("9000")

    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_id
    )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.wynik_rachunkowy(conn, okres=okres, na_dzien=_KONIEC_2027) == Decimal(
        "100000"
    )
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    assert ewidencja.podatek_nalezny == Decimal("9000")


def test_druga_zaliczka_po_zaksiegowaniu_podatku_na_870_nie_maleje(spolka_2027) -> None:
    cfg, conn, okres_id = spolka_2027
    _sprzedaz(conn, date(2027, 2, 10), Decimal("100000"))
    pierwsza = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-02")
    assert pierwsza.podatek_narastajaco == Decimal("9000")

    _podatek_cit(conn, date(2027, 2, 28), Decimal("9000"))
    druga = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert druga.podatek_narastajaco == Decimal("9000")


def test_zamkniecie_nie_zawyza_przychodu_kosztami_zespolu_7(spolka_2027) -> None:
    """Przychód 9 000 000 zł, storno 1 000 000 zł (Wn 700) i koszt 1 000 000 zł na 730.
    Przychód 8 000 000 zł mieści się w limicie 8 553 000 zł: stawka 9 %, podatek
    (8 000 000 − 1 000 000) × 9 % = 630 000 zł. Dekret zamknięcia zdejmuje 730 po
    stronie Ma, więc bez wyłączenia go przychód wynosi 10 000 000 zł i stawka spada do 19 %."""
    cfg, conn, okres_id = spolka_2027
    _sprzedaz(conn, date(2027, 3, 1), Decimal("9000000"))
    _storno_sprzedazy(conn, date(2027, 3, 15), Decimal("1000000"))
    _koszt(conn, date(2027, 4, 1), Decimal("1000000"))

    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.przychod_narastajaco(conn, okres=okres, na_dzien=_KONIEC_2027) == Decimal(
        "8000000"
    )

    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_id
    )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.przychod_narastajaco(conn, okres=okres, na_dzien=_KONIEC_2027) == Decimal(
        "8000000"
    )
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    assert ewidencja.stawka == Decimal("0.09")
    assert ewidencja.podatek_nalezny == Decimal("630000")


def _zapisz_kurs_roku(conn, okres_id: int) -> None:
    """Kurs EUR NBP z ostatniego dnia roboczego roku okresu 2027 (art. 38ae ust. 4 pkt 3) z atrapy
    tabeli. Program wymaga go, gdy przychód roku poprzedniego jest dodatni, i bez niego odmawia."""

    def odpowiedz(request: httpx.Request) -> httpx.Response:
        dzien = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        tresc = (
            '[{"table":"A","no":"250/A/NBP/2027","effectiveDate":"%s",'
            '"rates":[{"currency":"euro","code":"EUR","mid":4.2000}]}]' % dzien
        )
        return httpx.Response(200, text=tresc)

    with mock.patch.object(nbp, "_dzis", lambda: date.max):
        uslugi_cit.zapisz_kurs_roku_art38ae(
            conn,
            kontekst=kontekst_testowy("kurs NBP do progu art. 38ae"),
            okres_id=okres_id,
            client=httpx.Client(transport=httpx.MockTransport(odpowiedz)),
        )


@pytest.mark.parametrize("wynik_starego_okresu", ["strata", "zysk"])
def test_zaliczka_likwidacji_nie_bierze_wyniku_okresu_otwartego_przed_otwarciem(
    spolka_2027, wynik_starego_okresu: str
) -> None:
    """Otwarcie likwidacji 30.09.2027 skraca okres 2027 do 29.09.2027 i zostawia go otwartym, więc
    jego wynik nie może wejść do zaliczki okresu likwidacji. Strata 100 000 zł (koszt 730, 10.03.2027)
    albo zysk 100 000 zł (sprzedaż 700, 10.03.2027) zostaje w okresie 2027. Od 30.09 zysk 20 000 zł
    (sprzedaż 5.10.2027) to cały dochód okresu likwidacji: podatek 20 000 × 9 % = 1 800 zł.
    Narastająco od początku ksiąg dałoby dochód -80 000 zł (zaliczka 0) albo 120 000 zł (podatek 10 800 zł)."""
    cfg, conn, okres_id = spolka_2027
    if wynik_starego_okresu == "strata":
        _koszt(conn, date(2027, 3, 10), Decimal("100000"))
        wynik_oczekiwany = Decimal("-100000")
    else:
        _sprzedaz(conn, date(2027, 3, 10), Decimal("100000"))
        wynik_oczekiwany = Decimal("100000")

    uslugi_likwidacja.otworz(
        cfg,
        conn,
        kontekst_testowy("otwarcie likwidacji"),
        data_tekst="2027-09-30",
        podstawa="uchwała nr 2/2027 Zgromadzenia Wspólników",
        dzis=date(2027, 9, 30),
    )
    stary = ksiegi_model.okres_po_id(conn, okres_id)
    assert stary.status == "otwarty"
    assert stary.data_do == date(2027, 9, 29)
    assert podatki_cit.wynik_rachunkowy(conn, okres=stary, na_dzien=stary.data_do) == wynik_oczekiwany

    likwidacja_id = uslugi_likwidacja.stan(conn).okres_id
    _sprzedaz(conn, date(2027, 10, 5), Decimal("20000"))
    potwierdz_stawke_cit_testowo(conn, okres_id=likwidacja_id)
    # Zysk 100 000 zł z okresu 2027 jest dodatni, więc program chce kursu progu art. 38ae z 29.09.2027.
    # Próg 8/12 × 50 000 000 euro × 4,2 to ok. 140 mln zł, więc 100 000 zł go nie przekracza.
    _zapisz_kurs_roku(conn, okres_id)

    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=likwidacja_id, miesiac="2027-10")
    assert zaliczka.dochod.dochod == Decimal("20000")
    assert zaliczka.stawka == Decimal("0.09")
    assert zaliczka.podatek_narastajaco == Decimal("1800")
    assert zaliczka.zaplacono == Decimal("0")


def test_dochod_roku_obrotowego_nie_zbiera_otwartego_roku_poprzedniego(
    spolka_rok_obrotowy,
) -> None:
    """Rok 2026/2027 zostaje otwarty z zyskiem 300 000 zł. Zysk 20 000 zł z 10.01.2028
    należy do roku 2027/2028: jego dochód to 20 000 zł. Wynik narastający od początku
    ksiąg dałby 320 000 zł."""
    _cfg, conn, ids = spolka_rok_obrotowy
    _sprzedaz(conn, date(2026, 8, 15), Decimal("300000"))
    _sprzedaz(conn, date(2028, 1, 10), Decimal("20000"))

    poprzedni = ksiegi_model.okres_po_id(conn, ids["2026/2027"])
    biezacy = ksiegi_model.okres_po_id(conn, ids["2027/2028"])
    assert podatki_cit.dochod_podatkowy(conn, okres=poprzedni).dochod == Decimal("300000")
    assert podatki_cit.dochod_podatkowy(conn, okres=biezacy).dochod == Decimal("20000")


def test_zaliczki_roku_obrotowego_nie_licza_wplat_poprzedniego_roku(spolka_rok_obrotowy) -> None:
    """Sześć zaliczek za 01–06.2026 (po 10 000 zł) należy do roku sprzed 1 lipca 2026.
    Zaliczka za lipiec 2026 przy przychodzie 100 000 zł: podatek 9 000 zł, zapłacono 0,
    do zapłaty 9 000 zł. Po wpłacie 4 000 zł za lipiec: zapłacono 4 000, do zapłaty 5 000."""
    cfg, conn, ids = spolka_rok_obrotowy
    okres_id = ids["2026/2027"]
    for miesiac in range(1, 7):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            data_wplaty=date(2026, miesiac, 20),
            okres=f"2026-{miesiac:02d}",
            kwota=Decimal("10000"),
        )
    _sprzedaz(conn, date(2026, 7, 15), Decimal("100000"))

    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2026-07")
    assert zaliczka.stawka == Decimal("0.09")
    assert zaliczka.zaplacono == Decimal("0")
    assert zaliczka.do_zaplaty == Decimal("9000")

    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        data_wplaty=date(2026, 8, 20),
        okres="2026-07",
        kwota=Decimal("4000"),
    )
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2026-07")
    assert zaliczka.zaplacono == Decimal("4000")
    assert zaliczka.do_zaplaty == Decimal("5000")

    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    assert ewidencja.zaliczki_zaplacone == Decimal("4000")
    assert ewidencja.do_zaplaty == Decimal("5000")


def test_podatek_na_870_nie_obniza_dochodu_roku_obrotowego(spolka_rok_obrotowy) -> None:
    """Ta sama reguła w roku 01.07.2026–30.06.2027: zysk 100 000 zł, podatek 9 000 zł na 870."""
    cfg, conn, ids = spolka_rok_obrotowy
    okres_id = ids["2026/2027"]
    _sprzedaz(conn, date(2026, 8, 10), Decimal("100000"))
    _podatek_cit(conn, date(2026, 8, 28), Decimal("9000"))

    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.wynik_rachunkowy(conn, okres=okres, na_dzien=okres.data_do) == Decimal(
        "100000"
    )
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2026-09")
    assert zaliczka.stawka == Decimal("0.09")
    assert zaliczka.podatek_narastajaco == Decimal("9000")

    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2026/2027"), okres_id=okres_id
    )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.wynik_rachunkowy(conn, okres=okres, na_dzien=okres.data_do) == Decimal(
        "100000"
    )
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    assert ewidencja.podatek_nalezny == Decimal("9000")


def test_druga_zaliczka_po_zaksiegowaniu_na_870_nie_maleje_w_roku_obrotowym(
    spolka_rok_obrotowy,
) -> None:
    cfg, conn, ids = spolka_rok_obrotowy
    okres_id = ids["2026/2027"]
    _sprzedaz(conn, date(2026, 8, 10), Decimal("100000"))
    pierwsza = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2026-08")
    assert pierwsza.podatek_narastajaco == Decimal("9000")

    _podatek_cit(conn, date(2026, 8, 28), Decimal("9000"))
    druga = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2026-09")
    assert druga.podatek_narastajaco == Decimal("9000")


def test_zamkniecie_nie_zawyza_przychodu_roku_obrotowego(spolka_rok_obrotowy) -> None:
    """Ta sama liczba co w roku 2027, w roku 01.07.2026–30.06.2027: przychód 8 000 000 zł
    po stornie, stawka 9 %, podatek (8 000 000 − 1 000 000) × 9 % = 630 000 zł."""
    cfg, conn, ids = spolka_rok_obrotowy
    okres_id = ids["2026/2027"]
    _sprzedaz(conn, date(2026, 8, 1), Decimal("9000000"))
    _storno_sprzedazy(conn, date(2026, 8, 15), Decimal("1000000"))
    _koszt(conn, date(2026, 9, 1), Decimal("1000000"))

    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.przychod_narastajaco(conn, okres=okres, na_dzien=okres.data_do) == Decimal(
        "8000000"
    )

    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2026/2027"), okres_id=okres_id
    )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    assert podatki_cit.przychod_narastajaco(conn, okres=okres, na_dzien=okres.data_do) == Decimal(
        "8000000"
    )
    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres_id)
    assert ewidencja.stawka == Decimal("0.09")
    assert ewidencja.podatek_nalezny == Decimal("630000")
