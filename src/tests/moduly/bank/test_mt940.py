"""Czytanie MT940 na zmyślonych wyciągach: salda, pozycje, opisy, znaczniki i odmowy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.bank.czytaj_mt940 import czytaj_mt940
from eliczydlo.silnik.odmowa import Odmowa

RACHUNEK = "11111111111111111111111111"


def _plik(*linie: str) -> bytes:
    return "\n".join(linie).encode("utf-8")


def test_debet_zmniejsza_saldo_i_saldo_po_operacji() -> None:
    (wyciag,) = czytaj_mt940(
        _plik(":60F:C261101PLN1000,00", ":61:2611031103D250,00NTRFREF1", ":62F:C261103PLN750,00")
    )
    (pozycja,) = wyciag.pozycje
    assert pozycja.kwota == Decimal("-250.00")
    assert pozycja.saldo_po == Decimal("750.00")
    assert wyciag.saldo_zamkniecia == Decimal("750.00")


def test_rok_ksiegowania_to_ten_najblizszy_dacie_waluty() -> None:
    (wyciag,) = czytaj_mt940(_plik(":61:2612310102C100,00"))
    (pozycja,) = wyciag.pozycje
    assert pozycja.data_waluty == date(2026, 12, 31)
    assert pozycja.data_ksiegowania == date(2027, 1, 2)


def test_storno_wplywu_rc_jest_ujemne() -> None:
    (wyciag,) = czytaj_mt940(_plik(":61:2611031103RC40,00NTRFREF1"))
    (pozycja,) = wyciag.pozycje
    assert pozycja.kwota == Decimal("-40.00")


def test_storno_wyplywu_rd_jest_dodatnie() -> None:
    (wyciag,) = czytaj_mt940(_plik(":61:2611031103RD40,00NTRFREF1"))
    (pozycja,) = wyciag.pozycje
    assert pozycja.kwota == Decimal("40.00")


def test_dwa_wyciagi_rozdzielone_minusem() -> None:
    wyciagi = czytaj_mt940(
        _plik(
            ":20:WYC1",
            ":61:2611031103C10,00NTRF",
            "-",
            ":20:WYC2",
            ":61:2611041104C20,00NTRF",
            "-",
        )
    )
    assert [wyciag.numer for wyciag in wyciagi] == ["WYC1", "WYC2"]


def test_nieznany_znacznik_odmawia_z_numerem_linii() -> None:
    plik = _plik(
        ":20:WYC1",
        f":25:{RACHUNEK}",
        ":60F:C261101PLN1000,00",
        ":61:2611031103D250,00NTRF",
        ":86:PRZELEW",
        ":62F:C261103PLN750,00",
        ":99:X",
    )
    with pytest.raises(Odmowa) as blad:
        czytaj_mt940(plik)
    assert blad.value.kod == "bank.mt940_linia"
    assert blad.value.komunikat == "Nie rozumiem linii 7: „:99:X”."
    assert blad.value.pole == "plik"


def test_opis_z_dwoch_linii_skleja_sie_bez_znaku() -> None:
    (wyciag,) = czytaj_mt940(_plik(":61:2611031103C10,00NTRF", ":86:FV/2026/1", "2"))
    (pozycja,) = wyciag.pozycje
    assert pozycja.opis == "FV/2026/12"


def test_dwa_obce_numery_w_opisie_daja_brak_kontrahenta() -> None:
    (wyciag,) = czytaj_mt940(
        _plik(
            f":25:{RACHUNEK}",
            ":61:2611031103C10,00NTRF",
            ":86:PRZELEW 22222222222222222222222222 OD 33333333333333333333333333",
        )
    )
    (pozycja,) = wyciag.pozycje
    assert pozycja.kontrahent_rachunek is None


def test_wlasny_numer_w_opisie_nie_jest_kontrahentem() -> None:
    (wyciag,) = czytaj_mt940(
        _plik(
            f":25:{RACHUNEK}",
            ":61:2611031103C10,00NTRF",
            f":86:PRZELEW {RACHUNEK} OD 22222222222222222222222222",
        )
    )
    (pozycja,) = wyciag.pozycje
    assert pozycja.kontrahent_rachunek == "22222222222222222222222222"


def test_rachunek_z_prefiksem_i_odstepami_jest_znormalizowany() -> None:
    (wyciag,) = czytaj_mt940(_plik(":25:PL11 1111 1111 1111 1111 1111 1111", ":61:2611031103C10,00NTRF"))
    assert wyciag.rachunek == RACHUNEK


def test_znaczniki_bez_wplywu_nie_zmieniaja_wyniku() -> None:
    (wyciag,) = czytaj_mt940(
        _plik(
            ":28C:1/1",
            ":60F:C261101PLN1000,00",
            ":61:2611031103D250,00NTRF",
            ":64:C261103PLN750,00",
            ":62F:C261103PLN750,00",
        )
    )
    (pozycja,) = wyciag.pozycje
    assert pozycja.saldo_po == Decimal("750.00")


def test_pusty_plik_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        czytaj_mt940(b"")
    assert blad.value.kod == "bank.plik_pusty"
    assert blad.value.komunikat == "W pliku nie ma żadnej operacji ani salda."


@pytest.mark.parametrize(
    ("linie", "rachunek"),
    [
        ([":25:PL61109010140000071219812874", "JAN KOWALSKI"], "61109010140000071219812874"),
        ([":25:PL61109010140000071219812874PLN"], "61109010140000071219812874"),
        ([":25:DE89370400440532013000/EUR"], "DE89370400440532013000"),
    ],
)
def test_rachunek_z_pola_25_to_sam_numer(linie: list[str], rachunek: str) -> None:
    (wyciag,) = czytaj_mt940(_plik(*linie, ":61:2611031103C10,00NTRF"))
    assert wyciag.rachunek == rachunek
    (pozycja,) = wyciag.pozycje
    assert pozycja.rachunek == rachunek


def test_nierozpoznany_rachunek_w_polu_25_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        czytaj_mt940(_plik(":25:NIE-WIEM", ":61:2611031103C10,00NTRF"))
    assert blad.value.kod == "bank.mt940_linia"
    assert blad.value.komunikat == "Nie rozumiem linii 1: „:25:NIE-WIEM”."


def test_opis_po_saldzie_zamkniecia_nie_trafia_do_pozycji() -> None:
    (wyciag,) = czytaj_mt940(
        _plik(
            f":25:{RACHUNEK}",
            ":61:2611031103C10,00NTRF",
            ":86:Zaplata FV/1",
            ":62F:C261103PLN1010,00",
            ":86:Wyciag miesieczny, infolinia, rachunek 22222222222222222222222222",
        )
    )
    (pozycja,) = wyciag.pozycje
    assert pozycja.opis == "Zaplata FV/1"
    assert pozycja.kontrahent_rachunek is None


def test_opis_po_saldzie_w_wyciagu_bez_operacji_nie_odrzuca_pliku() -> None:
    (wyciag,) = czytaj_mt940(
        _plik(":60F:C261101PLN1000,00", ":62F:C261101PLN1000,00", ":86:Wyciag miesieczny")
    )
    assert wyciag.pozycje == ()
    assert wyciag.saldo_zamkniecia == Decimal("1000.00")


def test_numer_kontrahenta_z_odstepami_w_opisie() -> None:
    (wyciag,) = czytaj_mt940(
        _plik(
            f":25:{RACHUNEK}",
            ":61:2611031103D10,00NTRF",
            ":86:Zaplata FV/2026/1 27 1140 2004 0000 3002 0135 5387",
            ":61:2611041104D20,00NTRF",
            ":86:Zaplata 27 1140 2004 0000 3002 0135 5387 2026-09-01",
        )
    )
    assert [pozycja.kontrahent_rachunek for pozycja in wyciag.pozycje] == ["27114020040000300201355387"] * 2
