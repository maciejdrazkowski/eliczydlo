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
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import dziennik, osoba, plan_kont
from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.ksiegi import model
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot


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
    """1.01.2026–30.11.2027: (2027−2026)·12 + 11 − 1 + 1 = 23 miesiące, przechodzi, bo to pierwszy okres po zmianie
    roku obrotowego (flaga, art. 8 ust. 3 CIT). Bez flagi okres z początkiem 1.01 nie jest z drugiej połowy roku.
    1.01.2028–31.12.2029: (2029−2028)·12 + 12 − 1 + 1 = 24 miesiące, odmowa przed zapisem."""
    oznacz_podmiot(conn)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="23 miesiące",
        data_od=date(2026, 1, 1), data_do=date(2027, 11, 30), podstawa="pierwszy okres spolki od 1.07.2026",
        pierwszy_po_zmianie_roku=True,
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


def test_okres_18_miesiecy_z_podstawa_zapisuje_ja_w_dzienniku(conn: sqlite3.Connection):
    """1.07.2026–31.12.2027: 18 miesięcy (6 w 2026 i 12 w 2027), pierwszy okres spółki z początkiem w drugiej połowie
    roku, kończy się z końcem roku następnego, więc przechodzi z podstawą (bez spacji na brzegach), która zostaje w dzienniku
    otwarcia okresu jako deklaracja człowieka."""
    oznacz_podmiot(conn)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="18 miesięcy",
        data_od=date(2026, 7, 1), data_do=date(2027, 12, 31), podstawa="  pierwszy okres spolki od 1.07.2026  ",
    )
    assert model.okres_po_id(conn, okres_id).data_do == date(2027, 12, 31)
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


def test_pierwszy_okres_dluzszy_niz_12_miesiecy_musi_konczyc_sie_z_koncem_nastepnego_roku(conn: sqlite3.Connection):
    """1.07.2026–31.07.2027: 13 pełnych miesięcy. 1.07.2026–15.12.2027: 17 pełnych miesięcy i 15 dni. Oba okresy trwają
    ponad 12 miesięcy i kończą się przed 31.12.2027, więc nie łączą się z rokiem następnym: odmowa przed zapisem, mimo podstawy."""
    oznacz_podmiot(conn)
    for koniec in (date(2027, 7, 31), date(2027, 12, 15)):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_ksiegi.otworz_okres_obrotowy(
                conn, kontekst=kontekst_testowy("okres"), nazwa="za krótki",
                data_od=date(2026, 7, 1), data_do=koniec, podstawa="pierwszy okres spolki od 1.07.2026",
            )
        assert blad.value.kod == "ksiegi.okres_dlugi_nie_pierwszy_od_polowy_roku"
    assert model.okresy(conn) == []


def test_okres_konczacy_sie_w_polowie_miesiaca_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """1.01.2026–15.06.2026: 5 miesięcy i 15 dni, czyli krótszy niż 12, więc długość go nie zatrzyma. Rok obrotowy to
    pełne miesiące, więc koniec ma wypaść na ostatni dzień miesiąca (30.06.2026): odmowa przed zapisem."""
    oznacz_podmiot(conn)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="do połowy czerwca",
            data_od=date(2026, 1, 1), data_do=date(2026, 6, 15),
        )
    assert blad.value.kod == "ksiegi.okres_koniec_nie_na_koncu_miesiaca"
    assert model.okresy(conn) == []


def test_koniec_w_polowie_miesiaca_przechodzi_tylko_przy_znanym_zamknieciu(conn: sqlite3.Connection):
    """Przykład z recenzji: 1.01.2027–15.06.2028 odmawia. Ten sam koniec przechodzi, gdy otwarcie likwidacji zna dzień
    zamknięcia ksiąg (`zamkniecie_znane`), bo wtedy rok liczy się od tego dnia."""
    oznacz_podmiot(conn)
    with pytest.raises(KsiegiError) as blad:
        model.otworz_okres(conn, nazwa="1.01.2027-15.06.2028", data_od=date(2027, 1, 1), data_do=date(2028, 6, 15))
    assert blad.value.kod == "ksiegi.okres_koniec_nie_na_koncu_miesiaca"
    assert model.okresy(conn) == []
    okres_id = model.otworz_okres(
        conn, nazwa="do likwidacji", data_od=date(2027, 1, 1), data_do=date(2028, 6, 15), zamkniecie_znane=True
    )
    assert model.okres_po_id(conn, okres_id).data_do == date(2028, 6, 15)


def test_pierwszy_okres_dluzszy_niz_rok_przed_druga_polowa_roku_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """1.03.2026–31.12.2027: (2027−2026)·12 + 12 − 3 + 1 = 22 miesiące, start w marcu. Rok obrotowy od 1.01, druga
    połowa od 1.07.2026, więc pierwszy okres nie może trwać dłużej niż rok. Odmowa przed zapisem, mimo podstawy."""
    oznacz_podmiot(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="22 miesiące",
            data_od=date(2026, 3, 1), data_do=date(2027, 12, 31), podstawa="pierwszy okres spółki od 1.03.2026",
        )
    assert blad.value.kod == "ksiegi.okres_dlugi_nie_pierwszy_od_polowy_roku"
    assert model.okresy(conn) == []


def test_dluzszy_okres_po_wczesniejszym_okresie_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """Pierwszy okres 1.01.2026–30.06.2026 (6 miesięcy), potem 1.07.2026–31.12.2027: (2027−2026)·12 + 12 − 7 + 1 = 18
    miesięcy, start w drugiej połowie roku. Okres nie jest pierwszy, więc 18 miesięcy bez zmiany roku odmawia."""
    oznacz_podmiot(conn)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="pierwszy",
        data_od=date(2026, 1, 1), data_do=date(2026, 6, 30),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="18 miesięcy",
            data_od=date(2026, 7, 1), data_do=date(2027, 12, 31), podstawa="drugi okres bez zmiany roku",
        )
    assert blad.value.kod == "ksiegi.okres_dlugi_nie_pierwszy_od_polowy_roku"
    assert [o.nazwa for o in model.okresy(conn)] == ["pierwszy"]


# --- poprawa i usunięcie okresu bez dekretów i powiązań ---


def test_poprawa_literowki_w_roku_zostawia_stan_przed_i_po_w_dzienniku(conn: sqlite3.Connection):
    """Literówka 2082 zamiast 2028: 1.01.2028–31.12.2082 to 660 miesięcy, model go założył (bez limitu),
    a usługa poprawy przyjmuje 12 miesięcy: 1.01.2028–31.12.2028 bez podstawy. Dziennik ma oba stany."""
    oznacz_podmiot(conn)
    okres_id = model.otworz_okres(
        conn, nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2082, 12, 31)
    )
    uslugi_ksiegi.popraw_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), okres_id=okres_id,
        nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31),
    )
    assert model.okres_po_id(conn, okres_id).data_do == date(2028, 12, 31)
    (wpis,) = [
        w for w in core_dziennik.wpisy_encji(conn, encja="okres_obrotowy", encja_id=okres_id)
        if w["operacja"] == "poprawa_okresu_obrotowego"
    ]
    assert '"data_do": "2082-12-31"' in wpis["dane_przed"]
    assert '"data_do": "2028-12-31"' in wpis["dane_po"]


def test_popraw_odmawia_okresu_dluzszego_niz_23_miesiace_bez_zapisu(conn: sqlite3.Connection):
    """1.01.2026–31.12.2028 to (2028−2026)·12 + 12 − 1 + 1 = 36 miesięcy: odmowa przed zapisem, okres bez zmian."""
    oznacz_podmiot(conn)
    okres_id = model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), okres_id=okres_id,
            nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2028, 12, 31),
        )
    assert blad.value.kod == "ksiegi.okres_za_dlugi"
    assert model.okres_po_id(conn, okres_id).data_do == date(2026, 12, 31)


def test_popraw_i_usun_odmawiaja_okresu_z_dekretami(conn: sqlite3.Connection):
    """Dekret na 100/700 wiąże okres: poprawa i usunięcie odmawiają, a okres zostaje z tym samym wierszem."""
    model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    plan_kont.zasiej_plan_kont(conn, obowiazuje_od=date(2027, 1, 1))
    okres_id = model.okres_dla_daty(conn, date(2027, 3, 1)).id
    dziennik.zaksieguj(
        conn,
        data_operacji=date(2027, 3, 1),
        data_zaksiegowania=date(2027, 3, 1),
        opis="wpłata",
        pozycje=[
            dziennik.PozycjaDekretu("100", "Wn", Decimal("100.00")),
            dziennik.PozycjaDekretu("700", "Ma", Decimal("100.00")),
        ],
    )
    with pytest.raises(KsiegiError) as poprawa:
        model.popraw_okres(
            conn, okres_id, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 6, 30),
            pierwszy_po_zmianie_roku=False, poczatek_roku_obrotowego=None,
            podstawa_zamkniecia=None,
        )
    assert poprawa.value.kod == "ksiegi.okres_ma_powiazania"
    assert "dekret (1)" in str(poprawa.value)
    with pytest.raises(KsiegiError) as usuniecie:
        model.usun_okres(conn, okres_id)
    assert usuniecie.value.kod == "ksiegi.okres_ma_powiazania"
    assert model.okres_po_id(conn, okres_id).data_do == date(2027, 12, 31)


def test_popraw_odmawia_zmiany_zostawiajacej_dziure_przy_sasiedzie(conn: sqlite3.Connection):
    """2026 i 2027 stykają się. Przesunięcie początku 2027 na 5.01 zostawia 1–4.01.2027 bez okresu."""
    model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    okres_2027 = model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    with pytest.raises(KsiegiError) as blad:
        model.popraw_okres(
            conn, okres_2027, nazwa="2027", data_od=date(2027, 1, 5), data_do=date(2027, 12, 31),
            pierwszy_po_zmianie_roku=False, poczatek_roku_obrotowego=None,
            podstawa_zamkniecia=None,
        )
    assert blad.value.kod == "ksiegi.okres_dziura"
    assert model.okres_po_id(conn, okres_2027).data_od == date(2027, 1, 1)


def test_popraw_odmawia_nachodzenia_na_sasiedni_okres(conn: sqlite3.Connection):
    model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    okres_2026 = model.okres_dla_daty(conn, date(2026, 6, 1)).id
    with pytest.raises(KsiegiError) as blad:
        model.popraw_okres(
            conn, okres_2026, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2027, 6, 30),
            pierwszy_po_zmianie_roku=False, poczatek_roku_obrotowego=None,
            podstawa_zamkniecia=None,
        )
    assert blad.value.kod == "ksiegi.okres_nachodzi"


def test_zamkniety_okres_nie_do_poprawy_ani_usuniecia(conn: sqlite3.Connection):
    model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    okres_id = model.okres_dla_daty(conn, date(2027, 3, 1)).id
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety'")
    with pytest.raises(KsiegiError) as poprawa:
        model.popraw_okres(
            conn, okres_id, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 6, 30),
            pierwszy_po_zmianie_roku=False, poczatek_roku_obrotowego=None,
            podstawa_zamkniecia=None,
        )
    assert poprawa.value.kod == "ksiegi.okres_zamkniety_nie_do_zmiany"
    with pytest.raises(KsiegiError) as usuniecie:
        model.usun_okres(conn, okres_id)
    assert usuniecie.value.kod == "ksiegi.okres_zamkniety_nie_do_zmiany"


def test_usun_odmawia_okresu_miedzy_dwoma_i_usuwa_krawedzowy(conn: sqlite3.Connection):
    """2027 leży między 2026 a 2028: usunięcie zostawiłoby 2027 bez okresu. Ostatni okres (2028) wolno usunąć,
    a dziennik dostaje jego stan przed usunięciem."""
    model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    okres_2027 = model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    okres_2028 = model.otworz_okres(conn, nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31))
    with pytest.raises(KsiegiError) as blad:
        model.usun_okres(conn, okres_2027)
    assert blad.value.kod == "ksiegi.okres_dziura"
    model.usun_okres(conn, okres_2028)
    assert [o.nazwa for o in model.okresy(conn)] == ["2026", "2027"]
    (wpis,) = [
        w for w in core_dziennik.wpisy_encji(conn, encja="okres_obrotowy", encja_id=okres_2028)
        if w["operacja"] == "usuniecie_okresu_obrotowego"
    ]
    assert '"data_do": "2028-12-31"' in wpis["dane_przed"]


def test_koniec_w_polowie_miesiaca_z_podstawa_przeksztalcenia_zapisuje_podstawe_w_bazie_i_dzienniku(
    conn: sqlite3.Connection,
):
    """1.01.2027–14.06.2027 z podstawą przekształcenia (art. 12 ust. 2 pkt 3 UoR). Podstawa idzie do kolumny okresu
    i do dziennika otwarcia, a koniec w połowie miesiąca przechodzi, bo przyczyna jest podana."""
    oznacz_podmiot(conn)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="do przekształcenia",
        data_od=date(2027, 1, 1), data_do=date(2027, 6, 14), podstawa_zamkniecia="przeksztalcenie",
    )
    okres = model.okres_po_id(conn, okres_id)
    assert (okres.data_do, okres.podstawa_zamkniecia) == (date(2027, 6, 14), "przeksztalcenie")
    (wpis,) = [
        w for w in core_dziennik.wpisy_encji(conn, encja="okres_obrotowy", encja_id=okres_id)
        if w["operacja"] == "otwarcie_okresu_obrotowego"
    ]
    assert '"podstawa_zamkniecia": "przeksztalcenie"' in wpis["dane_po"]


def test_koniec_w_polowie_miesiaca_bez_podstawy_odmawia_bez_zapisu_i_nie_powoluje_zmiany_roku(
    conn: sqlite3.Connection,
):
    """Bez przyczyny zamknięcia odmowa zostaje. Tekst podaje drogę (art. 12 ust. 2 pkt 2–6 UoR, pole podstawy)
    i nie powołuje art. 8 ust. 3 CIT, bo tu nie chodzi o zmianę roku obrotowego."""
    oznacz_podmiot(conn)
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="bez podstawy",
            data_od=date(2027, 1, 1), data_do=date(2027, 6, 14),
        )
    assert blad.value.kod == "ksiegi.okres_koniec_nie_na_koncu_miesiaca"
    assert "art. 8 ust. 3" not in str(blad.value)
    assert "art. 12 ust. 2 pkt 2–6 UoR" in str(blad.value)
    assert "--podstawa-zamkniecia" in str(blad.value)
    assert model.okresy(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'otwarcie_okresu_obrotowego'").fetchone()[0] == 0


def test_nieznana_podstawa_zamkniecia_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """Podstawa spoza listy odmawia, także przy końcu w ostatnim dniu miesiąca, gdzie przyczyna nie jest potrzebna."""
    oznacz_podmiot(conn)
    for koniec in (date(2027, 6, 14), date(2027, 6, 30)):
        with pytest.raises(KsiegiError) as blad:
            uslugi_ksiegi.otworz_okres_obrotowy(
                conn, kontekst=kontekst_testowy("okres"), nazwa="zła podstawa",
                data_od=date(2027, 1, 1), data_do=koniec, podstawa_zamkniecia="fuzja_z_wiatrem",
            )
        assert blad.value.kod == "ksiegi.okres_podstawa_zamkniecia_nieznana"
    assert model.okresy(conn) == []


def test_ostatni_dzien_miesiaca_z_podstawa_przechodzi(conn: sqlite3.Connection):
    """Podstawa podana przy końcu w ostatnim dniu miesiąca jest dozwolona i zostaje w kolumnie."""
    oznacz_podmiot(conn)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="do końca czerwca",
        data_od=date(2027, 1, 1), data_do=date(2027, 6, 30), podstawa_zamkniecia="zakonczenie_dzialalnosci",
    )
    assert model.okres_po_id(conn, okres_id).podstawa_zamkniecia == "zakonczenie_dzialalnosci"


def test_kolejny_okres_od_15_czerwca_przylega_do_okresu_z_podstawa(conn: sqlite3.Connection):
    """Po okresie do 14.06.2027 z podstawą kolejny zaczyna się 15.06 i przylega: dzień 14.06 i 15.06 należą do
    różnych okresów, a poprawa początku drugiego okresu na 16.06 zostawiłaby dzień 15.06 bez okresu."""
    oznacz_podmiot(conn)
    pierwszy = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="do przekształcenia",
        data_od=date(2027, 1, 1), data_do=date(2027, 6, 14), podstawa_zamkniecia="przeksztalcenie",
    )
    drugi = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="po przekształceniu",
        data_od=date(2027, 6, 15), data_do=date(2027, 12, 31),
    )
    assert model.okres_dla_daty(conn, date(2027, 6, 14)).id == pierwszy
    assert model.okres_dla_daty(conn, date(2027, 6, 15)).id == drugi
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.popraw_okres_obrotowy(
            conn, kontekst=kontekst_testowy("poprawa"), okres_id=drugi, nazwa="po przekształceniu",
            data_od=date(2027, 6, 16), data_do=date(2027, 12, 31),
        )
    assert blad.value.kod == "ksiegi.okres_dziura"
    assert model.okres_po_id(conn, drugi).data_od == date(2027, 6, 15)


def test_pierwszy_okres_skrocony_podstawa_nie_musi_konczyc_sie_z_koncem_nastepnego_roku(
    conn: sqlite3.Connection,
):
    """Spółka od 1.07.2026 kończy pierwszy okres 15.12.2027 (18 miesięcy) z podstawą przekształcenia. Przed końcem
    roku następnego jest dozwolony, bo przyczyna zamknięcia go uzasadnia. Bez podstawy ten sam koniec odmawia."""
    oznacz_podmiot(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres"), nazwa="pierwszy skrócony",
            data_od=date(2026, 7, 1), data_do=date(2027, 12, 15),
            podstawa="pierwszy okres spółki od 1.07.2026",
        )
    assert blad.value.kod == "ksiegi.okres_dlugi_nie_pierwszy_od_polowy_roku"
    assert model.okresy(conn) == []
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("okres"), nazwa="pierwszy skrócony",
        data_od=date(2026, 7, 1), data_do=date(2027, 12, 15),
        podstawa="pierwszy okres spółki od 1.07.2026", podstawa_zamkniecia="przeksztalcenie",
    )
    assert model.okres_po_id(conn, okres_id).data_do == date(2027, 12, 15)


def test_poczatek_roku_29_lutego_w_roku_nieprzestepnym_odmawia_bez_valueerror(conn: sqlite3.Connection):
    """Poczatek przyjetego roku 29.02.2024 w roku 2025 nie ma dnia 29.02. Ta sama regula co w modelu daje 28.02.2025,
    wiec druga polowa roku to 28.08.2025. Okres 01.03.2025-31.08.2026 (18 miesiecy, z podstawa, bez zmiany roku)
    zaczyna sie przed ta polowa, wiec odmawia kodem reguły. Wcześniej `date(2025, 2, 29)` rzucało ValueError."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy("okres"),
            nazwa="2025-2026",
            data_od=date(2025, 3, 1),
            data_do=date(2026, 8, 31),
            podstawa="pierwszy okres spolki od 1.03.2025",
            poczatek_roku_obrotowego=date(2024, 2, 29),
        )
    assert blad.value.kod == "ksiegi.okres_dlugi_nie_pierwszy_od_polowy_roku"
    assert model.okresy(conn) == []


def test_model_odmawia_nieznanej_podstawy_przy_zakladaniu_i_poprawie(conn: sqlite3.Connection):
    """Model sam pilnuje listy: wołający spoza usługi (likwidacja, testy) nie obejdzie jej."""
    okres_id = model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    with pytest.raises(KsiegiError) as blad:
        model.otworz_okres(
            conn, nazwa="zła", data_od=date(2027, 1, 1), data_do=date(2027, 6, 14), podstawa_zamkniecia="zla",
        )
    assert blad.value.kod == "ksiegi.okres_podstawa_zamkniecia_nieznana"
    with pytest.raises(KsiegiError) as poprawa:
        model.popraw_okres(
            conn, okres_id, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31),
            pierwszy_po_zmianie_roku=False, poczatek_roku_obrotowego=None, podstawa_zamkniecia="zla",
        )
    assert poprawa.value.kod == "ksiegi.okres_podstawa_zamkniecia_nieznana"
    assert [o.nazwa for o in model.okresy(conn)] == ["2027"]


def test_check_migracji_0338_przyjmuje_kazdy_kod_z_listy_i_nic_spoza_niej(conn: sqlite3.Connection):
    """Lista w `PODSTAWY_ZAMKNIECIA` i CHECK migracji 0338 mają być jedną listą: każdy kod z programu zapisuje się,
    a kod spoza listy odrzuca baza, nie tylko program."""
    okres_id = model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    for kod in model.PODSTAWY_ZAMKNIECIA:
        conn.execute("UPDATE okres_obrotowy SET podstawa_zamkniecia = ? WHERE id = ?", (kod, okres_id))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE okres_obrotowy SET podstawa_zamkniecia = 'zla' WHERE id = ?", (okres_id,))
