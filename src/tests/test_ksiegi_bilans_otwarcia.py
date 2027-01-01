"""Bilans otwarcia spółki: pierwszy dekret, kolumna BO, kapitały.

Podmiot jest SYNTETYCZNĄ SPÓŁKĄ założoną
procedurą startu (`inicjacja.zaloz_podmiot(..., forma_prawna="sp_zoo")`)
— ten sam wzorzec, co w `test_uslugi_ksiegi_dokumenty.py`, i z tego
samego powodu: gałąź `sp_zoo` szablonu wygląda inaczej niż ręcznie
zbudowana `Konfiguracja`, a bilans otwarcia jest czynnością, którą lista
czynności właściciela zleca właśnie spółce.

Cztery rzeczy, których pilnują testy tego pliku:

* **Bilans otwarcia stoi w KOLUMNIE BILANSU OTWARCIA, nie w obrotach.**
  To jest jedyny pomiar, który odróżnia to rozstrzygnięcie od
  wpisania bilansu zwykłym dekretem — i błąd, którego bez niego nie
  widać, bo sumy zestawienia domykają się tak samo w obu wypadkach.
* **Jeden bilans otwarcia na okres, i tylko w okresie pierwszym.** Drugi
  jest kapitałem zaksięgowanym dwa razy; wpisany w okresie drugim
  dubluje salda, które i tak się przenoszą.
* **Storno dziedziczy rodzaj.** Storno bilansu otwarcia z rodzajem
  `zwykly` zdejmowałoby z obrotów kwotę, której w obrotach nie było.
* **Kapitał zakładowy nie ma własnej tabeli.** Jego kwota JEST saldem
  konta 800 i odczyt kapitałów czyta księgę, a nie kartotekę.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.core import db
from eliczydlo.ksiegi import bilans_otwarcia as ksiegi_bilans_otwarcia
from eliczydlo.ksiegi.bilans_otwarcia import PozycjaBilansuOtwarcia
from eliczydlo.bledy import KsiegiError
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_START_2028 = date(2028, 1, 1)
_KONIEC_2028 = date(2028, 12, 31)
_KAPITAL = Decimal("5000.00")


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z otwartym okresem obrotowym i planem kont."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    yield conn, okres_id
    conn.close()


def _pozycje_kapitalu() -> list[PozycjaBilansuOtwarcia]:
    """Bilans otwarcia spółki jednoosobowej tuż po rejestracji: kapitał
    zakładowy wniesiony na rachunek bieżący."""
    return [
        PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=_KAPITAL),
        PozycjaBilansuOtwarcia(
            konto_numer=ksiegi_bilans_otwarcia.KONTO_KAPITAL_ZAKLADOWY,
            strona="Ma",
            kwota=_KAPITAL,
        ),
    ]


def _wiersz(zestawienie, konto: str):
    return next(w for w in zestawienie.wiersze if w.konto_numer == konto)


def test_bilans_otwarcia_stoi_w_kolumnie_bo_a_nie_w_obrotach(spolka) -> None:
    """SEDNO. Dekret otwarcia jest datowany pierwszym dniem
    okresu, więc bez oznaczenia `rodzaj` wpadłby do obrotów — a kapitał
    zakładowy nie jest obrotem konta 800, tylko jego bilansem otwarcia.

    Test mierzy OBIE kolumny naraz, bo błąd polega na przeniesieniu
    kwoty z jednej do drugiej: sprawdzenie samej kolumny BO przeszłoby
    także wtedy, gdyby kwota stała w obu."""
    conn, okres_id = spolka
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=_pozycje_kapitalu(),
    )

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    kapital = _wiersz(zestawienie, "800")
    rachunek = _wiersz(zestawienie, "130")

    assert kapital.bo_ma == _KAPITAL
    assert kapital.obroty_ma == Decimal("0")
    assert kapital.obroty_wn == Decimal("0")
    assert rachunek.bo_wn == _KAPITAL
    assert rachunek.obroty_wn == Decimal("0")

    # Saldo końcowe liczy się z bilansu otwarcia tak samo jak z obrotów —
    # przeniesienie kwoty między kolumnami jest dla salda niewidoczne i
    # dlatego właśnie ten błąd byłby cichy.
    assert kapital.saldo_ma == _KAPITAL
    assert rachunek.saldo_wn == _KAPITAL


def test_zestawienie_domyka_sie_i_bilanse_otwarcia_sa_rowne(spolka) -> None:
    """Trzecia kontrola zestawienia — „suma bilansów otwarcia Wn = Ma" —
    w pierwszym okresie spółki wreszcie ma co mierzyć. Dopóki bilansu
    otwarcia nie było jak wprowadzić, obie sumy były zerami i kontrola
    przechodziła, nie sprawdzając niczego."""
    conn, okres_id = spolka
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=_pozycje_kapitalu(),
    )

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    zestawienie.sprawdz()
    assert zestawienie.suma_bo_wn == _KAPITAL
    assert zestawienie.suma_bo_ma == _KAPITAL
    assert zestawienie.suma_obrotow_wn == Decimal("0")
    assert zestawienie.suma_obrotow_ma == Decimal("0")


def test_drugi_bilans_otwarcia_odmowa(spolka) -> None:
    """Drugi bilans otwarcia to kapitał zakładowy zaksięgowany dwa razy,
    a nie „bilans otwarcia w dwóch ratach"."""
    conn, okres_id = spolka
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=_pozycje_kapitalu(),
    )

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.wprowadz_bilans_otwarcia(
            conn,
            kontekst=kontekst_testowy("bilans otwarcia drugi raz"),
            okres_id=okres_id,
            pozycje=_pozycje_kapitalu(),
        )
    assert blad.value.kod == "ksiegi.bilans_otwarcia_juz_istnieje"
    assert "stornem" in str(blad.value)

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    assert _wiersz(zestawienie, "800").bo_ma == _KAPITAL


def test_bilans_otwarcia_drugiego_okresu_odmowa(spolka) -> None:
    """Bilans otwarcia drugiego roku nie jest wpisem — jest saldem
    zamknięcia pierwszego i przenosi się sam (granica okresu w
    `obroty_salda`). Wpisany ręcznie zdublowałby to, co już tam jest."""
    conn, okres_id = spolka
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=_pozycje_kapitalu(),
    )
    okres_2028 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres 2028"),
        nazwa="2028",
        data_od=_START_2028,
        data_do=_KONIEC_2028,
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START_2028)

    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.wprowadz_bilans_otwarcia(
            conn,
            kontekst=kontekst_testowy("bilans otwarcia 2028"),
            okres_id=okres_2028,
            pozycje=_pozycje_kapitalu(),
        )
    assert exc.value.kod == "ksiegi.okres_nie_pierwszy"

    # A samoczynne przeniesienie działa: kapitał wchodzi w rok 2028 z
    # kolumny BO, bez ani jednego dekretu w tym okresie.
    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_2028)
    assert _wiersz(zestawienie, "800").bo_ma == _KAPITAL


def test_storno_bilansu_otwarcia_dziedziczy_rodzaj(spolka) -> None:
    """Storno bilansu otwarcia ma zdjąć kwotę Z TEJ SAMEJ KOLUMNY, w
    której ona stoi. Storno z rodzajem `zwykly` dałoby bilans otwarcia
    nietknięty i obroty ujemne — obie kolumny rozbite jedną korektą.

    MUTACJA-DOWOD (zastosowana i zmierzona): celem jest
    dziedziczenie rodzaju w `ksiegi.dziennik.stornuj_czerwonym`
    (`rodzaj="bilans_otwarcia" if wiersz["rodzaj"] == ... else "zwykly"`).
    Po podmianie na stałe `"zwykly"` czerwienieje DOKŁADNIE ten test i
    tylko on: `bo_ma` zostaje 5000, a `obroty_ma` schodzi na −5000.
    Zmierzone: 1 failed, 52 passed."""
    conn, okres_id = spolka
    dekret_id = uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=_pozycje_kapitalu(),
    )
    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno bilansu otwarcia"),
        dekret_id=dekret_id,
        data_zaksiegowania=_START,
        opis="Storno bilansu otwarcia — błędna kwota kapitału",
    )

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    kapital = _wiersz(zestawienie, "800")
    assert kapital.bo_ma == Decimal("0")
    assert kapital.obroty_ma == Decimal("0")
    assert kapital.obroty_wn == Decimal("0")
    zestawienie.sprawdz()

    # Po stornie bilans otwarcia wolno wprowadzić od nowa — indeks
    # migracji 0035 wyklucza dekrety stornowane i storna.
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia poprawiony"),
        okres_id=okres_id,
        pozycje=[
            PozycjaBilansuOtwarcia(
                konto_numer="130", strona="Wn", kwota=Decimal("6000.00")
            ),
            PozycjaBilansuOtwarcia(
                konto_numer="800", strona="Ma", kwota=Decimal("6000.00")
            ),
        ],
    )
    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    assert _wiersz(zestawienie, "800").bo_ma == Decimal("6000.00")


def test_bilans_otwarcia_niezbilansowany_nie_zostawia_wiersza(spolka) -> None:
    """Bilans otwarcia jest bilansem: aktywa równają się pasywom. Odmowa
    idzie przez tę samą bramkę, co każdy inny dekret, i tak samo nie
    zostawia w bazie ani dekretu roboczego, ani zapisu."""
    from eliczydlo.bledy import KsiegiError

    conn, okres_id = spolka
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.wprowadz_bilans_otwarcia(
            conn,
            kontekst=kontekst_testowy("bilans otwarcia krzywy"),
            okres_id=okres_id,
            pozycje=[
                PozycjaBilansuOtwarcia(
                    konto_numer="130", strona="Wn", kwota=_KAPITAL
                ),
                PozycjaBilansuOtwarcia(
                    konto_numer="800", strona="Ma", kwota=Decimal("4999.99")
                ),
            ],
        )
    assert exc.value.kod == "ksiegi.dekret_niezbilansowany"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == 0


def test_kapital_zakladowy_jest_saldem_konta_a_nie_kartoteka(spolka) -> None:
    """Kapitał zakładowy nie ma w tym programie własnej tabeli. Jego kwota
    jest saldem konta 800 — druga kopia tej liczby rozjechałaby się przy
    pierwszym podwyższeniu kapitału."""
    conn, okres_id = spolka
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=_pozycje_kapitalu(),
    )

    # Saldo kapitału jest DODATNIE po stronie Ma — odwrotnie niż w
    # `saldo_konta`, gdzie plus znaczy Wn. Kapitał pokazany jako liczba
    # ujemna byłby wierny konwencji i nieprawdziwy wobec bilansu.
    assert uslugi_ksiegi.saldo_konta(conn, konto_numer="800", na_dzien=_KONIEC) == -_KAPITAL


def test_dekret_otwarcia_jest_widoczny_w_ksiedze_konta(spolka) -> None:
    """Bilans otwarcia jest PIERWSZYM WIERSZEM księgi konta, choć w
    zestawieniu nie jest obrotem. To nie jest rozjazd — księga konta jest
    zapisem chronologicznym i wycięcie z niej pozycji otwarcia
    zostawiłoby saldo, którego nie da się wyprowadzić z widocznych
    wierszy."""
    conn, okres_id = spolka
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=_pozycje_kapitalu(),
    )

    ksiega = uslugi_ksiegi.ksiega_glowna(conn, okres_id=okres_id, konto_numer="800")
    assert len(ksiega.wiersze) == 1
    assert ksiega.wiersze[0].kwota == _KAPITAL
    assert ksiega.saldo_koncowe == -_KAPITAL

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    assert _wiersz(zestawienie, "800").saldo == ksiega.saldo_koncowe


def test_dekret_otwarcia_nie_ma_konta_technicznego(spolka) -> None:
    """Rozstrzygnięcie: dekret otwarcia zamiast konta 013.
    Zapadka — gdyby ktoś kiedyś wprowadził konto techniczne bilansu
    otwarcia, w zestawieniu pojawi się trzeci wiersz i ten test spadnie
    razem z powodem wypisanym w `bilans_otwarcia`."""
    conn, okres_id = spolka
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=_pozycje_kapitalu(),
    )

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_id)
    assert sorted(w.konto_numer for w in zestawienie.wiersze) == ["130", "800"]


def test_dekret_otwarcia_ma_date_pierwszego_dnia_okresu(spolka) -> None:
    """Data operacji nie jest argumentem: bilans otwarcia opisuje stan NA
    początek okresu, a każda inna data znaczyłaby, że część okresu
    przebiegła bez sald, które w nim od początku były."""
    conn, okres_id = spolka
    dekret_id = uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst_testowy("bilans otwarcia"),
        okres_id=okres_id,
        pozycje=_pozycje_kapitalu(),
    )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT data_operacji, rodzaj FROM dekret WHERE id = ?", (dekret_id,)
    ).fetchone()
    assert wiersz["data_operacji"] == _START.isoformat()
    assert wiersz["rodzaj"] == "bilans_otwarcia"


def test_bilans_otwarcia_nie_przyjmuje_konta_wynikowego(spolka) -> None:
    """Konto wynikowe nie ma salda na początku roku: jego saldo z poprzedniego
    roku jest już na 860. Pozycja 700 Ma 100 000,00 (przychód poprzedniego
    roku z zestawienia sprzed zamknięcia) przeszłaby do RZiS i dochodu CIT
    nowego roku, więc odmowa idzie przed zapisem dekretu.

    Liczba ręczna: 130 Wn 100 000,00 = 700 Ma 100 000,00, bilans zbilansowany,
    więc jedyną przyczyną odmowy jest rodzaj konta 700."""
    conn, okres_id = spolka
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.wprowadz_bilans_otwarcia(
            conn,
            kontekst=kontekst_testowy("bilans otwarcia z przychodem"),
            okres_id=okres_id,
            pozycje=[
                PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("100000.00")),
                PozycjaBilansuOtwarcia(konto_numer="700", strona="Ma", kwota=Decimal("100000.00")),
            ],
        )
    assert exc.value.kod == "ksiegi.bilans_otwarcia_konto_wynikowe"
    assert ksiegi_bilans_otwarcia.dekret_otwarcia(conn, okres_id) is None
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == 0
