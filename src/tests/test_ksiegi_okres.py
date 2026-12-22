"""Okres obrotowy jest PARĄ DAT, a nie rokiem jako liczbą.

Test broni jednej konsekwencji, która kosztuje migrację, jeżeli ktoś ją
kiedyś „uprości”: model przyjmuje okres dłuższy niż dwanaście miesięcy (pierwszy rok
obrotowy spółki rozpoczętej w drugiej połowie roku wolno połączyć z rokiem następnym,
a likwidacja zakłada okres wprost). Odmowa okresu ponad 23 miesięcy leży w usłudze,
która jest wejściem użytkownika.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.ksiegi import model
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_okres_dluzszy_niz_rok_przechodzi(conn: sqlite3.Connection):
    """Pierwszy okres spółki: 14.07.2026 – 31.12.2027, czyli 536 dni."""
    okres_id = model.otworz_okres(
        conn,
        nazwa="pierwszy (14.07.2026–31.12.2027)",
        data_od=date(2026, 7, 14),
        data_do=date(2027, 12, 31),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 7, 14))
    okres = model.okres_dla_daty(conn, date(2027, 6, 1))
    assert okres is not None
    assert okres.id == okres_id
    assert (okres.data_do - okres.data_od).days + 1 == 536


def test_okres_nie_moze_konczyc_sie_przed_poczatkiem(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        model.otworz_okres(
            conn, nazwa="wsteczny", data_od=date(2027, 5, 1), data_do=date(2027, 1, 1)
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 5, 1))
    assert model.okresy(conn) == []


def test_dwa_okresy_nie_moga_nachodzic(conn: sqlite3.Connection):
    """Dwa okresy obowiązujące tego samego dnia znaczą dwa różne bilanse
    za ten sam dzień — odmawia wyzwalacz, nie kod."""
    model.otworz_okres(
        conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    with pytest.raises(KsiegiError, match="nachodzi"):
        model.otworz_okres(
            conn, nazwa="2027b", data_od=date(2027, 12, 31), data_do=date(2028, 6, 30)
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 12, 31))
    assert [o.nazwa for o in model.okresy(conn)] == ["2027"]


def test_okresy_stykajace_sie_dzien_po_dniu_przechodza(conn: sqlite3.Connection):
    """Granica jest WŁĄCZNA po obu stronach, więc 31.12 i 1.01 to jeszcze
    nie nachodzenie — gdyby było, żaden kolejny rok obrotowy by nie
    wszedł."""
    model.otworz_okres(
        conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    model.otworz_okres(
        conn, nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2028, 1, 1))
    assert [o.nazwa for o in model.okresy(conn)] == ["2027", "2028"]


def test_brak_okresu_dla_daty_konczy_sie_odmowa_a_nie_domyslnym_rokiem(
    conn: sqlite3.Connection,
):
    """zasada programu: brak okresu to odmowa, nie okres policzony z daty.

    Gdyby program dobudował okres „rok kalendarzowy tej daty", odebrałby
    właścicielowi decyzję, której nie da się cofnąć bez przeliczenia
    sprawozdania."""
    with pytest.raises(KsiegiError) as exc:
        model.wymagaj_okres_otwarty(conn, date(2027, 3, 1))
    assert exc.value.kod == "ksiegi.okres_nieznany"


def test_zamkniety_okres_nie_przyjmuje_ksiegowan(conn: sqlite3.Connection):
    model.otworz_okres(
        conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety'")
    with pytest.raises(KsiegiError) as exc:
        model.wymagaj_okres_otwarty(conn, date(2027, 3, 1))
    assert exc.value.kod == "ksiegi.okres_zamkniety"


def test_uslugi_odmawia_okresu_dluzszego_niz_23_miesiace(conn: sqlite3.Connection):
    """Literówka w roku: 1.01.2026–31.12.2028 to (2028−2026)·12 + 12 − 1 + 1 = 36 miesięcy. Odmowa przed zapisem."""
    oznacz_podmiot(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="literówka",
            data_od=date(2026, 1, 1), data_do=date(2028, 12, 31),
        )
    assert blad.value.kod == "ksiegi.okres_za_dlugi"
    assert model.okresy(conn) == []


def test_uslugi_przyjmuje_23_miesiace_a_24_odmawia(conn: sqlite3.Connection):
    """1.01.2026–30.11.2027: (2027−2026)·12 + 11 − 1 + 1 = 23 miesiące, przechodzi.
    1.01.2028–31.12.2029: (2029−2028)·12 + 12 − 1 + 1 = 24 miesiące, odmowa przed zapisem."""
    oznacz_podmiot(conn)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="23 miesiące",
        data_od=date(2026, 1, 1), data_do=date(2027, 11, 30), podstawa="pierwszy okres spolki od 1.07.2026",
    )
    assert model.okres_po_id(conn, okres_id).data_do == date(2027, 11, 30)
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="24 miesiące",
            data_od=date(2028, 1, 1), data_do=date(2029, 12, 31),
        )
    assert blad.value.kod == "ksiegi.okres_za_dlugi"
    assert [o.nazwa for o in model.okresy(conn)] == ["23 miesiące"]


def test_okres_ponad_12_miesiecy_bez_podstawy_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """1.01.2026–31.01.2027: (2027−2026)·12 + 1 − 1 + 1 = 13 miesięcy, czyli więcej niż 12. Podstawa z samych
    spacji to brak podstawy. Program nie sprawdza warunku z art. 3 ust. 1 pkt 9 UoR, więc odmowa przed zapisem."""
    oznacz_podmiot(conn)
    for podstawa in (None, "   "):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_ksiegi.otworz_okres_obrotowy(
                conn, kontekst=kontekst_testowy("okres"), nazwa="13 miesięcy",
                data_od=date(2026, 1, 1), data_do=date(2027, 1, 31), podstawa=podstawa,
            )
        assert blad.value.kod == "ksiegi.okres_dlugi_bez_podstawy"
    assert model.okresy(conn) == []


def test_okres_13_miesiecy_z_podstawa_zapisuje_ja_w_dzienniku(conn: sqlite3.Connection):
    """Ta sama para dat z podstawą: 13 miesięcy przechodzi, a podstawa (bez spacji na brzegach) zostaje
    w dzienniku otwarcia okresu jako deklaracja człowieka."""
    oznacz_podmiot(conn)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="13 miesięcy",
        data_od=date(2026, 1, 1), data_do=date(2027, 1, 31), podstawa="  pierwszy okres spolki od 1.07.2026  ",
    )
    assert model.okres_po_id(conn, okres_id).data_do == date(2027, 1, 31)
    (wpis,) = [
        w for w in core_dziennik.wpisy_encji(conn, encja="okres_obrotowy", encja_id=okres_id)
        if w["operacja"] == "otwarcie_okresu_obrotowego"
    ]
    assert '"podstawa_dluzszego_okresu": "pierwszy okres spolki od 1.07.2026"' in wpis["dane_po"]


def test_nazwa_zajeta_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """Ta sama nazwa na nienachodzącym okresie: odmowa domenowa (KsiegiError), a nie surowy IntegrityError
    z UNIQUE. Bez poprawki ten test dostaje sqlite3.IntegrityError, czyli jest czerwony."""
    model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    with pytest.raises(KsiegiError, match="już istnieje"):
        model.otworz_okres(conn, nazwa="2027", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31))
    assert [o.nazwa for o in model.okresy(conn)] == ["2027"]


def test_okres_konczacy_sie_w_polowie_miesiaca_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """Koniec 30.12.2027 zostawia 31.12 poza okresami. Program przyjmuje tylko koniec ostatniego dnia miesiąca.
    Ręcznie: grudzień ma 31 dni, więc 30.12 odpada. Bez poprawki okres był przyjęty: test czerwony."""
    oznacz_podmiot(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="2027",
            data_od=date(2027, 1, 1), data_do=date(2027, 12, 30),
        )
    assert blad.value.kod == "ksiegi.okres_nie_konczy_miesiaca"
    # Komunikat wskazuje istniejącą drogę na koniec w środku miesiąca (likwidacja), a nie tylko odmawia.
    assert "ksiegi likwidacja otworz" in str(blad.value)
    assert model.okresy(conn) == []


def test_luka_miedzy_okresami_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """Okres 2026 kończy się 31.12.2026, następny zaczyna się 2.01.2027: dzień 1.01.2027 wypada z okresów.
    Bez poprawki drugi okres przechodzi i test jest czerwony."""
    oznacz_podmiot(conn)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2026",
        data_od=date(2026, 1, 1), data_do=date(2026, 12, 31),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="2027",
            data_od=date(2027, 1, 2), data_do=date(2027, 12, 31),
        )
    assert blad.value.kod == "ksiegi.okres_luka"
    assert [o.nazwa for o in model.okresy(conn)] == ["2026"]


def test_dlugi_okres_bez_zmiany_roku_odmawia_nawet_z_podstawa(conn: sqlite3.Connection):
    """Okres 1.01.2027–31.01.2028 to 13 miesięcy po istniejącym 2026. Podstawa nie zastępuje warunku z
    art. 3 ust. 1 pkt 9 UoR: dłuższy okres wolno tylko jako pierwszy po zmianie roku albo pierwszy okres spółki.
    Bez poprawki okres przechodzi: test czerwony."""
    oznacz_podmiot(conn)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2026",
        data_od=date(2026, 1, 1), data_do=date(2026, 12, 31),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="dlugi",
            data_od=date(2027, 1, 1), data_do=date(2028, 1, 31), podstawa="pierwszy okres spolki",
        )
    assert blad.value.kod == "ksiegi.okres_dlugi_bez_zmiany_roku"
    assert [o.nazwa for o in model.okresy(conn)] == ["2026"]


def test_dlugi_okres_przechodzi_gdy_przed_nim_nie_ma_okresu_mimo_pozniejszego(conn: sqlite3.Connection):
    """Okres 2028 leży PO pierwszym okresie spółki 1.07.2026–31.12.2027. Warunek długiego okresu patrzy na
    okres poprzedzający (tu go nie ma), a nie na jakikolwiek, więc 18 miesięcy z podstawą przechodzi.
    Ręcznie: 1.07.2026–31.12.2027 to 18 pełnych miesięcy. Bez poprawki (warunek na `okresy`) test jest czerwony."""
    oznacz_podmiot(conn)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="2028",
        data_od=date(2028, 1, 1), data_do=date(2028, 12, 31),
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="pierwszy",
        data_od=date(2026, 7, 1), data_do=date(2027, 12, 31), podstawa="pierwszy okres spółki od 1.07.2026",
    )
    assert sorted((o.data_od, o.data_do) for o in model.okresy(conn)) == [
        (date(2026, 7, 1), date(2027, 12, 31)),
        (date(2028, 1, 1), date(2028, 12, 31)),
    ]
