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
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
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


def _ustal_polityke(conn: sqlite3.Connection, od: date) -> None:
    """Polityka rachunkowości potrzebna do zamknięcia okresu (`zamknij_okres` jej wymaga). `od` to pierwszy
    dzień okresu obrotowego, bo polityka wiąże się z jego początkiem."""
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości", nip=NIP_TESTOWY_SPOLKA),
        obowiazuje_od=od,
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


def _zaloz_spolke(katalog: Path, okresy: list[tuple[str, date, date]]) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Spółka z podanymi okresami obrotowymi, planem kont i polityką."""
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka likwidacyjna",
        data_rozpoczecia=okresy[0][1],
        forma_prawna="sp_zoo",
    )
    cfg: Konfiguracja = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn: sqlite3.Connection = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    for nazwa, od, do in okresy:
        uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst, nazwa=nazwa, data_od=od, data_do=do)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=okresy[0][1])
    _ustal_polityke(conn, okresy[0][1])
    ksiegi_osoba.ustal(conn, nazwa="Anna Testowa", od=okresy[0][1])
    return cfg, conn


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z okresem obrotowym 2027 (1.01 do 31.12.2027), planem kont i polityką."""
    cfg, conn = _zaloz_spolke(tmp_path / "spolka", [("2027", _START, _KONIEC)])
    yield cfg, conn
    conn.close()


@pytest.fixture
def zaloz_spolke(tmp_path: Path):
    """Fabryka spółek z własnymi okresami obrotowymi; każda w osobnym katalogu."""
    polaczenia: list[sqlite3.Connection] = []

    def zaloz(okresy: list[tuple[str, date, date]]) -> tuple[Konfiguracja, sqlite3.Connection]:
        cfg, conn = _zaloz_spolke(tmp_path / f"spolka{len(polaczenia)}", okresy)
        polaczenia.append(conn)
        return cfg, conn

    yield zaloz
    for conn in polaczenia:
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


def test_otwarcie_30_09_2027_skraca_rok_i_zaklada_okres_likwidacji(spolka):
    """Otwarcie 30.09.2027: rok podatkowy kończy się 29.09.2027 (CIT art. 8 ust. 6, UoR art. 12
    ust. 2 pkt 6). Okres 2027 zostaje skrócony do 29.09.2027 i pozostaje otwarty, bo zamknięcie
    to osobne polecenie. Okres likwidacji od 30.09.2027 do 31.12.2027."""
    cfg, conn = spolka
    wynik = _otworz(cfg, conn)

    assert wynik.ostatni_dzien_okresu_przed == date(2027, 9, 29)
    assert wynik.okres_przed_zamkniety is False
    assert wynik.koniec_okresu_likwidacji == date(2027, 12, 31)
    assert _okresy(conn) == [
        ("2027", "2027-01-01", "2027-09-29", "otwarty"),
        ("Likwidacja od 30.09.2027 do 31.12.2027", "2027-09-30", "2027-12-31", "otwarty"),
    ]
    otwarta = uslugi_likwidacja.stan(conn)
    assert otwarta is not None
    assert (otwarta.data_otwarcia, otwarta.podstawa) == (date(2027, 9, 30), _PODSTAWA)
    assert _dziennik(conn, "otwarcie_likwidacji") == 1
    assert _dziennik(conn, "skrocenie_okresu_obrotowego") == 1


def test_okres_skrocony_zostaje_otwarty_i_przyjmuje_dekret_z_dniem_granicy(spolka):
    """Otwarcie 30.09.2027: okres 2027 kończy się 29.09.2027 i jest nadal otwarty, więc dekret z datą
    29.09.2027 przechodzi. Termin zamknięcia ksiąg (3 miesiące od 30.09.2027, czyli 30.12.2027) jest w skrzynce."""
    cfg, conn = spolka
    _otworz(cfg, conn)
    assert _okresy(conn)[0] == ("2027", "2027-01-01", "2027-09-29", "otwarty")
    with operacja(conn, _kontekst()):
        ksiegi_dziennik.zaksieguj(
            conn,
            data_operacji=date(2027, 9, 29),
            data_zaksiegowania=date(2027, 9, 29),
            opis="przychód na granicy roku",
            pozycje=[
                PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("100"), opis=None),
                PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100"), opis=None),
            ],
            typ_dowodu="wewnetrzny",
        )
    assert conn.execute("SELECT COUNT(*) FROM dekret WHERE data_operacji = '2027-09-29'").fetchone()[0] >= 1
    assert (
        date(2027, 12, 30),
        "Zamknięcie ksiąg na dzień 2027-09-29, najpóźniej 3 miesiące od 2027-09-30 (UoR art. 12 ust. 2 pkt 6)",
    ) in _terminy(cfg, conn, date(2027, 10, 1))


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
    assert wynik.ostatni_dzien_okresu_przed == date(2027, 9, 29)


def test_wynik_roku_przeksieguje_sie_przy_zamknieciu_na_dzien_przed_otwarciem(spolka):
    """Przychód 100 zł z 10.03.2027 (konto 700 Ma, 130 Wn) daje wynik 100 zł za rok 1.01 do 29.09.2027.
    Otwarcie niczego nie przeksięgowuje. Przeksięgowanie powstaje dopiero przy zamknięciu okresu
    (`ksiegi zamknij`) i jest datowane 29.09.2027, nie 31.12.2027: zestawienie na 30.09 pokazuje
    zerowe konta wynikowe, a wynik nie jest policzony dwa razy."""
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
    _otworz(cfg, conn)
    assert conn.execute("SELECT COUNT(*) FROM dekret WHERE opis LIKE 'Przeksięgowanie%'").fetchone()[0] == 0

    okres_id = int(conn.execute("SELECT id FROM okres_obrotowy WHERE nazwa = '2027'").fetchone()[0])
    wynik_zamkniecia = ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres_id)
    assert wynik_zamkniecia.wynik_finansowy == Decimal("100")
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
    assert any(d == date(2027, 12, 31) and "CIT-8 za okres obrotowy „2027”" in opis for d, opis in terminy)
    assert any(
        d == date(2027, 12, 29) and "Sprawozdanie finansowe za okres obrotowy „2027”" in opis for d, opis in terminy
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
        rodzaj="wykreslenie",
        data=date(2028, 3, 1),
        kontekst=kontekst_testowy("wykreślenie", nip=NIP_TESTOWY_SPOLKA),
    )
    assert _dziennik(conn, "podmiot.zdarzenie.wykreslenie") == 1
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


def test_ksiegi_likwidacji_i_zamkniecie_maja_terminy_z_art_12(spolka):
    """Otwarcie 30.09.2027. Księgi likwidacji otwiera się w ciągu 15 dni od dnia otwarcia: 30.09 plus 15 dni,
    czyli 15.10.2027 (UoR art. 12 ust. 1 pkt 5). Księgi zamyka się na dzień przed otwarciem, najpóźniej w 3 miesiące
    od zdarzenia: 30.09.2027 plus 3 miesiące, czyli 30.12.2027 (UoR art. 12 ust. 2 pkt 6, termin w miesiącach według
    art. 112 KC). Przed otwarciem żadnej z tych pozycji nie ma."""
    cfg, conn = spolka
    assert not [t for t in _terminy(cfg, conn, date(2027, 10, 1)) if "UoR art. 12 ust. 1 pkt 5" in t[1] or "UoR art. 12 ust. 2 pkt 6" in t[1]]
    _otworz(cfg, conn)
    terminy = _terminy(cfg, conn, date(2027, 10, 1))
    assert (
        date(2027, 10, 15),
        "Otwarcie ksiąg likwidacji: 15 dni od 2027-09-30 (UoR art. 12 ust. 1 pkt 5)",
    ) in terminy
    assert (
        date(2027, 12, 30),
        "Zamknięcie ksiąg na dzień 2027-09-29, najpóźniej 3 miesiące od 2027-09-30 (UoR art. 12 ust. 2 pkt 6)",
    ) in terminy


def test_obowiazki_likwidatorow_bez_terminu_sa_na_skrzynce_bez_daty(spolka):
    """KSH art. 281 § 1 i § 2, art. 288 § 1 i § 3 oraz UoR art. 12 ust. 2 pkt 2: ustawa nie podaje dnia, więc
    pozycje nie mają terminu. Kategoria pokazuje, czy to zatwierdzenie zgromadzenia, czy decyzja właściciela."""
    cfg, conn = spolka
    assert not [p for p in _pozycje_skrzynki(cfg, conn, date(2027, 10, 1)) if p.identyfikator.startswith("likwidacja:")]
    _otworz(cfg, conn)
    obowiazki = {
        p.identyfikator: (p.kategoria, p.termin)
        for p in _pozycje_skrzynki(cfg, conn, date(2027, 10, 1))
        if p.identyfikator.startswith("likwidacja:")
    }
    assert obowiazki == {
        "likwidacja:bilans-otwarcia": ("Do zatwierdzenia", None),
        "likwidacja:sprawozdanie-likwidatorow": ("Do zatwierdzenia", None),
        "likwidacja:sprawozdanie-likwidacyjne": ("Terminy", None),
        "likwidacja:przechowanie-ksiag": ("Do decyzji", None),
        "likwidacja:zamkniecie-ksiag-koniec": ("Terminy", None),
    }


def _zamkniecia_przed_likwidacja(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date):
    # Od 2028 r. rejestr nie ma limitu zwolnienia z VAT, więc skrzynka zgłasza jego odmowę w `bledy_zrodel`.
    pozycje = (
        _pozycje_skrzynki_za_horyzontem_stawek(cfg, conn, dzisiaj)
        if dzisiaj.year == 2028
        else _pozycje_skrzynki(cfg, conn, dzisiaj)
    )
    return [p for p in pozycje if p.identyfikator.startswith("termin:zamkniecie-okresu-przed-likwidacja:")]


def test_zamkniecie_okresu_przed_likwidacja_zostaje_na_skrzynce_do_zamkniecia(spolka):
    """Otwarcie 30.09.2027 zostawia okres 2027 otwartym (kończy się 29.09.2027). Skrzynka ma jedną pozycję
    z terminem 30.12.2027 i wskazaniem `ksiegi zamknij --okres` z identyfikatorem okresu. Po terminie pozycja
    jest zaległa (10.01.2028 to 11 dni po terminie), a po zamknięciu okresu znika razem z terminem z kalendarza."""
    cfg, conn = spolka
    wynik = _otworz(cfg, conn)

    przed_terminem = _zamkniecia_przed_likwidacja(cfg, conn, date(2027, 10, 1))
    assert len(przed_terminem) == 1
    assert przed_terminem[0].termin == date(2027, 12, 30)
    assert przed_terminem[0].cel_nawigacji == "Zamknięcia"
    assert przed_terminem[0].naprawa == (
        f"python -m eliczydlo ksiegi zamknij --okres {wynik.okres_przed_id} --zatwierdzono <data zatwierdzenia> albo --bez-zatwierdzenia"
    )

    po_terminie = _zamkniecia_przed_likwidacja(cfg, conn, date(2028, 1, 10))
    assert len(po_terminie) == 1
    assert po_terminie[0].waga == "Wysoki"
    assert po_terminie[0].termin_tekst == "Po terminie od 11 dni"

    ksiegi_zamkniecie.zamknij_okres(conn, okres_id=wynik.okres_przed_id)
    assert _zamkniecia_przed_likwidacja(cfg, conn, date(2028, 1, 10)) == []
    assert not any("Zamknięcie ksiąg na dzień" in opis for _, opis in _terminy(cfg, conn, date(2027, 10, 1)))


def test_zamkniety_okres_innej_granicy_odmawia_bez_zmiany(spolka):
    """Okres 2027 zamknięty na 31.12.2027 nie kończy się dniem przed otwarciem 30.09.2027. Zamkniętego okresu
    program nie skraca, więc odmawia przed zapisem: granice i wiersz likwidacji zostają bez zmian."""
    cfg, conn = spolka
    okres_id = int(conn.execute("SELECT id FROM okres_obrotowy").fetchone()[0])
    ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres_id)
    przed = _okresy(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn)
    assert blad.value.kod == "likwidacja.okres_zamkniety"
    assert _okresy(conn) == przed
    assert uslugi_likwidacja.stan(conn) is None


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


def test_zapis_po_dniu_przed_otwarciem_przechodzi_do_okresu_likwidacji(spolka):
    """Likwidacja od 30.09.2027 wpisana po fakcie. Dekret z 10.09 zostaje w roku 2027, zatwierdzony dekret
    z 5.10 przechodzi do okresu likwidacji z tym samym numerem i kwotą."""
    cfg, conn = spolka
    with operacja(conn, _kontekst()):
        for dzien, opis in ((date(2027, 9, 10), "przed otwarciem"), (date(2027, 10, 5), "po otwarciu")):
            ksiegi_dziennik.zaksieguj(
                conn,
                data_operacji=dzien,
                data_zaksiegowania=dzien,
                opis=opis,
                pozycje=[
                    PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("100"), opis=None),
                    PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100"), opis=None),
                ],
                typ_dowodu="wewnetrzny",
            )

    wynik = _otworz(cfg, conn)

    assert wynik.przeniesione_dekrety == 1
    zapisy = conn.execute(
        "SELECT o.nazwa, d.numer, d.data_operacji, d.status FROM dekret AS d "
        "JOIN okres_obrotowy AS o ON o.id = d.okres_id ORDER BY d.data_operacji"
    ).fetchall()
    assert [tuple(z) for z in zapisy] == [
        ("2027", 1, "2027-09-10", "zatwierdzony"),
        (wynik.okres_likwidacji_nazwa, 2, "2027-10-05", "zatwierdzony"),
    ]
    # Poza skróceniem okresu zatwierdzony dekret dalej nie zmienia przypisania.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE dekret SET okres_id = ? WHERE numer = 1", (uslugi_likwidacja.stan(conn).okres_id,))


def test_przeniesienie_przenosi_roznice_podatkowe_od_dnia_otwarcia(spolka):
    """Różnica z 10.09.2027 (przed otwarciem 30.09.2027) zostaje w okresie 2027. Różnica z 5.10.2027 (po otwarciu)
    przechodzi do okresu likwidacji. Kwoty bez zmian: 100,00 zł = 10000 gr, 250,00 zł = 25000 gr (dane fikcyjne)."""
    cfg, conn = spolka
    okres_2027 = conn.execute("SELECT id FROM okres_obrotowy WHERE nazwa = '2027'").fetchone()[0]
    with operacja(conn, _kontekst()):
        for dzien, kwota, opis in (("2027-09-10", 10000, "przed otwarciem"), ("2027-10-05", 25000, "po otwarciu")):
            conn.execute(
                "INSERT INTO roznica_podatkowa (okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna) "
                "VALUES (?, ?, 'przychod_niepodatkowy', ?, ?, 'test przeniesienia różnic')",
                (okres_2027, dzien, kwota, opis),
            )

    _otworz(cfg, conn)

    okres_likwidacji = uslugi_likwidacja.stan(conn).okres_id
    roznice = conn.execute(
        "SELECT data_ujecia, okres_id, kwota_grosze FROM roznica_podatkowa ORDER BY data_ujecia"
    ).fetchall()
    assert [tuple(r) for r in roznice] == [
        ("2027-09-10", okres_2027, 10000),
        ("2027-10-05", okres_likwidacji, 25000),
    ]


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


def _ogloszenie(cfg: Konfiguracja, conn: sqlite3.Connection, data: str, dzis: date = date(2027, 10, 20)):
    return uslugi_likwidacja.wpisz_ogloszenie(cfg, conn, _kontekst(), data_tekst=data, dzis=dzis)


def _pozycje_skrzynki(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date):
    """Pozycje skrzynki. Skrzynka łapie wyjątek każdego źródła i zapisuje go w `bledy_zrodel`, więc asercja
    przeczący (`== []`, `not in`) przechodziłaby także wtedy, gdy źródło się wywraca. Dlatego błędy są jawnie puste."""
    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    assert not skrzynka.bledy_zrodel, skrzynka.bledy_zrodel
    return skrzynka.pozycje


def _pozycje_skrzynki_za_horyzontem_stawek(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date):
    """Jak `_pozycje_skrzynki`, dla dat w 2028 r., na które rejestr reguł nie ma limitu zwolnienia z VAT. Program odmawia
    wtedy limitu (zamiast zgadywać wartość). Odmowę czytają trzy źródła, które korzystają z limitu: `Limit zwolnienia VAT`,
    `Naliczony VAT przed utratą` i `Faktury zw po utracie`; każde zgłasza ją w `bledy_zrodel` tym samym komunikatem.
    Dopuszczalne są tylko te trzy błędy z tą odmową na rok 2028; każdy inny błąd nadal wywraca asercję."""
    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    assert [zrodlo for zrodlo, _ in skrzynka.bledy_zrodel] == [
        "Limit zwolnienia VAT",
        "Naliczony VAT przed utratą",
        "Faktury zw po utracie",
    ], skrzynka.bledy_zrodel
    for _, komunikat in skrzynka.bledy_zrodel:
        assert "Brak limitu zwolnienia z VAT na 2028 r." in komunikat, skrzynka.bledy_zrodel
    return skrzynka.pozycje


def test_ogloszenie_15_10_2027_daje_podzial_16_04_2028(spolka):
    """Ogłoszenie 15.10.2027. Podział nie może nastąpić przed upływem sześciu miesięcy od ogłoszenia
    (KSH art. 286 § 1). Termin w miesiącach kończy się według art. 112 KC z upływem dnia odpowiadającego
    początkowemu dniowi: 15.10 + 6 miesięcy to 15.04.2028, czyli termin upływa z końcem 15.04.2028.
    Podział wolno dopiero 16.04.2028."""
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    wynik = _ogloszenie(cfg, conn, "2027-10-15")
    assert wynik.data_ogloszenia == date(2027, 10, 15)
    assert wynik.podzial_najwczesniej == date(2028, 4, 16)
    assert conn.execute("SELECT data_ogloszenia FROM likwidacja").fetchone()[0] == "2027-10-15"
    assert uslugi_likwidacja.stan(conn).data_ogloszenia == date(2027, 10, 15)


def test_podzial_po_koncu_miesiaca_liczy_sie_z_art_112_kc(spolka):
    """Ogłoszenie 31.08.2027. W miesiącu docelowym (lutym 2028, rok przestępny) nie ma 31. dnia, więc
    termin kończy się z upływem ostatniego dnia lutego: 29.02.2028 (art. 112 KC, zdanie drugie). Podział
    wolno od 1.03.2028. Likwidacja otwarta 1.08.2027, żeby ogłoszenie nie wypadało przed otwarciem."""
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-08-01")
    wynik = _ogloszenie(cfg, conn, "2027-08-31")
    assert wynik.podzial_najwczesniej == date(2028, 3, 1)
    assert uslugi_likwidacja.podzial_najwczesniej(date(2027, 8, 31)) == date(2028, 3, 1)


def test_ogloszenie_drugi_raz_odmawia_bez_zmiany_wiersza(spolka):
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    _ogloszenie(cfg, conn, "2027-10-15")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ogloszenie(cfg, conn, "2027-10-18")
    assert blad.value.kod == "likwidacja.ogloszenie_wpisane"
    assert conn.execute("SELECT data_ogloszenia FROM likwidacja").fetchone()[0] == "2027-10-15"


def test_ogloszenie_bez_otwarcia_odmawia(spolka):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ogloszenie(cfg, conn, "2027-10-15")
    assert blad.value.kod == "likwidacja.brak_otwarcia"
    assert conn.execute("SELECT COUNT(*) FROM likwidacja").fetchone()[0] == 0


def test_ogloszenie_przed_otwarciem_odmawia(spolka):
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ogloszenie(cfg, conn, "2027-09-29")
    assert blad.value.kod == "likwidacja.ogloszenie_przed_otwarciem"
    assert uslugi_likwidacja.stan(conn).data_ogloszenia is None


def test_ogloszenie_z_przyszlosci_odmawia(spolka):
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ogloszenie(cfg, conn, "2027-10-21", dzis=date(2027, 10, 20))
    assert blad.value.kod == "likwidacja.ogloszenie_z_przyszlosci"
    assert uslugi_likwidacja.stan(conn).data_ogloszenia is None


def test_trigger_zamraza_otwarcie_takze_po_ogloszeniu(spolka):
    """Migracja 0202 zachowuje zamrożenie otwarcia z 0197: zmiana podstawy albo daty otwarcia to ABORT."""
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    _ogloszenie(cfg, conn, "2027-10-15")
    with pytest.raises(sqlite3.DatabaseError, match="nie zmienia się po zapisie"):
        conn.execute("UPDATE likwidacja SET podstawa = 'inna uchwała'")
    with pytest.raises(sqlite3.DatabaseError, match="nie zmienia się po zapisie"):
        conn.execute("UPDATE likwidacja SET data_otwarcia = '2027-10-01'")


def test_trigger_nie_wpisuje_ogloszenia_przed_otwarciem(spolka):
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    with pytest.raises(sqlite3.DatabaseError, match="nie może być wcześniejsze"):
        conn.execute("UPDATE likwidacja SET data_ogloszenia = '2027-09-29'")
    assert conn.execute("SELECT data_ogloszenia FROM likwidacja").fetchone()[0] is None


def test_trigger_nie_zmienia_wpisanego_ogloszenia(spolka):
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    _ogloszenie(cfg, conn, "2027-10-15")
    with pytest.raises(sqlite3.DatabaseError, match="już wpisana"):
        conn.execute("UPDATE likwidacja SET data_ogloszenia = '2027-10-16'")


def test_skrzynka_pokazuje_brak_ogloszenia_a_po_wpisie_termin_podzialu(spolka):
    """Bez ogłoszenia skrzynka ma pozycję bez daty (art. 279 KSH). Po wpisie 15.10.2027 jest pozycja
    „Podział majątku najwcześniej 16.04.2028” (art. 286 § 1 KSH), a po tym dniu znika."""
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    brak = [p for p in _pozycje_skrzynki(cfg, conn, date(2027, 10, 20)) if p.identyfikator == "termin:ogloszenie-likwidacji"]
    assert [(p.termin, p.tytul) for p in brak] == [
        (None, "Ogłoszenie o otwarciu likwidacji i wezwanie wierzycieli (art. 279 KSH)")
    ]

    _ogloszenie(cfg, conn, "2027-10-15")
    pozycje = _pozycje_skrzynki(cfg, conn, date(2027, 10, 20))
    assert not [p for p in pozycje if p.identyfikator == "termin:ogloszenie-likwidacji"]
    podzial = [p for p in pozycje if p.tytul.startswith("Podział majątku")]
    assert [(p.termin, p.tytul) for p in podzial] == [
        (date(2028, 4, 16), "Podział majątku najwcześniej 16.04.2028 (art. 286 § 1 KSH)")
    ]
    w_dniu_podzialu = _pozycje_skrzynki_za_horyzontem_stawek(cfg, conn, date(2028, 4, 16))
    assert [p for p in w_dniu_podzialu if p.tytul.startswith("Podział majątku")]
    po_terminie = _pozycje_skrzynki_za_horyzontem_stawek(cfg, conn, date(2028, 4, 17))
    assert not [p for p in po_terminie if p.tytul.startswith("Podział majątku")]


def test_dywidenda_w_likwidacji_odmawia_bez_wiersza(spolka):
    """Likwidacja otwarta 30.09.2027. Dywidenda z wypłatą 1.12.2027 przypada w okresie likwidacji:
    odmowa z cytatem art. 275 § 2 KSH i zero wierszy."""
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, data_wyplaty=date(2027, 12, 1))
    assert blad.value.kod == "dywidenda.likwidacja"
    assert "art. 275 § 2" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM dywidenda").fetchone()[0] == 0


def test_dywidenda_wyplacona_dzien_przed_otwarciem_przechodzi(spolka):
    """Wypłata 29.09.2027, dzień przed otwarciem 30.09.2027: likwidacji jeszcze nie ma, wiersz powstaje.
    PIT 19 % od 10 000 zł to 1 900 zł (stawka dywidendy z rejestru reguł, liczona przy wypłacie)."""
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    wynik = _dywidenda(cfg, conn, data_wyplaty=date(2027, 9, 29))
    assert wynik.pit == Decimal("1900")
    assert conn.execute("SELECT COUNT(*) FROM dywidenda").fetchone()[0] == 1


def test_dywidenda_wyplacona_w_dniu_otwarcia_likwidacji_odmawia_bez_wiersza(spolka):
    """Likwidacja otwarta 30.09.2027, wypłata tego samego dnia: od dnia otwarcia likwidacja już trwa,
    więc odmowa z cytatem art. 275 § 2 KSH i zero wierszy."""
    cfg, conn = spolka
    _otworz(cfg, conn, data="2027-09-30")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda(cfg, conn, data_wyplaty=date(2027, 9, 30))
    assert blad.value.kod == "dywidenda.likwidacja"
    assert "art. 275 § 2" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM dywidenda").fetchone()[0] == 0


def _dywidenda(cfg: Konfiguracja, conn: sqlite3.Connection, **zmiany):
    dane = dict(
        kontekst=_kontekst(),
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026,
        uchwala=date(2027, 9, 1),
        dzien_dywidendy=date(2027, 9, 10),
        kwota=Decimal("10000"),
        data_wyplaty=date(2027, 9, 29),
    )
    dane.update(zmiany)
    return uslugi_dywidenda.zapisz_dywidende(cfg, conn, **dane)


def test_otwarcie_w_roku_kwietniowym_konczy_likwidacje_na_koncu_przyjetego_roku(zaloz_spolke):
    """Rok obrotowy 1.04.2027 do 31.03.2028, otwarcie 30.09.2027. Rok podatkowy kończy się dniem przed
    otwarciem (29.09.2027), więc okres jest skracany. Przyjęty rok kończy się 31.03.2028, czyli pierwotnym
    końcem okresu (CIT art. 8 ust. 6). Okres likwidacji od 30.09.2027 do 31.03.2028. Dawny kod wpisywał
    31.12.2027, czyli koniec roku kalendarzowego zamiast roku obrotowego."""
    cfg, conn = zaloz_spolke([("2027/2028", date(2027, 4, 1), date(2028, 3, 31))])
    wynik = _otworz(cfg, conn, data="2027-09-30")

    assert wynik.koniec_okresu_likwidacji == date(2028, 3, 31)
    assert _okresy(conn) == [
        ("2027/2028", "2027-04-01", "2027-09-29", "otwarty"),
        ("Likwidacja od 30.09.2027 do 31.03.2028", "2027-09-30", "2028-03-31", "otwarty"),
    ]


def test_otwarcie_bez_skracania_liczy_koniec_roku_od_dnia_przed_otwarciem(zaloz_spolke):
    """Rok obrotowy 1.04.2027 do 31.03.2028 kończy się dniem przed otwarciem 1.04.2028, więc nic nie
    skracamy. Przyjęty rok od 1.04.2028 kończy się 31.03.2029 (dwanaście miesięcy). Okres likwidacji od 1.04.2028
    do 31.03.2029. Dawny kod wpisywał 31.12.2028."""
    cfg, conn = zaloz_spolke([("2027/2028", date(2027, 4, 1), date(2028, 3, 31))])
    wynik = _otworz(cfg, conn, data="2028-04-01")

    assert wynik.koniec_okresu_likwidacji == date(2029, 3, 31)
    assert _okresy(conn) == [
        ("2027/2028", "2027-04-01", "2028-03-31", "otwarty"),
        ("Likwidacja od 01.04.2028 do 31.03.2029", "2028-04-01", "2029-03-31", "otwarty"),
    ]


def test_otwarcie_przyjmuje_okres_likwidacji_juz_zalozony_dokladnie_od_dnia_otwarcia(zaloz_spolke):
    """Okresy 2027 i 2028 (kalendarzowe) są już założone. Otwarcie 1.01.2028: okres 2027 kończy się dniem
    przed otwarciem, więc nie jest skracany. Przyjęty rok od 1.01.2028 kończy się 31.12.2028.
    Okres 2028 leży dokładnie od 1.01.2028 do 31.12.2028, więc jest okresem likwidacji. Dawny kod próbował
    założyć drugi okres na tym przedziale i wpadał w wyzwalacz nakładania okresów."""
    cfg, conn = zaloz_spolke(
        [
            ("2027", date(2027, 1, 1), date(2027, 12, 31)),
            ("2028", date(2028, 1, 1), date(2028, 12, 31)),
        ]
    )
    wynik = _otworz(cfg, conn, data="2028-01-01")

    id_2028 = conn.execute("SELECT id FROM okres_obrotowy WHERE nazwa = '2028'").fetchone()[0]
    assert wynik.okres_likwidacji_nazwa == "2028"
    assert wynik.koniec_okresu_likwidacji == date(2028, 12, 31)
    assert _okresy(conn) == [
        ("2027", "2027-01-01", "2027-12-31", "otwarty"),
        ("2028", "2028-01-01", "2028-12-31", "otwarty"),
    ]
    otwarta = uslugi_likwidacja.stan(conn)
    assert otwarta is not None
    assert otwarta.okres_id == id_2028


def test_otwarcie_odmawia_gdy_okres_likwidacji_nachodzi_na_inny_okres(zaloz_spolke):
    """Okresy 2027 i 1.01.2028 do 30.06.2028. Otwarcie 1.01.2028 wymaga okresu do 31.12.2028, który nachodzi
    na okres z 1.01 do 30.06.2028 i nie jest jego dokładnym odpowiednikiem. Odmowa domenowa przed zapisem,
    bez zmiany okresów i bez wpisu likwidacji. Dawny kod wyrzucał wyjątek bazy z wyzwalacza."""
    cfg, conn = zaloz_spolke(
        [
            ("2027", date(2027, 1, 1), date(2027, 12, 31)),
            ("2028 do czerwca", date(2028, 1, 1), date(2028, 6, 30)),
        ]
    )
    okresy_przed = _okresy(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn, data="2028-01-01")

    assert blad.value.kod == "likwidacja.okres_nachodzi"
    assert "2028 do czerwca" in str(blad.value)
    assert _okresy(conn) == okresy_przed
    assert uslugi_likwidacja.stan(conn) is None


def test_otwarcie_odmawia_gdy_dekret_lezy_po_koncu_okresu(spolka):
    """Okres 2027 kończy się 31.12.2027 i ma dekret z 15.01.2028 (stan spoza jego granic, wpisany wprost SQL-em).
    Otwarcie 30.09.2027 skróciłoby okres do 29.09 i przeniosłoby dekret do okresu likwidacji, który kończy się
    31.12.2027, więc dekret zostałby poza każdym okresem. Program odmawia przed zapisem: kod
    likwidacja.zapisy_po_dniu, okresy bez zmian, brak wiersza likwidacji, dekret dalej w okresie 2027."""
    cfg, conn = spolka
    okres_2027 = conn.execute("SELECT id FROM okres_obrotowy WHERE nazwa = '2027'").fetchone()[0]
    with operacja(conn, _kontekst()):
        conn.execute(
            "INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania,"
            " opis, status, zatwierdzono_ts, osoba_odpowiedzialna)"
            " VALUES (?, 900, '2028-01-15', '2028-01-15', 'po końcu okresu', 'roboczy', NULL, 'Anna Testowa')",
            (okres_2027,),
        )
    okresy_przed = _okresy(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn, data="2027-09-30")

    assert blad.value.kod == "likwidacja.zapisy_po_dniu"
    assert "2028-01-15" in str(blad.value)
    assert "2027-12-31" in str(blad.value)
    assert _okresy(conn) == okresy_przed
    assert uslugi_likwidacja.stan(conn) is None
    assert conn.execute("SELECT okres_id FROM dekret WHERE numer = 900").fetchone()[0] == okres_2027


def test_otwarcie_1_03_koniec_okresu_likwidacji_w_roku_przestepnym_na_29_02(zaloz_spolke):
    """Okres 1.03.2026 do 28.02.2027 kończy się dniem przed otwarciem 1.03.2027, więc nic nie skracamy.
    Ręcznie: 1.03.2027 + 12 miesięcy to 1.03.2028, minus jeden dzień, czyli 29.02.2028 (2028 jest przestępny).
    Dawny kod liczył 12 miesięcy od dnia przed otwarciem i wpisywał 28.02.2028, który nie jest końcem miesiąca."""
    cfg, conn = zaloz_spolke([("2026/2027", date(2026, 3, 1), date(2027, 2, 28))])
    wynik = _otworz(cfg, conn, data="2027-03-01")

    assert wynik.koniec_okresu_likwidacji == date(2028, 2, 29)
    assert _okresy(conn) == [
        ("2026/2027", "2026-03-01", "2027-02-28", "otwarty"),
        ("Likwidacja od 01.03.2027 do 29.02.2028", "2027-03-01", "2028-02-29", "otwarty"),
    ]


def test_rok_kalendarzowy_okres_do_30_06_likwidacja_od_01_07_konczy_sie_31_12(zaloz_spolke):
    """Rok kalendarzowy 2027 z okresem skróconym do 30.06 i likwidacją od 1.07.2027. Przyjęty rok
    zaczyna się 1.01 (okres zaczyna się 1.01), więc rok z dniem otwarcia kończy się 31.12.2027 (CIT art. 8 ust. 6).
    Dawny kod liczył 30.06 + 12 miesięcy = 30.06.2028."""
    cfg, conn = zaloz_spolke([("2027/H1", date(2027, 1, 1), date(2027, 6, 30))])
    wynik = _otworz(cfg, conn, data="2027-07-01")

    assert wynik.koniec_okresu_likwidacji == date(2027, 12, 31)
    assert _okresy(conn) == [
        ("2027/H1", "2027-01-01", "2027-06-30", "otwarty"),
        ("Likwidacja od 01.07.2027 do 31.12.2027", "2027-07-01", "2027-12-31", "otwarty"),
    ]


def test_istniejacy_okres_od_dnia_otwarcia_zgodny_z_rokiem_zostaje_przyjety(zaloz_spolke):
    """Okres 1.07.2027 do 31.12.2027 zaktualizowany przed otwarciem jest tym samym rokiem, więc nie powstaje
    drugi okres. Dawny kod szukał okresu do 30.06.2028 i odmawiał przez nakładanie."""
    cfg, conn = zaloz_spolke(
        [("2027/H1", date(2027, 1, 1), date(2027, 6, 30)), ("likwidacja 2027", date(2027, 7, 1), date(2027, 12, 31))]
    )
    okresy_przed = _okresy(conn)
    wynik = _otworz(cfg, conn, data="2027-07-01")

    assert wynik.okres_likwidacji_nazwa == "likwidacja 2027"
    assert wynik.koniec_okresu_likwidacji == date(2027, 12, 31)
    assert _okresy(conn) == okresy_przed


def test_koniec_roku_z_zapisow_przy_przyjetym_roku_od_1_07_liczy_sie_od_tego_dnia(zaloz_spolke):
    """Okres 1.07.2026 do 30.06.2027 trwa dokładnie dwanaście miesięcy, więc pokazuje początek roku 1.07.
    Otwarcie 1.07.2027 to początek następnego roku: koniec 30.06.2028 (nie 31.12.2027)."""
    cfg, conn = zaloz_spolke([("2026/2027", date(2026, 7, 1), date(2027, 6, 30))])
    wynik = _otworz(cfg, conn, data="2027-07-01")

    assert wynik.koniec_okresu_likwidacji == date(2028, 6, 30)
    assert _okresy(conn) == [
        ("2026/2027", "2026-07-01", "2027-06-30", "otwarty"),
        ("Likwidacja od 01.07.2027 do 30.06.2028", "2027-07-01", "2028-06-30", "otwarty"),
    ]


def test_nieznany_poczatek_roku_odmawia_i_prosi_o_date_konca_roku(zaloz_spolke):
    """Pierwszy okres spółki 15.03.2027 do 30.06.2027 nie ma zapisanego początku roku i nie zaczyna się
    1 stycznia, więc program nie zgaduje końca roku: odmowa bez zapisu. Podany koniec 31.12.2027 obejmuje
    dzień otwarcia 1.07.2027 (rok 1.01 do 31.12.2027), więc otwarcie przechodzi. Koniec 31.12.2026 go nie obejmuje."""
    cfg, conn = zaloz_spolke([("2027/I", date(2027, 3, 15), date(2027, 6, 30))])
    okresy_przed = _okresy(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _otworz(cfg, conn, data="2027-07-01")
    assert blad.value.kod == "likwidacja.przyjety_rok_nieznany"
    assert _okresy(conn) == okresy_przed
    assert uslugi_likwidacja.stan(conn) is None

    with pytest.raises(NieprawidloweDaneError) as zle:
        uslugi_likwidacja.otworz(
            cfg, conn, _kontekst(), data_tekst="2027-07-01", podstawa=_PODSTAWA,
            koniec_roku_tekst="2026-12-31", dzis=_DZIS_TESTU,
        )
    assert zle.value.kod == "likwidacja.koniec_roku_nie_obejmuje_otwarcia"
    assert _okresy(conn) == okresy_przed

    wynik = uslugi_likwidacja.otworz(
        cfg, conn, _kontekst(), data_tekst="2027-07-01", podstawa=_PODSTAWA,
        koniec_roku_tekst="2027-12-31", dzis=_DZIS_TESTU,
    )
    assert wynik.koniec_okresu_likwidacji == date(2027, 12, 31)
    assert _okresy(conn) == [
        ("2027/I", "2027-03-15", "2027-06-30", "otwarty"),
        ("Likwidacja od 01.07.2027 do 31.12.2027", "2027-07-01", "2027-12-31", "otwarty"),
    ]


def test_koniec_roku_sprzeczny_z_zapisami_odmawia_bez_zapisu(zaloz_spolke):
    """Okres 1.01.2027 do 30.06.2027 wskazuje rok kalendarzowy, więc koniec 31.12.2027. Podany koniec 30.06.2028
    jest sprzeczny z zapisami: program nie przyjmuje go po cichu."""
    cfg, conn = zaloz_spolke([("2027/H1", date(2027, 1, 1), date(2027, 6, 30))])
    okresy_przed = _okresy(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_likwidacja.otworz(
            cfg, conn, _kontekst(), data_tekst="2027-07-01", podstawa=_PODSTAWA,
            koniec_roku_tekst="2028-06-30", dzis=_DZIS_TESTU,
        )
    assert blad.value.kod == "likwidacja.koniec_roku_sprzeczny"
    assert _okresy(conn) == okresy_przed
    assert uslugi_likwidacja.stan(conn) is None


def test_okres_konczacy_sie_po_dniu_przed_otwarciem_ma_koniec_przyjetego_roku_bez_podawania(zaloz_spolke):
    """Pierwszy okres spółki 15.03.2027 do 31.12.2027 nie ma zapisanego początku roku i nie zaczyna się 1 stycznia,
    ale sięga poza dzień przed otwarciem 1.10.2027, więc zostanie skrócony. Jego koniec 31.12.2027 jest końcem
    przyjętego roku: otwarcie przechodzi bez `koniec_roku`, a likwidacja trwa 1.10 do 31.12.2027."""
    cfg, conn = zaloz_spolke([("2027/I", date(2027, 3, 15), date(2027, 12, 31))])
    wynik = _otworz(cfg, conn, data="2027-10-01")

    assert wynik.koniec_okresu_likwidacji == date(2027, 12, 31)
    assert _okresy(conn) == [
        ("2027/I", "2027-03-15", "2027-09-30", "otwarty"),
        ("Likwidacja od 01.10.2027 do 31.12.2027", "2027-10-01", "2027-12-31", "otwarty"),
    ]


def test_okres_konczacy_sie_po_dniu_przed_otwarciem_odrzuca_inny_koniec_roku(zaloz_spolke):
    """Ten sam okres 15.03.2027 do 31.12.2027: podany koniec 30.06.2028 nie zgadza się z końcem zapisanym na okresie,
    więc odmowa `likwidacja.koniec_roku_sprzeczny` bez zapisu. Okresy i brak likwidacji zostają jak były."""
    cfg, conn = zaloz_spolke([("2027/I", date(2027, 3, 15), date(2027, 12, 31))])
    okresy_przed = _okresy(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_likwidacja.otworz(
            cfg, conn, _kontekst(), data_tekst="2027-10-01", podstawa=_PODSTAWA,
            koniec_roku_tekst="2028-06-30", dzis=_DZIS_TESTU,
        )
    assert blad.value.kod == "likwidacja.koniec_roku_sprzeczny"
    assert _okresy(conn) == okresy_przed
    assert uslugi_likwidacja.stan(conn) is None


def test_koniec_roku_wpisany_recznie_bez_konca_miesiaca_odmawia_bez_zapisu(zaloz_spolke):
    """Okres 15.03.2027 do 30.06.2027 nie ma zapisanego początku roku, więc koniec roku podaje człowiek. Koniec
    30.03.2028 to literówka w 31.03.2028: obejmuje dzień otwarcia 1.07.2027, więc dotąd przechodził i zostawiał
    likwidację do 30.03.2028. Program odmawia przed zapisem: ręczny koniec roku musi być ostatnim dniem miesiąca."""
    cfg, conn = zaloz_spolke([("2027/I", date(2027, 3, 15), date(2027, 6, 30))])
    okresy_przed = _okresy(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_likwidacja.otworz(
            cfg, conn, _kontekst(), data_tekst="2027-07-01", podstawa=_PODSTAWA,
            koniec_roku_tekst="2028-03-30", dzis=_DZIS_TESTU,
        )
    assert blad.value.kod == "likwidacja.koniec_roku_nie_koniec_miesiaca"
    assert _okresy(conn) == okresy_przed
    assert uslugi_likwidacja.stan(conn) is None

    wynik = uslugi_likwidacja.otworz(
        cfg, conn, _kontekst(), data_tekst="2027-07-01", podstawa=_PODSTAWA,
        koniec_roku_tekst="2028-03-31", dzis=_DZIS_TESTU,
    )
    assert wynik.koniec_okresu_likwidacji == date(2028, 3, 31)
    assert _okresy(conn) == [
        ("2027/I", "2027-03-15", "2027-06-30", "otwarty"),
        ("Likwidacja od 01.07.2027 do 31.03.2028", "2027-07-01", "2028-03-31", "otwarty"),
    ]


def test_numeracja_dziennika_po_podziale_okresu_jest_ciagla_w_obu_okresach(spolka):
    """Dekrety A (nr 1, 10.09), B (nr 2, 5.10, po otwarciu) i C (nr 3, 20.09). Otwarcie 30.09 przenosi B do
    likwidacji. Zapisane numery zostają (1, 2, 3). Numer w dzienniku liczy się chronologicznie od 1 w każdym okresie:
    2027 ma A=1, C=2, a likwidacja ma B=1, bez luki po B."""
    cfg, conn = spolka
    with operacja(conn, _kontekst()):
        for dzien, opis in ((date(2027, 9, 10), "A"), (date(2027, 10, 5), "B"), (date(2027, 9, 20), "C")):
            ksiegi_dziennik.zaksieguj(
                conn,
                data_operacji=dzien,
                data_zaksiegowania=dzien,
                opis=opis,
                pozycje=[
                    PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("100"), opis=None),
                    PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100"), opis=None),
                ],
                typ_dowodu="wewnetrzny",
            )

    okres_2027 = conn.execute(
        "SELECT id FROM okres_obrotowy WHERE data_od <= '2027-09-10' AND data_do >= '2027-10-05'"
    ).fetchone()[0]
    # Przed podziałem numer liczy się po dacie zaksięgowania, a nie po zapisanym numerze: B (5.10) jest trzeci.
    assert {w["opis"]: w["nr_w_dzienniku"] for w in ksiegi_dziennik.dekrety_okresu(conn, okres_2027)} == {
        "A": 1,
        "C": 2,
        "B": 3,
    }

    wynik = _otworz(cfg, conn)

    stary = {
        w["opis"]: (w["numer"], w["nr_w_dzienniku"])
        for w in ksiegi_dziennik.dekrety_okresu(conn, wynik.okres_przed_id)
    }
    nowy = {
        w["opis"]: (w["numer"], w["nr_w_dzienniku"])
        for w in ksiegi_dziennik.dekrety_okresu(conn, uslugi_likwidacja.stan(conn).okres_id)
    }
    assert stary == {"A": (1, 1), "C": (3, 2)}
    assert nowy == {"B": (2, 1)}
