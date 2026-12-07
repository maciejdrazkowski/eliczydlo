"""Testy `podatki.danina_solidarnosciowa` — 4% nadwyżki podstawy
ponad 1 000 000 zł, dla roku o jednolitej formie skala/liniowy. Stan
„nie należy się" jest tu POZYTYWNYM wynikiem, nie brakiem — testowany na
równi z rachunkiem samym. Oczekiwane kwoty policzone RĘCZNIE, nie
testowaną funkcją."""

from __future__ import annotations

from eliczydlo.bledy import KpirError, PodatkiError
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import danina_solidarnosciowa, pit36_roczny, profil as podatki_profil, stawki, wplaty
from tests.conftest import zasiej_zbieg_tytulow


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date = date(2026, 1, 1),
    obowiazuje_do: date | None = None,
    forma_opodatkowania: str = "skala",
    status_vat: str = "czynny",
    czestotliwosc_jpk: str = "miesieczna",
    kod_urzedu_skarbowego: str = "1435",
    nazwa_urzedu: str = "Urząd Skarbowy Warszawa-Śródmieście",
    adres_urzedu: str = "ul. Marszałkowska 100/102",
) -> int:
    """Parametry jawne, nie `**nadpisz` + `dict.update` — ten sam powód co
    `_profil_skala` w `test_podatki_pit36_roczny.py`: nowy plik nie ma
    powodu przenosić cudzego długu mypy."""
    return podatki_profil.zapisz(
        conn,
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=obowiazuje_do,
        forma_opodatkowania=forma_opodatkowania,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        kod_urzedu_skarbowego=kod_urzedu_skarbowego,
        nazwa_urzedu=nazwa_urzedu,
        adres_urzedu=adres_urzedu,
    )


def _zaksieguj_przychod(conn: sqlite3.Connection, miesiac: str, kwota: str, nr: int) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=int(miesiac[:4]),
        miesiac=miesiac,
        data_zdarzenia=date.fromisoformat(f"{miesiac}-10"),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis=f"Faktura {nr}",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def _remanent_poczatkowy(conn: sqlite3.Connection, rok: int, *, wartosc: str = "0") -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal(wartosc)
    )


def _zamknij_rok(
    conn: sqlite3.Connection,
    rok: int,
    *,
    remanent_koncowy: str = "0",
    pomin_miesiac: int | None = None,
) -> None:
    for m in range(1, 13):
        if m == pomin_miesiac:
            continue
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal(remanent_koncowy)
    )


def _wplac_zdrowotna(conn: sqlite3.Connection, rok: int, kwota_miesieczna: str) -> None:
    """Składka zdrowotna za każdy miesiąc roku, wpłacona 20. dnia tego
    samego miesiąca. Wpłaty roku `rok` wchodzą do odliczenia tego roku
    (składka zapłacona w roku podatkowym)."""
    for m in range(1, 13):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            data_wplaty=date(rok, m, 20),
            okres=f"{rok}-{m:02d}",
            kwota=Decimal(kwota_miesieczna),
        )


# --- stan normalny: "nie należy się" -------------------------------------


def test_ponizej_progu_danina_nie_jest_nalezna(conn: sqlite3.Connection):
    """Ten stan jest OCZEKIWANY dla jednoosobowej działalności — nie jest
    brzegowym przypadkiem, jest tym, co program w praktyce pokaże."""
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "skala"
    assert dane.podstawa_zrodlowa == Decimal("50000")
    assert dane.prog == Decimal("1000000")
    assert dane.stawka == Decimal("0.04")
    assert dane.nadwyzka == Decimal("0")
    assert dane.danina_nalezna == Decimal("0.00")
    assert dane.czy_nalezna is False


def test_ponizej_progu_wydruk_mowi_wprost_ze_nie_nalezna(conn: sqlite3.Connection):
    """Milcząca funkcja zwracająca zero jest nie do odróżnienia od
    funkcji, która się nie policzyła — wydruk ma to nazwać."""
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    wydruk = danina_solidarnosciowa.formatuj_wydruk(dane)

    assert "NIE JEST należna" in wydruk
    assert "50000" in wydruk
    assert "1000000" in wydruk
    # Wynik z danych programu, nie „brak danych”: program nie zna dochodu z pracy.
    assert "nie brak danych" not in wydruk
    assert "program nie zna" in wydruk


# --- stan normalny: danina należna, obie formy ----------------------------


def test_powyzej_progu_skala_liczy_4_procent_nadwyzki(conn: sqlite3.Connection):
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "skala"
    assert dane.podstawa_zrodlowa == Decimal("1300000")
    assert dane.nadwyzka == Decimal("300000")
    # 300 000 × 4% = 12 000,00.
    assert dane.danina_nalezna == Decimal("12000.00")
    assert dane.czy_nalezna is True


def test_powyzej_progu_liniowy_liczy_4_procent_nadwyzki(conn: sqlite3.Connection):
    rok = 2026
    _profil(conn, forma_opodatkowania="liniowy")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "liniowy"
    # PIT-36L bez żadnej wpłaconej składki zdrowotnej: podstawa = dochód,
    # bez odliczenia (odliczenie_skladki_zdrowotnej == 0 tutaj).
    assert dane.podstawa_zrodlowa == Decimal("1300000")
    assert dane.nadwyzka == Decimal("300000")
    assert dane.danina_nalezna == Decimal("12000.00")
    assert dane.czy_nalezna is True


def test_powyzej_progu_wydruk_pokazuje_kwote_i_rachunek(conn: sqlite3.Connection):
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    wydruk = danina_solidarnosciowa.formatuj_wydruk(dane)

    assert "NALEŻNA" in wydruk
    assert "12000.00" in wydruk
    assert "300000" in wydruk


# --- odmowy: rok o formie niejednolitej ------------------------------------


def test_odmawia_dla_roku_o_formie_mieszanej(conn: sqlite3.Connection):
    rok = 2026
    _profil(conn, forma_opodatkowania="skala", obowiazuje_do=date(rok, 6, 30))
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(rok, 7, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok)

    with pytest.raises(PodatkiError) as wyjatek:
        danina_solidarnosciowa.wylicz(conn, rok)
    assert "skala" in str(wyjatek.value)
    assert "liniowy" in str(wyjatek.value)


def test_odmawia_dla_roku_na_ryczalcie(conn: sqlite3.Connection):
    """Forma JEDNOLITA przez cały rok, ale inna niż skala/liniowy — danina
    sumuje tylko te dwie z definicji art. 30h ust. 2, więc
    ryczałt odmawia dokładnie tak samo jak forma mieszana."""
    rok = 2026
    _profil(conn, forma_opodatkowania="ryczalt")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok)

    with pytest.raises(PodatkiError, match="ryczalt"):
        danina_solidarnosciowa.wylicz(conn, rok)


# --- odmowy: kompletność i stawki -------------------------------------------


def test_odmawia_dla_roku_z_niezamknietym_miesiacem(conn: sqlite3.Connection):
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok, pomin_miesiac=6)

    with pytest.raises(KpirError, match="2026-06"):
        danina_solidarnosciowa.wylicz(conn, rok)


def test_odmawia_dla_roku_bez_modulu_stawek(conn: sqlite3.Connection):
    with pytest.raises(PodatkiError, match="2028"):
        danina_solidarnosciowa.wylicz(conn, 2028)


def test_stawki_sprawdzane_przed_kompletnoscia(conn: sqlite3.Connection):
    """Ten sam porządek odmów co `pit36_roczny.wylicz`/`pit36l_roczny
    .wylicz` — brak modułu stawek ma przebić się PRZED odczytem
    remanentów, nawet gdy baza jest zupełnie pusta."""
    with pytest.raises(PodatkiError):
        danina_solidarnosciowa.wylicz(conn, 2028)


# --- spójność z pit36_roczny -----------------------------------------------


def test_podstawa_zrodlowa_to_dokladnie_podstawa_z_pit36_roczny(conn: sqlite3.Connection):
    """Jedno źródło liczby — danina nie ma własnej kopii wzoru skali."""
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok, wartosc="1000")
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok, remanent_koncowy="200")

    dane_pit36 = pit36_roczny.wylicz(conn, rok)
    dane_danina = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane_danina.podstawa_zrodlowa == dane_pit36.podstawa_opodatkowania


# --- zaokrąglenie -----------------------------------------------


def test_danina_nalezna_nadwyzka_realistyczna_dokladna_kwota(conn: sqlite3.Connection):
    """Uwaga, nie tylko test: `danina_nalezna` w tym module
    deklaruje ROUND_HALF_UP do pełnego grosza (`quantize(_GROSZ,
    rounding=ROUND_HALF_UP)` na `nadwyzka * stawka_daniny`), ale
    `nadwyzka` NIGDY nie jest niczym innym niż CAŁKOWITĄ liczbą złotych
    w prawdziwym potoku: `podstawa_zrodlowa` pochodzi WYŁĄCZNIE z
    `pit36_roczny.wylicz.podstawa_opodatkowania` albo
    `pit36l_roczny.wylicz.podstawa_opodatkowania` — OBIE już
    zaokrąglone do pełnych złotych (`_ZLOTY`) w SWOICH modułach, zanim
    ten moduł je zobaczy (patrz ich własne testy). `prog` (1 000 000
    zł) jest też całkowity. Różnica dwóch liczb całkowitych jest
    całkowita, a stawka_daniny = 4% = 0,04 ma dokładnie DWA miejsca po
    przecinku — całkowita_liczba × 0,04 ma WIĘC ZAWSZE co najwyżej dwa
    miejsca po przecinku (0,04 = 4/100, żadna wielokrotność całkowita nie
    wytwarza trzeciej cyfry), więc `quantize(_GROSZ, ...)` w tej funkcji
    nigdy nie ma nic do rozstrzygnięcia — to jest operacja tożsamościowa
    na już-czystej liczbie, niezależnie od wybranego trybu.

    Sprawdzone przeszukaniem: dla KAŻDEJ całkowitej `nadwyzka` i
    stawki 0,04, `(nadwyzka * Decimal("0.04")).quantize(GROSZ,
    ROUND_HALF_UP)` daje TEN SAM wynik co z `ROUND_HALF_EVEN` — nie
    istnieje wejście przechodzące przez `pit36_roczny`/`pit36l_roczny`,
    które wylądowałoby na połowie grosza w TYM module. Mutacja
    dowodowa zadania na tym pliku ma więc PRZEWIDYWALNIE nie
    poczerwienić żadnego testu w tym pliku — to jest przewidywanie samo
    w sobie, zgłoszone właścicielowi, nie coś do naprawienia w tej
    karcie (produkcyjny kod jest dziś poprawny: liczba WYCHODZI dobra
    przy KAŻDYM trybie, bo zaokrąglenie nigdy się nie uruchamia
    realnie).

    Test niżej i tak sprawdza dokładną kwotę przez PRAWDZIWĄ arytmetykę
    (nowy scenariusz, nie powtórka istniejących wyżej), żeby przynajmniej
    ta wartość miała dowód liczbowy, skoro dowodu na tryb zaokrąglenia
    nie da się tu zbudować."""
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "2450000.00", 1)
    _zamknij_rok(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.podstawa_zrodlowa == Decimal("2450000")
    assert dane.nadwyzka == Decimal("1450000")
    # 1 450 000 x 4% = 58 000,00 dokładnie — żadnej cyfry po drugim
    # miejscu po przecinku, więc quantize niżej nie ma czego zaokrąglać.
    assert dane.danina_nalezna == Decimal("58000.00")


# --- rok 2027: podstawa po Dz.U. 2026 poz. 1585 (art. 30h ust. 2 i 2a) ------


def test_skala_2027_wplaty_zdrowotnej_nie_pomniejszaja_podstawy_daniny(conn: sqlite3.Connection):
    """Od daniny za rok 2027 katalog pomniejszeń jest zamknięty (ust. 2a).
    Składka zdrowotna z art. 30c ust. 2 pkt 2 dotyczy dochodu liniowego;
    program jej na skali nie odlicza. Wpłacone 18 000 zł nie zmienia więc
    podstawy 1 200 000 zł. Ręcznie: 1 200 000 - 1 000 000 = 200 000;
    200 000 x 4% = 8 000,00. Art. 30c ust. 2 pkt 2 lit. a obejmuje tę składkę
    tylko z działalności liniowej, więc wynik wynika z ustawy."""
    rok = 2027
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1200000.00", 1)
    _zamknij_rok(conn, rok)
    _wplac_zdrowotna(conn, rok, "1500.00")

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "skala"
    assert dane.podstawa_zrodlowa == Decimal("1200000")
    assert dane.nadwyzka == Decimal("200000")
    assert dane.danina_nalezna == Decimal("8000.00")


def test_skala_2026_wplaty_zdrowotnej_nie_pomniejszaja_podstawy_daniny(conn: sqlite3.Connection):
    """Ten sam przepis co dla 2027: składka z art. 30c ust. 2 pkt 2 lit. a
    dotyczy tylko działalności liniowej, więc na skali w 2026 też nic nie
    odlicza. Ręcznie: 1 200 000 - 1 000 000 = 200 000; 200 000 x 4% = 8 000,00."""
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1200000.00", 1)
    _zamknij_rok(conn, rok)
    _wplac_zdrowotna(conn, rok, "1500.00")

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "skala"
    assert dane.podstawa_zrodlowa == Decimal("1200000")
    assert dane.danina_nalezna == Decimal("8000.00")


def test_liniowy_2026_odlicza_zdrowotna_tylko_do_limitu_art_30c_ust_2_pkt_2(conn: sqlite3.Connection):
    """Składka zapłacona 18 000 zł, limit roczny 14 100 zł (rok 2026).
    Ręcznie: podstawa 1 200 000 - 14 100 = 1 185 900; nadwyżka 185 900;
    danina 185 900 x 4% = 7 436,00. Odliczenie całej wpłaty dałoby 7 280,00,
    więc test rozstrzyga, że liczy się kwota odliczona, a nie zapłacona."""
    rok = 2026
    _profil(conn, forma_opodatkowania="liniowy")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1200000.00", 1)
    _zamknij_rok(conn, rok)
    _wplac_zdrowotna(conn, rok, "1500.00")

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "liniowy"
    assert dane.podstawa_zrodlowa == Decimal("1185900")
    assert dane.nadwyzka == Decimal("185900")
    assert dane.danina_nalezna == Decimal("7436.00")


def test_liniowy_2027_odlicza_zdrowotna_do_limitu_2027(conn: sqlite3.Connection):
    """Ten sam scenariusz co dla 2026, limit roczny 15 100 zł z rejestru (2027).
    Ręcznie: podstawa 1 200 000 - 15 100 = 1 184 900; nadwyżka 184 900;
    danina 184 900 x 4% = 7 396,00."""
    rok = 2027
    _profil(conn, forma_opodatkowania="liniowy")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1200000.00", 1)
    _zamknij_rok(conn, rok)
    _wplac_zdrowotna(conn, rok, "1500.00")

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "liniowy"
    assert dane.podstawa_zrodlowa == Decimal("1184900")
    assert dane.nadwyzka == Decimal("184900")
    assert dane.danina_nalezna == Decimal("7396.00")


def _punkt_wydruku(wydruk: str, poczatek: str) -> str:
    """Jeden punkt listy wydruku (od „- “ do następnego punktu), który
    zaczyna się od `poczatek`. Kierunek błędu sprawdza się w tym punkcie,
    a nie w całym wydruku: samo słowo ZAWYŻONA gdzieś w wydruku nie mówi,
    przy której pozycji stoi."""
    punkty = [p for p in wydruk.split("\n- ") if p.startswith(poczatek)]
    assert len(punkty) == 1, poczatek
    return punkty[0]


def test_wydruk_2027_nazywa_straty_ip_box_i_dochod_z_umowy_o_prace(conn: sqlite3.Connection):
    """Pozycje, których program nie liczy, mają być w wydruku z kierunkiem
    błędu, a nie cichym zerem. Stary akapit o składkach z art. 30h ust. 3
    (zła numeracja) ma zniknąć."""
    rok = 2027
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1200000.00", 1)
    _zamknij_rok(conn, rok)

    wydruk = danina_solidarnosciowa.formatuj_wydruk(
        danina_solidarnosciowa.wylicz(conn, rok)
    )

    assert "art. 30h ust. 3" not in wydruk
    assert "art. 30c ust. 2 pkt 2 lit. a" in wydruk
    assert "pomniejszają podstawę daniny" in _punkt_wydruku(wydruk, "Straty z art. 9")
    assert "IP Box" in _punkt_wydruku(wydruk, "Dochodu z kapitałów")
    assert "ZANIŻONA" in _punkt_wydruku(wydruk, "Dochodu z kapitałów")
    assert "odmawia" in _punkt_wydruku(wydruk, "Składki społeczne z działalności")
    assert "ZANIŻONA" in _punkt_wydruku(wydruk, "Dochodów ze skali z innych źródeł")


def test_wydruk_liniowy_2026_mowi_o_odliczeniu_i_stratach_nierozstrzygnietych(
    conn: sqlite3.Connection,
):
    """Wydruk roku 2026 na liniowym: składka zdrowotna jest odliczana do
    limitu, a straty za 2026 nie pomniejszają podstawy daniny. Kwota tego nie pokaże,
    więc sprawdzają to zdania w treści."""
    rok = 2026
    _profil(conn, forma_opodatkowania="liniowy")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1200000.00", 1)
    _zamknij_rok(conn, rok)

    wydruk = danina_solidarnosciowa.formatuj_wydruk(
        danina_solidarnosciowa.wylicz(conn, rok)
    )
    # Akapity są łamane wierszami, więc zdanie sprawdza się po ujednoliceniu spacji.
    zwykly = " ".join(wydruk.split())

    assert "Na liniowym odlicza się składkę zdrowotną" in zwykly
    assert "Składka zdrowotna na skali:" in zwykly
    assert "NIE pomniejszają podstawy daniny" in _punkt_wydruku(wydruk, "Straty z art. 9")


@pytest.fixture
def conn_bez_zbiegu(tmp_path):
    """Jak `conn`, ale okres ubezpieczenia podatnika ma kod inny niż zbieg
    tytułów 05 10 (tu 05 70)."""
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie, kod_tytulu="05 70 00")
    yield polaczenie
    polaczenie.close()


def test_odmawia_dla_innego_tytulu_ubezpieczenia_nie_podaje_kwoty(
    conn_bez_zbiegu: sqlite3.Connection,
):
    """Składki społeczne z działalności są zerem tylko przy zbiegu tytułów
    05 10. Przy innym kodzie program nie podaje daniny z zerowymi składkami:
    `wylicz` odmawia kodem, którym odmawia zaliczka PIT i DRA."""
    rok = 2026
    _profil(conn_bez_zbiegu, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn_bez_zbiegu, rok)
    _zaksieguj_przychod(conn_bez_zbiegu, f"{rok}-01", "1200000.00", 1)
    _zamknij_rok(conn_bez_zbiegu, rok)

    with pytest.raises(PodatkiError) as blad:
        danina_solidarnosciowa.wylicz(conn_bez_zbiegu, rok)

    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"
