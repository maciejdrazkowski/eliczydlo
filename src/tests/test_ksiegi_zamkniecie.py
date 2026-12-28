"""Zamknięcie okresu obrotowego: wynik przeksięgowany, pieczęć, twardość
i ciągłość bilansu.

Podmiot jest SYNTETYCZNĄ SPÓŁKĄ założoną
procedurą startu (`inicjacja.zaloz_podmiot(..., forma_prawna="sp_zoo")`)
— ten sam wzorzec, co w `test_ksiegi_bilans_otwarcia.py`.

Cztery rzeczy, których pilnują testy tego pliku:

* **Wynik schodzi z kont wynikowych na 860.** Mierzone z obu stron:
  konta wynikowe mają po zamknięciu zero, a 860 dokładnie wynik.
  Sprawdzenie samego 860 przeszłoby także wtedy, gdyby kwota stała w
  obu miejscach naraz — a wtedy rok następny zaczynałby się z kosztami
  roku poprzedniego.
* **Bilans otwarcia okresu 2 = salda zamknięcia okresu 1.** To jest
  kotwica ciągłości bilansu i jedyny pomiar, który dowodzi, że bilans
  otwarcia drugiego okresu NIE JEST WPISEM, tylko konsekwencją
  zamknięcia pierwszego. Porównanie idzie konto po koncie, nie po
  sumach: sumy zgadzałyby się także przy przestawieniu kwot między
  kontami.
* **Zamknięty okres jest zamknięty dla każdej drogi do bazy.** Nie
  tylko dla warstwy usług — także dla ręcznego SQL-a, bo pilnują tego
  wyzwalacze migracji 0036. Test wchodzi obiema drogami.
* **Zamknięcie wymaga polityki rachunkowości.** Pieczęć zapisuje, którą
  polityką liczono; bez niej nie ma czego zapisać, a wariant przyjęty
  domyślnie byłby uproszczeniem, którego nikt nie uchwalił.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.core import db
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.model import nr_w_dzienniku_sql
from eliczydlo.bledy import KsiegiError
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_START_2028 = date(2028, 1, 1)
_KONIEC_2028 = date(2028, 12, 31)

_KAPITAL = Decimal("5000.00")
_SPRZEDAZ_NETTO = Decimal("1000.00")
_SPRZEDAZ_VAT = Decimal("230.00")
_SPRZEDAZ_BRUTTO = Decimal("1230.00")
_USLUGA_NETTO = Decimal("400.00")
_USLUGA_VAT = Decimal("92.00")
_USLUGA_BRUTTO = Decimal("492.00")
#: Przychody minus koszty — jedyna liczba, którą ten scenariusz ma
#: wyprodukować i którą da się sprawdzić w głowie.
_WYNIK = _SPRZEDAZ_NETTO - _USLUGA_NETTO


def _ustal_polityke(conn) -> int:
    """Polityka rachunkowości jednostki małej — rekomendacja w
    całości, uchwalona przed początkiem pierwszego okresu."""
    return uslugi_ksiegi.ustal_polityke_rachunkowosci(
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


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z dwoma okresami, planem kont, bilansem otwarcia i
    trzema dekretami roku 2027.

    Dwa okresy od razu, bo sednem jest GRANICA między nimi —
    fixture zakładający drugi okres dopiero w teście ciągłości kusiłby,
    żeby resztę testów przepuścić na jednym."""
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
    okres_1 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    okres_2 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2028",
        data_od=_START_2028,
        data_do=_KONIEC_2028,
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START_2028)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    _ustal_polityke(conn)

    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_1,
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="130", strona="Wn", kwota=_KAPITAL
            ),
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="800", strona="Ma", kwota=_KAPITAL
            ),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 10),
        data_zaksiegowania=date(2027, 3, 10),
        opis="Faktura sprzedaży 1/2027",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=_SPRZEDAZ_BRUTTO),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=_SPRZEDAZ_NETTO),
            PozycjaDekretu(konto_numer="221", strona="Ma", kwota=_SPRZEDAZ_VAT),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 4, 5),
        data_zaksiegowania=date(2027, 4, 5),
        opis="Faktura zakupu — usługa obca",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=_USLUGA_NETTO),
            PozycjaDekretu(konto_numer="222", strona="Wn", kwota=_USLUGA_VAT),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=_USLUGA_BRUTTO),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 5, 20),
        data_zaksiegowania=date(2027, 5, 20),
        opis="Wpłata odbiorcy",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=_SPRZEDAZ_BRUTTO),
            PozycjaDekretu(konto_numer="200", strona="Ma", kwota=_SPRZEDAZ_BRUTTO),
        ],
    )
    yield conn, okres_1, okres_2
    conn.close()


def _saldo(zestawienie, konto: str) -> Decimal:
    """Saldo konta ze znakiem (Wn dodatnie) albo zero, gdy konta nie ma
    w zestawieniu — konto bez ani jednego zapisu nie jest wypisywane."""
    for w in zestawienie.wiersze:
        if w.konto_numer == konto:
            return w.saldo
    return Decimal("0")


def test_zamkniecie_przeksieguje_wynik_z_kont_wynikowych_na_860(spolka) -> None:
    """SEDNO. Wynik schodzi z kont wynikowych i ląduje na 860.

    Mierzone z OBU stron naraz, bo błąd polega na przeniesieniu kwoty:
    sprawdzenie samego salda 860 przeszłoby także wtedy, gdyby konta
    wynikowe zachowały swoje salda — a wtedy rok następny zaczynałby
    się z przychodami i kosztami roku poprzedniego, bo bilans otwarcia
    jest netto ruchów sprzed granicy."""
    conn, okres_1, _ = spolka

    wynik = uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )

    assert wynik.wynik_finansowy == _WYNIK
    assert wynik.dekret_wyniku_id is not None

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_1)
    assert _saldo(zestawienie, "700") == Decimal("0")
    assert _saldo(zestawienie, "402") == Decimal("0")
    # 860 po stronie Ma, czyli saldo ze znakiem ujemne: zysk jest
    # źródłem finansowania, jak każdy kapitał.
    assert _saldo(zestawienie, "860") == -_WYNIK
    zestawienie.sprawdz()


def test_zamkniecie_roku_z_saldem_zapasow_po_stronie_ma_odmawia_przed_pieczecia(spolka, monkeypatch) -> None:
    """Saldo konta 330 (zapasy, pozycja B.I sprawozdania) po stronie Ma na koniec roku 2027: pozycja bierze je tylko po
    stronie Wn, więc sprawozdania z tego roku nie da się potem sporządzić. Zamknięcie jest nieodwracalne, więc program
    odmawia przed pieczęcią: KsiegiError z `ksiegi.sprawozdanie_niepelne`, brak wiersza zamkniecie_okresu, okres otwarty.

    Dekret 330 Ma 330,00 zł / 130 Wn 330,00 zł daje saldo 330 Ma 330,00 zł (kapitał i sprzedaż z fixtury nie dotykają
    konta 330). Zegar 05.01.2028, bo zamknięcie roku wymaga dnia po końcu okresu (`ksiegi.okres_trwa`).

    Przed poprawką zamknięcie przechodzi: wiersz zamkniecie_okresu powstaje, a status to `zamkniety`."""
    from eliczydlo.core import zegar

    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2028, 1, 5, 10, 0).astimezone())
    conn, okres_1, _ = spolka
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("zapasy po stronie Ma"),
        data_operacji=date(2027, 11, 20),
        data_zaksiegowania=date(2027, 11, 20),
        opis="Rozchód zapasów",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("330.00")),
            PozycjaDekretu(konto_numer="330", strona="Ma", kwota=Decimal("330.00")),
        ],
    )

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zamknij_okres(
            conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
        )

    assert blad.value.kod == "ksiegi.sprawozdanie_niepelne"
    assert "330" in str(blad.value) and "po stronie Ma" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM zamkniecie_okresu WHERE okres_id = ?", (okres_1,)).fetchone()[0] == 0
    assert conn.execute("SELECT status FROM okres_obrotowy WHERE id = ?", (okres_1,)).fetchone()[0] == "otwarty"


def test_bilans_otwarcia_okresu_drugiego_rowna_sie_saldom_zamkniecia(spolka) -> None:
    """KOTWICA CIĄGŁOŚCI. Bilans otwarcia okresu 2 nie jest wpisem — jest
    saldem zamknięcia okresu 1, konto po koncie.

    Porównanie po sumach byłoby bezwartościowe: suma bilansów otwarcia
    domyka się także wtedy, gdy kwoty przeskoczyły między kontami.
    Dlatego porównywany jest CAŁY SŁOWNIK konto → saldo, a nie jego
    suma."""
    conn, okres_1, okres_2 = spolka
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )

    zamkniecie_1 = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_1)
    otwarcie_2 = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_2)

    salda_konca = {
        w.konto_numer: w.saldo for w in zamkniecie_1.wiersze if w.saldo != Decimal("0")
    }
    bilans_otwarcia_2 = {
        w.konto_numer: w.bo_wn - w.bo_ma
        for w in otwarcie_2.wiersze
        if (w.bo_wn - w.bo_ma) != Decimal("0")
    }
    assert bilans_otwarcia_2 == salda_konca

    # Konta wynikowe NIE przechodzą — to jest cała różnica między
    # zamknięciem roku a jego brakiem.
    assert "700" not in bilans_otwarcia_2
    assert "402" not in bilans_otwarcia_2
    assert bilans_otwarcia_2["860"] == -_WYNIK

    # I to, po co się to wszystko robi: zestawienie okresu drugiego się
    # domyka, choć nikt nie wpisał do niego ani jednej kwoty otwarcia.
    otwarcie_2.sprawdz()


def test_okres_zamkniety_nie_przyjmuje_nowego_dekretu_z_uslug(spolka) -> None:
    """Warstwa usług odmawia — komunikatem dla człowieka."""
    conn, okres_1, _ = spolka
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst_testowy("spóźniony dokument"),
            data_operacji=date(2027, 6, 1),
            data_zaksiegowania=date(2027, 6, 1),
            opis="Dokument z zamkniętego roku",
            pozycje=[
                PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("10.00")),
                PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("10.00")),
            ],
        )
    assert blad.value.kod == "ksiegi.okres_zamkniety"
    assert "zamknięty" in str(blad.value)


def test_okres_zamkniety_odbija_takze_reczny_sql(spolka) -> None:
    """SEDNO TWARDOŚCI (C006#6, R112#1). Odmowa w Pythonie widzi jedną ścieżkę; wyzwalacze migracji 0036 widzą każdą.

    Dekret ROBOCZY, nie zatwierdzony: zatwierdzony odbijają najpierw wyzwalacze niezmienności z 0033 i 0325, więc
    test mierzyłby je, a nie 0036. Zamknięcie usługą odmawia przy dekrecie roboczym, więc okres ustawiamy na
    zamknięty wprost SQL-em: wyzwalacze 0036 sprawdzają tylko status okresu. Każda próba ma dopasowany komunikat
    z 0036, więc nie przejdzie na innym wyzwalaczu. Zestaw obejmuje wszystkie sześć wyzwalaczy dekretu i zapisu
    (insert, update, delete), wyzwalacz powrotu statusu i wyzwalacz granic okresu."""
    conn, okres_1, _ = spolka
    roboczy = uslugi_ksiegi.zapisz_dekret_roboczy(
        conn,
        kontekst=kontekst_testowy("szkic w zamykanym roku"),
        data_operacji=date(2027, 6, 1),
        data_zaksiegowania=date(2027, 6, 1),
        opis="Szkic w zamykanym roku",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("10.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("10.00")),
        ],
    )
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE id = ?", (okres_1,))

    with pytest.raises(sqlite3.IntegrityError, match="i nie da się go zmienić"):
        conn.execute("UPDATE dekret SET opis = 'podmiana' WHERE id = ?", (roboczy,))
    with pytest.raises(sqlite3.IntegrityError, match="nie powstanie w nim żaden nowy dekret"):
        conn.execute(
            "INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania, opis, osoba_odpowiedzialna) "
            "VALUES (?, 900, '2027-06-02', '2027-06-02', 'Ręczny dekret', 'Anna Testowa')",
            (okres_1,),
        )
    with pytest.raises(sqlite3.IntegrityError, match="Dekret należy do zamkniętego okresu obrotowego i nie da się go usunąć"):
        conn.execute("DELETE FROM dekret WHERE id = ?", (roboczy,))

    with pytest.raises(sqlite3.IntegrityError, match="Zapis należałby do dekretu z zamkniętego okresu obrotowego"):
        conn.execute(
            "INSERT INTO zapis (dekret_id, lp, konto_numer, strona, kwota_grosze) "
            "VALUES (?, 99, '402', 'Wn', 100)",
            (roboczy,),
        )
    with pytest.raises(sqlite3.IntegrityError, match="Zapis należy do zamkniętego okresu obrotowego i nie da się go zmienić"):
        conn.execute("UPDATE zapis SET kwota_grosze = 200 WHERE dekret_id = ? AND lp = 1", (roboczy,))
    with pytest.raises(sqlite3.IntegrityError, match="Zapis należy do zamkniętego okresu obrotowego i nie da się go usunąć"):
        conn.execute("DELETE FROM zapis WHERE dekret_id = ? AND lp = 1", (roboczy,))

    with pytest.raises(sqlite3.IntegrityError, match="nie otwiera się z powrotem"):
        conn.execute("UPDATE okres_obrotowy SET status = 'otwarty' WHERE id = ?", (okres_1,))
    with pytest.raises(sqlite3.IntegrityError, match="jego granic nie da się przesunąć"):
        conn.execute("UPDATE okres_obrotowy SET data_do = '2027-12-30' WHERE id = ?", (okres_1,))

    # Każda odmowa zostawia księgę bez zmian: opis, dwa zapisy i daty okresu jak były.
    assert conn.execute("SELECT opis FROM dekret WHERE id = ?", (roboczy,)).fetchone()[0] == "Szkic w zamykanym roku"
    assert conn.execute("SELECT COUNT(*) FROM zapis WHERE dekret_id = ?", (roboczy,)).fetchone()[0] == 2
    okres = conn.execute("SELECT status, data_do FROM okres_obrotowy WHERE id = ?", (okres_1,)).fetchone()
    assert (okres[0], okres[1]) == ("zamkniety", "2027-12-31")


def test_pieczec_jest_jednorazowa_i_niezmienna(spolka) -> None:
    """Zamknięcie jest jednorazowe, a pieczęć nie daje się nadpisać.

    Drugie zamknięcie zdejmowałoby z kont wynikowych kwoty, których tam
    już nie ma; nadpisywalna pieczęć nie byłaby pieczęcią."""
    conn, okres_1, _ = spolka
    wynik = uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )

    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.zamknij_okres(
            conn, kontekst=kontekst_testowy("drugie zamknięcie"), okres_id=okres_1
        )
    assert exc.value.kod == "ksiegi.okres_juz_zamkniety"

    pieczec = uslugi_ksiegi.pieczec_okresu(conn, okres_1)
    assert pieczec is not None
    assert pieczec["suma_kontrolna"] == wynik.suma_kontrolna
    assert pieczec["suma_kontrolna"].startswith("sha256=")
    assert pieczec["wersja_regul"]
    assert pieczec["polityka_id"] == wynik.polityka_id

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE zamkniecie_okresu SET suma_kontrolna = 'sha256=0' WHERE okres_id = ?",
            (okres_1,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM zamkniecie_okresu WHERE okres_id = ?", (okres_1,))


def test_pieczec_zmienia_sie_z_trescia_ksiegi(spolka, tmp_path: Path) -> None:
    """Suma kontrolna opisuje TREŚĆ okresu, nie sam fakt zamknięcia.

    Bez tego pomiaru pieczęć mogłaby być stałą — wyglądałaby tak samo i
    tak samo dawała się zapisać."""
    conn, okres_1, _ = spolka
    okres = next(o for o in uslugi_ksiegi.okresy(conn) if o.id == okres_1)
    przed = ksiegi_zamkniecie.hash_tresci_okresu(conn, okres)

    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("druga sprzedaż"),
        data_operacji=date(2027, 7, 1),
        data_zaksiegowania=date(2027, 7, 1),
        opis="Faktura sprzedaży 2/2027",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("100.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100.00")),
        ],
    )
    assert ksiegi_zamkniecie.hash_tresci_okresu(conn, okres) != przed


def test_zamkniecie_bez_polityki_rachunkowosci_odmawia(tmp_path: Path) -> None:
    """Bez polityki nie ma czego zapisać w pieczęci — i nie ma na czym
    oprzeć wariantu sprawozdania. Odmowa, nie wariant domyślny."""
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
    try:
        with pytest.raises(KsiegiError) as exc:
            uslugi_ksiegi.zamknij_okres(
                conn, kontekst=kontekst_testowy("zamknięcie"), okres_id=okres_id
            )
        assert exc.value.kod == "ksiegi.polityka_nieustalona"
        # Okres ZOSTAJE otwarty: odmowa nie może zostawić po sobie
        # połowy zamknięcia.
        okres = next(o for o in uslugi_ksiegi.okresy(conn) if o.id == okres_id)
        assert okres.status == "otwarty"
    finally:
        conn.close()


def test_konto_z_saldem_odmawia_zamkniecia_a_rok_zamyka_je_na_koniec_okresu(spolka) -> None:
    """Konto 700 ma 1000,00 zł Ma z 10 marca 2027 (sprzedaż netto), więc saldo na 30 czerwca 2027 wynosi
    -1000,00 zł. Zamknięcie 30 czerwca odmawia kodem `ksiegi.konto_ma_saldo` i konto zostaje otwarte. Zamknięcie
    na 31 grudnia 2027, ostatni dzień okresu, przechodzi, bo przeksięgowanie roku wyzeruje konto wynikowe, a okres
    zamyka się bez odmowy `ksiegi.konto_zamkniete`. Zamknięcie datą sprzed zapisu odmawia kodem
    `ksiegi.konto_ma_zapisy_po_dacie`, bo zapis z 10 marca 2027 by wypadł z otwartego konta."""
    conn, okres_1, _ = spolka
    with pytest.raises(KsiegiError) as zapisy:
        uslugi_ksiegi.zamknij_konto(
            conn, kontekst=kontekst_testowy("zamknięcie konta"), numer="700", obowiazuje_do=date(2027, 2, 28)
        )
    assert zapisy.value.kod == "ksiegi.konto_ma_zapisy_po_dacie"

    with pytest.raises(KsiegiError) as saldo:
        uslugi_ksiegi.zamknij_konto(
            conn, kontekst=kontekst_testowy("zamknięcie konta"), numer="700", obowiazuje_do=date(2027, 6, 30)
        )
    assert saldo.value.kod == "ksiegi.konto_ma_saldo"
    assert conn.execute("SELECT obowiazuje_do FROM konto WHERE numer = '700'").fetchone()[0] is None

    uslugi_ksiegi.zamknij_konto(
        conn, kontekst=kontekst_testowy("zamknięcie konta"), numer="700", obowiazuje_do=_KONIEC
    )
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1)
    assert ksiegi_zamkniecie.czy_zamkniety(conn, okres_1)


def test_zamkniecie_odmawia_przy_dekretach_roboczych(spolka) -> None:
    """Dekret roboczy w zamkniętym okresie byłby wierszem, którego nie da
    się już ani zatwierdzić, ani usunąć."""
    conn, okres_1, _ = spolka
    uslugi_ksiegi.zapisz_dekret_roboczy(
        conn,
        kontekst=kontekst_testowy("szkic"),
        data_operacji=date(2027, 8, 1),
        data_zaksiegowania=date(2027, 8, 1),
        opis="Szkic dekretu",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("10.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("10.00")),
        ],
    )
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.zamknij_okres(
            conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
        )
    assert exc.value.kod == "ksiegi.okres_z_dekretami_roboczymi"


def test_konto_z_dekretem_roboczym_odmawia_zamkniecia_przed_koncem_okresu(spolka) -> None:
    """Konto 400 (wynikowe) bez salda w zasiewie. Dekret roboczy 10,00 zł Wn na 400 i Ma na 210 z 10 marca 2027, więc
    saldo zatwierdzonych zapisów na 400 wynosi 0,00 zł. Zamknięcie 30 czerwca 2027 nie jest ostatnim dniem okresu, więc
    przeksięgowanie roku nie wyzeruje konta. Odmowa `ksiegi.konto_ma_zapisy_robocze` przed zapisem, konto zostaje otwarte.
    Przed poprawką zamknięcie przechodziło, a po zatwierdzeniu szkicu konto dostałoby 10,00 zł salda."""
    conn, _okres_1, _ = spolka
    uslugi_ksiegi.zapisz_dekret_roboczy(
        conn,
        kontekst=kontekst_testowy("szkic"),
        data_operacji=date(2027, 3, 10),
        data_zaksiegowania=date(2027, 3, 10),
        opis="Szkic na 400",
        pozycje=[
            PozycjaDekretu(konto_numer="400", strona="Wn", kwota=Decimal("10.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("10.00")),
        ],
    )

    with pytest.raises(KsiegiError) as odmowa:
        uslugi_ksiegi.zamknij_konto(
            conn, kontekst=kontekst_testowy("zamknięcie konta"), numer="400", obowiazuje_do=date(2027, 6, 30)
        )
    assert odmowa.value.kod == "ksiegi.konto_ma_zapisy_robocze"
    assert conn.execute("SELECT obowiazuje_do FROM konto WHERE numer = '400'").fetchone()[0] is None


def test_okresu_nie_zamyka_sie_przed_poprzednim(spolka) -> None:
    """Rok, którego poprzednik jest jeszcze otwarty, nie ma stabilnego
    bilansu otwarcia — każdy dekret dopisany wstecz przesunąłby salda
    już zapieczętowane."""
    conn, _, okres_2 = spolka
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.zamknij_okres(
            conn, kontekst=kontekst_testowy("zamknięcie 2028"), okres_id=okres_2
        )
    assert exc.value.kod == "ksiegi.okres_poprzedni_otwarty"


def test_rozliczenie_wyniku_przenosi_saldo_860_w_okresie_nastepnym(spolka) -> None:
    """Podział wyniku jest zdarzeniem roku NASTĘPNEGO — dzieje się pod
    datą uchwały, w okresie wtedy otwartym.

    Konto docelowe jest argumentem bez wartości domyślnej: 820 gdy
    uchwały jeszcze nie ma, 801 gdy uchwała przeznaczyła zysk na kapitał
    zapasowy. Test przechodzi wprost na 801, żeby zmierzyć obie strony
    przeniesienia."""
    conn, okres_1, okres_2 = spolka
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )

    uslugi_ksiegi.rozlicz_wynik_finansowy(
        conn,
        kontekst=kontekst_testowy("podział wyniku"),
        data_operacji=date(2028, 6, 30),
        konto_docelowe="801",
        opis="Uchwała nr 1/2028 — zysk na kapitał zapasowy",
    )

    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_2)
    assert _saldo(zestawienie, "860") == Decimal("0")
    assert _saldo(zestawienie, "801") == -_WYNIK
    zestawienie.sprawdz()


def test_rozliczenie_wyniku_odmawia_przy_saldzie_zerowym(spolka) -> None:
    """Bez zamknięcia okresu na 860 nie ma jeszcze czego przenosić, a
    dekret na zero jest wierszem bez treści."""
    conn, _, _ = spolka
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.rozlicz_wynik_finansowy(
            conn,
            kontekst=kontekst_testowy("podział wyniku"),
            data_operacji=date(2028, 6, 30),
            konto_docelowe="820",
            opis="Przedwczesny podział",
        )
    assert exc.value.kod == "ksiegi.brak_wyniku_do_rozliczenia"


def test_drugi_podzial_z_wczesniejsza_data_odmawia_przed_dekretem(spolka) -> None:
    """Przeniesienie 860 na 801 z 30.06 zdjęło 100 000 zł z 860. Drugi podział z 15.06 widzi na 860 nadal
    100 000 zł (saldo na 15.06 nie zna przeniesienia z 30.06), więc bez tej odmowy zdjęłby je drugi raz.
    Odmowa przychodzi przed dekretem: liczba dekretów i saldo 860 zostają bez zmian."""
    conn, okres_1, okres_2 = spolka
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )
    uslugi_ksiegi.rozlicz_wynik_finansowy(
        conn,
        kontekst=kontekst_testowy("podział wyniku"),
        data_operacji=date(2028, 6, 30),
        konto_docelowe="801",
        opis="Uchwała nr 1/2028 — zysk na kapitał zapasowy",
    )
    dekrety_przed = conn.execute("SELECT count(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.rozlicz_wynik_finansowy(
            conn,
            kontekst=kontekst_testowy("podział wyniku"),
            data_operacji=date(2028, 6, 15),
            konto_docelowe="820",
            opis="Uchwała nr 2/2028 — poprawiona data",
        )
    assert exc.value.kod == "ksiegi.podzial_wyniku_pozniejszy"
    assert conn.execute("SELECT count(*) FROM dekret").fetchone()[0] == dekrety_przed
    zestawienie = uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres_2)
    assert _saldo(zestawienie, "860") == Decimal("0")


def test_odmowa_podzialu_podaje_numer_w_dzienniku_i_id(spolka) -> None:
    """Przeniesienie z 30.06.2028 jest jedynym dekretem roku 2028, więc w dzienniku ma numer, a w bazie
    id, które liczy wszystkie dekrety od początku ksiąg (dekrety 2027 idą przed nim). Odmowa ma podać
    oba, bo człowiek szuka dekretu po numerze z dziennika. Przed poprawką komunikat ma samo id jako „nr”."""
    conn, okres_1, _ = spolka
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )
    uslugi_ksiegi.rozlicz_wynik_finansowy(
        conn,
        kontekst=kontekst_testowy("podział wyniku"),
        data_operacji=date(2028, 6, 30),
        konto_docelowe="801",
        opis="Uchwała nr 1/2028 — zysk na kapitał zapasowy",
    )
    dekret_id = conn.execute("SELECT id FROM dekret WHERE data_operacji = '2028-06-30'").fetchone()[0]
    nr = conn.execute(
        f"SELECT {nr_w_dzienniku_sql('d')} FROM dekret AS d WHERE d.id = ?", (dekret_id,)
    ).fetchone()[0]
    assert nr != dekret_id, "test ma sens tylko wtedy, gdy numer w dzienniku różni się od id"

    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.rozlicz_wynik_finansowy(
            conn,
            kontekst=kontekst_testowy("podział wyniku"),
            data_operacji=date(2028, 6, 15),
            konto_docelowe="820",
            opis="Uchwała nr 2/2028 — poprawiona data",
        )
    assert exc.value.kod == "ksiegi.podzial_wyniku_pozniejszy"
    assert f"dekretem nr {nr} (ID {dekret_id})" in str(exc.value)


def test_rozliczenie_odmawia_konta_spoza_820_i_801_bez_dekretu(spolka) -> None:
    """Konto podziału wyniku to 820 albo 801. Inne konto nie jest rozliczeniem wyniku, więc
    odmowa przychodzi przed jakimkolwiek dekretem, także przed sprawdzeniem salda 860."""
    conn, _, _ = spolka
    dekrety_przed = conn.execute("SELECT count(*) FROM dekret").fetchone()[0]
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.rozlicz_wynik_finansowy(
            conn,
            kontekst=kontekst_testowy("podział wyniku"),
            data_operacji=date(2028, 6, 30),
            konto_docelowe="999",
            opis="Podział na konto spoza listy",
        )
    assert exc.value.kod == "ksiegi.konto_podzialu_wyniku"
    assert conn.execute("SELECT count(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_polityka_od_dnia_zamknietego_okresu_odmawia_i_nie_rusza_pieczeci(spolka) -> None:
    """Okresy 2027 i 2028 zamknięte pod polityką otwartą od 2027. Nowa polityka od
    1.01.2028 odmawia.

    Bez tej odmowy `ustal` domknąłby otwartą politykę dniem 31.12.2027, a pieczęć
    okresu 2028 wskazuje ją po id: zamknięty rok liczyłby się inną regułą, bez śladu.
    Ręcznie: okres 2028 kończy się 31.12.2028 (>= 1.01.2028), więc jest objęty."""
    conn, okres_1, okres_2 = spolka
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2028"), okres_id=okres_2
    )
    polityka_2028 = uslugi_ksiegi.polityka_rachunkowosci(conn, na_dzien=_KONIEC_2028)
    assert polityka_2028 is not None

    with pytest.raises(ValueError, match="jest zamknięty"):
        uslugi_ksiegi.ustal_polityke_rachunkowosci(
            conn,
            kontekst=kontekst_testowy("zmiana polityki"),
            obowiazuje_od=_START_2028,
            uchwala_data=date(2027, 12, 10),
            uchwala_oznaczenie="Uchwała nr 1/2027",
            zalacznik_sprawozdania="1",
            wariant_rzis="porownawczy",
            odroczony_podatek="pominiety",
            amortyzacja_bilansowa="wlasna",
            prog_istotnosci_rmk=Decimal("500.00"),
            leasing="podatkowy",
            rachunek_przeplywow="pominiety",
        )

    historia = uslugi_ksiegi.historia_polityki(conn)
    assert [(p.id, p.obowiazuje_do) for p in historia] == [(polityka_2028.id, None)]
    assert uslugi_ksiegi.pieczec_okresu(conn, okres_2)["polityka_id"] == polityka_2028.id


def test_okres_wczesniejszy_niz_bilans_otwarcia_odmawia(spolka) -> None:
    """Fixture wpisał BO do okresu 2027. Okres 2026 otwarty PRZED nim dałby drugi BO na
    starcie: przy kapitale _KAPITAL = 5000,00 zł saldą kapitał liczyłby się jako 10000,00 zł.
    Odmowa przed INSERT-em: liczba okresów się nie zmienia."""
    conn, _, _ = spolka
    okresow_przed = conn.execute("SELECT count(*) FROM okres_obrotowy").fetchone()[0]
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy("okres 2026"),
            nazwa="2026",
            data_od=date(2026, 1, 1),
            data_do=date(2026, 12, 31),
        )
    assert exc.value.kod == "ksiegi.okres_przed_bilansem_otwarcia"
    assert conn.execute("SELECT count(*) FROM okres_obrotowy").fetchone()[0] == okresow_przed


def test_okres_wczesniejszy_niz_zamkniety_odmawia(spolka) -> None:
    """Zamknięty 2027 ma zapiecztowane salda. Okres 2026 otwarty przed nim pozwoliłby
    wpisać dekret w zamknięty rok przez wcześniejszy okres, więc odmowa."""
    conn, okres_1, _ = spolka
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy("okres 2026"),
            nazwa="2026",
            data_od=date(2026, 1, 1),
            data_do=date(2026, 12, 31),
        )
    assert exc.value.kod == "ksiegi.okres_przed_zamknietym"


def _okres_o_id(conn: sqlite3.Connection, okres_id: int):
    return next(o for o in uslugi_ksiegi.okresy(conn) if o.id == okres_id)


def test_bilans_roku_bez_zamkniecia_poprzedniego_odmawia_a_po_zamknieciu_domyka_sie(spolka) -> None:
    """Wynik 2027 to 1000,00 przychodu minus 400,00 usług = 600,00 zysku. Dopóki 2027 nie jest
    zamknięty, ten wynik stoi na kontach wynikowych, a 860 jest puste. Bilans 2028 bierze z 2027
    tylko salda bilansowe: aktywa 130 = 6230,00 i 222 = 92,00, czyli 6322,00; pasywa 800 = 5000,00,
    210 i 221 razem 722,00, czyli 5722,00. Różnica 600,00 to wynik 2027, więc program ma odmówić.
    Odmowa dotyczy też bilansu próbnego w środku 2028 roku, bo wynik poprzedni jest tak samo poza bilansem.
    Po zamknięciu 2027 wynik wchodzi na 860 jako saldo pasywów i bilans 2028 domyka się na 6322,00."""
    conn, okres_1, okres_2 = spolka

    with pytest.raises(KsiegiError) as exc:
        ksiegi_sprawozdanie.sporzadz(conn, okres=_okres_o_id(conn, okres_2))
    assert exc.value.kod == "ksiegi.poprzedni_okres_niezamkniety"
    assert "600" in str(exc.value)

    with pytest.raises(KsiegiError) as exc:
        ksiegi_sprawozdanie.sporzadz(
            conn, okres=_okres_o_id(conn, okres_2), na_dzien=date(2028, 6, 30)
        )
    assert exc.value.kod == "ksiegi.poprzedni_okres_niezamkniety"

    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )
    spr = ksiegi_sprawozdanie.sporzadz(conn, okres=_okres_o_id(conn, okres_2))
    assert spr.suma_aktywow == Decimal("6322.00")
    assert spr.suma_pasywow == Decimal("6322.00")
    assert spr.zgadza_sie


def test_pieczec_wiaze_skrot_z_trescia_kazdego_zamknietego_okresu(spolka) -> None:
    """Pieczęć zamknięcia niesie skrót zestawienia tego okresu liczony PO przeksięgowaniu, nie stałą.

    Dwa okresy zamykane kolejno: każda pieczęć równa się `hash_tresci_okresu` swojego okresu, a obie się różnią.
    Poprzednie asercje przechodziłyby przy `sha256=0`, bo porównywały tylko dwie kopie tej samej wartości
    i przedrostek."""
    conn, okres_1, okres_2 = spolka
    wynik_1 = uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2027"), okres_id=okres_1
    )
    okres_1_po = next(o for o in uslugi_ksiegi.okresy(conn) if o.id == okres_1)
    pieczec_1 = uslugi_ksiegi.pieczec_okresu(conn, okres_1)["suma_kontrolna"]
    assert pieczec_1 == wynik_1.suma_kontrolna
    assert pieczec_1.startswith(f"sha256={ksiegi_zamkniecie.hash_tresci_okresu(conn, okres_1_po)};")

    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("sprzedaż 2028"),
        data_operacji=date(2028, 2, 1),
        data_zaksiegowania=date(2028, 2, 1),
        opis="Faktura sprzedaży 1/2028",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("100.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100.00")),
        ],
    )
    wynik_2 = uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie 2028"), okres_id=okres_2
    )
    okres_2_po = next(o for o in uslugi_ksiegi.okresy(conn) if o.id == okres_2)
    pieczec_2 = uslugi_ksiegi.pieczec_okresu(conn, okres_2)["suma_kontrolna"]
    assert pieczec_2 == wynik_2.suma_kontrolna
    assert pieczec_2.startswith(f"sha256={ksiegi_zamkniecie.hash_tresci_okresu(conn, okres_2_po)};")
    assert pieczec_1 != pieczec_2
