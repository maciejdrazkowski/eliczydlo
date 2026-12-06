"""Testy `uslugi.zwolnienie_vat` — licznik limitu zwolnienia z VAT
(art. 113 ustawy o VAT) i jego pozycja w Skrzynce pracy.

Rachunek ręczny: limit 2026 to 240 000,00 zł (`stawki_2026`). Proporcja
z art. 113 ust. 9 dla rozpoczęcia 1.07.2026: 184 dni działalności
(lipiec 31 + sierpień 31 + wrzesień 30 + październik 31 + listopad 30 +
grudzień 31) z 365 dni roku, czyli 240 000 × 184/365 = 120 986,3013…
→ 120 986,30 zł (grosze, HALF_UP). Progi: ostrzeżenie od 192 000,00 zł
(80%), alarm od 228 000,00 zł (95%). Dane faktur są fikcyjne; kwoty
wchodzą do rejestru VAT przez ten sam kod co produkcja
(`rejestr_vat.model.zasilanie_sprzedaz`)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import stawki
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zwolnienie_vat
from tests.conftest import NIP_TESTOWY
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

DZISIAJ = date(2026, 8, 29)
ROK = 2026
LIMIT_2026 = Decimal("240000.00")
LIMIT_2027 = Decimal("240000.00")
DZISIAJ_2027 = date(2027, 3, 15)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(
    tmp_path: Path,
    *,
    data_rozpoczecia: date = date(2026, 1, 1),
    status_vat: str = "niezarejestrowany",
) -> core_config.Konfiguracja:
    """Konfiguracja JDG: status VAT w `config.toml` zna tylko
    „niezarejestrowany" i „czynny" — „zwolniony" przychodzi wyłącznie
    z profilu podatkowego (`podatki.profil.STATUSY_VAT`), więc testy
    zwolnienia zakładają profil w bazie."""
    return core_config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {
                "data_rozpoczecia": data_rozpoczecia,
                "status_vat": status_vat,
            },
            "podatki": {"kod_urzedu_skarbowego": "2213"},
            "jpk": {"kwota_przychodu_2024": "1000"},
        },
    )


def _profil_zwolniony(conn: sqlite3.Connection, od: date = date(2026, 1, 1)) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="skala",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )


def _sprzedaz(
    conn: sqlite3.Connection,
    stawka: str,
    netto: str,
    *,
    numer: str = "FV/2026/1",
    data: str = "2026-09-05",
) -> None:
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=numer, data=data, pozycje=((stawka, netto, "0.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)


# --- licznik -----------------------------------------------------------------


def test_limit_roku_z_modulu_stawek():
    assert zwolnienie_vat.limit_roku(ROK) == LIMIT_2026


def test_limit_roku_nieogloszonego_to_odmowa():
    with pytest.raises(
        RuntimeError, match="Brak zakodowanych stawek podatkowych dla roku 2025"
    ):
        zwolnienie_vat.limit_roku(2025)


def test_czynny_podatnik_nie_ma_licznika(conn, tmp_path: Path):
    cfg = _cfg(tmp_path, status_vat="czynny")
    assert zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=DZISIAJ) is None


def test_licznik_sumuje_wszystkie_stawki_netto(conn, tmp_path: Path):
    # Ręcznie: 5 000 (zw) + 2 000 (0%) + 3 000 (5%) + 4 000 (8%) + 10 000 (23%)
    # = 24 000,00 zł, czyli 10% limitu — poziom cisza.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "5000.00", numer="FV/2026/1")
    _sprzedaz(conn, "0", "2000.00", numer="FV/2026/2")
    _sprzedaz(conn, "5", "3000.00", numer="FV/2026/3")
    _sprzedaz(conn, "8", "4000.00", numer="FV/2026/4")
    _sprzedaz(conn, "23", "10000.00", numer="FV/2026/5")
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.uzycie == Decimal("24000.00")
    assert licznik.limit == LIMIT_2026
    assert licznik.procent == Decimal("10")
    assert licznik.poziom == "cisza"


def test_prog_ostrzezenia_80_procent(conn, tmp_path: Path):
    # 200 000,00 zł = 83% limitu (200 000 ≥ 192 000), poniżej 228 000.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00")
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.poziom == "ostrzezenie"
    assert licznik.procent == Decimal("83")
    assert "83% limitu zwolnienia z VAT (200000,00 z 240000,00 zł)" in (
        licznik.zdanie_naruszenia()
    )


def test_prog_alarmu_95_procent(conn, tmp_path: Path):
    # 230 000,00 zł = 95,8% limitu (≥ 228 000), poniżej limitu.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "230000.00")
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.poziom == "alarm"
    assert licznik.procent == Decimal("95")  # w dół: 95,83 → 95
    assert licznik.zdanie_naruszenia().startswith("Sprzedaż narastająco w 2026 r.")


def test_przekroczony_limit(conn, tmp_path: Path):
    # 240 000,00 zł dokładnie to już przekroczenie progu ust. 5? Nie:
    # art. 113 ust. 1 zwalnia, gdy sprzedaż NIE przekroczyła limitu,
    # więc równość z limitem jest ostatnim bezpiecznym złotóworem;
    # poziom „przekroczony" zaczyna się od uzycie >= limit, bo od
    # sprzedaży nad 240 000,00 zł zwolnienie traci moc.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "240000.00")
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.poziom == "przekroczony"


def test_korekta_zmniejsza_zuzycie(conn, tmp_path: Path):
    # Sprzedaż 250 000,00 zł i ujemny składnik −10 000,00 zł dają razem
    # 240 000,00 zł. W produkcji ujemny wiersz rejestru pochodzi z korekty
    # (znak − z `stan_przed`, `rejestr_vat.model.zasilanie_sprzedaz`); tu
    # liczy się samo to, że ujemne kolumny K_ zmniejszają sumę licznika.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00", numer="FV/2026/1")
    _sprzedaz(
        conn,
        "23",
        "-10000.00",
        numer="FV/2026/2",
    )
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.uzycie == Decimal("240000.00")
    assert licznik.poziom == "przekroczony"


def test_proporcja_od_rozpoczecia_w_trakcie_roku(conn, tmp_path: Path):
    # 1.07.2026 → 184/365 × 240 000 = 120 986,30 zł (rachunek w docstringu).
    _profil_zwolniony(conn)
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 1)),
        conn,
        rok=ROK,
        dzisiaj=DZISIAJ,
    )
    assert licznik is not None
    assert licznik.limit == Decimal("120986.30")
    # 80% tej proporcji to 96 789,04 zł: sprzedaż 96 789,04 właśnie
    # wchodzi na poziom ostrzeżenia (ułamek grosza po granicy w dół).
    _sprzedaz(conn, "23", "96789.04")
    licznik_po_sprzedazy = zwolnienie_vat.licznik(
        _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 1)),
        conn,
        rok=ROK,
        dzisiaj=DZISIAJ,
    )
    assert licznik_po_sprzedazy is not None
    assert licznik_po_sprzedazy.poziom == "ostrzezenie"


def test_proporcja_w_roku_przestepnym_wlicza_366_dni():
    # 2028: 366 dni; start 1.07.2028 = 184 dni działalności;
    # 240 000 × 184/366 = 120 655,7377… → 120 655,74 zł. Liczone
    # wprost na funkcji proporcji, bo modułu stawek 2028 jeszcze nie ma
    # i `licznik` słusznie by odmówił.
    assert zwolnienie_vat._limit_w_proporcji(
        Decimal("240000.00"), date(2028, 7, 1), 2028
    ) == Decimal("120655.74")


def test_status_profilu_wygrywa_z_config_toml(conn, tmp_path: Path):
    # config.toml mówi „czynny", profil „zwolniony": licznik istnieje —
    # pierwszeństwo profilu, tak jak w `podatki.profil.status_vat_biezacy`.
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, status_vat="czynny")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None


def test_fakty_z_rejestru_poza_rokiem_nie_wliczaja_sie(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz(
        conn, "23", "100000.00", numer="FV/2025/1", data="2025-12-15"
    )
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.uzycie == Decimal("0.00")
    assert licznik.poziom == "cisza"


# --- pozycja w Skrzynce pracy ------------------------------------------------


def test_skrzynka_pokazuje_pozycje_limitu_dla_zwolnionego(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ
    )
    pozycje = [p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026"]
    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert pozycja.zrodlo == "VAT"
    assert pozycja.cel_nawigacji == "VAT i JPK"
    assert "art. 113 ust. 5" in pozycja.zdanie
    assert "art. 96 ust. 5 pkt 2" in pozycja.zdanie
    assert "bez wyłączeń z art. 113 ust. 2" in pozycja.zdanie
    assert "VAT-R" in pozycja.naprawa
    assert pozycja.termin is None


def test_skrzynka_nie_pokazuje_limitu_cynnemu_i_pod_progiem(conn, tmp_path: Path):
    _sprzedaz(conn, "23", "1000.00")  # niezarejestrowany (config), cisza
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path, status_vat="czynny"), conn, dzisiaj=DZISIAJ
    )
    assert not [p for p in wynik.pozycje if p.identyfikator.startswith("vat-limit")]
    wynik_zwolniony = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ
    )
    assert not [
        p for p in wynik_zwolniony.pozycje if p.identyfikator.startswith("vat-limit")
    ]
    assert wynik_zwolniony.bledy_zrodel == ()


def test_skrzynka_ostrzezenie_ma_wage_srednia(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.waga == "Średni"
    assert "próg ostrzeżenia 80%" in pozycja.zdanie


def test_brak_stawek_roku_to_blad_zrodla_nie_awaria_skrzynki(
    conn, tmp_path: Path
):
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00", numer="FV/2025/1", data="2025-11-20")
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ, rok=2025
    )
    bledy_limitu = [b for b in wynik.bledy_zrodel if b[0] == "Limit zwolnienia VAT"]
    assert len(bledy_limitu) == 1
    assert "Brak zakodowanych stawek podatkowych dla roku 2025" in bledy_limitu[0][1]
    # Reszta skrzynki liczy się dalej.
    assert wynik.pozycje or wynik.bledy_zrodel

# --- pole limitu na każdy rok ze stawkami -------------------------------------


def test_limit_2027_z_rejestru_regul():
    """Rejestr reguł zna limit zwolnienia z VAT na 2027 r. (ta sama kwota
    i ten sam akt co w 2026: art. 113 ust. 1 ustawy o VAT, t.j. Dz.U.
    2026 poz. 1263), więc `limit_roku(2027)` nie odmawia i licznik roku
    2027 policzy się."""
    assert zwolnienie_vat.limit_roku(2027) == LIMIT_2027


def test_kazdy_rok_ze_stawkami_ma_pole_limitu():
    """Rok z modułem stawek BEZ pola `LIMIT_ZWOLNIENIA_VAT_ART113` odmówi
    dopiero w dniu użycia licznika; ten test pada od razu. MUTACJA-DOWOD:
    usunięcie pola z `stawki_2026.py` czerwieni asercję na rok 2026."""
    for rok in range(2026, 2036):
        if not stawki.czy_dostepne(rok):
            continue
        modul = stawki.pobierz_modul_stawek(rok)
        limit = getattr(modul, "LIMIT_ZWOLNIENIA_VAT_ART113", None)
        assert isinstance(limit, Decimal), (
            f"stawki_{rok} nie ma pola LIMIT_ZWOLNIENIA_VAT_ART113 — "
            "licznik zwolnienia z VAT dla tego roku odmówi"
        )


def test_rejestr_ma_okna_limitu_na_2027_a_nie_na_2028():
    """Grudniowa karta gotowości roku: 2027 jest kompletny (nic nie
    ostrzega), 2028 ma brak limitu VAT — więc w grudniu 2027 skrzynka
    każe sprawdzić Dziennik Ustaw, zanim program wciągnie starą kwotę
    w nowy rok."""
    assert rejestr_regul.brakujace(date(2027, 7, 1)) == ()
    assert rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113 in set(
        rejestr_regul.brakujace(date(2028, 7, 1))
    )


def test_licznik_na_rok_2027_liczy_sie_z_rejestru(conn, tmp_path: Path):
    # Limit 2027 = 240 000,00 zł z rejestru; sprzedaż 250 000,00 zł
    # przekracza limit jeszcze w 2027 r. Sprzedaż roku poprzedniego (2026)
    # jest pusta, więc zwolnienie w 2027 na ten moment obowiązuje.
    _profil_zwolniony(conn, od=date(2027, 1, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2027/1", data="2027-09-05")
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path), conn, rok=2027, dzisiaj=DZISIAJ_2027
    )
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)
    assert licznik.limit == LIMIT_2027
    assert licznik.uzycie == Decimal("250000.00")
    assert licznik.poziom == "przekroczony"


# --- rok poprzedni: utrata prawa ----------------------------------------------


def _sprzedaz_2026_nad_limit(conn: sqlite3.Connection, netto: str, numer: str) -> None:
    _sprzedaz(conn, "23", netto, numer=numer, data="2026-09-05")


def test_utrata_prawa_z_roku_poprzedniego_zabiera_zwolnienie(
    conn, tmp_path: Path
):
    # 2026: sprzedaż 250 000,00 zł > limit 240 000,00 zł — prawo utracone
    # w 2026 r. (art. 113 ust. 5). 2027: zwolnienie nie przysługuje od
    # 1 stycznia, bo art. 113 ust. 1 liczy sprzedaż w poprzednim ani
    # bieżącym roku; licznik zwraca odmowę, nie „zużycie".
    _profil_zwolniony(conn)
    _sprzedaz_2026_nad_limit(conn, "250000.00", "FV/2026/1")
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path), conn, rok=2027, dzisiaj=DZISIAJ_2027
    )
    assert isinstance(licznik, zwolnienie_vat.UtrataPrawaWRoku)
    assert licznik.rok == 2027
    assert licznik.rok_utraty == 2026
    assert licznik.suma == Decimal("250000.00")
    assert licznik.limit == Decimal("240000.00")
    # Ręcznie: 250 000 / 240 000 = 104,16% → w dół 104%.
    assert licznik.procent == Decimal("104")
    # Powrót: koniec 2026 + rok = koniec 2027, więc najwcześniej 1.01.2028.
    assert licznik.najwczesniejszy_powrot == 2028
    assert licznik.zdanie_naruszenia() == (
        "Sprzedaż narastająco w 2026 r. doszła 104% limitu zwolnienia "
        "z VAT (250000,00 z 240000,00 zł)"
    )


def test_suma_rowna_limitowi_poprzedniego_roku_zachowuje_zwolnienie(
    conn, tmp_path: Path
):
    # Art. 113 ust. 1 zwalnia, gdy sprzedaż limitu NIE przekroczyła:
    # równość 240 000,00 zł z limitem prawa nie odbiera (granica
    # prawna, ostrzejsza niż próg poziomu „przekroczony").
    _profil_zwolniony(conn)
    _sprzedaz_2026_nad_limit(conn, "240000.00", "FV/2026/1")
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path), conn, rok=2027, dzisiaj=DZISIAJ_2027
    )
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)


def test_utrata_liczona_z_proporcja_roku_rozpoczecia(conn, tmp_path: Path):
    # Start w połowie roku (jak w testach proporcji wyżej): limit 2026
    # w proporcji 184/365 = 120 986,30 zł. Sprzedaż 125 000,00 zł
    # przekracza ten zredukowany limit, choć pełne 240 000 zł nie zostało
    # osiągnięte — i to wystarcza do utraty prawa na 2027 r.
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 1))
    _sprzedaz_2026_nad_limit(conn, "125000.00", "FV/2026/1")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=2027, dzisiaj=DZISIAJ_2027)
    assert isinstance(licznik, zwolnienie_vat.UtrataPrawaWRoku)
    assert licznik.limit == Decimal("120986.30")
    assert licznik.suma == Decimal("125000.00")
    assert licznik.procent == Decimal("103")  # 103,3% → w dół


def test_dzialalnosc_rozpoczeta_w_roku_nie_ocenia_roku_poprzedniego(
    conn, tmp_path: Path
):
    # Firma ruszyła 1.07.2027. W bazie został jednak wiersz sprzedaży z
    # 2026 r. (skutek błędu importu albo korekty sprzed rozpoczęcia):
    # strażnik `data_rozpoczecia.year <= rok - 1` ma taką danę pominąć —
    # w roku poprzednim firmy nie było, więc limit proporcji byłby zerem
    # i każda suma „przekraczała" zero.
    _profil_zwolniony(conn, od=date(2027, 1, 1))
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2027, 7, 1))
    _sprzedaz_2026_nad_limit(conn, "1000.00", "FV/2026/0")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=2027, dzisiaj=DZISIAJ_2027)
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)


def test_rok_poprzedni_bez_stawek_nie_wywala_licznika(conn, tmp_path: Path):
    # Działalność od 1.06.2025, rok licznika 2026: rok poprzedni (2025)
    # nie ma modułu stawek, więc nie da się go ocenić — program pomija go
    # bez zgadywania i liczy 2026, zamiast odmówić albo wymyślić limit.
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2025, 6, 1))
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=DZISIAJ)
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)
    assert licznik.uzycie == Decimal("0.00")


# --- pozycje skrzynki: rok następny i utrata prawa ---------------------------


def test_skrzynka_przekroczony_mowi_o_skutku_na_rok_nastepny(
    conn, tmp_path: Path
):
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert "Skutek sięga roku następnego" in pozycja.zdanie
    assert "poprzednim ani bieżącym roku podatkowym" in pozycja.zdanie
    assert "w 2027 r. zwolnienie nie przysługuje" in pozycja.zdanie
    assert "najwcześniej od 1 stycznia 2028 r." in pozycja.zdanie
    assert "art. 113 ust. 11" in pozycja.zdanie


def test_skrzynka_utrata_prawa_pozycja(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz_2026_nad_limit(conn, "250000.00", "FV/2026/1")
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ_2027
    )
    pozycje = [p for p in wynik.pozycje if p.identyfikator == "vat-utrata:2027"]
    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert pozycja.waga == "Wysoki"
    assert pozycja.zrodlo == "VAT"
    assert pozycja.cel_nawigacji == "VAT i JPK"
    assert pozycja.tytul == "W 2027 r. zwolnienie z VAT nie przysługuje"
    assert "104% limitu zwolnienia z VAT (250000,00 z 240000,00 zł)" in (
        pozycja.zdanie
    )
    assert "utracono w 2026 r." in pozycja.zdanie
    assert "w 2027 r. zwolnienie nie przysługuje" in pozycja.zdanie
    assert "najwcześniej od 1 stycznia 2028 r." in pozycja.zdanie
    assert "art. 113 ust. 11" in pozycja.zdanie
    assert "VAT-R" in pozycja.naprawa
    assert pozycja.termin is None
    # Pozycji licznika roku 2027 przy utraconym prawie nie ma: jedno
    # zdanie o stanie prawa zamiast pozornego „zużycia".
    assert not [p for p in wynik.pozycje if p.identyfikator == "vat-limit:2027"]
