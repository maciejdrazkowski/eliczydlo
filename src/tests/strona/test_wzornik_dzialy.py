"""Wzornik: pięć działów, liczba spraw, długa nazwa firmy, rodzaje firm, odmowa, tryb tylko do odczytu i pusta lista."""

from __future__ import annotations

import re
from pathlib import Path

from eliczydlo.strona import wzornik
from eliczydlo.strona.dzialy import Dzial
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import StanWysylki

STRONA = Path(wzornik.__file__).parent
_GLOWNY = re.compile(r'<[a-zA-Z][^>]*?\sclass="(?:[^"]*\s)?(?:przycisk-glowny|przycisk-nieodwracalny)(?:\s[^"]*)?"')


def _renderuj() -> dict[str, str]:
    srodowisko = zbuduj_srodowisko(lambda: "token-wzornika")
    return {
        nazwa: srodowisko.get_template(szablon).render(rama=dane.rama, e=dane)
        for nazwa, szablon, dane in wzornik.strony()
    }


def test_rama_ma_piec_dzialow_w_kolejnosci_z_ikonami() -> None:
    dzialy = wzornik.RAMA_FIRMY.dzialy
    assert tuple(p.etykieta for p in dzialy) == tuple(d.value for d in Dzial)
    assert tuple(p.ikona for p in dzialy) == tuple(d.ikona for d in Dzial)
    ikony = (STRONA / "statyczne" / "ikony.svg").read_text(encoding="utf-8")
    for p in dzialy:
        assert f'id="{p.ikona}"' in ikony, p.ikona


def test_dzial_pokazuje_liczbe_spraw() -> None:
    assert {p.etykieta: p.czeka for p in wzornik.RAMA_FIRMY.dzialy if p.czeka} == {"Zakupy": "2"}


def test_dluga_nazwa_firmy_stoi_na_stronie() -> None:
    html = _renderuj()
    assert wzornik.RAMA_DLUGA_NAZWA.firma in html["makro-naglowek-dluga-nazwa-firmy"]


def test_rodzaje_firm_zwolnienie_ryczalt_i_spolka_maja_stan() -> None:
    html = _renderuj()["makro-lista_przyciskow-rodzaje-firm"]
    assert "Zwolnienie z VAT." in html
    assert "Ryczałt od przychodów ewidencjonowanych." in html
    assert "Spółka z o.o." in html


def test_odmowa_i_tryb_tylko_do_odczytu_maja_stan() -> None:
    strony = [dane for _, _, dane in wzornik.strony()]
    assert any(
        isinstance(dane, wzornik.EkranWynik) and dane.wynik.stan is StanWysylki.ODRZUCONE for dane in strony
    )
    assert any(dane.rama.tylko_odczyt for dane in strony)


def test_pusta_lista_ma_stan() -> None:
    assert any(
        isinstance(dane, wzornik.Wzorzec)
        and dane.makro == "tabela"
        and dane.argumenty[0].wiersze == ()
        for _, _, dane in wzornik.strony()
    )


def test_kazda_strona_ma_najwyzej_jeden_glowny_przycisk() -> None:
    for nazwa, html in _renderuj().items():
        assert len(_GLOWNY.findall(html)) <= 1, nazwa
