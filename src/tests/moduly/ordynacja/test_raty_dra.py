from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import baza_raty, usluga_decyzja, usluga_raty, usluga_raty_dra
from eliczydlo.moduly.ordynacja.dane_decyzja import NosicielRat, NowaRata, Zobowiazanie67a, ZapiszDecyzje
from eliczydlo.moduly.ordynacja.dane_raty import CofnijWplateRaty, PoprawWplateRaty, WplataRaty, ZaplacRate
from eliczydlo.moduly.ordynacja.dane_raty_dra import CzescDra, CzescWplatyDra, SkladkaZRaty
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

# Przykład N11-1-10a: rata 1 050 zł z 50 zł odsetek, wpłata 30.04.2026 z podziałem 700 + 250 + 50 zł.
DZIEN_WPLATY = date(2026, 4, 30)
PODZIAL_WPLATY = (
    CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("700")),
    CzescWplatyDra(rodzaj=CzescDra.ZDROWOTNA, kwota=Decimal("250")),
    CzescWplatyDra(rodzaj=CzescDra.FP_FS, kwota=Decimal("50")),
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "raty_dra.sqlite")
    yield polaczenie
    polaczenie.close()


def _firma_zoo() -> Firma:
    cechy = Cechy(
        forma=Forma.SPOLKA_ZOO,
        ksiega=Ksiega.KSIEGI_RACHUNKOWE,
        opodatkowanie=Opodatkowanie.CIT,
        vat=StatusVat.ZWOLNIONY,
    )
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )


def _k(conn: sqlite3.Connection, dzien: date) -> Kontekst:
    # Zegar stoi w południe dnia, żeby `dzis()` w Warszawie dawał ten sam dzień.
    zegar = Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, tzinfo=UTC))
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=zegar, firma=_firma_zoo())


def _zus_dra(conn: sqlite3.Connection) -> int:
    """Decyzja ZUS DRA za 2026-03: trzy raty po 1 050 zł, w każdej 50 zł odsetek. Zwraca numer pierwszej raty."""
    k = _k(conn, date(2026, 4, 1))
    terminy = (date(2026, 4, 20), date(2026, 5, 20), date(2026, 6, 22))
    decyzja_id = usluga_decyzja.zapisz_decyzje(
        k,
        ZapiszDecyzje(
            zobowiazanie=Zobowiazanie67a.ZUS_DRA,
            okres="2026-03",
            wspolnik_id=None,
            rodzaj=RodzajUlgi.SKLADKA,
            wniosek=None,
            data_decyzji=date(2026, 4, 1),
            doreczono=None,
            kwota=Decimal("3150"),
            oplata_prolongacyjna=None,
            termin_pierwotny=date(2026, 4, 20),
            raty=tuple(
                NowaRata(nr=nr, termin_podany=termin, kwota=Decimal("1050"), w_tym_odsetki=Decimal("50"))
                for nr, termin in enumerate(terminy, start=1)
            ),
            uwagi=None,
        ),
    )
    return usluga_decyzja.raty(k, NosicielRat.DECYZJA_ORGANU, decyzja_id)[0].id


def _zaplac(conn: sqlite3.Connection, rata_id: int, kwota: str, skladki: tuple[CzescWplatyDra, ...] = ()) -> WplataRaty:
    return usluga_raty.zaplac_rate(
        _k(conn, DZIEN_WPLATY),
        ZaplacRate(rata_id=rata_id, data=DZIEN_WPLATY, kwota=Decimal(kwota), mimo_wplaty=False, skladki=skladki),
    )


def _liczba(conn: sqlite3.Connection, tabela: str) -> int:
    wynik: tuple[int] = conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()
    return wynik[0]


def test_przyjecie_skladki_z_raty_po_wplacie_z_podzialem(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)
    wplata = _zaplac(conn, rata_id, "1050", PODZIAL_WPLATY)

    wynik = usluga_raty_dra.skladki_z_rat(_k(conn, DZIEN_WPLATY), zaplacone=Okres.rok(2026), naleznosc=None)

    assert len(wynik.skladki) == 3
    zdrowotna = [skladka for skladka in wynik.skladki if skladka.rodzaj is CzescDra.ZDROWOTNA]
    assert zdrowotna == [
        SkladkaZRaty(
            wplata_id=wplata.id,
            data=DZIEN_WPLATY,
            okres_naleznosci=Okres(date(2026, 3, 1), date(2026, 3, 31)),
            rodzaj=CzescDra.ZDROWOTNA,
            kwota=Decimal("250"),
            osoba_id=None,
        )
    ]
    assert wynik.bez_podzialu == ()


def test_przyjecie_cofniecie_wplaty_oprozna_skladki(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)
    wplata = _zaplac(conn, rata_id, "1050", PODZIAL_WPLATY)
    usluga_raty.cofnij_wplate_raty(
        _k(conn, DZIEN_WPLATY), CofnijWplateRaty(wplata_id=wplata.id, powod="Pomyłka w przelewie.")
    )

    wynik = usluga_raty_dra.skladki_z_rat(_k(conn, DZIEN_WPLATY), zaplacone=None, naleznosc=None)

    assert wynik.skladki == ()
    assert wynik.bez_podzialu == ()


def test_przyjecie_wplata_bez_podzialu_to_odmowa_bez_wiersza(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)

    with pytest.raises(Odmowa) as blad:
        _zaplac(conn, rata_id, "1050")

    assert blad.value.kod == "ordynacja.podzial_skladek_wymagany"
    assert _liczba(conn, "decyzja_organu_wplata") == 0
    assert _liczba(conn, "decyzja_organu_wplata_skladka") == 0


@pytest.mark.parametrize(
    ("skladki", "pole"),
    [
        ((CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("0")),), "skladki.0.kwota"),
        (
            (
                CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("500")),
                CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("500")),
            ),
            "skladki.1.kwota",
        ),
    ],
)
def test_podzial_z_pusta_albo_powtorzona_pozycja_to_odmowa(
    conn: sqlite3.Connection, skladki: tuple[CzescWplatyDra, ...], pole: str
) -> None:
    rata_id = _zus_dra(conn)

    with pytest.raises(Odmowa) as blad:
        _zaplac(conn, rata_id, "1050", skladki)

    assert blad.value.kod == "ordynacja.podzial_skladek_pozycja"
    assert blad.value.pole == pole


def test_podzial_wiekszy_niz_wplata_to_odmowa(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)

    with pytest.raises(Odmowa) as blad:
        _zaplac(conn, rata_id, "1050", (CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("1100")),))

    assert blad.value.kod == "ordynacja.podzial_skladek_suma"


def test_podzial_dla_raty_innej_niz_zus_dra_to_odmowa(conn: sqlite3.Connection) -> None:
    k = _k(conn, date(2026, 4, 1))
    decyzja_id = usluga_decyzja.zapisz_decyzje(
        k,
        ZapiszDecyzje(
            zobowiazanie=Zobowiazanie67a.VAT,
            okres="2026-03",
            wspolnik_id=None,
            rodzaj=RodzajUlgi.PODATEK,
            wniosek=None,
            data_decyzji=date(2026, 4, 1),
            doreczono=None,
            kwota=Decimal("1000"),
            oplata_prolongacyjna=None,
            termin_pierwotny=date(2026, 4, 20),
            raty=(NowaRata(nr=1, termin_podany=date(2026, 4, 20), kwota=Decimal("1000")),),
            uwagi=None,
        ),
    )
    rata_id = usluga_decyzja.raty(k, NosicielRat.DECYZJA_ORGANU, decyzja_id)[0].id

    with pytest.raises(Odmowa) as blad:
        _zaplac(conn, rata_id, "1000", (CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("1000")),))

    assert blad.value.kod == "ordynacja.podzial_skladek_nie_dra"


def test_wplata_bez_czesci_naleznosci_nie_przyjmuje_podzialu(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)
    _zaplac(conn, rata_id, "1050", PODZIAL_WPLATY)
    # Należność raty 1 000 zł jest już w cało zapłacona, więc kolejne 50 zł to same odsetki.
    assert usluga_raty_dra.naleznosc_wplaty(_k(conn, DZIEN_WPLATY), rata_id, Decimal("50")) == Decimal("0")

    with pytest.raises(Odmowa) as blad:
        _zaplac(conn, rata_id, "50", (CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("50")),))
    assert blad.value.kod == "ordynacja.podzial_skladek_suma"

    wplata = _zaplac(conn, rata_id, "50")
    assert wplata.uwaga is None


def test_naleznosc_wplaty_przed_pierwsza_wplata(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)

    # 525 zł z raty 1 050 zł to połowa raty, a należność raty bez odsetek to 1 000 zł: połowa z 1 000 zł to 500 zł.
    wynik = usluga_raty_dra.naleznosc_wplaty(_k(conn, DZIEN_WPLATY), rata_id, Decimal("525"))

    assert wynik == Decimal("500")


def test_suma_rozna_od_czesci_naleznosci_zapisana_z_uwaga(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)

    wplata = _zaplac(conn, rata_id, "1050", (CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("900")),))

    assert wplata.uwaga is not None
    assert "Z decyzji wynika" in wplata.uwaga
    assert wplata.uwaga.endswith("Sprawdź podział na koncie w ZUS.")


def test_poprawa_wplaty_zastepuje_podzial(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)
    wplata = _zaplac(conn, rata_id, "1050", PODZIAL_WPLATY)
    nowy_podzial = (
        CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("800")),
        CzescWplatyDra(rodzaj=CzescDra.ZDROWOTNA, kwota=Decimal("200")),
    )

    poprawka_id = usluga_raty.popraw_wplate_raty(
        _k(conn, DZIEN_WPLATY),
        PoprawWplateRaty(
            wplata_id=wplata.id,
            data=DZIEN_WPLATY,
            kwota=Decimal("1050"),
            powod="Zły podział.",
            skladki=nowy_podzial,
        ),
    )

    wynik = usluga_raty_dra.skladki_z_rat(_k(conn, DZIEN_WPLATY), zaplacone=None, naleznosc=None)
    wiersze = sorted((skladka.rodzaj.value, skladka.kwota, skladka.wplata_id) for skladka in wynik.skladki)
    assert wiersze == [("spoleczne", Decimal("800"), poprawka_id), ("zdrowotna", Decimal("200"), poprawka_id)]


def test_skladki_z_rat_filtruja_po_dniu_wplaty_i_miesiacu_naleznosci(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)
    _zaplac(conn, rata_id, "1050", PODZIAL_WPLATY)
    k = _k(conn, DZIEN_WPLATY)

    assert usluga_raty_dra.skladki_z_rat(k, zaplacone=Okres.miesiac(2026, 5), naleznosc=None).skladki == ()
    assert usluga_raty_dra.skladki_z_rat(k, zaplacone=None, naleznosc=Okres.miesiac(2026, 4)).skladki == ()
    assert len(usluga_raty_dra.skladki_z_rat(k, zaplacone=None, naleznosc=Okres.miesiac(2026, 3)).skladki) == 3


def test_wplata_sprzed_podzialu_trafia_do_bez_podzialu(conn: sqlite3.Connection) -> None:
    rata_id = _zus_dra(conn)
    # Wpłata bez wierszy podziału została zapisana przed tą zmianą, więc zapis przez usługę jej nie tworzy.
    with transakcja(conn):
        wplata_id = baza_raty.dodaj_wplate(
            conn, rata_id, DZIEN_WPLATY, Decimal("1050"), datetime(2026, 4, 30, 12, tzinfo=UTC)
        )

    wynik = usluga_raty_dra.skladki_z_rat(_k(conn, DZIEN_WPLATY), zaplacone=None, naleznosc=None)

    assert wynik.skladki == ()
    assert [wplata.id for wplata in wynik.bez_podzialu] == [wplata_id]
