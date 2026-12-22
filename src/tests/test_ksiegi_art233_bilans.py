"""Ostrze\u017cenie KSH art. 233 \u00a7 1 w wyniku sprawozdania (bilansu).

Obowi\u0105zek wynika z bilansu, wi\u0119c ostrze\u017cenie ma by\u0107 w `Sprawozdanie.uwagi`, z kt\u00f3rego
czytaj\u0105 CLI, okno i strona, a nie tylko przy zapisie dywidendy.

Rachunek r\u0119czny: kapita\u0142 zak\u0142adowy 5000,00 z\u0142, zapasowy 0,00 z\u0142, strata 60000,00 z\u0142.
Pr\u00f3g = 0,00 + 5000,00 / 2 = 2500,00 z\u0142; 60000,00 > 2500,00, wi\u0119c ostrze\u017cenie.
Strata 2000,00 z\u0142 nie przewy\u017csza progu 2500,00 z\u0142, wi\u0119c ostrze\u017cenia nie ma."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.ksiegi.model import OkresObrotowy
from eliczydlo.ksiegi.sprawozdanie import Sprawozdanie, WierszSprawozdania

_OKRES = OkresObrotowy(
    id=1,
    nazwa="2026",
    data_od=date(2026, 1, 1),
    data_do=date(2026, 12, 31),
    status="otwarty",
)


def _wiersz(pozycja: str, kwota: str) -> WierszSprawozdania:
    return WierszSprawozdania(
        pozycja=pozycja, tytul=pozycja, kwota=Decimal(kwota), kwota_poprzedni=None
    )


def _sprawozdanie(*, na_dzien: date, pasywa: list[WierszSprawozdania]) -> Sprawozdanie:
    return Sprawozdanie(
        okres=_OKRES,
        na_dzien=na_dzien,
        zalacznik="5",
        wariant_rzis="porownawczy",
        polityka_id=1,
        aktywa=(),
        pasywa=tuple(pasywa),
        rzis=(),
        wynik_netto=Decimal("0"),
        wynik_z_sald=Decimal("0"),
        okres_poprzedni=None,
        kontrole_poprzedniego=None,
    )


def _ostrzezenia_233(sprawozdanie: Sprawozdanie) -> list[str]:
    return [u for u in sprawozdanie.uwagi if "art. 233" in u]


def test_strata_przewyzszajaca_prog_jest_w_uwagach_bilansu_rocznego():
    bilans = _sprawozdanie(
        na_dzien=date(2026, 12, 31),
        pasywa=[_wiersz("A.I", "5000.00"), _wiersz("A.VI", "-60000.00")],
    )

    ostrzezenia = _ostrzezenia_233(bilans)

    assert len(ostrzezenia) == 1
    assert "60000.00 z\u0142" in ostrzezenia[0]
    assert "2500.00 z\u0142" in ostrzezenia[0]


def test_strata_ponizej_progu_nie_daje_ostrzezenia():
    bilans = _sprawozdanie(
        na_dzien=date(2026, 12, 31),
        pasywa=[_wiersz("A.I", "5000.00"), _wiersz("A.VI", "-2000.00")],
    )

    assert _ostrzezenia_233(bilans) == []


def test_bilans_w_srodku_roku_nie_podlega_art_233():
    """Art. 233 dotyczy bilansu rocznego. Ten sam stan na 30.06 nie jest obowi\u0105zkiem."""
    bilans = _sprawozdanie(
        na_dzien=date(2026, 6, 30),
        pasywa=[_wiersz("A.I", "5000.00"), _wiersz("A.VI", "-60000.00")],
    )

    assert _ostrzezenia_233(bilans) == []
