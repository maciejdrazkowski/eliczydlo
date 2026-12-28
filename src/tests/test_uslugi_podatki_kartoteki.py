"""Testy warstwy usług dla kartotek „Profile podatkowe" (ekran 21) i
„Profile ubezpieczeniowe" (ekran 22) — 
-szczegoly.md`, zbudowane na migracji `0026_kartoteki_i_historie.sql`."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import NIP_TESTOWY, oznacz_podmiot


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


# --- Profile podatkowe ---


def test_dane_profili_pustych_ma_ostrzezenie_silnika_i_pusta_liste(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1))

    assert dane.profile == ()
    assert dane.biezacy_id is None
    assert "NIEPOKRYTE" in dane.ostrzezenie_silnika


def test_ostrzezenie_nie_twierdzi_ze_program_nie_liczy_ryczaltu(tmp_path, conn):
    # Ryczałt liczy ekran Ryczałt (uslugi/ryczalt.py), więc kartoteka profilu
    # nie może mówić, że program go nie liczy.
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1))

    assert "ryczałt — program" not in dane.ostrzezenie_silnika
    assert "ekran Ryczałt" in dane.ostrzezenie_silnika


def test_ostrzezenie_mowi_ze_ryczalt_czyta_forme_z_profilu(tmp_path, conn):
    # Ryczałt bierze formę i wpłaty z tego profilu, więc zdanie o nim nie może twierdzić, że profil jest bez związku.
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1))

    assert "Ryczałt czyta formę i wpłaty z tego profilu" in dane.ostrzezenie_silnika
    assert "a nie ten profil" not in dane.ostrzezenie_silnika


def test_ostrzezenie_silnika_zawsze_obecne_takze_gdy_profil_jest_liniowy(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Test",
        adres_urzedu="ul. Testowa 1",
    )

    dane = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1))

    # Po silnik NAPRAWDĘ czyta profil dla liniowego — to nie jest już
    # przypadkowa zgodność. Ostrzeżenie mimo to zostaje bezwarunkowe
    # bo opisuje inne, wciąż realne luki (ryczałt, wydruk PIT-36,
    # ekran „Składka zdrowotna"), które dotyczą KAŻDEGO profilu, nie tylko
    # tego, co akurat zapisano.
    assert "NIEPOKRYTE" in dane.ostrzezenie_silnika


def test_zapisz_profil_podatkowy_etykieta_formy_liniowy_ma_stawke(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Test",
        adres_urzedu="ul. Testowa 1",
    )

    dane = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1))

    assert len(dane.profile) == 1
    assert "19" in dane.profile[0].etykieta_formy
    assert dane.profile[0].biezacy is True
    assert dane.biezacy_id == dane.profile[0].id


def test_zapisz_profil_podatkowy_etykieta_formy_skala_bez_liczby(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Test",
        adres_urzedu="ul. Testowa 1",
    )

    dane = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 6, 1))

    assert dane.profile[0].etykieta_formy == "PIT skala podatkowa"
    assert not any(ch.isdigit() for ch in dane.profile[0].etykieta_formy)


def test_zapisz_profil_podatkowy_zle_sformatowana_data_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="poprawną datą"):
        uslugi_podatki.zapisz_profil_podatkowy(
            cfg,
            conn,
            kontekst=kontekst,
            obowiazuje_od_tekst="01.01.2026",
            forma_opodatkowania="liniowy",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1435",
            nazwa_urzedu="US Test",
            adres_urzedu="ul. Testowa 1",
        )


def test_zaplanuj_zmiane_profilu_domyka_poprzedni(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Test",
        adres_urzedu="ul. Testowa 1",
    )
    uslugi_podatki.zaplanuj_zmiane_profilu(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2027-01-01",
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Test",
        adres_urzedu="ul. Testowa 1",
    )

    dane_przed = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2026, 3, 1))
    dane_po = uslugi_podatki.dane_profili_podatkowych(cfg, conn, na_dzien=date(2027, 1, 1))

    assert len(dane_przed.profile) == 2
    assert dane_przed.profile[0].forma_opodatkowania in ("liniowy", "skala")
    # Marzec należy jeszcze do profilu liniowego (zamknięcie 31.12.2026).
    biezacy_przed = next(p for p in dane_przed.profile if p.biezacy)
    assert biezacy_przed.forma_opodatkowania == "liniowy"
    biezacy_po = next(p for p in dane_po.profile if p.biezacy)
    assert biezacy_po.forma_opodatkowania == "skala"


def test_pobierz_historie_profili_ma_wpis_po_zapisaniu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    wynik = uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Test",
        adres_urzedu="ul. Testowa 1",
    )

    historia = uslugi_podatki.pobierz_historie_profili(cfg, conn, wynik.profil_id)

    assert len(historia) == 1
    assert historia[0].operacja == "profil_podatkowy_zapisany"
    assert "liniowy" in (historia[0].dane_po or "")


# --- Profile ubezpieczeniowe ---


def test_dane_profili_ubezpieczeniowych_pustych(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    assert uslugi_podatki.dane_profili_ubezpieczeniowych(cfg, conn, na_dzien=date(2026, 6, 1)) == ()


def test_zapisz_profil_ubezpieczonego_pesel_nigdy_nie_wraca_pelny(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uslugi_podatki.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst, imie="Jan", nazwisko="Kowalski",
        pesel="87010112349", rola="wlasciciel",
    )

    dane = uslugi_podatki.dane_profili_ubezpieczeniowych(cfg, conn, na_dzien=date(2026, 6, 1))

    assert len(dane) == 1
    assert dane[0].pesel_zamaskowany == "870101•••••"
    assert "87010112349" not in dane[0].pesel_zamaskowany


def test_zapisz_profil_ubezpieczonego_pesel_nie_trafia_do_dziennika(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    osoba_id = uslugi_podatki.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst, imie="Jan", nazwisko="Kowalski",
        pesel="87010112349", rola="wlasciciel",
    )

    historia = uslugi_podatki.pobierz_historie_ubezpieczenia(cfg, conn, osoba_id)

    assert len(historia) == 1
    assert "87010112349" not in (historia[0].dane_po or "")


def test_zapisz_okres_ubezpieczenia_z_kodem_i_zakresem(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    osoba_id = uslugi_podatki.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst, imie="Jan", nazwisko="Kowalski",
        pesel="87010112349", rola="wlasciciel",
    )
    uslugi_podatki.zapisz_okres_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst,
        ubezpieczony_id=osoba_id,
        kod_tytulu="05 11 00",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        zakres_skladek=("zdrowotne", "emerytalne"),
        podstawa_zdrowotnej="dochod",
    )

    dane = uslugi_podatki.dane_profili_ubezpieczeniowych(cfg, conn, na_dzien=date(2026, 6, 1))

    assert len(dane[0].okresy) == 1
    okres = dane[0].okresy[0]
    assert okres.kod_tytulu == "05 11 00"
    assert okres.kod_tytulu_opis == (
        "Osoba współpracująca z osobą prowadzącą pozarolniczą działalność "
        "oraz osobą fizyczną, o której mowa w art. 18 ust. 1 ustawy z 6.03.2018 r. "
        "Prawo przedsiębiorców (nie tytuł właściciela działalności)"
    )
    assert set(okres.zakres_skladek) == {"zdrowotne", "emerytalne"}
    assert okres.biezacy is True


def test_zapisz_okres_ubezpieczenia_nakladajacy_sie_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    osoba_id = uslugi_podatki.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst, imie="Jan", nazwisko="Kowalski",
        pesel="87010112349", rola="wlasciciel",
    )
    uslugi_podatki.zapisz_okres_ubezpieczenia(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba_id, kod_tytulu="05 11 00",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst="2026-06-30",
        zakres_skladek=("zdrowotne",), podstawa_zdrowotnej="dochod",
    )

    with pytest.raises(PodatkiError):
        uslugi_podatki.zapisz_okres_ubezpieczenia(
            cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba_id, kod_tytulu="05 10 00",
            obowiazuje_od_tekst="2026-03-01", obowiazuje_do_tekst=None,
            zakres_skladek=("zdrowotne",), podstawa_zdrowotnej="dochod",
        )


def test_zapisz_ulge_skladkowa_na_start_przekracza_limit_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    osoba_id = uslugi_podatki.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst, imie="Jan", nazwisko="Kowalski",
        pesel="87010112349", rola="wlasciciel",
    )
    uslugi_podatki.zapisz_okres_ubezpieczenia(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba_id, kod_tytulu="05 11 00",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        zakres_skladek=("zdrowotne",), podstawa_zdrowotnej="dochod",
    )
    dane = uslugi_podatki.dane_profili_ubezpieczeniowych(cfg, conn, na_dzien=date(2026, 6, 1))
    okres_id = dane[0].okresy[0].id

    with pytest.raises(NieprawidloweDaneError):
        uslugi_podatki.zapisz_ulge_skladkowa(
            cfg,
            conn,
            kontekst=kontekst,
            okres_ubezpieczenia_id=okres_id,
            rodzaj="ulga_na_start",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst="2026-12-31",
            podstawa_prawna="art. 18 ust. 1",
            byly_pracodawca=False,
        )


def test_zapisz_ulge_skladkowa_w_granicy_widoczna_w_odczycie(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    osoba_id = uslugi_podatki.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst, imie="Jan", nazwisko="Kowalski",
        pesel="87010112349", rola="wlasciciel",
    )
    uslugi_podatki.zapisz_okres_ubezpieczenia(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba_id, kod_tytulu="05 11 00",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        zakres_skladek=("zdrowotne",), podstawa_zdrowotnej="dochod",
    )
    dane = uslugi_podatki.dane_profili_ubezpieczeniowych(cfg, conn, na_dzien=date(2026, 6, 1))
    okres_id = dane[0].okresy[0].id

    uslugi_podatki.zapisz_ulge_skladkowa(
        cfg,
        conn,
        kontekst=kontekst,
        okres_ubezpieczenia_id=okres_id,
        rodzaj="ulga_na_start",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst="2026-06-30",
        podstawa_prawna="art. 18 ust. 1",
        byly_pracodawca=False,
    )

    dane_po = uslugi_podatki.dane_profili_ubezpieczeniowych(cfg, conn, na_dzien=date(2026, 3, 1))
    assert len(dane_po[0].okresy[0].ulgi) == 1
    assert dane_po[0].okresy[0].ulgi[0].rodzaj == "ulga_na_start"


# --- Ostrzeżenie o niezgodności nazwy urzędu z wykazem ---
#
# Trzy stany, nie dwa — patrz `uslugi.podatki._ostrzezenia_urzedu_profilu`:
#   1) kod W wykazie, nazwa NIEZGODNA -> ostrzeżenie,
#   2) kod W wykazie, nazwa ZGODNA    -> brak ostrzeżenia ("sprawdzone i zgodne"),
#   3) kod SPOZA wykazu               -> brak ostrzeżenia ("nie było czego sprawdzić").
# (2) i (3) dają ten sam pusty wynik z zupełnie różnego powodu — dlatego
# są tu jako dwa odrębne testy, nie jeden.
#
# Wpis wykazu nie ma daty początku względem profilu: data pobrania pliku nie jest początkiem urzędu,
# więc profil od wcześniejszej daty (np. 1.01.2026) dostaje ostrzeżenie tak samo jak późniejszy.


def test_profil_od_1_stycznia_2026_z_nazwa_niezgodna_ma_ostrzezenie(tmp_path, conn, kontekst):
    """Kod 1435 w wykazie to Warszawa-Śródmieście. Profil od 1.01.2026 z nazwą „US w Bolesławcu” musi mieć
    ostrzeżenie. Przed poprawką `znajdz` sprawdzał wpis na 1.01.2026, a pakowany wykaz zaczyna się 26.08.2026,
    więc ostrzeżenie było puste."""
    cfg = _cfg(tmp_path)

    wynik = uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US w Bolesławcu",
        adres_urzedu="ul. Testowa 1",
    )

    assert len(wynik.ostrzezenia) == 1
    assert "PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE" in wynik.ostrzezenia[0]


def test_zapisz_profil_kod_w_wykazie_nazwa_niezgodna_ma_ostrzezenie(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)

    wynik = uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-09-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US w Bolesławcu",
        adres_urzedu="ul. Testowa 1",
    )

    # Dwa ostrzeżenia: nazwa urzędu niezgodna z wykazem (pierwsze) i luka przed profilem od 1.01.2026.
    assert len(wynik.ostrzezenia) == 2
    assert "1435" in wynik.ostrzezenia[0]
    assert "PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE" in wynik.ostrzezenia[0]
    assert "US w Bolesławcu" in wynik.ostrzezenia[0]
    assert "2026-09-01" in wynik.ostrzezenia[1]


def test_zapisz_profil_kod_w_wykazie_nazwa_zgodna_bez_wzgledu_na_wielkosc_liter_brak_ostrzezenia(
    tmp_path, conn, kontekst
):
    cfg = _cfg(tmp_path)

    wynik = uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-09-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="urząd skarbowy w bolesławcu",
        adres_urzedu="ul. Testowa 1",
    )

    # Start 1.01.2026, pierwszy profil od 1.09.2026: sierpień i wcześniej bez profilu. Nazwa urzędu zgodna z wykazem,
    # więc jedynym ostrzeżeniem jest luka, a nie niezgodność nazwy.
    assert len(wynik.ostrzezenia) == 1
    assert "2026-09-01" in wynik.ostrzezenia[0] and "2026-01-01" in wynik.ostrzezenia[0]


def test_zapisz_profil_kod_spoza_wykazu_brak_ostrzezenia_bo_nie_bylo_czego_sprawdzic(
    tmp_path, conn, kontekst
):
    """Odróżnij od testu wyżej (nazwa zgodna): tu WYKAZ nie ma kodu 9999
    wcale, więc nie ma z czym porównać podanej nazwy — to nie jest to samo
    „brak ostrzeżenia" co „sprawdzone i zgodne"."""
    cfg = _cfg(tmp_path)

    wynik = uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-09-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="9999",
        nazwa_urzedu="Cokolwiek Zupełnie Innego",
        adres_urzedu="ul. Testowa 1",
    )

    # Kod spoza wykazu nie daje ostrzeżenia o nazwie. Jedynym ostrzeżeniem jest luka przed pierwszym profilem.
    assert len(wynik.ostrzezenia) == 1
    assert "2026-09-01" in wynik.ostrzezenia[0]


def test_zaplanuj_zmiane_profilu_kod_w_wykazie_nazwa_niezgodna_ma_ostrzezenie(tmp_path, conn, kontekst):
    """Ta sama logika musi działać przez `zaplanuj_zmiane_profilu`, nie
    tylko przez `zapisz_profil_podatkowy` — oba wywołują wspólny
    `_ostrzezenia_urzedu_profilu`."""
    cfg = _cfg(tmp_path)
    uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Test",
        adres_urzedu="ul. Testowa 1",
    )

    wynik = uslugi_podatki.zaplanuj_zmiane_profilu(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2027-01-01",
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Zupełnie Inny Urząd",
        adres_urzedu="ul. Testowa 1",
    )

    assert len(wynik.ostrzezenia) == 1
    assert "0202" in wynik.ostrzezenia[0]
    assert "URZĄD SKARBOWY W BOLESŁAWCU" in wynik.ostrzezenia[0]


def test_popraw_profil_zapisuje_stan_przed_i_po_w_dzienniku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Test",
        adres_urzedu="ul. Testowa 1",
    )
    pid = conn.execute("SELECT id FROM profil_podatkowy").fetchone()[0]

    wynik = uslugi_podatki.popraw_profil(
        cfg,
        conn,
        kontekst=kontekst,
        profil_id=pid,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="US Test",
        adres_urzedu="ul. Testowa 1",
    )

    assert wynik.profil_id == pid
    przed, po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'profil_podatkowy_poprawiony'"
    ).fetchone()
    assert (json.loads(przed)["forma_opodatkowania"], json.loads(po)["forma_opodatkowania"]) == ("liniowy", "skala")
    assert json.loads(po)["obowiazuje_od"] == json.loads(przed)["obowiazuje_od"] == "2026-01-01"


def test_pelna_historia_osoby_ma_okresy_i_ulgi_takze_usunieta(tmp_path, conn, kontekst):
    """`Pokaż pełną historię` czytał tylko wpisy o osobie, więc okres i ulga zapisane po jej dodaniu
    były niewidoczne. Ulga usunięta nie ma już wiersza, a jej zapis z `dane_przed` też ma wejść do historii.
    Kolejność: dodanie osoby, okres, ulga zapisana, ulga usunięta (id zapisów rosną)."""
    cfg = _cfg(tmp_path)
    osoba_id = uslugi_podatki.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst, imie="Jan", nazwisko="Kowalski",
        pesel="87010112349", rola="wlasciciel",
    )
    uslugi_podatki.zapisz_okres_ubezpieczenia(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba_id, kod_tytulu="05 11 00",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        zakres_skladek=("zdrowotne",), podstawa_zdrowotnej="dochod",
    )
    okres_id = uslugi_podatki.dane_profili_ubezpieczeniowych(
        cfg, conn, na_dzien=date(2026, 6, 1)
    )[0].okresy[0].id
    uslugi_podatki.zapisz_ulge_skladkowa(
        cfg, conn, kontekst=kontekst, okres_ubezpieczenia_id=okres_id, rodzaj="ulga_na_start",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst="2026-06-30",
        podstawa_prawna="art. 18 ust. 1", byly_pracodawca=False,
    )
    ulga_id = conn.execute("SELECT id FROM ulga_skladkowa").fetchone()[0]
    uslugi_podatki.usun_ulge_skladkowa(
        cfg, conn, kontekst=kontekst, ulga_id=ulga_id, potwierdzam_korekte_dra=True
    )

    historia = uslugi_podatki.pobierz_historie_ubezpieczenia(cfg, conn, osoba_id)

    assert [w.operacja for w in historia] == [
        "ubezpieczony_zapisany",
        "okres_ubezpieczenia_zapisany",
        "ulga_skladkowa_zapisana",
        "ulga_skladkowa_usunieta",
    ]


def _profil_z_dra(cfg, conn, kontekst) -> int:
    """Profil od 1 września 2026 z dwiema złożonymi DRA (wrzesień i październik): forma wchodzi do DRA."""
    wynik = uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-09-01",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE",
        adres_urzedu="ul. Testowa 1",
    )
    for okres in ("2026-09", "2026-10"):
        zlozenia_model.zapisz(
            conn, kanal="zus_dra", rodzaj="ZUS DRA", zlozono=f"{okres}-10", status="przyjete", okres=okres
        )
    return wynik.profil_id


def test_popraw_zmiana_formy_po_zlozonej_dra_ma_ostrzezenie_z_miesiacami(tmp_path, conn, kontekst):
    """Forma opodatkowania wchodzi do DRA (składka zdrowotna). Korekta formy za okres ze złożoną DRA
    przechodzi, ale wynik niesie ostrzeżenie z miesiącami do korekty DRA. Bez tego ostrzeżenia dawna forma
    zostaje w złożonej DRA bez śladu na ekranie."""
    cfg = _cfg(tmp_path)
    pid = _profil_z_dra(cfg, conn, kontekst)

    wynik = uslugi_podatki.popraw_profil(
        cfg,
        conn,
        kontekst=kontekst,
        profil_id=pid,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE",
        adres_urzedu="ul. Testowa 1",
    )

    assert len(wynik.ostrzezenia) == 1
    assert "DRA za miesiące 2026-09, 2026-10" in wynik.ostrzezenia[0]


def test_popraw_bez_zmiany_formy_nie_mowi_o_dra(tmp_path, conn, kontekst):
    """Korekta, która nie zmienia formy, nie dotyka składki zdrowotnej w DRA, więc nie ma ostrzeżenia o DRA."""
    cfg = _cfg(tmp_path)
    pid = _profil_z_dra(cfg, conn, kontekst)

    wynik = uslugi_podatki.popraw_profil(
        cfg,
        conn,
        kontekst=kontekst,
        profil_id=pid,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE",
        adres_urzedu="ul. Inna 2",
    )

    assert wynik.ostrzezenia == ()


def test_historia_zachowuje_usuniety_okres_i_jego_ulgi(tmp_path, conn, kontekst):
    """Okres 05 10 00 (kod właściciela; 05 11 00 to kod osoby współpracującej, więc program go dla właściciela
    odmawia) od 1.01.2026 z ulgą `ulga_na_start` na 2026-01..06. Program nie usuwa okresu z ulgą: najpierw ulga
    (`usun_ulge_skladkowa`), potem okres. Historia osoby zachowuje dodanie okresu, dodanie i usunięcie ulgi oraz
    usunięcie okresu. Rachunek: okres 1 zapisany, ulga 1 zapisana i usunięta, okres usunięty; po usunięciu nie
    ma wierszy okresu ani ulgi, a w historii są cztery operacje."""
    cfg = _cfg(tmp_path)
    osoba_id = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    uslugi_podatki.zapisz_okres_ubezpieczenia(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba_id, kod_tytulu="05 10 00",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None,
        zakres_skladek=("zdrowotne",), podstawa_zdrowotnej="dochod",
    )
    okres_id = conn.execute("SELECT id FROM okres_ubezpieczenia").fetchone()[0]
    uslugi_podatki.zapisz_ulge_skladkowa(
        cfg, conn, kontekst=kontekst, okres_ubezpieczenia_id=okres_id, rodzaj="ulga_na_start",
        obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst="2026-06-30",
        podstawa_prawna="art. 18 ust. 1", byly_pracodawca=False,
    )
    ulga_id = conn.execute("SELECT id FROM ulga_skladkowa").fetchone()[0]
    uslugi_podatki.usun_ulge_skladkowa(
        cfg, conn, kontekst=kontekst, ulga_id=ulga_id, potwierdzam_korekte_dra=True
    )
    uslugi_podatki.usun_okres_ubezpieczenia(
        cfg, conn, kontekst=kontekst, okres_id=okres_id, potwierdzam_korekte_dra=True
    )

    assert conn.execute("SELECT COUNT(*) FROM okres_ubezpieczenia").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM ulga_skladkowa").fetchone()[0] == 0
    historia = uslugi_podatki.pobierz_historie_ubezpieczenia(cfg, conn, osoba_id)
    operacje = [w.operacja for w in historia]
    assert operacje.count("okres_ubezpieczenia_zapisany") == 1
    assert "ulga_skladkowa_zapisana" in operacje
    assert "ulga_skladkowa_usunieta" in operacje
    assert "okres_ubezpieczenia_usuniety" in operacje


def test_zmiana_skladki_recznej_za_rozliczony_miesiac_zapisuje_korekte_w_dzienniku_i_komunikacie(
    tmp_path, conn, kontekst
):
    """Składka ręczna za 2026-07 wpisana na 1234,56 zł, potem zmiana na 1300,00 zł po wpłacie składki właściciela
    za lipiec 2026 (miesiąc rozliczony). Rachunek: zmiana kwoty przelicza 2026-07, więc bez potwierdzenia odmowa;
    z potwierdzeniem zapis, komunikat wymienia 2026-07 do korekty DRA, a dziennik ma `miesiace_do_korekty_dra`
    z tym samym miesiącem. Pierwszy zapis bez wpłaty nie ma korekty (komunikat bez ostrzeżenia)."""
    cfg = _cfg(tmp_path)
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    # Ręczna kwota ma sens tylko za miesiąc, którego program nie liczy: Mały ZUS Plus od połowy miesiąca
    # (kod właściciela 05 90 00, ulga maly_zus_plus, podstawa MZP na rok). Pełny ZUS 05 10 00 program liczy sam
    # i odrzuca ręczną kwotę, więc tu nie pasuje.
    uslugi_podatki.zapisz_okres_ubezpieczenia(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba, kod_tytulu="05 90 00",
        obowiazuje_od_tekst="2026-07-13", obowiazuje_do_tekst=None,
        zakres_skladek=("emerytalne", "zdrowotne"), podstawa_zdrowotnej="dochod",
    )
    okres_id = conn.execute("SELECT id FROM okres_ubezpieczenia").fetchone()[0]
    uslugi_podatki.zapisz_ulge_skladkowa(
        cfg, conn, kontekst=kontekst, okres_ubezpieczenia_id=okres_id, rodzaj="maly_zus_plus",
        obowiazuje_od_tekst="2026-07-13", obowiazuje_do_tekst=None,
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych", byly_pracodawca=None,
    )
    uslugi_podatki.zapisz_podstawe_mzp(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba, rok=2026,
        kwota_tekst="2465,76", potwierdzam_korekte_dra=False,
    )
    pierwszy = uslugi_podatki.zapisz_skladke_reczna(
        cfg, conn, kontekst=kontekst, miesiac="2026-07", kwota_tekst="1234,56",
    )
    assert "korektę DRA" not in pierwszy, pierwszy

    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 8, 10),
        okres="2026-07",
        kwota=Decimal("1000.00"),
    )
    with pytest.raises(NieprawidloweDaneError, match="korekty DRA"):
        uslugi_podatki.zapisz_skladke_reczna(
            cfg, conn, kontekst=kontekst, miesiac="2026-07", kwota_tekst="1300,00",
        )

    zmiana = uslugi_podatki.zapisz_skladke_reczna(
        cfg, conn, kontekst=kontekst, miesiac="2026-07", kwota_tekst="1300,00",
        potwierdzam_korekte_dra=True,
    )
    assert "korektę DRA" in zmiana and "2026-07" in zmiana, zmiana
    dane_po = json.loads(
        conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'skladka_reczna_zapisana' ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
    )
    assert dane_po["miesiace_do_korekty_dra"] == ["2026-07"]


def test_popraw_osobe_nazwisko_w_dziennik_przed_i_po_pesel_bez_zmian(tmp_path, conn, kontekst):
    """Zmiana nazwiska Testowy na Nowak. PESEL 90010100016 (fikcyjny) zostaje; dziennik ma stare
    nazwisko w `dane_przed` i nowe w `dane_po` (operacja `ubezpieczony_poprawiony`). Rachunek: jeden wiersz
    dziennika, odczyt z bazy zwraca `Nowak` i ten sam PESEL."""
    cfg = _cfg(tmp_path)
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )

    uslugi_podatki.popraw_osobe_ubezpieczenia(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba, imie="Jan", nazwisko="Nowak"
    )

    assert tuple(conn.execute("SELECT imie, nazwisko, pesel FROM ubezpieczony").fetchone()) == (
        "Jan", "Nowak", "90010100016",
    )
    przed, po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'ubezpieczony_poprawiony'"
    ).fetchall()[0]
    assert json.loads(przed)["nazwisko"] == "Testowy"
    assert json.loads(po)["nazwisko"] == "Nowak"


def test_historia_osoby_ma_poprawke_podstawy_z_etatu_z_ubezpieczony_id(tmp_path, conn, kontekst):
    """Uwaga z recenzji 7 i 10: wpis poprawki podstawy z etatu niesie `ubezpieczony_id`, więc trafia do historii osoby.
    Rachunek: okno od 2026-07 bez końca, poprawka kwoty na 5000,00 zł bez wpłat (bez potwierdzenia); historia
    ma `podstawa_etatu_poprawiona` z `ubezpieczony_id` osoby."""
    cfg = _cfg(tmp_path)
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=osoba, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4806.00")
    )
    okno = conn.execute("SELECT id FROM podstawa_etatu").fetchone()[0]

    uslugi_podatki.popraw_podstawe_etatu(
        cfg, conn, kontekst=kontekst, okno_id=okno, miesiac_od="2026-07", miesiac_do=None,
        kwota_tekst="5000,00", potwierdzam_korekte_dra=False,
    )

    historia = uslugi_podatki.pobierz_historie_ubezpieczenia(cfg, conn, osoba)
    assert "podstawa_etatu_poprawiona" in [w.operacja for w in historia]


def test_usuniecie_okna_mowi_ktore_zamknieto_i_od_ktorego_miesiaca_brak_podstawy(tmp_path, conn, kontekst):
    """Uwaga z recenzji 8: usunięcie okna wpisanego po otwartym oknie zostawia poprzednie zamknięte, a komunikat to
    mówi. Rachunek: okno A od 2026-01 bez końca; okno B od 2026-07 bez końca zamyka A na 2026-06 (miesiąc przed
    początkiem B). Usunięcie B: A zostaje zamknięte na 2026-06, a od 2026-07 nie ma podstawy z etatu. Brak wpłat,
    więc nie ma korekty DRA."""
    cfg = _cfg(tmp_path)
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=osoba, miesiac_od="2026-01", miesiac_do=None, kwota=Decimal("4806.00")
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=osoba, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("5000.00")
    )
    okno_b = conn.execute("SELECT id FROM podstawa_etatu WHERE miesiac_od = '2026-07'").fetchone()[0]

    tekst = uslugi_podatki.usun_podstawe_etatu(
        cfg, conn, kontekst=kontekst, okno_id=okno_b, potwierdzam_korekte_dra=False
    )

    assert "Okno od 2026-01 zostaje zamknięte na 2026-06." in tekst
    assert "Od 2026-07 nie ma podstawy z etatu." in tekst


def test_dziennik_poprawki_podstawy_z_etatu_ma_osobe_i_kwoty_przed_i_po(tmp_path, conn, kontekst):
    """Treść wpisu poprawki podstawy z etatu: `dane_przed` i `dane_po` niosą `ubezpieczony_id` osoby oraz kwotę
    sprzed i po. Rachunek: okno od 2026-07 bez końca za 4806,00 zł, poprawka na 5000,00 zł (bez wpłat, bez
    potwierdzenia). Oczekiwane: przed `ubezpieczony_id` = osoba i kwota `4806.00`; po kwota `5000.00`."""
    cfg = _cfg(tmp_path)
    osoba = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=osoba, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4806.00")
    )
    okno = conn.execute("SELECT id FROM podstawa_etatu").fetchone()[0]

    uslugi_podatki.popraw_podstawe_etatu(
        cfg, conn, kontekst=kontekst, okno_id=okno, miesiac_od="2026-07", miesiac_do=None,
        kwota_tekst="5000,00", potwierdzam_korekte_dra=False,
    )

    przed, po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'podstawa_etatu_poprawiona'"
    ).fetchall()[0]
    assert json.loads(przed)["ubezpieczony_id"] == osoba
    assert json.loads(przed)["kwota"] == "4806.00"
    assert json.loads(po)["ubezpieczony_id"] == osoba
    assert json.loads(po)["kwota"] == "5000.00"


def test_usluga_profil_od_startu_dopisany_przed_pozniejszym_dostaje_koniec(tmp_path, conn, kontekst):
    """Start 1.01.2026 z konfiguracji. Profil liniowy od 1.09.2026, potem profil liniowy od startu. Usługa zapisu zamyka
    nowy profil 31.08.2026 zamiast odmawiać nakładania. Oba profile zostają w kartotece."""
    cfg = _cfg(tmp_path)
    argumenty = dict(
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Pierwszy Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Testowa 1",
    )
    uslugi_podatki.zapisz_profil_podatkowy(cfg, conn, kontekst=kontekst, obowiazuje_od_tekst="2026-09-01", **argumenty)
    uslugi_podatki.zapisz_profil_podatkowy(cfg, conn, kontekst=kontekst, obowiazuje_od_tekst="2026-01-01", **argumenty)
    conn.commit()

    profile = sorted(podatki_profil.lista(conn), key=lambda p: p.obowiazuje_od)
    assert [(p.obowiazuje_od, p.obowiazuje_do) for p in profile] == [
        (date(2026, 1, 1), date(2026, 8, 31)),
        (date(2026, 9, 1), None),
    ]
