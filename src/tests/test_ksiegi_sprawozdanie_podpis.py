"""Podpis sprawozdania przy zarządzie jednoosobowym i wieloosobowym (art. 52 ust. 2b ustawy
o rachunkowości): pozostali członkowie składają oświadczenie albo odmawiają, a program nie
zgaduje wielkości zarządu.

Oczekiwane wartości wpisane wprost: pozycje są napisami, więc test sprawdza ich obecność
(słowo „zarząd”), a nie całe zdanie, i sprawdza wiersze tabeli członków w bazie.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import kontekst_testowy
from tests.test_ksiegi_sprawozdanie_zal5 import cfg_spolki, spolka  # noqa: F401  (fixture)


def _pozycje_zarzadu(pozycje: tuple[str, ...]) -> list[str]:
    return [p for p in pozycje if "zarząd" in p]


def _czlonkowie_w_bazie(conn, okres_id: int) -> list[tuple[str, str]]:
    return [
        (wiersz[0], wiersz[1])
        for wiersz in conn.execute(
            "SELECT nazwisko, oswiadczenie FROM sprawozdanie_czlonek_zarzadu "
            "WHERE okres_id = ? ORDER BY nazwisko",
            (okres_id,),
        ).fetchall()
    ]


def _podpis(conn, okres_id: int, **kwargs) -> None:
    uslugi_ksiegi.zapisz_podpis_i_badanie(
        conn,
        kontekst=kontekst_testowy("podpis"),
        okres_id=okres_id,
        podpisal="Testowy Prezes",
        data_podpisu=date(2028, 3, 15),
        **kwargs,
    )


def test_bez_podpisu_pozycja_zarzadu_nie_powstaje_osobno(spolka, tmp_path: Path) -> None:
    # Brak podpisu ma własną pozycję; zarząd nie dokłada drugiej, bo nie ma czego opisać.
    conn, _okres_2026, okres_2027 = spolka
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert _pozycje_zarzadu(ocena.pozycje) == []
    assert any("brak osoby i daty podpisu" in p for p in ocena.pozycje)


def test_podpis_bez_wielkosci_zarzadu_to_pozycja(spolka, tmp_path: Path) -> None:
    conn, _okres_2026, okres_2027 = spolka
    _podpis(conn, okres_2027)
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert len(_pozycje_zarzadu(ocena.pozycje)) == 1
    assert "nie wpisano" in _pozycje_zarzadu(ocena.pozycje)[0]


def test_zarzad_jednoosobowy_zamyka_pozycje(spolka, tmp_path: Path) -> None:
    conn, _okres_2026, okres_2027 = spolka
    _podpis(conn, okres_2027, zarzad_jednoosobowy=True)
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert _pozycje_zarzadu(ocena.pozycje) == []
    assert _czlonkowie_w_bazie(conn, okres_2027) == []


def test_zarzad_wieloosobowy_z_oswiadczeniem_i_odmowa_zapisuje_obie_osoby(spolka, tmp_path: Path) -> None:
    conn, _okres_2026, okres_2027 = spolka
    _podpis(
        conn,
        okres_2027,
        czlonkowie=(
            uslugi_ksiegi.CzlonekZarzadu(nazwisko="Anna Nowak", oswiadczenie="oswiadczenie"),
            uslugi_ksiegi.CzlonekZarzadu(nazwisko="Piotr Kowal", oswiadczenie="odmowa"),
        ),
    )
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert _pozycje_zarzadu(ocena.pozycje) == []
    assert _czlonkowie_w_bazie(conn, okres_2027) == [
        ("Anna Nowak", "oswiadczenie"),
        ("Piotr Kowal", "odmowa"),
    ]


def test_zarzad_wieloosobowy_bez_czlonkow_to_pozycja(spolka, tmp_path: Path) -> None:
    conn, _okres_2026, okres_2027 = spolka
    _podpis(conn, okres_2027, zarzad_jednoosobowy=False)
    ocena = uslugi_ksiegi.progi_jednostki(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    pozycje = _pozycje_zarzadu(ocena.pozycje)
    assert len(pozycje) == 1
    assert "wieloosobowy" in pozycje[0]


def test_ponowny_zapis_podpisu_zastepuje_czlonkow(spolka) -> None:
    conn, _okres_2026, okres_2027 = spolka
    _podpis(
        conn,
        okres_2027,
        czlonkowie=(uslugi_ksiegi.CzlonekZarzadu(nazwisko="Anna Nowak", oswiadczenie="odmowa"),),
    )
    _podpis(conn, okres_2027, zarzad_jednoosobowy=True)
    assert _czlonkowie_w_bazie(conn, okres_2027) == []


def test_jednoosobowy_z_czlonkami_odmawia(spolka) -> None:
    conn, _okres_2026, okres_2027 = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _podpis(
            conn,
            okres_2027,
            zarzad_jednoosobowy=True,
            czlonkowie=(uslugi_ksiegi.CzlonekZarzadu(nazwisko="Anna Nowak", oswiadczenie="odmowa"),),
        )
    assert blad.value.kod == "ksiegi.zarzad_sprzeczny"


def test_oswiadczenie_spoza_zbioru_odmawia_zapisu(spolka) -> None:
    conn, _okres_2026, okres_2027 = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _podpis(
            conn,
            okres_2027,
            czlonkowie=(uslugi_ksiegi.CzlonekZarzadu(nazwisko="Anna Nowak", oswiadczenie="tak"),),
        )
    assert blad.value.kod == "ksiegi.czlonek_oswiadczenie"
    assert _czlonkowie_w_bazie(conn, okres_2027) == []


def test_ten_sam_czlonek_dwa_razy_odmawia(spolka) -> None:
    conn, _okres_2026, okres_2027 = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _podpis(
            conn,
            okres_2027,
            czlonkowie=(
                uslugi_ksiegi.CzlonekZarzadu(nazwisko="Anna Nowak", oswiadczenie="odmowa"),
                uslugi_ksiegi.CzlonekZarzadu(nazwisko="Anna Nowak", oswiadczenie="oswiadczenie"),
            ),
        )
    assert blad.value.kod == "ksiegi.czlonek_powtorzony"


def test_wpis_czlonka_rozdziela_na_dwukropku_ostatnim(spolka) -> None:
    assert uslugi_ksiegi.czlonek_zarzadu_z_wpisu("Anna Nowak:odmowa") == uslugi_ksiegi.CzlonekZarzadu(
        nazwisko="Anna Nowak", oswiadczenie="odmowa"
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ksiegi.czlonek_zarzadu_z_wpisu("Anna Nowak odmowa")
    assert blad.value.kod == "ksiegi.czlonek_format"


def test_podpis_przed_dniem_bilansowym_odmawia_i_nic_nie_zapisuje(spolka) -> None:
    # Data podpisu trafia do e-Sprawozdania jako data sporządzenia: przed dniem bilansowym
    # (31.12.2027) i w tym dniu odmowa, a w bazie zostaje brak wiersza podpisu.
    conn, _okres_2026, okres_2027 = spolka
    for dzien in (date(2027, 3, 15), date(2027, 12, 31)):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_ksiegi.zapisz_podpis_i_badanie(
                conn,
                kontekst=kontekst_testowy("podpis"),
                okres_id=okres_2027,
                podpisal="Testowy Prezes",
                data_podpisu=dzien,
            )
        assert blad.value.kod == "ksiegi.podpis_przed_bilansem"
    assert conn.execute(
        "SELECT COUNT(*) FROM sprawozdanie_podpis WHERE okres_id = ?", (okres_2027,)
    ).fetchone()[0] == 0


def test_klient_zapisuje_podpis_z_tekstu_i_pokazuje_zarzad(spolka, tmp_path: Path) -> None:
    # Okno i strona przekazują tekst; ten sam zapis co CLI, a pozycja zarządu znika.
    # Progi czytają datę powstania spółki z configu, więc klient dostaje prawdziwy config, nie None.
    conn, _okres_2026, okres_2027 = spolka
    polecenia.zapisz_podpis(
        None,
        conn,
        kontekst=kontekst_testowy("okno"),
        podpisal="Testowy Prezes",
        dzien="2028-03-15",
        okres_id=okres_2027,
        zarzad="wieloosobowy",
        czlonkowie_tekst="Anna Nowak: oswiadczenie\n\nPiotr Kowal: odmowa\n",
    )
    assert _czlonkowie_w_bazie(conn, okres_2027) == [
        ("Anna Nowak", "oswiadczenie"),
        ("Piotr Kowal", "odmowa"),
    ]
    # Ponownie otwarty formularz pokazuje zapisanych członków, a nie puste pole, którego zapis by ich skasował.
    zapisane = uslugi_ksiegi.pola_podpisu(conn, okres_id=okres_2027)
    assert zapisane["zarzad"] == "wieloosobowy"
    assert sorted(zapisane["czlonkowie_tekst"].splitlines()) == ["Anna Nowak: oswiadczenie", "Piotr Kowal: odmowa"]
    dane = polecenia.pobierz_progi(cfg_spolki(tmp_path), conn, kontekst=kontekst_testowy("okno"))
    assert _pozycje_zarzadu(dane.pozycje) == []


def test_klient_odrzuca_nieznany_rodzaj_zarzadu(spolka) -> None:
    conn, _okres_2026, okres_2027 = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        polecenia.zapisz_podpis(
            None,
            conn,
            kontekst=kontekst_testowy("okno"),
            podpisal="Testowy Prezes",
            dzien="2028-03-15",
            okres_id=okres_2027,
            zarzad="trzyosobowy",
        )
    assert blad.value.kod == "ksiegi.zarzad_nieznany"


def test_klient_zatrudnienie_z_przecinkiem_i_zla_liczba(spolka) -> None:
    # Okno i strona przekazują okres wybrany na liście; zapis idzie do niego, a nie do innego.
    conn, _okres_2026, okres_2027 = spolka
    polecenia.zapisz_zatrudnienie(
        None,
        conn,
        kontekst=kontekst_testowy("okno"),
        etaty="12,5",
        oswiadczyl="Testowy Kierownik",
        dzien="2027-01-20",
        okres_id=okres_2027,
    )
    wiersz = conn.execute(
        "SELECT zatrudnienie FROM sprawozdanie_zatrudnienie WHERE okres_id = ?", (okres_2027,)
    ).fetchone()
    assert Decimal(wiersz[0]) == Decimal("12.5")
    with pytest.raises(NieprawidloweDaneError) as blad:
        polecenia.zapisz_zatrudnienie(
            None,
            conn,
            kontekst=kontekst_testowy("okno"),
            etaty="dwanaście",
            oswiadczyl="Testowy Kierownik",
            dzien="2027-01-20",
            okres_id=okres_2027,
        )
    assert blad.value.kod == "ksiegi.zle_liczba"


def test_klient_zapis_bez_wyboru_okresu_odmawia_i_nie_pisze(spolka) -> None:
    # Bez wskazanego okresu program nie wybiera ostatniego (tu 2027) i odmawia. Wiersz nie powstaje.
    conn, _okres_2026, _okres_2027 = spolka
    przed = conn.execute("SELECT COUNT(*) FROM sprawozdanie_zatrudnienie").fetchone()[0]
    with pytest.raises(KsiegiError) as blad:
        polecenia.zapisz_zatrudnienie(
            None,
            conn,
            kontekst=kontekst_testowy("okno"),
            etaty="12,5",
            oswiadczyl="Testowy Kierownik",
            dzien="2027-01-20",
            okres_id=None,
        )
    assert blad.value.kod == "sprawozdanie.brak_wyboru_okresu"
    assert conn.execute("SELECT COUNT(*) FROM sprawozdanie_zatrudnienie").fetchone()[0] == przed


def test_awaria_zapisu_czlonkow_wycofuje_caly_podpis(spolka) -> None:
    # Podpis i członkowie zarządu idą w jednej transakcji. Wyzwalacz odrzuca wstawienie członka,
    # więc INSERT pada już po UPSERT podpisu i po DELETE członków. Po wycofaniu zostaje stan sprzed
    # wywołania: podpis Testowy Prezes z 15.03.2028 i Anna Nowak, bez zmian.
    conn, _okres_2026, okres_2027 = spolka
    _podpis(
        conn,
        okres_2027,
        czlonkowie=(uslugi_ksiegi.CzlonekZarzadu(nazwisko="Anna Nowak", oswiadczenie="oswiadczenie"),),
    )
    conn.execute(
        "CREATE TRIGGER blokuj_czlonka BEFORE INSERT ON sprawozdanie_czlonek_zarzadu "
        "BEGIN SELECT RAISE(ABORT, 'awaria zapisu'); END"
    )
    with pytest.raises(sqlite3.Error):
        uslugi_ksiegi.zapisz_podpis_i_badanie(
            conn,
            kontekst=kontekst_testowy("podpis"),
            okres_id=okres_2027,
            podpisal="Nowy Prezes",
            data_podpisu=date(2028, 4, 1),
            czlonkowie=(uslugi_ksiegi.CzlonekZarzadu(nazwisko="Piotr Kowal", oswiadczenie="odmowa"),),
        )
    podpis = conn.execute(
        "SELECT podpisal, data_podpisu FROM sprawozdanie_podpis WHERE okres_id = ?", (okres_2027,)
    ).fetchone()
    assert (podpis[0], podpis[1]) == ("Testowy Prezes", "2028-03-15")
    assert _czlonkowie_w_bazie(conn, okres_2027) == [("Anna Nowak", "oswiadczenie")]
