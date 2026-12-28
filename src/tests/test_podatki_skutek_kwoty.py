"""Skutek kwoty i porównanie form na poziomie podatków. Wartości oczekiwane liczone ręcznie w docstringach."""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import ryczalt as podatki_ryczalt
from eliczydlo.podatki import skutek_kwoty as sk


@pytest.fixture
def skladka_ryczaltu_1000(monkeypatch: pytest.MonkeyPatch) -> None:
    """Składka ryczałtu 1 000 zł miesięcznie, żeby wynik nie zależał od przeciętnego wynagrodzenia."""
    monkeypatch.setattr(
        podatki_ryczalt, "skladka_zdrowotna_ryczalt_miesieczna", lambda rok, przychody: Decimal("1000")
    )


def test_skala_koszt_20_tys_zmniejsza_podatek_i_skladke() -> None:
    """Skala 2026, dochód 130 000, koszt 20 000.

    Dochód po kosztach 110 000. PIT z progiem 120 000, stawkami 12 %/32 % i kwotą zmniejszającą 3 600:
    dla 130 000 → 120 000 · 0,12 + 10 000 · 0,32 − 3 600 = 14 000; dla 110 000 → 110 000 · 0,12 − 3 600 = 9 600.
    Różnica podatku 4 400. Składka 9 % (ponad minimum 12 · 432,54 = 5 190,48): 11 700 i 9 900, różnica 1 800.
    Razem 6 200. Dodatnia wartość znaczy mniej do zapłaty."""
    wynik = sk.skutek_kwoty("skala", dochod=Decimal("130000"), kwota=Decimal("20000"), rok=2026)

    assert wynik.podatek == Decimal("4400")
    assert wynik.skladka_zdrowotna == Decimal("1800")
    assert wynik.razem == Decimal("6200")


def test_liniowy_odlicza_skladke_do_limitu_i_pilnuje_minimum() -> None:
    """Liniowy 2026, dochód 200 000 i koszt 20 000.

    Składka 4,9 %: 9 800 dla 200 000 i 8 820 dla 180 000, różnica 980 (poniżej limitu 14 100).
    PIT 19 % po odliczeniu składki: (200 000 − 9 800) · 0,19 = 36 138 i (180 000 − 8 820) · 0,19 = 32 524,20 → 32 524.
    Różnica 3 614, razem z składką 4 594.

    Dochód 100 000, koszt 10 000: 4,9 % daje 4 900 i 4 410, obie poniżej minimum 5 190,48 zł, więc składka to minimum
    z obu stron i różnica składki 0. Podstawa 100 000 − 5 190,48 = 94 809,52 → 94 810, PIT 18 013,90 → 18 014.
    Podstawa 90 000 − 5 190,48 = 84 809,52 → 84 810, PIT 16 113,90 → 16 114. Różnica 1 900."""
    wynik = sk.skutek_kwoty("liniowy", dochod=Decimal("200000"), kwota=Decimal("20000"), rok=2026)
    assert wynik.podatek == Decimal("3614")
    assert wynik.skladka_zdrowotna == Decimal("980")
    assert wynik.razem == Decimal("4594")

    wynik_minimum = sk.skutek_kwoty("liniowy", dochod=Decimal("100000"), kwota=Decimal("10000"), rok=2026)
    assert wynik_minimum.podatek == Decimal("1900")
    assert wynik_minimum.skladka_zdrowotna == Decimal("0")


def test_cit_koszt_daje_9_procent_ryczalt_koszt_daje_zero() -> None:
    """CIT 9 %, dochód 100 000 przy koszcie 20 000. Bez kosztu 100 000 · 0,09 = 9 000, z kosztem 80 000 · 0,09 = 7 200.
    Różnica 1 800, składka 0.

    Ryczałt: koszt nie zmienia podatku, więc wynik 0. Przychód 20 000 przy stawce 12 % podnosi podatek o 2 400,
    więc skutek to −2 400 (mniej na rękę, nie mniej do zapłaty)."""
    wynik = sk.skutek_kwoty("cit", dochod=Decimal("100000"), kwota=Decimal("20000"), rok=2026, stawka=Decimal("0.09"))
    assert wynik.podatek == Decimal("1800")
    assert wynik.skladka_zdrowotna == Decimal("0")

    koszt = sk.skutek_kwoty("ryczalt", dochod=None, kwota=Decimal("20000"), rok=2026, stawka=Decimal("0.12"))
    assert koszt.razem == Decimal("0")

    przychod = sk.skutek_kwoty(
        "ryczalt", dochod=None, kwota=Decimal("20000"), rok=2026, rodzaj="przychod", stawka=Decimal("0.12")
    )
    assert przychod.razem == Decimal("-2400")


def test_ryczalt_bez_stawki_to_odmowa_nie_zero() -> None:
    """Ryczałt bez stawki punktu nie ma wyniku. Odmowa z kodem `sytuacje.brak_stawki`, a nie zero zł."""
    with pytest.raises(PodatkiError) as blad:
        sk.skutek_kwoty("ryczalt", dochod=None, kwota=Decimal("20000"), rok=2026, rodzaj="przychod", stawka=None)
    assert blad.value.kod == "sytuacje.brak_stawki"
    assert str(blad.value) == "Podaj stawkę ryczałtu."


def test_cit_zaokragla_podstawe_do_zlotych_przed_stawka() -> None:
    """CIT 9 %, dochód 100 005,49, koszt 19 999,99. Dochód po kosztach 80 005,50.

    Art. 63 § 1 Ordynacji: podstawę zaokrągla się do pełnych złotych, 50 groszy i więcej w górę.
    Z zaokrągleniem: przed kosztem 100 005 · 0,09 = 9 000,45 → 9 000; po kosztach 80 006 · 0,09 = 7 200,54 → 7 201.
    Skutek 9 000 − 7 201 = 1 799.
    Bez zaokrąglenia podstawy: 100 005,49 · 0,09 = 9 000,49 → 9 000 i 80 005,50 · 0,09 = 7 200,495 → 7 200, skutek 1 800."""
    wynik = sk.skutek_kwoty(
        "cit", dochod=Decimal("100005.49"), kwota=Decimal("19999.99"), rok=2026, stawka=Decimal("0.09")
    )
    assert wynik.podatek == Decimal("1799")


def test_ryczalt_zaokragla_podstawe_do_zlotych_przed_stawka(skladka_ryczaltu_1000: None) -> None:
    """Ryczałt 17 %, rok 2026, przychód 206 002,94, składka ryczałtu 1 000 zł miesięcznie, bez kosztów.

    Składka 12 · 1 000 = 12 000, połowa składki 6 000. Podstawa 206 002,94 − 6 000 = 200 002,94, po zaokrągleniu
    do złotych 200 003. Podatek 200 003 · 0,17 = 34 000,51 → 34 001.
    Bez zaokrąglenia podstawy: 200 002,94 · 0,17 = 34 000,4998 → 34 000."""
    warianty = sk.porownanie_form(
        przychod=Decimal("206002.94"),
        koszty=Decimal("0"),
        spoleczne=Decimal("0"),
        rok=2026,
        stawka_ryczaltu=Decimal("0.17"),
    )
    ryczalt = next(w for w in warianty if w.forma == "ryczalt")
    assert ryczalt.podatek == Decimal("34001")


def test_wspolne_rozliczenie_dwa_razy_polowa_sumy() -> None:
    """Skala 2026, dochód 180 000, małżonek 0.

    PIT 180 000: 120 000 · 0,12 + 60 000 · 0,32 − 3 600 = 30 000. PIT 0: 0 (kwota zmniejszająca nie schodzi poniżej zera).
    Połowa sumy 90 000: 90 000 · 0,12 − 3 600 = 7 200. Oszczędność 30 000 + 0 − 2 · 7 200 = 15 600."""
    assert sk.wspolne_rozliczenie(Decimal("180000"), Decimal("0"), 2026) == Decimal("15600")


def test_porownanie_form_sortuje_po_obciazeniu_i_liczy_na_reke(skladka_ryczaltu_1000: None) -> None:
    """Rok 2026, przychód 200 000, koszty 40 000, składki społeczne 0, ryczałt 12 %, składka ryczałtu 1 000 zł miesięcznie.

    Skala: dochód 160 000. PIT 120 000 · 0,12 + 40 000 · 0,32 − 3 600 = 23 600. Składka 9 % = 14 400. Razem 38 000.
    Na rękę 200 000 − 40 000 − 38 000 = 122 000.
    Liniowy: składka 4,9 % = 7 840 (limit 14 100). Podstawa 160 000 − 7 840 = 152 160, PIT 28 910,40 → 28 910.
    Razem 36 750. Na rękę 200 000 − 40 000 − 36 750 = 123 250.
    Ryczałt: składka 12 · 1 000 = 12 000. Podstawa 200 000 − 0 − 6 000 (połowa składki) = 194 000, podatek 12 % = 23 280.
    Razem 35 280. Na rękę 200 000 − 40 000 − 35 280 = 124 720.
    Kolejność po łącznym obciążeniu: ryczałt, liniowy, skala."""
    warianty = sk.porownanie_form(
        przychod=Decimal("200000"),
        koszty=Decimal("40000"),
        spoleczne=Decimal("0"),
        rok=2026,
        stawka_ryczaltu=Decimal("0.12"),
    )

    assert [w.forma for w in warianty] == ["ryczalt", "liniowy", "skala"]
    ryczalt, liniowy, skala = warianty
    assert (ryczalt.podatek, ryczalt.skladka_zdrowotna, ryczalt.razem) == (
        Decimal("23280"),
        Decimal("12000"),
        Decimal("35280"),
    )
    assert (liniowy.podatek, liniowy.skladka_zdrowotna, liniowy.razem) == (
        Decimal("28910"),
        Decimal("7840"),
        Decimal("36750"),
    )
    assert (skala.podatek, skala.skladka_zdrowotna, skala.razem) == (
        Decimal("23600"),
        Decimal("14400"),
        Decimal("38000"),
    )
    assert [w.na_reke for w in warianty] == [Decimal("124720"), Decimal("123250"), Decimal("122000")]


def test_porownanie_bez_stawki_ryczaltu_pomija_wariant() -> None:
    """Przychód 100 000, koszty 4 800, składki społeczne 21 459,48, rok 2026, bez stawki ryczałtu.

    Dochód 100 000 − 4 800 − 21 459,48 = 73 740,52. Skala: PIT z podstawy 73 741 → 73 741 · 0,12 − 3 600 = 5 248,92 → 5 249.
    Składka 9 % = 6 636,65. Razem 11 885,65. Na rękę 73 740,52 − 11 885,65 = 61 854,87 → 61 855.
    Wariantu ryczałtu nie ma, bo stawki nie podano."""
    warianty = sk.porownanie_form(
        przychod=Decimal("100000"),
        koszty=Decimal("4800"),
        spoleczne=Decimal("21459.48"),
        rok=2026,
        stawka_ryczaltu=None,
    )

    assert "ryczalt" not in [w.forma for w in warianty]
    skala = next(w for w in warianty if w.forma == "skala")
    assert skala.na_reke == Decimal("61855")


def test_danina_na_skali_i_liniowym_bez_daniny_na_ryczalcie(skladka_ryczaltu_1000: None) -> None:
    """Rok 2026, przychód 1 500 000, koszty 0, składki społeczne 0, ryczałt 12 %.

    Danina: (podstawa − 1 000 000) · 4 %. Skala: PIT 120 000 · 0,12 + 1 380 000 · 0,32 − 3 600 = 452 400, danina 20 000,
    składka 9 % = 135 000, na rękę 1 500 000 − 452 400 − 20 000 − 135 000 = 892 600.
    Liniowy: składka 73 500 (limit 14 100), podstawa 1 500 000 − 14 100 = 1 485 900, PIT 19 % = 282 321,
    danina (1 485 900 − 1 000 000) · 4 % = 19 436, na rękę 1 500 000 − 282 321 − 19 436 − 73 500 = 1 124 743.
    Ryczałt bez daniny: podstawa 1 500 000 − 6 000 = 1 494 000, podatek 179 280, składka 12 000,
    na rękę 1 500 000 − 179 280 − 12 000 = 1 308 720.

    Skutek kwoty 100 000 koszt na skali: bez kosztu PIT 452 400 + danina 20 000 = 472 400; z kosztem dochód 1 400 000,
    PIT 120 000 · 0,12 + 1 280 000 · 0,32 − 3 600 = 420 400, danina 400 000 · 0,04 = 16 000, razem 436 400.
    Różnica podatku 36 000 (32 000 + 4 000 danina). Składka 135 000 − 126 000 = 9 000. Razem 45 000."""
    warianty = sk.porownanie_form(
        przychod=Decimal("1500000"),
        koszty=Decimal("0"),
        spoleczne=Decimal("0"),
        rok=2026,
        stawka_ryczaltu=Decimal("0.12"),
    )
    skala, liniowy, ryczalt = (
        next(w for w in warianty if w.forma == forma) for forma in ("skala", "liniowy", "ryczalt")
    )
    assert (skala.podatek, skala.na_reke) == (Decimal("472400"), Decimal("892600"))
    assert (liniowy.podatek, liniowy.na_reke) == (Decimal("301757"), Decimal("1124743"))
    assert (ryczalt.podatek, ryczalt.na_reke) == (Decimal("179280"), Decimal("1308720"))

    skutek = sk.skutek_kwoty("skala", dochod=Decimal("1500000"), kwota=Decimal("100000"), rok=2026)
    assert (skutek.podatek, skutek.skladka_zdrowotna, skutek.razem) == (
        Decimal("36000"),
        Decimal("9000"),
        Decimal("45000"),
    )


def test_brak_skladki_na_rok_zostawia_tylko_ten_wariant_bez_kwot(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rok 2027, przychód 200 000, koszty 40 000, składki 0, ryczałt 12 %.

    Przeciętne wynagrodzenie z IV kwartału 2026 (potrzebne do składki ryczałtu na 2027) jest podstawiane w teście
    jako brak reguły, a nie czytane z rejestru. Test nie zmienia się więc, gdy GUS ogłosi kwotę na 2027 r.
    Ryczałt nie ma kwot i ma powód. Skala: dochód 160 000, PIT 23 600, składka 14 400, na rękę 122 000.
    Liniowy: składka 7 840, PIT 28 910, na rękę 123 250. Oba liczą się bez zmian."""
    prawdziwe = podatki_ryczalt.przecietne_wynagrodzenie_iv_kw

    def bez_kwoty_na_2027(rok: int) -> Decimal:
        if rok == 2027:
            raise PodatkiError(
                "Reguła 'ryczalt_zdrowotna_przecietne_iv_kw' nie ma zakodowanej wartości na 2027.",
                kod="podatki.brak_reguly",
            )
        return prawdziwe(rok)

    monkeypatch.setattr(podatki_ryczalt, "przecietne_wynagrodzenie_iv_kw", bez_kwoty_na_2027)

    warianty = sk.porownanie_form(
        przychod=Decimal("200000"),
        koszty=Decimal("40000"),
        spoleczne=Decimal("0"),
        rok=2027,
        stawka_ryczaltu=Decimal("0.12"),
    )

    assert [w.forma for w in warianty] == ["liniowy", "skala", "ryczalt"]
    liniowy, skala, ryczalt = warianty
    assert liniowy.na_reke == Decimal("123250")
    assert skala.na_reke == Decimal("122000")
    assert (ryczalt.razem, ryczalt.na_reke) == (None, None)
    assert ryczalt.powod == "Program nie zna jeszcze składki zdrowotnej na 2027."
