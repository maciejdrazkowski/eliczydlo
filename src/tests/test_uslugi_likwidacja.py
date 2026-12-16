"""Otwarcie likwidacji spółki: zamknięcie ksiąg dniem przed otwarciem, okres likwidacji,
terminy w skrzynce i odmowy przed zapisem.

Wartości oczekiwane liczone ręcznie z przepisu, w komentarzach przy testach.
Spółka jest syntetyczna, z numerem testowym, bez danych prawdziwej firmy.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import osoba as ksiegi_osoba
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from eliczydlo.uslugi.wejscie import operacja
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_PODSTAWA = "uchwała wspólników nr 1/2027"
#: Dzień „dzisiejszy” dla usługi w testach: po wszystkich datach otwarcia z tego pliku,
#: więc odmowa z przyszłości nie wchodzi tu w grę. Odmowę z przyszłości mierzy osobny test.
_DZIS_TESTU = date(2028, 12, 31)


def _ustal_polityke(conn: sqlite3.Connection) -> None:
    """Polityka rachunkowości potrzebna do zamknięcia okresu (`zamknij_okres` jej wymaga)."""
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości", nip=NIP_TESTOWY_SPOLKA),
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


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z okresem obrotowym 2027 (1.01 do 31.12.2027), planem kont i polityką."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka likwidacyjna",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg: Konfiguracja = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn: sqlite3.Connection = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    _ustal_polityke(conn)
    ksiegi_osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY),
        nip=NIP_TESTOWY,
        nazwa="Testowa działalność",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    cfg: Konfiguracja = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn: sqlite3.Connection = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


def _kontekst():
    return kontekst_testowy("otwarcie likwidacji", nip=NIP_TESTOWY_SPOLKA)


def _okresy(conn: sqlite3.Connection) -> list[tuple[str, str, str, str]]:
    return [
        (str(w[0]), str(w[1]), str(w[2]), str(w[3]))
        for w in conn.execute("SELECT nazwa, data_od, data_do, status FROM okres_obrotowy ORDER BY data_od")
    ]


def _terminy(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> list[tuple[date, str]]:
    return [(t.data, t.opis) for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj)]


def _otworz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    data: str = "2027-09-30",
    podstawa: str = _PODSTAWA,
    dzis: date = _DZIS_TESTU,
):
    return uslugi_likwidacja.otworz(
        cfg, conn, _kontekst(), data_tekst=data, podstawa=podstawa, dzis=dzis
    )


def _dziennik(conn: sqlite3.Connection, operacja_nazwa: str) -> int:
    return int(
        conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja_nazwa,)).fetchone()[0]
    )


def test_otwarcie_30_09_2027_zamyka_rok_dniem_przed_i_zaklada_okres_likwidacji(spolka):
    """Otwarcie 30.09.2027: rok podatkowy kończy się 29.09.2027 (CIT art. 8 ust. 6, UoR art. 12
    ust. 2 pkt 6), okres 2027 zamknięty; okres likwidacji od 30.09.2027 do 31.12.2027."""
    cfg, conn = spolka
    wynik = _otworz(cfg, conn)

    assert wynik.dzien_zamkniecia == date(2027, 9, 29)
    assert wynik.koniec_okresu_likwidacji == date(2027, 12, 31)
    assert _okresy(conn) == [
        ("2027", "2027-01-01", "2027-09-29", "zamkniety"),
        ("Likwidacja od 30.09.2027 do 31.12.2027", "2027-09-30", "2027-12-31", "otwarty"),
    ]
    otwarta = uslugi_likwidacja.stan(conn)
    assert otwarta is not None
    assert (otwarta.data_otwarcia, otwarta.podstawa) == (date(2027, 9, 30), _PODSTAWA)
    assert _dziennik(conn, "otwarcie_likwidacji") == 1
    assert _dziennik(conn, "skrocenie_okresu_obrotowego") == 1


def test_otwarcie_z_przyszlosci_odmawia_przed_zapisem(spolka):
    """Otwarcie 30.09.2027 wpisane 29.09.2027 to odmowa: zamknięcie 2027 jest nieodwracalne,
    a dzień otwarcia jeszcze nie nadszedł. Okres i wiersz likwidacji zostają nietknięte.
    W dniu otwarcia ten sam wpis przechodzi."""
    cfg, conn = spolka
    przed = _okresy(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn, dzis=date(2027, 9, 29))
    assert blad.value.kod == "likwidacja.data_z_przyszlosci"
    assert "wpisz otwarcie w dniu uchwały albo później" in str(blad.value)
    assert _okresy(conn) == przed
    assert uslugi_likwidacja.stan(conn) is None
    assert _dziennik(conn, "otwarcie_likwidacji") == 0

    wynik = _otworz(cfg, conn, dzis=date(2027, 9, 30))
    assert wynik.dzien_zamkniecia == date(2027, 9, 29)


def test_wynik_roku_przeksieguje_sie_na_dzien_przed_otwarciem(spolka):
    """Przychód 100 zł z 10.03.2027 (konto 700 Ma, 130 Wn) daje wynik 100 zł za rok 1.01 do 29.09.2027.
    Przeksięgowanie wyniku jest datowane 29.09.2027, nie 31.12.2027: zestawienie na 30.09
    pokazuje zerowe konta wynikowe, a wynik nie jest policzony dwa razy."""
    cfg, conn = spolka
    with operacja(conn, _kontekst()):
        ksiegi_dziennik.zaksieguj(
            conn,
            data_operacji=date(2027, 3, 10),
            data_zaksiegowania=date(2027, 3, 10),
            opis="sprzedaż usługi testowa",
            pozycje=[
                PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("100"), opis=None),
                PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100"), opis=None),
            ],
            typ_dowodu="wewnetrzny",
        )
    wynik = _otworz(cfg, conn)
    assert wynik.wynik_finansowy == Decimal("100")
    daty = [
        str(w[0])
        for w in conn.execute("SELECT data_operacji FROM dekret WHERE opis LIKE 'Przeksięgowanie%'")
    ]
    assert daty == ["2027-09-29"]


def test_rok_cit_konczy_sie_29_09_a_cit8_do_31_12_2027(spolka):
    """CIT art. 27 ust. 1: zeznanie do końca trzeciego miesiąca po dniu bilansowym (29.09.2027),
    czyli 31.12.2027. Sprawozdanie finansowe (UoR art. 52 ust. 1): 3 miesiące od dnia bilansowego,
    czyli 29.12.2027. Skrzynka liczy je od ostatniego okresu, który już się skończył."""
    cfg, conn = spolka
    _otworz(cfg, conn)
    terminy = _terminy(cfg, conn, date(2027, 10, 1))
    assert any(d == date(2027, 12, 31) and "CIT-8 za okres obrotowy 2027" in opis for d, opis in terminy)
    assert any(
        d == date(2027, 12, 29) and "Sprawozdanie finansowe za okres obrotowy 2027" in opis for d, opis in terminy
    )


def test_zgloszenie_otwarcia_do_krs_w_7_dni(spolka):
    """KRS art. 22 ust. 1: zgłoszenie otwarcia likwidacji w 7 dni od 30.09.2027, czyli 7.10.2027."""
    cfg, conn = spolka
    _otworz(cfg, conn)
    assert (date(2027, 10, 7), "Zgłoszenie otwarcia likwidacji do KRS z 2027-09-30") in _terminy(
        cfg, conn, date(2027, 10, 1)
    )


def test_wykreslenie_z_krs_nie_daje_terminu_crbr(spolka):
    """Wykreślenie 1.03.2028 zostaje w dzienniku, ale art. 59 ustawy o przeciwdziałaniu praniu
    pieniędzy nie wymienia wykreślenia wśród informacji zgłaszanych do CRBR, więc skrzynka
    nie pokazuje żadnego terminu CRBR."""
    cfg, conn = spolka
    uslugi_zdarzenia.zapisz_zdarzenie(
        conn,
        rodzaj="wykreslenie_krs",
        data=date(2028, 3, 1),
        kontekst=kontekst_testowy("wykreślenie", nip=NIP_TESTOWY_SPOLKA),
    )
    assert _dziennik(conn, "podmiot.zdarzenie.wykreslenie_krs") == 1
    assert not any("CRBR" in opis for _, opis in _terminy(cfg, conn, date(2028, 3, 2)))


def test_otwarcie_likwidacji_daje_crbr_zmiany_likwidatorow_14_dni_roboczych(spolka):
    """Otwarcie 30.09.2027 (czwartek): likwidatorzy zgłaszają zmianę osób reprezentujących do CRBR
    w 14 dni roboczych od dnia otwarcia (art. 60 ust. 1a pkt 1 i ust. 2 ustawy o przeciwdziałaniu
    praniu pieniędzy). Ręcznie: 1, 4 do 8, 11 do 15, 18 do 20 października 2027, bez świąt, czyli 20.10.2027.
    Pozycja znika po tym dniu, jak inne pozycje CRBR."""
    cfg, conn = spolka
    _otworz(cfg, conn)
    assert (date(2027, 10, 20), "Zgłoszenie zmiany do CRBR (likwidatorzy) z 2027-09-30") in _terminy(
        cfg, conn, date(2027, 10, 1)
    )
    assert not any("CRBR (likwidatorzy)" in opis for _, opis in _terminy(cfg, conn, date(2027, 10, 21)))


def test_odmowa_dla_jdg_bez_zapisu(jdg):
    """Likwidacja dotyczy spółki. JDG ma zakończenie działalności, a odmowa nie zostawia wiersza."""
    cfg, conn = jdg
    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn)
    assert blad.value.kod == "likwidacja.nie_spolka"
    assert uslugi_likwidacja.stan(conn) is None


def test_druga_likwidacja_odmawia_bez_zmian(spolka):
    cfg, conn = spolka
    _otworz(cfg, conn)
    przed = _okresy(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn, data="2027-10-15")
    assert blad.value.kod == "likwidacja.juz_otwarta"
    assert _okresy(conn) == przed


def test_zapis_po_dniu_przed_otwarciem_odmawia_bez_skrocenia(spolka):
    """Dekret z 5.10.2027 leży po 29.09.2027: okres nie może się skrócić ani zamknąć nad nim.
    Odmowa przychodzi przed jakąkolwiek zmianą granic."""
    cfg, conn = spolka
    with operacja(conn, _kontekst()):
        ksiegi_dziennik.zaksieguj(
            conn,
            data_operacji=date(2027, 10, 5),
            data_zaksiegowania=date(2027, 10, 5),
            opis="przelew testowy po otwarciu",
            pozycje=[
                PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("100"), opis=None),
                PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100"), opis=None),
            ],
            typ_dowodu="wewnetrzny",
        )
    przed = _okresy(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn)
    assert blad.value.kod == "likwidacja.zapisy_po_dniu"
    assert _okresy(conn) == przed
    assert uslugi_likwidacja.stan(conn) is None


def test_dzien_bez_okresu_odmawia(spolka):
    """Dzień przed 1.06.2028 (31.05.2028) nie leży w żadnym okresie: program nie zakłada okresu."""
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn, data="2028-06-01")
    assert blad.value.kod == "likwidacja.brak_okresu"


def test_brak_podstawy_odmawia(spolka):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn, podstawa="   ")
    assert blad.value.kod == "likwidacja.brak_podstawy"
    assert uslugi_likwidacja.stan(conn) is None


def test_zla_data_odmawia(spolka):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn, data="30.09.2027")
    assert blad.value.kod == "likwidacja.zla_data"
    assert _okresy(conn) == [("2027", "2027-01-01", "2027-12-31", "otwarty")]
