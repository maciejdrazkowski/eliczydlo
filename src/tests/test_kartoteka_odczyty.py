"""Funkcje odczytu dołożone razem z migracją 0026:

* `kpir.kst.nazwa_grupy` — rozwinięcie symbolu KŚT do nazwy grupy,
* `dokumenty.model.po_encji` — dokumenty powiązane z encją,
* `core.dziennik.wpisy_encji` — historia JEDNEGO obiektu,
* `kpir.srodki_trwale.karta_skladnika` — pełna karta składnika majątku.

Wszystko na `tmp_path`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db, dziennik
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.kpir import kst, srodki_trwale


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _przyjmij(conn, nazwa: str = "Samochód dostawczy", kst_symbol: str = "741-2") -> int:
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa,
        kst_symbol,
        date(2026, 2, 15),
        Decimal("120000.00"),
        Decimal("0.20"),
        rodzaj_skladnika="srodek_trwaly",
        data_nabycia=date(2026, 2, 10),
        sposob_nabycia="F",
        dokument_przyjecia="OT/2026/001",
    )


# --- słownik KŚT ---------------------------------------------------------


@pytest.mark.parametrize(
    ("symbol", "oczekiwana"),
    [
        ("741-2", "Środki transportu"),
        ("741", "Środki transportu"),
        ("7", "Środki transportu"),
        ("0", "Grunty"),
        ("491", "Maszyny, urządzenia i aparaty ogólnego zastosowania"),
        ("9", "Inwentarz żywy"),
    ],
)
def test_nazwa_grupy_czyta_pierwszy_znak_symbolu(symbol, oczekiwana):
    assert kst.nazwa_grupy(symbol) == oczekiwana


@pytest.mark.parametrize("symbol", ["", "   ", "WNiP", "-741"])
def test_nazwa_grupy_odmawia_zamiast_zgadywac(symbol):
    """Wartość niematerialna i prawna KŚT-u nie ma. `None` znaczy „nie
    wiem", a ekran pokazuje wtedy brak — nie „Środki transportu"
    postawione przy licencji na oprogramowanie."""
    assert kst.nazwa_grupy(symbol) is None


def test_nazwa_grupy_nie_obcina_dlugich_nazw_z_rozporzadzenia():
    assert kst.nazwa_grupy("1").startswith("Budynki i lokale")
    assert "spółdzielcze własnościowe prawo do lokalu mieszkalnego" in kst.nazwa_grupy("1")


# --- dokumenty powiązane z encją -----------------------------------------


def _dokument(conn, sciezka: str, **wiazanie) -> int:
    return dokumenty_model.zapisz_dokument(
        conn, rodzaj="inny", sciezka=sciezka, zrodlo="recznie", **wiazanie
    )


def test_po_encji_zwraca_tylko_dokumenty_tej_encji(conn):
    srodek_id = _przyjmij(conn)
    a = _dokument(conn, "ot.pdf", encja_typ="srodek_trwaly", encja_id=srodek_id)
    b = _dokument(conn, "polisa.pdf", encja_typ="srodek_trwaly", encja_id=srodek_id)
    _dokument(conn, "obcy.pdf", encja_typ="srodek_trwaly", encja_id=srodek_id + 999)
    _dokument(conn, "lezacy.pdf")
    conn.commit()

    wynik = dokumenty_model.po_encji(
        conn, encja_typ="srodek_trwaly", encja_id=srodek_id
    )

    assert [d.id for d in wynik] == [a, b]


def test_po_encji_pokazuje_takze_zastapione_wersje(conn):
    """Inaczej niż `niezaksiegowane`: pytanie brzmi „co stoi za tym
    wpisem", a stoi za nim również dokument, po którym przyszła korekta."""
    srodek_id = _przyjmij(conn)
    pierwotny = _dokument(conn, "ot.pdf", encja_typ="srodek_trwaly", encja_id=srodek_id)
    korekta = dokumenty_model.zapisz_dokument(
        conn,
        rodzaj="inny",
        sciezka="ot-korekta.pdf",
        zrodlo="recznie",
        wersja=2,
        poprzednia_wersja_id=pierwotny,
        encja_typ="srodek_trwaly",
        encja_id=srodek_id,
    )
    conn.commit()

    wynik = dokumenty_model.po_encji(
        conn, encja_typ="srodek_trwaly", encja_id=srodek_id
    )
    assert [d.id for d in wynik] == [pierwotny, korekta]


def test_po_encji_bez_powiazan_zwraca_pusto(conn):
    assert dokumenty_model.po_encji(conn, encja_typ="srodek_trwaly", encja_id=1) == []


# --- historia jednego obiektu --------------------------------------------


def test_wpisy_encji_zawezaja_do_jednego_skladnika(conn):
    pierwszy = _przyjmij(conn, "Samochód")
    drugi = _przyjmij(conn, "Laptop", "491")
    srodki_trwale.uzupelnij_dane_jpk_st(conn, pierwszy, dokument_przyjecia="OT/2026/007")

    wszystkie = dziennik.wpisy(conn, "srodek_trwaly")
    jednego = dziennik.wpisy_encji(conn, encja="srodek_trwaly", encja_id=pierwszy)

    assert len(wszystkie) == 3
    assert [w["operacja"] for w in jednego] == [
        "przyjecie_srodka_trwalego",
        "uzupelnienie_danych_jpk_st",
    ]
    assert {w["encja_id"] for w in jednego} == {pierwszy}
    assert len(dziennik.wpisy_encji(conn, encja="srodek_trwaly", encja_id=drugi)) == 1


def test_wpisy_encji_pomijaja_zdarzenia_bez_identyfikatora(conn):
    """`encja_id IS NULL` znaczy „nie wiadomo, którego obiektu dotyczy" —
    a to nie jest to samo co „dotyczy tego"."""
    srodek_id = _przyjmij(conn)
    dziennik.zapisz(conn, "backup_zrzut", "srodek_trwaly", dane_po={"plik": "x.db"})
    conn.commit()

    jednego = dziennik.wpisy_encji(conn, encja="srodek_trwaly", encja_id=srodek_id)

    assert [w["operacja"] for w in jednego] == ["przyjecie_srodka_trwalego"]
    assert len(dziennik.wpisy(conn, "srodek_trwaly")) == 2


# --- karta składnika majątku ---------------------------------------------


def test_karta_skladnika_zbiera_dane_kartotekowe_dokumenty_i_historie(conn):
    srodek_id = _przyjmij(conn)
    conn.execute(
        """
        UPDATE srodek_trwaly SET
            numer_inwentarzowy = 'ST/2026/001',
            opis = 'Furgon do rozwożenia części',
            lokalizacja = 'Warszawa, ul. Konstruktorska 12',
            miejsce_uzytkowania = 'Garaż nr 3',
            osoba_odpowiedzialna = 'Anna Malinowska',
            stan_techniczny = 'dobry',
            numer_rejestracyjny = 'WX 12345',
            numer_vin = 'WBA12345678901234'
        WHERE id = ?
        """,
        (srodek_id,),
    )
    dokument_id = _dokument(
        conn, "ot.pdf", encja_typ="srodek_trwaly", encja_id=srodek_id
    )
    conn.commit()

    karta = srodki_trwale.karta_skladnika(conn, srodek_id)

    assert karta.srodek_trwaly_id == srodek_id
    assert karta.numer_inwentarzowy == "ST/2026/001"
    assert karta.status == "aktywny"
    assert karta.lokalizacja == "Warszawa, ul. Konstruktorska 12"
    assert karta.osoba_odpowiedzialna == "Anna Malinowska"
    assert karta.numer_vin == "WBA12345678901234"
    assert karta.data_nabycia == "2026-02-10"
    assert karta.dokument_przyjecia == "OT/2026/001"
    assert karta.sposob_nabycia == "F"
    assert karta.kst == "741-2"
    assert karta.kst_nazwa_grupy == "Środki transportu"
    # 120 000 * 20% / 12 = 2000,00 zł; 120 000 / 2000 = 60 rat.
    assert karta.odpis_miesieczny_tekst == "2000.00"
    assert karta.okres_amortyzacji_rat == 60
    assert karta.stawka_amortyzacji_roczna_tekst == "20%"
    # Przyjęcie 15.02.2026 -> pierwszy odpis dopiero za marzec
    # (art. 22h ust. 1 pkt 1), sześćdziesiąta rata za luty 2031.
    assert karta.miesiac_pierwszego_odpisu == "2026-03"
    assert karta.miesiac_ostatniego_odpisu == "2031-02"
    assert [d.id for d in karta.dokumenty_powiazane] == [dokument_id]
    assert [w["operacja"] for w in karta.historia] == ["przyjecie_srodka_trwalego"]


def test_karta_skladnika_pokazuje_braki_jako_brak_a_nie_wartosc_zastepcza(conn):
    """Składnik przyjęty bez danych kartotekowych ma je puste — i karta
    ma to powiedzieć wprost, a nie podstawić napis."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "491", date(2026, 3, 1), Decimal("6000.00"), Decimal("0.30")
    )

    karta = srodki_trwale.karta_skladnika(conn, srodek_id)

    assert karta.numer_inwentarzowy is None
    assert karta.opis is None
    assert karta.lokalizacja is None
    assert karta.osoba_odpowiedzialna is None
    assert karta.numer_vin is None
    assert karta.data_nabycia is None
    assert karta.sposob_nabycia is None
    assert karta.dokumenty_powiazane == ()


def test_karta_skladnika_po_zbyciu_ma_status_zbyty_i_uciety_plan(conn):
    srodek_id = _przyjmij(conn)
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = '2026-08-20', przyczyna_zbycia = 'S' "
        "WHERE id = ?",
        (srodek_id,),
    )
    conn.commit()

    karta = srodki_trwale.karta_skladnika(conn, srodek_id)

    assert karta.status == "zbyty"
    # Miesiąc zbycia ma jeszcze pełną ratę, następny już żadnej.
    assert karta.miesiac_ostatniego_odpisu == "2026-08"


def test_karta_skladnika_odmawia_dla_nieistniejacego_id(conn):
    with pytest.raises(ValueError):
        srodki_trwale.karta_skladnika(conn, 4242)


def test_karta_pokazuje_odpisy_sprzed_programu_osobno_od_rat_planu(conn):
    """Uwaga 5 z recenzji 360: karta nie mówiła o odpisach sprzed programu, a liczba rat wyglądała jak cały okres.
    Ręcznie: odpisy sprzed programu 1 800 zł (9 × 200 zł) do 2025-12. Karta podaje kwotę 1800.00 i miesiąc 2025-12
    osobno. Liczba rat to tylko plan w programie, więc odpisy sprzed programu w niej nie są, a ich miesiące nie wchodzą
    do planu (plan zaczyna się od 2026-01)."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "487", date(2025, 3, 10), Decimal("12000"), Decimal("0.20"),
        odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
    )

    karta = srodki_trwale.karta_skladnika(conn, srodek_id)

    assert karta.odpisy_przed_programem_tekst == "1800.00"
    assert karta.odpisy_przed_programem_do == "2025-12"
    assert karta.miesiac_pierwszego_odpisu == "2025-04"
    assert karta.miesiac_ostatniego_odpisu is not None
    assert karta.miesiac_ostatniego_odpisu > "2025-12"


def test_karta_bez_odpisow_sprzed_programu_ma_brak_zamiast_zera(conn):
    """Składnik bez odpisów sprzed programu: pola są `None`, a nie `"0.00"`, bo 0 udawałoby odpisy, których nie było."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "487", date(2025, 3, 10), Decimal("12000"), Decimal("0.20"),
    )

    karta = srodki_trwale.karta_skladnika(conn, srodek_id)

    assert karta.odpisy_przed_programem_tekst is None
    assert karta.odpisy_przed_programem_do is None
