"""Historia zdarzeń: przykłady H6-H14, H16-H18, H21 i H22 z planu oraz stała liczba zapytań przy 100 000 wpisów."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_historia import PokazHistorie, StatusHistorii, WynikZdarzenia, ZakresHistorii
from eliczydlo.moduly.rdzen.operacje_historia import OPERACJE_HISTORII
from eliczydlo.moduly.rdzen.usluga_historia import historia, historia_wiersza, nieudane_od, zdarzen_od
from eliczydlo.operacje.deklaracja import Menu, WynikLista
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

ID_POLECENIA = "0123456789abcdef0123456789abcdef"
ID_WYKONANIA = "fedcba9876543210fedcba9876543210"
ID_WYKONANIA_DRUGIE = "ab" * 16


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    kontekst = kontekst_testowy(conn)
    yield kontekst
    conn.close()


def _czas(minuty: int) -> str:
    """Znacznik UTC w formacie dziennika, `minuty` po 1 marca 2027 o 08:00 UTC."""
    return chwila_utc(datetime(2027, 3, 1, 8, tzinfo=UTC) + timedelta(minutes=minuty))


def _pokaz(
    *,
    miesiac: Okres | None = None,
    zakres: ZakresHistorii | None = None,
    status: StatusHistorii | None = None,
    operacja: str | None = None,
    encja: str | None = None,
    wejscie: str | None = None,
    strona: int | None = None,
) -> PokazHistorie:
    return PokazHistorie(miesiac, zakres, status, operacja, encja, wejscie, strona)


def _zdarzenie(
    k: Kontekst,
    czas: str,
    *,
    operacja: str = "faktura_sprzedazy.zapis",
    tabela: str = "faktura_sprzedazy",
    wiersz_id: int | None = None,
    osoba: str | None = "Osoba testowa",
    po: str | None = None,
) -> None:
    """Wpis dziennika tak, jak zapisuje go silnik: w transakcji, z czasem UTC i wejściem CLI."""
    with transakcja(k.conn):
        k.conn.execute(
            "INSERT INTO dziennik_zdarzen (czas, id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, "
            "osoba, wejscie, powod, utworzono) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, 'CLI', NULL, ?)",
            (czas, ID_POLECENIA, operacja, tabela, wiersz_id, po, osoba, czas),
        )


def _wykonanie(
    k: Kontekst,
    id_polecenia: str,
    stan: str,
    *,
    zlecono: str,
    zakonczono: str,
    odmowa: str | None = None,
) -> None:
    """Wiersz wykonania w stanie końcowym, tak jak zapisuje go `eliczydlo.operacje.wykonanie`."""
    odmowa_json = None
    if odmowa is not None:
        opis = OpisOdmowy(kod="operacje.test", komunikat=odmowa, co_dalej="Spróbuj ponownie.", pole=None, przepisy=())
        odmowa_json = do_json(opis)
    with transakcja(k.conn):
        k.conn.execute(
            "INSERT INTO wykonanie_operacji (id_polecenia, id_grupy, operacja, wejscie, osoba, dane_json, skrot_danych, "
            "podglad_json, skrot_podgladu, stan, wynik_json, odmowa_json, zlecono, rozpoczeto, zakonczono, utworzono) "
            "VALUES (?, NULL, 'faktura_sprzedazy.zapis', 'CLI', 'Osoba testowa', '{}', 'skrot', NULL, NULL, "
            "?, NULL, ?, ?, ?, ?, ?)",
            (id_polecenia, stan, odmowa_json, zlecono, zlecono, zakonczono, zlecono),
        )


def _zapytania(k: Kontekst, wywolanie: Callable[[], object]) -> list[str]:
    zapytania: list[str] = []
    k.conn.set_trace_callback(zapytania.append)
    try:
        wywolanie()
    finally:
        k.conn.set_trace_callback(None)
    return zapytania


@pytest.mark.parametrize(
    ("czas", "w_wyniku"),
    [
        pytest.param("2027-02-28T23:00:00.000Z", True, id="h6-poczatek-marca-w-polsce"),
        pytest.param("2027-02-28T22:59:59.000Z", False, id="h7-przed-poczatkiem"),
        pytest.param("2027-03-31T21:59:59.000Z", True, id="h8-czas-letni-przed-koncem"),
        pytest.param("2027-03-31T22:00:00.000Z", False, id="h9-poczatek-kwietnia"),
    ],
)
def test_h6_h9_granice_miesiaca_liczy_sie_w_czasie_polskim(k: Kontekst, czas: str, w_wyniku: bool) -> None:
    _zdarzenie(k, czas)

    strona = historia(k, _pokaz(miesiac=Okres.miesiac(2027, 3), zakres=ZakresHistorii.TEN_MIESIAC))

    assert (len(strona.wiersze) == 1) is w_wyniku


def test_h10_piecdziesiat_wpisow_to_jedna_strona_a_piecdziesiat_jeden_dwie(k: Kontekst) -> None:
    for minuta in range(50):
        _zdarzenie(k, _czas(minuta))
    jedna = historia(k, _pokaz())
    assert jedna.stron == 1
    assert len(jedna.wiersze) == 50

    _zdarzenie(k, _czas(50))
    dwie = historia(k, _pokaz(strona=2))
    assert dwie.stron == 2
    assert len(dwie.wiersze) == 1


def test_h11_strona_zero_i_za_duza_daje_odmowe(k: Kontekst) -> None:
    for minuta in range(51):
        _zdarzenie(k, _czas(minuta))

    for numer in (0, 3):
        with pytest.raises(Odmowa) as blad:
            historia(k, _pokaz(strona=numer))
        assert blad.value.kod == "rdzen.historia_strona"
        assert blad.value.pole == "strona"
        assert blad.value.komunikat == "Nie ma takiej strony."
        assert blad.value.co_dalej == "Wróć na pierwszą stronę."


def test_h12_odmowa_w_wykonaniu_jest_nieudana_z_czasem_zakonczenia(k: Kontekst) -> None:
    _wykonanie(
        k,
        ID_WYKONANIA,
        "odmowa",
        zlecono="2027-03-05T09:00:00.000Z",
        zakonczono="2027-03-05T10:00:00.000Z",
        odmowa="Nie wysłano: brak numeru.",
    )

    strona = historia(k, _pokaz(status=StatusHistorii.NIEUDANE))

    [wpis] = strona.wiersze
    assert wpis.id < 0
    assert wpis.odmowa == "Nie wysłano: brak numeru."
    assert wpis.wynik is WynikZdarzenia.NIEUDANE
    assert wpis.czas.hour == 11  # 10:00 UTC w czasie polskim
    assert wpis.czas.minute == 0


def test_h13_pusty_dziennik_i_filtr_bez_trafien_maja_rozne_zdania(k: Kontekst) -> None:
    pusta = historia(k, _pokaz())
    assert pusta.uwagi == ("Nie ma jeszcze zdarzeń.",)

    for minuta in range(7):
        _zdarzenie(k, _czas(minuta))
    bez_trafien = historia(k, _pokaz(encja="nieistniejaca_encja"))

    assert bez_trafien.uwagi == ("Żadne zdarzenie nie pasuje do filtrów. W księgach jest ich 7.",)
    assert bez_trafien.uwagi != pusta.uwagi


def test_h14_wpis_przeniesiony_bez_osoby_i_wiersza_jest_widoczny(k: Kontekst) -> None:
    _zdarzenie(k, _czas(0), osoba=None, wiersz_id=None)

    [wpis] = historia(k, _pokaz()).wiersze

    assert wpis.osoba is None
    assert wpis.wiersz_id is None


def test_h16_niepewny_krok_to_do_sprawdzenia_a_nie_porazka(k: Kontekst) -> None:
    _wykonanie(k, ID_WYKONANIA, "niepewne", zlecono=_czas(0), zakonczono=_czas(1))
    _zdarzenie(k, _czas(2))

    strona = historia(k, _pokaz())

    [do_sprawdzenia] = [wpis for wpis in strona.wiersze if wpis.wynik is WynikZdarzenia.DO_SPRAWDZENIA]
    assert do_sprawdzenia.adres == f"/wykonania/{ID_WYKONANIA}"
    assert do_sprawdzenia.zdanie == "Program nie zna wyniku. Sprawdź go."
    assert strona.do_sprawdzenia == 1
    assert nieudane_od(k, datetime(2027, 1, 1, tzinfo=UTC)) == ()


def test_h17_filtr_nieudane_ma_jeden_wiersz_a_liczniki_zostaja(k: Kontekst) -> None:
    for minuta in range(3):
        _zdarzenie(k, _czas(minuta))
    _wykonanie(k, ID_WYKONANIA, "odmowa", zlecono=_czas(10), zakonczono=_czas(11), odmowa="Odmowa.")
    _wykonanie(k, ID_WYKONANIA_DRUGIE, "niepewne", zlecono=_czas(12), zakonczono=_czas(13))

    strona = historia(k, _pokaz(status=StatusHistorii.NIEUDANE))

    assert len(strona.wiersze) == 1
    assert strona.razem == 1
    assert (strona.wszystkich, strona.udanych, strona.nieudanych, strona.do_sprawdzenia) == (5, 3, 1, 1)


def test_h18_zakres_od_miesiaca_i_cala_historia(k: Kontekst) -> None:
    _zdarzenie(k, "2027-02-10T10:00:00.000Z")
    _zdarzenie(k, "2027-03-10T10:00:00.000Z")
    _zdarzenie(k, "2027-04-10T10:00:00.000Z")
    marzec = Okres.miesiac(2027, 3)

    od_miesiaca = historia(k, _pokaz(miesiac=marzec))
    cala = historia(k, _pokaz(miesiac=marzec, zakres=ZakresHistorii.CALA_HISTORIA))

    assert sorted(wpis.czas.month for wpis in od_miesiaca.wiersze) == [3, 4]
    assert len(cala.wiersze) == 3


def test_h21_operacja_historii_otwiera_liste_a_nie_formularz() -> None:
    [operacja] = [op for op in OPERACJE_HISTORII if op.klucz == "rdzen.historia"]

    assert isinstance(operacja.wynik, WynikLista)
    assert all(pole.nieobowiazkowe for pole in operacja.pola)
    assert operacja.menu == Menu("Ustawienia", 50)


def test_h22_historia_wiersza_od_najnowszego(k: Kontekst) -> None:
    _zdarzenie(k, _czas(0), wiersz_id=5)
    _zdarzenie(k, _czas(1), wiersz_id=5)
    _zdarzenie(k, _czas(2), wiersz_id=5)
    _zdarzenie(k, _czas(3), wiersz_id=6)

    wpisy = historia_wiersza(k, "faktura_sprzedazy", 5)

    assert [wpis.id for wpis in wpisy] == [3, 2, 1]


def test_nieudana_proba_z_warunkiem_w_po_jest_nieudana_tylko_z_ta_wartoscia(k: Kontekst) -> None:
    _zdarzenie(k, _czas(0), operacja="edeklaracje_wynik", po='{"przyjete": false}')
    _zdarzenie(k, _czas(1), operacja="edeklaracje_wynik", po='{"przyjete": true}')
    _zdarzenie(k, _czas(2), operacja="edeklaracje_wynik", po="[1")

    strona = historia(k, _pokaz(status=StatusHistorii.NIEUDANE))

    assert [wpis.wynik for wpis in strona.wiersze] == [WynikZdarzenia.NIEUDANE]
    assert zdarzen_od(k, datetime(2027, 3, 1, tzinfo=UTC)) == 3


def test_strona_ma_stala_liczbe_zapytan_przy_stu_tysiacach_wpisow(k: Kontekst) -> None:
    czasy = [chwila_utc(datetime(2027, 3, 1, tzinfo=UTC) + timedelta(seconds=s)) for s in range(100_000)]
    with transakcja(k.conn):
        k.conn.executemany(
            "INSERT INTO dziennik_zdarzen (czas, id_polecenia, operacja, tabela, wiersz_id, przed_json, po_json, "
            "osoba, wejscie, powod, utworzono) VALUES (?, ?, 'faktura_sprzedazy.zapis', 'faktura_sprzedazy', ?, "
            "NULL, NULL, 'Osoba testowa', 'CLI', NULL, ?)",
            ((czas, ID_POLECENIA, numer, czas) for numer, czas in enumerate(czasy)),
        )

    pierwsza = _zapytania(k, lambda: historia(k, _pokaz(strona=1)))
    ostatnia = _zapytania(k, lambda: historia(k, _pokaz(strona=2000)))
    strona = historia(k, _pokaz(strona=2000))

    assert len(pierwsza) == len(ostatnia)
    assert strona.stron == 2000
    assert len(strona.wiersze) == 50
