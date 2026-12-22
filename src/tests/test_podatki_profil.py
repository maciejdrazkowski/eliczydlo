"""Testy `podatki.profil` (ekran 21, migracja 0026) — CRUD i effective
dating profilu podatkowego. Blokady nakładania/otwartych okresów siedzą w
triggerach bazy (migracja 0026); te testy dowodzą, że kolizja dochodzi do
wołającego jako czytelny wyjątek domenowy, nie goły `sqlite3
.IntegrityError`."""

from __future__ import annotations

from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import pytest

from eliczydlo.core import db
from eliczydlo.podatki import profil


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapisz(conn, **nadpisz):
    pola = dict(
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    return profil.zapisz(conn, **pola)


def test_zapisz_zwraca_id_i_obowiazujacy_go_znajduje(tmp_path, conn):
    pid = _zapisz(conn)

    znaleziony = profil.obowiazujacy(conn, date(2026, 6, 1))

    assert znaleziony.id == pid
    assert znaleziony.forma_opodatkowania == "liniowy"
    assert znaleziony.biezacy is True


def test_obowiazuje_do_none_znaczy_naleza_do_kazdego_pozniejszego_dnia(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)

    # Dzień odległy o dekady wciąż jest objęty profilem otwartym — to jest
    # sedno effective dating: NULL nie znaczy "nie ten okres".
    znaleziony = profil.obowiazujacy(conn, date(2050, 1, 1))
    assert znaleziony.obowiazuje_do is None


def test_brak_profilu_na_dzien_rzuca_brak_profilu_error(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 6, 1), obowiazuje_do=None)

    with pytest.raises(PodatkiError, match="2026-01-01"):
        profil.obowiazujacy(conn, date(2026, 1, 1))


def test_nakladajace_sie_okresy_rzucaja_czytelny_blad_nie_integrity_error(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 6, 30))

    # Nowy profil zaczyna się W ŚRODKU istniejącego zamkniętego okresu.
    with pytest.raises(PodatkiError, match="nachodzi"):
        _zapisz(conn, obowiazuje_od=date(2026, 3, 1), obowiazuje_do=None)


def test_dwa_otwarte_profile_odmawiaja(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)

    with pytest.raises(PodatkiError):
        _zapisz(conn, obowiazuje_od=date(2026, 6, 1), obowiazuje_do=None)


def test_nieznana_forma_opodatkowania_odmawia_przed_baza(tmp_path, conn):
    with pytest.raises(NieprawidloweDaneError, match="ryczalt_uproszczony"):
        _zapisz(conn, forma_opodatkowania="ryczalt_uproszczony")


def test_zaplanuj_zmiane_domyka_poprzedni_dniem_wczesniejszym(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None, forma_opodatkowania="liniowy")

    nowy_id = profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US",
        adres_urzedu="X",
    )

    wszystkie = profil.lista(conn)
    assert len(wszystkie) == 2
    stary = next(p for p in wszystkie if p.id != nowy_id)
    nowy = next(p for p in wszystkie if p.id == nowy_id)
    assert stary.obowiazuje_do == date(2026, 12, 31)
    assert nowy.obowiazuje_do is None
    assert nowy.forma_opodatkowania == "skala"


@pytest.mark.parametrize(("poprzednia", "nowa"), [("liniowy", "skala"), ("skala", "liniowy")])
def test_zaplanuj_zmiane_miedzy_liniowym_a_skala_w_srodku_roku_odmawia(tmp_path, conn, poprzednia, nowa):
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None, forma_opodatkowania=poprzednia)

    with pytest.raises(NieprawidloweDaneError, match="tylko od 1 stycznia"):
        profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 7, 1),
            forma_opodatkowania=nowa,
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="US",
            adres_urzedu="X",
        )
    assert [p.forma_opodatkowania for p in profil.lista(conn)] == [poprzednia]


def test_zaplanuj_zmiane_bez_odpowiedzi_zostawia_sposob_wplat_i_posrednika(conn):
    # Zmiana urzędu w środku roku nie przestawia po cichu zaliczek kwartalnych na miesięczne.
    zmiana = dict(status_vat="czynny", czestotliwosc_jpk="miesieczna", kod_urzedu_skarbowego="1435", nazwa_urzedu="US", adres_urzedu="X")
    profil.zaplanuj_zmiane(
        conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="liniowy", zaliczki_sposob="kwartalne",
        posrednik_art2pkt25b=True, **zmiana,
    )
    nowy_id = profil.zaplanuj_zmiane(conn, obowiazuje_od=date(2026, 5, 1), forma_opodatkowania="liniowy", **zmiana)
    nowy = next(p for p in profil.lista(conn) if p.id == nowy_id)
    assert (nowy.zaliczki_sposob, nowy.posrednik_art2pkt25b) == ("kwartalne", True)


def test_zaplanuj_zmiane_bez_otwartego_profilu_po_prostu_zaklada(tmp_path, conn):
    nowy_id = profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US",
        adres_urzedu="X",
    )
    assert len(profil.lista(conn)) == 1
    assert profil.lista(conn)[0].id == nowy_id


def test_lista_malejaco_po_dacie_poczatku(tmp_path, conn):
    _zapisz(conn, obowiazuje_od=date(2024, 1, 1), obowiazuje_do=date(2024, 12, 31))
    _zapisz(conn, obowiazuje_od=date(2025, 1, 1), obowiazuje_do=date(2025, 12, 31))
    _zapisz(conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=None)

    wynik = profil.lista(conn)
    assert [p.obowiazuje_od.year for p in wynik] == [2026, 2025, 2024]
