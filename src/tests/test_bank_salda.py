"""Testy łańcucha sald wyciągów (`bank.salda`, migracje 0059 i 0060).

Salda zapisuje import MT940 (`bank_wyciag`).
`rozjazdy` liczy nad bazą czysty odczyt: otwarcie wyciągu musi być równe
zamknięciu poprzedniego wyciągu tego samego rachunku. Zgodności salda
zamknięcia z pozycjami wyciągu nie liczy tu nic: niezgodny plik odrzuca
parser, zanim cokolwiek trafi do bazy (zasada importu, który odrzuca cały plik). Pozycje CSV
nie mają wyciągu i nie biorą udziału w saldach. Rozstrzygnięta para
(migracja 0060) nie wraca na listę rozjazdów.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest

from eliczydlo.bank import model as bank_model
from eliczydlo.bank import salda as bank_salda
from eliczydlo.bledy import BankError
from eliczydlo.core import db
from eliczydlo.uslugi import bank as uslugi_bank
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zaladuj_wyciag(
    conn: sqlite3.Connection,
    *,
    saldo_otwarcia: Decimal,
    saldo_zamkniecia: Decimal | None,
    kwoty: tuple[Decimal, ...] = (),
    rachunek: str = "PL61109010140000071219812874",
    numer: str | None = "STMT0001",
    data_zamkniecia: str | None = "2026-09-30",
    waluta: str | None = None,
) -> tuple[int, int]:
    """Zapisuje jeden wyciąg z pozycjami tą samą drogą co import MT940:
    najpierw pozycje, potem `zapisz_wyciagi` z wiązaniem po hashu."""
    pozycje = tuple(
        bank_model.PozycjaWyciagu(
            rachunek_wlasny=rachunek,
            data_waluty="2026-09-15",
            kwota=kwota,
            opis="pozycja syntetyczna",
            zrodlo_pliku="test.sta",
            typ_zrodla="mt940",
        )
        for kwota in kwoty
    )
    raport = bank_model.importuj(conn, list(pozycje))
    wyciag = bank_model.WyciagBankowy(
        rachunek_wlasny=rachunek,
        numer=numer,
        saldo_otwarcia=saldo_otwarcia,
        saldo_zamkniecia=saldo_zamkniecia,
        data_otwarcia="2026-09-01",
        data_zamkniecia=data_zamkniecia,
        pozycje=pozycje,
        zrodlo_pliku="test.sta",
        waluta=waluta,
    )
    return bank_model.zapisz_wyciagi(conn, [wyciag])[0], len(raport.zaimportowane)


def test_spojny_lancuch_sald_nie_ma_rozjazdow(conn):
    wyciag_id, _ = _zaladuj_wyciag(
        conn,
        saldo_otwarcia=Decimal("1000.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("100.00"), Decimal("-230.00")),
    )
    assert bank_salda.rozjazdy(conn) == ()
    wyciagi = bank_salda.wyciagi(conn)
    assert len(wyciagi) == 1
    assert wyciagi[0].wyciag_id == wyciag_id


def test_rozjazd_ciagu_sald_ma_kwote_roznicy_i_opis_z_numerem_wyciagu(conn):
    poprzedni_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    wyciag_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("900.00"),  # zgodne byłoby 870,00
        saldo_zamkniecia=Decimal("950.00"),
        kwoty=(Decimal("50.00"),),
    )
    rozjazdy = bank_salda.rozjazdy(conn)
    assert len(rozjazdy) == 1
    r = rozjazdy[0]
    assert r.wyciag_id == wyciag_id
    assert r.poprzedni_wyciag_id == poprzedni_id
    assert r.roznica == Decimal("30.00")
    assert "STMT2" in r.opis
    assert "30,00" in r.opis


def test_ciag_sald_zgodny_nie_ma_rozjazdu(conn):
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("870.00"),
        saldo_zamkniecia=Decimal("920.00"),
        kwoty=(Decimal("50.00"),),
    )
    assert bank_salda.rozjazdy(conn) == ()


def test_rozstrzygnieta_para_nie_wraca_na_liste_rozjazdow(conn):
    poprzedni_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    wyciag_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("900.00"),
        saldo_zamkniecia=Decimal("950.00"),
        kwoty=(Decimal("50.00"),),
    )
    assert len(bank_salda.rozjazdy(conn)) == 1
    conn.execute(
        "INSERT INTO bank_rozjazd_decyzja (wyciag_id, poprzedni_wyciag_id, uzasadnienie) VALUES (?, ?, ?)",
        (wyciag_id, poprzedni_id, "bank poprawi wyciąg w kolejnym dniu"),
    )
    assert bank_salda.rozjazdy(conn) == ()


def test_wyciag_bez_zamkniecia_i_pozycji_csv_nie_maja_rozjazdu(conn):
    _zaladuj_wyciag(
        conn,
        saldo_otwarcia=Decimal("1000.00"),
        saldo_zamkniecia=None,
        kwoty=(Decimal("-50.00"),),
    )
    # Pozycja CSV bez wyciągu — nie przynależy do żadnego salda.
    bank_model.importuj(
        conn,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL61109010140000071219812874",
                data_waluty="2026-09-20",
                kwota=Decimal("-77.00"),
                opis="pozycja z csv",
                zrodlo_pliku="test.csv",
                typ_zrodla="csv",
            )
        ],
    )
    assert bank_salda.rozjazdy(conn) == ()
    assert len(bank_salda.wyciagi(conn)) == 1


def test_ponowny_import_tego_samego_wyciagu_nie_dubluje_wiersza(conn):
    salda = dict(
        saldo_otwarcia=Decimal("1000.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("100.00"), Decimal("-230.00")),
    )
    pierwszy_id, _ = _zaladuj_wyciag(conn, **salda)
    drugi_id, zaimportowane = _zaladuj_wyciag(conn, **salda)
    assert drugi_id == pierwszy_id
    assert zaimportowane == 0  # pozycje wszystkie jako duplikaty
    assert len(bank_salda.wyciagi(conn)) == 1
    assert bank_salda.rozjazdy(conn) == ()


def test_niedomkniety_wyciag_jest_porownany_z_poprzednikiem(conn):
    """Uwaga 8: wyciąg bez `:62F:` ma `data_zamkniecia` NULL. Sortowanie po
    samym zamknięciu stawiało go PRZED poprzednikiem (NULL sortuje się pierwszy
    w SQLite), więc jego otwarcie nigdy nie było porównane. Teraz porządek bierze
    datę otwarcia, gdy zamknięcia brak: rozjazd na ostatnim wyciągu jest widoczny."""
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    niedomkniety_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia=None,
        saldo_otwarcia=Decimal("900.00"),  # zgodne byloby 870,00
        saldo_zamkniecia=None,
        kwoty=(Decimal("50.00"),),
    )
    rozjazdy = bank_salda.rozjazdy(conn)
    assert len(rozjazdy) == 1
    assert rozjazdy[0].wyciag_id == niedomkniety_id
    assert rozjazdy[0].roznica == Decimal("30.00")


def test_rozstrzygniecie_wyciagu_bez_rozjazdu_odmawia(conn):
    """Uwaga 11: `bank.rozjazd_nieaktualny` — wyciąg bez aktualnego rozjazdu nie przyjmuje
    decyzji, a decyzja nie zostaje zapisana."""
    oznacz_podmiot(conn)
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    wyciag_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("870.00"),
        saldo_zamkniecia=Decimal("920.00"),
        kwoty=(Decimal("50.00"),),
    )
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.rozstrzygnij_rozjazd_salda(
            conn, wyciag_id, uzasadnienie="brak rozjazdu", kontekst=kontekst_testowy("salda bez rozjazdu")
        )
    assert wyjatek.value.kod == "bank.rozjazd_nieaktualny"
    assert conn.execute("SELECT COUNT(*) FROM bank_rozjazd_decyzja").fetchone()[0] == 0


#: Drugi rachunek (ten sam format IBAN); sortuje się przed domyślnym `PL61...`, więc łańcuchy stoją obok siebie.
RACHUNEK_DRUGI = "PL27114020040000300201355387"
RACHUNEK_DOMYSLNY = "PL61109010140000071219812874"


def test_dwa_rachunki_nie_porownuja_sald_miedzy_soba(conn):
    """Sortowanie łańcucha idzie po rachunku, więc pierwszy wyciąg drugiego rachunku stoi tuż za ostatnim
    wyciągiem pierwszego. Bez resetu na zmianie rachunku (`salda.rozjazdy`) otwarcie 5 000,00 zł porównane z
    zamknięciem 870,00 zł dawałoby fałszywy rozjazd 4 130,00 zł. Rozjazd na właściwym rachunku zostaje."""
    _zaladuj_wyciag(
        conn,
        numer="DRUGI1",
        rachunek=RACHUNEK_DRUGI,
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    _zaladuj_wyciag(
        conn,
        numer="DOMYSLNY1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("5000.00"),
        saldo_zamkniecia=Decimal("5050.00"),
        kwoty=(Decimal("50.00"),),
    )
    assert bank_salda.rozjazdy(conn) == ()
    wyciag_id, _ = _zaladuj_wyciag(
        conn,
        numer="DOMYSLNY2",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("5100.00"),  # zgodne byłoby 5050,00
        saldo_zamkniecia=Decimal("5150.00"),
        kwoty=(Decimal("60.00"), Decimal("-10.00")),
    )
    rozjazdy = bank_salda.rozjazdy(conn)
    assert [(r.wyciag_id, r.rachunek_wlasny, r.roznica) for r in rozjazdy] == [
        (wyciag_id, RACHUNEK_DOMYSLNY, Decimal("50.00"))
    ]


def test_decyzja_dla_pary_nie_chowa_rozjazdu_wobec_wyciagu_wstawionego_miedzy(conn):
    """Decyzja dotyczy pary (wyciąg, poprzednik). Po imporcie B między A i C poprzednikiem C jest B, więc
    rozjazd C wobec B ma być widoczny, mimo że para (C, A) jest rozstrzygnięta."""
    a_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    c_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("920.00"),
        saldo_zamkniecia=Decimal("950.00"),
        kwoty=(Decimal("30.00"),),
    )
    assert [(r.wyciag_id, r.poprzedni_wyciag_id) for r in bank_salda.rozjazdy(conn)] == [(c_id, a_id)]
    conn.execute(
        "INSERT INTO bank_rozjazd_decyzja (wyciag_id, poprzedni_wyciag_id, uzasadnienie) VALUES (?, ?, ?)",
        (c_id, a_id, "bank poprawi wyciąg w kolejnym dniu"),
    )
    assert bank_salda.rozjazdy(conn) == ()
    b_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-15",
        saldo_otwarcia=Decimal("870.00"),
        saldo_zamkniecia=Decimal("900.00"),
        kwoty=(Decimal("10.00"), Decimal("20.00")),
    )
    rozjazdy = bank_salda.rozjazdy(conn)
    assert [(r.wyciag_id, r.poprzedni_wyciag_id, r.roznica) for r in rozjazdy] == [(c_id, b_id, Decimal("20.00"))]


def test_poprzednik_bez_salda_zamkniecia_to_pozycja_nie_do_sprawdzenia_a_nie_zgodnosc(conn):
    """Plik B ucięty przed :62F: nie ma salda zamknięcia. Zgodności C wobec B nie da się sprawdzić, więc pusta lista
    znaczyłaby „zgodne”. Pozycja bez kwoty pokazuje, który wyciąg pobrać w pełnej wersji."""
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("870.00"),
        kwoty=(Decimal("370.00"),),
    )
    b_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-15",
        saldo_otwarcia=Decimal("870.00"),
        saldo_zamkniecia=None,
        kwoty=(Decimal("10.00"), Decimal("20.00")),
    )
    c_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("920.00"),
        saldo_zamkniecia=Decimal("950.00"),
        kwoty=(Decimal("30.00"),),
    )
    rozjazdy = bank_salda.rozjazdy(conn)
    assert len(rozjazdy) == 1
    assert (rozjazdy[0].wyciag_id, rozjazdy[0].poprzedni_wyciag_id) == (c_id, b_id)
    assert rozjazdy[0].roznica is None
    assert rozjazdy[0].saldo_zamkniecia is None
    assert "pełny plik" in rozjazdy[0].opis


@pytest.mark.parametrize(
    "waluta, tekst, zl_w_opisie",
    [("EUR", "200,00 EUR", False), ("PLN", "200,00 zł", True), (None, "200,00 w nieznanej walucie", False)],
)
def test_rozjazd_pokazuje_walute_wyciagu_a_nie_zlote(conn, waluta, tekst, zl_w_opisie):
    """Wyciągi z przerwą w łańcuchu: zamknięcie 1 000,00, następne otwarcie 1 200,00. Rozjazd 200,00 jednostek
    waluty wyciągu. W euro to 200,00 EUR, a nie 200,00 zł; wyciąg bez zapisanej waluty to „w nieznanej walucie”."""
    _zaladuj_wyciag(conn, saldo_otwarcia=Decimal("900.00"), saldo_zamkniecia=Decimal("1000.00"), waluta=waluta)
    _zaladuj_wyciag(
        conn,
        saldo_otwarcia=Decimal("1200.00"),
        saldo_zamkniecia=Decimal("1500.00"),
        numer="STMT0002",
        data_zamkniecia="2026-10-31",
        waluta=waluta,
    )

    rozjazdy = uslugi_bank.rozjazdy_sald(conn)

    assert len(rozjazdy) == 1
    assert rozjazdy[0].roznica == Decimal("200.00")
    assert rozjazdy[0].roznica_tekst == tekst
    assert tekst in rozjazdy[0].opis
    assert ("zł" in rozjazdy[0].opis) is zl_w_opisie


def test_ciag_liczy_sie_osobno_dla_kazdej_waluty_i_wykrywa_rozjazd_w_pln(conn):
    """PLN, EUR, PLN na jednym rachunku. Ciąg w PLN to wyciąg 1 i 3: zamknięcie 1 100,00 zł, otwarcie 1 150,00 zł,
    więc rozjazd 1 150,00 - 1 100,00 = 50,00 zł. Wyciąg w EUR stoi między nimi, ale jest jedynym w swoim ciągu,
    więc nie daje rozjazdu. Przed poprawką każda zmiana waluty zrywała ciąg i rozjazd znikał."""
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("1000.00"),
        saldo_zamkniecia=Decimal("1100.00"),
        waluta="PLN",
    )
    _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-15",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("600.00"),
        waluta="EUR",
    )
    pln_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("1150.00"),
        saldo_zamkniecia=Decimal("1200.00"),
        kwoty=(Decimal("50.00"),),
        waluta="PLN",
    )

    rozjazdy = bank_salda.rozjazdy(conn)

    assert len(rozjazdy) == 1
    assert rozjazdy[0].wyciag_id == pln_id
    assert rozjazdy[0].roznica == Decimal("50.00")
    assert rozjazdy[0].poprzedni_wyciag_id is not None


def test_wyciag_bez_waluty_na_rachunku_z_jedna_waluta_nie_daje_rozjazdu_przy_zgodnych_saldach(conn):
    """NULL, PLN, NULL na jednym rachunku. Wyciąg bez waluty dołącza do jedynej znanej waluty rachunku, więc ciąg to
    0 -> 600 (wyciąg 1), 600 -> 700 (PLN), 700 -> 800 (wyciąg 3). Każde otwarcie zgadza się z zamknięciem poprzednika."""
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("600.00"),
    )
    _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-15",
        saldo_otwarcia=Decimal("600.00"),
        saldo_zamkniecia=Decimal("700.00"),
        waluta="PLN",
    )
    _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("700.00"),
        saldo_zamkniecia=Decimal("800.00"),
    )

    assert bank_salda.rozjazdy(conn) == ()


def test_wyciag_bez_waluty_z_niezgodnym_otwarciem_daje_rozjazd_wobec_jedynej_waluty(conn):
    """Ten sam rachunek co wyżej, ale wyciąg 3 otwiera się na 750,00 zamiast 700,00. Ciąg to NULL, PLN, NULL, więc
    rozjazd 750,00 - 700,00 = 50,00 jest na wyciągu 3 wobec wyciągu PLN."""
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("600.00"),
    )
    pln_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-15",
        saldo_otwarcia=Decimal("600.00"),
        saldo_zamkniecia=Decimal("700.00"),
        waluta="PLN",
    )
    niezgodny_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("750.00"),
        saldo_zamkniecia=Decimal("800.00"),
        kwoty=(Decimal("50.00"),),
    )

    rozjazdy = bank_salda.rozjazdy(conn)

    assert len(rozjazdy) == 1
    assert (rozjazdy[0].wyciag_id, rozjazdy[0].poprzedni_wyciag_id) == (niezgodny_id, pln_id)
    assert rozjazdy[0].roznica == Decimal("50.00")


def test_wyciag_bez_waluty_przy_dwoch_walutach_jest_niesprawdzony_i_nie_dopinany(conn):
    """Rachunek z wyciągiem w PLN i w EUR oraz wyciągiem bez waluty. Wyciąg bez waluty ma otwarcie 600,00, zgodne
    z zamknięciem PLN, ale program nie wie, że to PLN, więc nie zgaduje. Pokazuje go jako niesprawdzony bez poprzednika."""
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("600.00"),
        waluta="PLN",
    )
    _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-15",
        saldo_otwarcia=Decimal("100.00"),
        saldo_zamkniecia=Decimal("150.00"),
        kwoty=(Decimal("60.00"),),
        waluta="EUR",
    )
    bez_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("600.00"),
        saldo_zamkniecia=Decimal("650.00"),
        kwoty=(Decimal("50.00"),),
    )

    rozjazdy = bank_salda.rozjazdy(conn)

    assert len(rozjazdy) == 1
    assert rozjazdy[0].wyciag_id == bez_id
    assert rozjazdy[0].poprzedni_wyciag_id is None
    assert rozjazdy[0].roznica is None
    assert rozjazdy[0].roznica_tekst == "nie sprawdzono"
    assert "PLN" in rozjazdy[0].opis and "EUR" in rozjazdy[0].opis
    assert "nie dopina" in rozjazdy[0].opis
    assert "ponownie zaimportować ten sam plik" in rozjazdy[0].opis


def test_ponowny_import_uzupelnia_brakujaca_walute_wyciagu(conn):
    """Wyciąg zapisany przed migracją 0354 nie ma waluty. Ponowny import tego samego pliku z walutą
    PLN uzupełnia ją (hash wyciągu nie zawiera waluty, więc to ten sam wiersz), a rozjazd „nie sprawdzono”
    znika. Ręcznie: otwarcie 600,00 zgadza się z zamknięciem PLN z STMT1 (600,00), więc łańcuch jest zgodny.

    MUTACJA-DOWOD: usunięcie aktualizacji waluty w `zapisz_wyciagi` zostawia NULL i czerwieni asercję `== ()`.
    Drugi import z tą samą walutą nie zmienia nic: jeden wpis w dzienniku, bez dubli wyciągów i pozycji."""
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("600.00"),
        waluta="PLN",
    )
    _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-15",
        saldo_otwarcia=Decimal("100.00"),
        saldo_zamkniecia=Decimal("150.00"),
        kwoty=(Decimal("60.00"),),
        waluta="EUR",
    )
    bez_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("600.00"),
        saldo_zamkniecia=Decimal("650.00"),
        kwoty=(Decimal("50.00"),),
    )
    assert [r.wyciag_id for r in bank_salda.rozjazdy(conn)] == [bez_id]

    ponownie, _ = _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("600.00"),
        saldo_zamkniecia=Decimal("650.00"),
        kwoty=(Decimal("50.00"),),
        waluta="PLN",
    )

    assert ponownie == bez_id
    assert conn.execute("SELECT waluta FROM bank_wyciag WHERE id = ?", (bez_id,)).fetchone()[0] == "PLN"
    assert bank_salda.rozjazdy(conn) == ()

    # Kolejny import tego samego pliku nie dubluje wyciągu ani pozycji i nie dopisuje drugiego wpisu.
    wyciagi_przed = conn.execute("SELECT count(*) FROM bank_wyciag").fetchone()[0]
    pozycje_przed = conn.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0]
    _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("600.00"),
        saldo_zamkniecia=Decimal("650.00"),
        kwoty=(Decimal("50.00"),),
        waluta="PLN",
    )

    assert conn.execute("SELECT count(*) FROM bank_wyciag").fetchone()[0] == wyciagi_przed == 3
    assert conn.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == pozycje_przed
    wpisy = conn.execute(
        "SELECT encja_id FROM dziennik_zdarzen WHERE operacja = 'uzupelnienie_waluty_wyciagu'"
    ).fetchall()
    assert [w[0] for w in wpisy] == [bez_id]


def test_niesprawdzonego_wyciagu_bez_poprzednika_nie_da_sie_rozstrzygnac_para(conn):
    """Brak pary oznacza, że tabela decyzji nie ma gdzie zapisać rozstrzygnięcia. Usługa odmawia czytelnie,
    zamiast próbować zapisać wiersz z pustym poprzednikiem (kolumna jest NOT NULL)."""
    oznacz_podmiot(conn)
    _zaladuj_wyciag(
        conn,
        numer="STMT1",
        data_zamkniecia="2026-08-31",
        saldo_otwarcia=Decimal("500.00"),
        saldo_zamkniecia=Decimal("600.00"),
        waluta="PLN",
    )
    _zaladuj_wyciag(
        conn,
        numer="STMT2",
        data_zamkniecia="2026-09-15",
        saldo_otwarcia=Decimal("100.00"),
        saldo_zamkniecia=Decimal("150.00"),
        kwoty=(Decimal("60.00"),),
        waluta="EUR",
    )
    bez_id, _ = _zaladuj_wyciag(
        conn,
        numer="STMT3",
        data_zamkniecia="2026-09-30",
        saldo_otwarcia=Decimal("600.00"),
        saldo_zamkniecia=Decimal("650.00"),
        kwoty=(Decimal("50.00"),),
    )

    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.rozstrzygnij_rozjazd_salda(
            conn, bez_id, uzasadnienie="test", kontekst=kontekst_testowy("salda bez poprzednika")
        )
    assert wyjatek.value.kod == "bank.rozjazd_bez_poprzednika"
    assert conn.execute("SELECT COUNT(*) FROM bank_rozjazd_decyzja").fetchone()[0] == 0


def test_naprawa_w_skrzynce_rozni_trzy_przypadki_rozjazdu():
    """Skrzynka podaje inną drogę naprawy w zależności od rodzaju rozjazdu. Wyciąg bez poprzednika (plik bez waluty
    na rachunku z kilkoma walutami) nie ma czego importować ani rozstrzygać poleceniem, więc wskazówka mówi o walucie.
    Uścięty poprzednik (`roznica` None) potrzebuje pełnego pliku, a rozjazd kwoty brakującego wyciągu albo rozstrzygnięcia.
    Każda wskazówka z poleceniem rozstrzygnięcia podaje je dla właściwego wyciągu."""
    from eliczydlo.uslugi import skrzynka

    bez_poprzednika = bank_salda.RozjazdSalda(
        wyciag_id=7, poprzedni_wyciag_id=None, rachunek_wlasny="PL0", numer=None, data_zamkniecia=None,
        saldo_otwarcia=Decimal("600.00"), saldo_zamkniecia=None, roznica=None, opis="", waluta=None,
        roznica_tekst="nie sprawdzono",
    )
    uciety = bank_salda.RozjazdSalda(
        wyciag_id=8, poprzedni_wyciag_id=3, rachunek_wlasny="PL0", numer=None, data_zamkniecia=None,
        saldo_otwarcia=Decimal("600.00"), saldo_zamkniecia=None, roznica=None, opis="", waluta="PLN",
        roznica_tekst="nie sprawdzono",
    )
    kwota = bank_salda.RozjazdSalda(
        wyciag_id=9, poprzedni_wyciag_id=3, rachunek_wlasny="PL0", numer=None, data_zamkniecia=None,
        saldo_otwarcia=Decimal("750.00"), saldo_zamkniecia=Decimal("700.00"), roznica=Decimal("50.00"), opis="",
        waluta="PLN", roznica_tekst="50,00 zł",
    )

    assert "salda rozstrzygnij" not in skrzynka._naprawa_salda(bez_poprzednika)
    assert "walut" in skrzynka._naprawa_salda(bez_poprzednika)
    assert "pełny plik poprzedniego wyciągu" in skrzynka._naprawa_salda(uciety)
    assert "--wyciag 8 " in skrzynka._naprawa_salda(uciety)
    assert "Brakujący wyciąg" in skrzynka._naprawa_salda(kwota)
    assert "--wyciag 9 " in skrzynka._naprawa_salda(kwota)
