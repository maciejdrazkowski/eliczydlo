"""Testy `core.kwoty` — parsowanie i formatowanie kwot wpisanych przez
człowieka."""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import (

    forma_liczebnika,
    formatuj_kwote,
    formatuj_procent,
    kwota_slownie,
    parsuj_kwote,
    parsuj_procent,
    parsuj_proporcje_procent,
    parsuj_proporcje_ulamek,
)


@pytest.mark.parametrize(
    "tekst, oczekiwana",
    [
        ("0,5", Decimal("0.5")),
        ("0.5", Decimal("0.5")),
        ("50%", Decimal("0.5")),
        ("50,00%", Decimal("0.5")),
        ("0,5%", Decimal("0.005")),
        (" 0,86 ", Decimal("0.86")),
    ],
)
def test_proporcja_ulamek_0_5_to_polowa_jak_w_cli(tekst: str, oczekiwana: Decimal) -> None:
    """`0,5` w oknie i na stronie to ten sam udział co `--proporcja 0.5` w CLI (50%), a nie 0,005."""
    assert parsuj_proporcje_ulamek(tekst) == oczekiwana


@pytest.mark.parametrize("tekst", ["50", "1", "0", "1,5", "-0,5", "abc"])
def test_proporcja_ulamek_odmawia_poza_przedzialem_bez_procentu(tekst: str) -> None:
    """Liczba bez % poza przedziałem (0, 1) to odmowa: `50` nie jest ułamkiem."""
    with pytest.raises(NieprawidloweDaneError):
        parsuj_proporcje_ulamek(tekst)


@pytest.mark.parametrize(
    "tekst, oczekiwana",
    [
        ("1234,56", Decimal("1234.56")),
        ("1234.56", Decimal("1234.56")),
        ("1 234,56", Decimal("1234.56")),
        ("1 234,56", Decimal("1234.56")),  # spacja niełamliwa
        ("12 345 678,90", Decimal("12345678.90")),
        ("0", Decimal("0")),
        ("  123,45  ", Decimal("123.45")),
        ("-50,00", Decimal("-50.00")),
    ],
)
def test_parsuj_kwote_poprawne(tekst, oczekiwana):
    assert parsuj_kwote(tekst) == oczekiwana


@pytest.mark.parametrize(
    "tekst",
    [
        "",
        "   ",
        "abc",
        "12,34,56",
        "12.34.56",
        "1234,5x",
        "zł 100",
        "NaN",
        "sNaN",
        "Infinity",
        "-Infinity",
        "inf",
    ],
)
def test_parsuj_kwote_bledne_rzuca_wyjatek_dla_uzytkownika(tekst):
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        parsuj_kwote(tekst)
    komunikat = str(exc_info.value)
    # Komunikat jest pisany pod użytkownika końcowego, nie pod
    # programistę — nie zawiera instrukcji wywołania funkcji.
    assert "parametrem" not in komunikat.lower()
    assert "wywołaj" not in komunikat.lower()


def test_parsuj_kwote_wymaga_tekstu():
    with pytest.raises(NieprawidloweDaneError):
        parsuj_kwote(1234.56)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kwota, oczekiwany_tekst",
    [
        (Decimal("1234.56"), "1234,56"),
        (Decimal("1234.5"), "1234,50"),
        (Decimal("1234"), "1234,00"),
        (Decimal("0"), "0,00"),
        (Decimal("1234.005"), "1234,01"),  # ROUND_HALF_UP, spójnie z faktury.model._zaokr
        (Decimal("1234.004"), "1234,00"),
    ],
)
def test_formatuj_kwote(kwota, oczekiwany_tekst):
    assert formatuj_kwote(kwota) == oczekiwany_tekst


def test_parsuj_formatuj_tam_i_z_powrotem():
    kwota = parsuj_kwote("1 234,56")
    assert formatuj_kwote(kwota) == "1234,56"


@pytest.mark.parametrize(
    "tekst, oczekiwana",
    [
        ("20", Decimal("0.20")),
        ("20%", Decimal("0.20")),
        ("20 %", Decimal("0.20")),
        ("20,5", Decimal("0.205")),
        ("100", Decimal("1")),
        ("0", Decimal("0")),
    ],
)
def test_parsuj_procent_poprawne(tekst, oczekiwana):
    assert parsuj_procent(tekst) == oczekiwana


@pytest.mark.parametrize("tekst", ["", "   ", "abc", "12,34,56", "20%%"])
def test_parsuj_procent_bledne_rzuca_wyjatek_dla_uzytkownika(tekst):
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        parsuj_procent(tekst)
    komunikat = str(exc_info.value)
    assert "parametrem" not in komunikat.lower()
    assert "wywołaj" not in komunikat.lower()


def test_parsuj_procent_wymaga_tekstu():
    with pytest.raises(NieprawidloweDaneError):
        parsuj_procent(20.5)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "ulamek, oczekiwany_tekst",
    [
        (Decimal("0.20"), "20,00%"),
        (Decimal("0.205"), "20,50%"),
        (Decimal("1"), "100,00%"),
        (Decimal("0"), "0,00%"),
    ],
)
def test_formatuj_procent(ulamek, oczekiwany_tekst):
    assert formatuj_procent(ulamek) == oczekiwany_tekst


def test_parsuj_procent_formatuj_procent_tam_i_z_powrotem():
    ulamek = parsuj_procent("20")
    assert formatuj_procent(ulamek) == "20,00%"


@pytest.mark.parametrize("tekst", ["0,2", "0.2", "0,5"])
def test_parsuj_procent_odmawia_liczby_ponizej_jednosci_bez_procentu(tekst):
    """`0,2` w polu stawki amortyzacji nie jest 0,2 procent ani 20 procent: to odmowa, zanim zapisze się 0,002."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        parsuj_procent(tekst)
    assert blad.value.kod == "kwoty.proporcja_dwuznaczna"
    assert "20%" in str(blad.value)


@pytest.mark.parametrize(
    "tekst, oczekiwana",
    [("20", Decimal("0.2")), ("0,5%", Decimal("0.005")), ("1", Decimal("0.01"))],
)
def test_parsuj_procent_przyjmuje_procent_ze_znakiem_i_jedynke(tekst, oczekiwana):
    assert parsuj_procent(tekst) == oczekiwana


@pytest.mark.parametrize(
    "tekst, oczekiwany",
    [
        ("50", Decimal("0.5")),
        ("50%", Decimal("0.5")),
        ("20,5", Decimal("0.205")),
        ("0,5%", Decimal("0.005")),
        ("1", Decimal("0.01")),
    ],
)
def test_proporcja_procent_bierze_liczbe_procentowa(tekst, oczekiwany):
    assert parsuj_proporcje_procent(tekst) == oczekiwany


@pytest.mark.parametrize("tekst", ["0.5", "0,5", "0,99", " 0.25 "])
def test_proporcja_ulamek_bez_znaku_procent_odmawia(tekst):
    # Liczba poniżej 1 bez znaku % jest dwuznaczna (0,5 to pół procenta albo połowa odliczenia),
    # więc program odmawia zamiast przeliczyć ją po cichu na 0,005.
    with pytest.raises(NieprawidloweDaneError) as blad:
        parsuj_proporcje_procent(tekst)
    assert blad.value.kod == "kwoty.proporcja_dwuznaczna"
    assert "bez znaku %" in str(blad.value)


@pytest.mark.parametrize(
    "kwota, slownie",
    [
        (Decimal("738.00"), "siedemset trzydzieści osiem złotych 00/100"),
        (Decimal("1"), "jeden złoty 00/100"),
        (Decimal("2.5"), "dwa złote 50/100"),
        (Decimal("12"), "dwanaście złotych 00/100"),
        (Decimal("22.01"), "dwadzieścia dwa złote 01/100"),
        (Decimal("0.99"), "zero złotych 99/100"),
        (Decimal("1000"), "tysiąc złotych 00/100"),
        (Decimal("1001"), "tysiąc jeden złotych 00/100"),
        (Decimal("21000"), "dwadzieścia jeden tysięcy złotych 00/100"),
        (Decimal("112000"), "sto dwanaście tysięcy złotych 00/100"),
        (
            Decimal("2345678.90"),
            "dwa miliony trzysta czterdzieści pięć tysięcy sześćset siedemdziesiąt "
            "osiem złotych 90/100",
        ),
        (Decimal("1000000"), "milion złotych 00/100"),
        (Decimal("2000"), "dwa tysiące złotych 00/100"),
        (Decimal("22000"), "dwadzieścia dwa tysiące złotych 00/100"),
        (Decimal("5000000000"), "pięć miliardów złotych 00/100"),
        (Decimal("0.005"), "zero złotych 01/100"),
        (Decimal("-15.40"), "minus piętnaście złotych 40/100"),
    ],
)
def test_kwota_slownie(kwota, slownie):
    assert kwota_slownie(kwota) == slownie


def test_forma_liczebnika_trzy_klasy():
    # 1 -> formy[0]; 2-4 (poza 12-14) -> formy[1]; reszta, w tym 11, 12, 14 -> formy[2].
    # 22 ma ostatnią cyfrę 2 i poza 12-14, więc wraca do drugiej klasy.
    formy = ("jednakowa decyzja", "jednakowe decyzje", "jednakowych decyzji")
    assert [forma_liczebnika(n, formy) for n in (1, 2, 4, 5, 11, 12, 14, 22)] == [
        "jednakowa decyzja",
        "jednakowe decyzje",
        "jednakowe decyzje",
        "jednakowych decyzji",
        "jednakowych decyzji",
        "jednakowych decyzji",
        "jednakowych decyzji",
        "jednakowe decyzje",
    ]


def test_kwota_slownie_poza_zakresem_to_odmowa():
    with pytest.raises(ValueError, match="poza zakresem"):
        kwota_slownie(Decimal("1000000000000"))


@pytest.mark.parametrize("tekst", ["1.500", "12.000", "-1.500", "1e5", "1_000"])
def test_zapis_niejednoznaczny_albo_nieliczbowy_odmawia(tekst):
    with pytest.raises(NieprawidloweDaneError):
        parsuj_kwote(tekst)


def test_trzy_miejsca_z_przecinkiem_i_ulamek_ponizej_jednosci_przechodza():
    assert parsuj_kwote("1,500") == Decimal("1.5")
    assert parsuj_kwote("0.125") == Decimal("0.125")
