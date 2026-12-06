"""Testy `podatki.pit36_roczny` — mirror `test_podatki_pit36l_roczny
.py`, ale dla skali: dochód roczny z korektą remanentową, podatek wg
progów skali (bez odliczenia składki zdrowotnej), odmowa dla roku o
formie niejednolitej i dla roku niekompletnego (miesiąc niezamknięty).
Oczekiwane kwoty policzone RĘCZNIE, nie testowaną funkcją."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import pit36_roczny, profil as podatki_profil, stawki, wplaty
from tests.conftest import zasiej_zbieg_tytulow


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil_skala(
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
    """Parametry jawne, nie `**nadpisz` + `dict.update` (wzorzec `_profil`
    w `test_podatki_skladka_roczna.py`) — tamten wzorzec nie przechodzi
    mypy (splat `dict[str, str | date | None]` w precyzyjnie otypowane
    kwargs `zapisz`), a to jest NOWY plik, więc nie ma powodu przenosić
    tu tego samego, już istniejącego długu."""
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
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis=f"Faktura {nr}",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def _remanent_poczatkowy(
    conn: sqlite3.Connection, rok: int, *, wartosc: str = "0"
) -> None:
    """Musi być wołane PRZED pierwszym `_zaksieguj_przychod` — remanent
    początkowy jest wymaganą pozycją nr 1 księgi (`kpir_model.
    zaksieguj_przychod` odmawia bez niego)."""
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
    """Zamyka wszystkie miesiące roku (poza `pomin_miesiac`, jeśli podany)
    i zapisuje remanent końcowy — wołać PO zaksięgowaniu przychodów."""
    for m in range(1, 13):
        if m == pomin_miesiac:
            continue
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal(remanent_koncowy)
    )


def test_dochod_i_podatek_skali_bez_korekty_remanentowej(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.przychod_roczny == Decimal("50000.00")
    assert dane.koszty_roczne == Decimal("0")
    assert dane.korekta_remanentowa == Decimal("0")
    assert dane.dochod_roczny == Decimal("50000.00")

    # Podstawa 50 000 zł, pod progiem 120 000 zł: 12% - kwota zmniejszająca
    # 3 600 zł = 6 000 - 3 600 = 2 400 zł. Żadnego odliczenia składki
    # zdrowotnej — na skali, od 2022 r., nie pomniejsza podstawy.
    assert dane.podstawa_opodatkowania == Decimal("50000")
    assert dane.podatek_nalezny_roczny == Decimal("2400")

    # Bez korekty remanentowej dochód roczny = dochód narastająco grudnia,
    # więc zaliczka należna za rok (ta sama funkcja skali) wychodzi na tę
    # samą kwotę co podatek należny roczny.
    assert dane.zaliczki_nalezne_rocznie == dane.podatek_nalezny_roczny
    assert dane.zaliczki_zaplacone_rocznie == Decimal("0")
    assert dane.kwota_do_doplaty == dane.podatek_nalezny_roczny


def test_korekta_remanentowa_dodatnia_podnosi_podatek(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok, remanent_koncowy="500")

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.korekta_remanentowa == Decimal("500")
    assert dane.dochod_roczny == Decimal("50500.00")
    assert dane.podstawa_opodatkowania == Decimal("50500")
    # 50 500 × 12% - 3 600 = 6 060 - 3 600 = 2 460.
    assert dane.podatek_nalezny_roczny == Decimal("2460")


def test_korekta_remanentowa_ujemna_obniza_dochod(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok, wartosc="1000")
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok, remanent_koncowy="200")

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.korekta_remanentowa == Decimal("-800")
    assert dane.dochod_roczny == Decimal("50000.00") - Decimal("800")


def test_podstawa_powyzej_progu_uzywa_drugiej_stawki(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "150000.00", 1)
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.dochod_roczny == Decimal("150000.00")
    # 120 000 × 12% - 3 600 + (150 000 - 120 000) × 32%
    # = 14 400 - 3 600 + 9 600 = 20 400.
    assert dane.podatek_nalezny_roczny == Decimal("20400")


def test_odmawia_dla_roku_liniowego(conn: sqlite3.Connection):
    """Bez profilu w bazie `deklaracja.forma_na_dzien` spada na
    rusztowanie ("liniowy") — PIT-36 (skala) ma to odrzucić, nie
    policzyć wg niewłaściwej formy."""
    rok = 2026
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    with pytest.raises(pit36_roczny.RokOFormieNiejednolitejError, match="liniowy"):
        pit36_roczny.wylicz(conn, rok)


def test_odmawia_dla_roku_o_formie_mieszanej(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn, obowiazuje_od=date(rok, 1, 1))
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
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    with pytest.raises(pit36_roczny.RokOFormieNiejednolitejError) as wyjatek:
        pit36_roczny.wylicz(conn, rok)
    assert "liniowy" in str(wyjatek.value)
    assert "skala" in str(wyjatek.value)


def test_odmawia_dla_roku_z_niezamknietym_miesiacem(conn: sqlite3.Connection):
    """Miesiąc bez wpisów, ale też bez formalnego zamknięcia, nie jest
    miesiącem z zerowym dochodem — jest miesiącem, o którym program
    niczego nie wie. Rozliczenie roczne ma to powiedzieć wprost."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok, pomin_miesiac=6)

    with pytest.raises(zamkniecie_roku.RokNiekompletnyError, match="2026-06"):
        pit36_roczny.wylicz(conn, rok)


def test_wylicz_rok_bez_stawek_rzuca_blad_czytelny_przed_kompletnoscia(conn: sqlite3.Connection):
    with pytest.raises(stawki.BrakStawekDlaRokuError, match="2028"):
        pit36_roczny.wylicz(conn, 2028)


def test_wylicz_bez_remanentu_koncowego_rzuca_niekompletny(conn: sqlite3.Connection):
    _profil_skala(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    with pytest.raises(zamkniecie_roku.RokNiekompletnyError):
        pit36_roczny.wylicz(conn, 2026)


def test_formatuj_wydruk_zawiera_kluczowe_kwoty(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)
    wydruk = pit36_roczny.formatuj_wydruk(dane)
    assert "# Dane do PIT-36 + PIT/B" in wydruk
    assert str(dane.dochod_roczny) in wydruk
    assert str(dane.podatek_nalezny_roczny) in wydruk
    assert "składka zdrowotna" in wydruk.lower()


def test_zaliczki_zaplacone_wchodza_do_rozliczenia_per_okres(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("300.00"),
    )

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.zaliczki_zaplacone_rocznie == Decimal("300.00")
    assert dane.kwota_do_doplaty == dane.podatek_nalezny_roczny - Decimal("300.00")


def test_podstawa_opodatkowania_polowa_zlotego_z_parzystej_podstawy_rozroznia_tryb(
    conn: sqlite3.Connection,
):
    """`pit36_roczny.py` (docstring `wylicz`, sekcja "Zaokrąglenie do
    pełnych złotych PRZED zastosowaniem progów") deklaruje ROUND_HALF_UP
    art. 63 Ordynacji podatkowej dla `podstawa_opodatkowania` — jedyne
    miejsce w TYM pliku, gdzie `quantize` jest wołane wprost (podatek
    sam liczy `obliczenia.zaliczka_narastajaco_calkowita_skala`, inny
    moduł, osobno pokryty).

    Dochód roczny 50 000,50 zł dociera tu PRAWDZIWĄ arytmetyką (jeden
    wpis przychodu, zero kosztów, zero korekty remanentowej) — nie jako
    gotowy `Decimal` podany prosto do `quantize`. 50 000 jest PARZYSTE:
    ROUND_HALF_UP daje 50 001 zł, ROUND_HALF_EVEN dałoby 50 000 zł (bo
    50 000 jest parzyste) — dwa różne wyniki, więc mutacja trybu ma się
    tu na czym rozbić."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.50", 1)
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.dochod_roczny == Decimal("50000.50")
    assert dane.podstawa_opodatkowania == Decimal("50001")
