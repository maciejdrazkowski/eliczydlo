"""Ekran czynności PCC: bloki formularza, jeden główny przycisk, braki i to, że ekran nie liczy.

Dane są fikcyjne. Szablon renderuje się na prawdziwym rejestrze i na trzech formach firmy.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.pcc.dane import Rodzaj
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.ekrany import StanEkranu
from eliczydlo.strona.ekrany import pcc_czynnosc
from eliczydlo.strona.ekrany.pcc_czynnosc import BLOKI, OPERACJA, widok
from eliczydlo.strona.menu import adres_operacji
from eliczydlo.strona.operacje import EkranOperacji
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import Rama

FORMY = (Forma.JDG, Forma.SPOLKA_CYWILNA, Forma.SPOLKA_ZOO)


def _kontekst(forma: Forma) -> Kontekst:
    cechy = Cechy(forma, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
    firma = Firma(id="1", nazwa="Firma Testowa", okresy=(OkresCech(Okno(date(2020, 1, 1), None), cechy),))
    zegar = Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    return cast("Kontekst", SimpleNamespace(firma=firma, zegar=zegar, config=Path("brak-configu.toml"), conn=None))


def _stan(
    wartosci: tuple[tuple[str, str], ...] = (), odmowy: tuple[OpisOdmowy, ...] = ()
) -> StanEkranu:
    return StanEkranu(
        parametry=(),
        miesiac=Okres.miesiac(2026, 12),
        wartosci=wartosci,
        odmowy=odmowy,
        id_polecenia="0" * 32,
        komunikat=None,
        firmy=(),
        rejestr=REJESTR,
        ekrany=(pcc_czynnosc.EKRAN,),
    )


def _odmowa(pole: str, komunikat: str) -> OpisOdmowy:
    return OpisOdmowy(kod="test.odmowa", komunikat=komunikat, co_dalej="Popraw pole.", pole=pole, przepisy=())


def _strona(forma: Forma, wartosci: tuple[tuple[str, str], ...] = (), odmowy: tuple[OpisOdmowy, ...] = ()) -> str:
    dane = cast("EkranOperacji", widok(_kontekst(forma), _stan(wartosci, odmowy)).dane)
    env = zbuduj_srodowisko(lambda: "token-testowy")
    return env.get_template("operacja.html").render(rama=Rama(), e=dane)


def _nazwy_pol(html: str) -> set[str]:
    nazwy = set(re.findall(r'<(?:input|select|textarea)\b[^>]*\bname="([^"]+)"', html))
    return nazwy - {"csrf", "id_polecenia"}


def _sekcje(html: str) -> list[str]:
    return re.findall(r"<h2>([^<]*)</h2>", html)


def test_blok_pcc_mapuje_kazde_pole_operacji() -> None:
    # Pole bez bloku zniknęłoby z formularza po cichu, więc mapa bloków musi obejmować całą operację
    klucze_bloku = {klucz for _, klucze in BLOKI for klucz in klucze}
    assert klucze_bloku == {pole.nazwa for pole in REJESTR.operacja(OPERACJA).pola}


@pytest.mark.parametrize("forma", FORMY)
def test_formularz_pcc_ma_jeden_glowny_przycisk(forma: Forma) -> None:
    assert _strona(forma).count("przycisk-glowny") == 1


def test_formularz_pcc_ma_pusty_naglowek_bez_czynnosci() -> None:
    # Czynność jest w formularzu, więc nagłówek nie dubluje przycisku zapisu
    html = _strona(Forma.JDG)
    naglowek = re.search(r'<header class="naglowek">(.*?)</header>', html, re.S)
    assert naglowek is not None
    assert "<button" not in naglowek.group(1)
    assert "<a " not in naglowek.group(1)


@pytest.mark.parametrize("forma", FORMY)
def test_data_czynnosci_startuje_pusta(forma: Forma) -> None:
    assert 'name="dzien" value=""' in _strona(forma)


def test_adres_zapisu_i_nazwy_pol_jak_przedtem() -> None:
    html = _strona(Forma.JDG, (("rodzaj", Rodzaj.UMOWA_SPOLKI.name),))
    assert f'action="{adres_operacji(OPERACJA)}"' in html
    assert _nazwy_pol(html) == {"rodzaj", "dzien", "wartosc", "forma_umowy"}


def test_jdg_i_spolka_cywilna_nie_dostaja_oplat_umowy() -> None:
    for forma in (Forma.JDG, Forma.SPOLKA_CYWILNA):
        assert "oplaty" not in _nazwy_pol(_strona(forma, (("rodzaj", Rodzaj.UMOWA_SPOLKI.name),)))


def test_spolka_zoo_dostaje_oplaty_umowy() -> None:
    html = _strona(Forma.SPOLKA_ZOO, (("rodzaj", Rodzaj.UMOWA_SPOLKI.name),))
    assert _nazwy_pol(html) == {"rodzaj", "dzien", "wartosc", "forma_umowy", "oplaty"}


def test_pozyczka_pokazuje_blok_kto_pozycza_a_umowy_nie() -> None:
    html = _strona(Forma.SPOLKA_CYWILNA, (("rodzaj", Rodzaj.POZYCZKA_ZACIAGNIETA.name),))
    assert "Kto pożycza" in _sekcje(html)
    assert "Umowa spółki" not in _sekcje(html)


def test_blok_bez_widocznych_pol_znika() -> None:
    assert _sekcje(_strona(Forma.JDG)) == ["Czynność"]


def test_bloki_ida_w_kolejnosci_ekranu() -> None:
    html = _strona(Forma.SPOLKA_ZOO, (("rodzaj", Rodzaj.ZMIANA_UMOWY_SPOLKI.name),))
    assert _sekcje(html) == ["Czynność", "Umowa spółki"]


def test_po_odmowie_wartosci_zostaja_a_blad_stoi_przy_polu() -> None:
    odmowa = _odmowa("wartosc", "Wartość musi być liczbą, na przykład 1000,00.")
    html = _strona(Forma.JDG, (("wartosc", "tysiąc"),), (odmowa,))
    assert 'value="tysiąc"' in html
    assert 'id="p-wartosc-blad"' in html
    assert html.index('id="p-wartosc"') < html.index('id="p-wartosc-blad"')


def test_brakuje_tylko_przy_pustym_polu_z_listy_braków() -> None:
    odmowy = (
        _odmowa("dzien", "Podaj dzień czynności."),
        _odmowa("wartosc", "Wartość musi być liczbą."),
    )
    html = _strona(Forma.JDG, (("wartosc", "abc"),), odmowy)
    # `dzien` jest pusty i na liście braków, `wartosc` ma wpis, więc ma tylko błąd
    assert html.count("Brakuje") == 1
    assert html.count("pole-brak") == 1
    assert html.count("pole-blad") == 2


def test_formularz_po_odmowie_nie_ma_brakuje_przy_wypelnionym_dniu() -> None:
    odmowa = _odmowa("wartosc", "Wartość musi być liczbą.")
    html = _strona(Forma.JDG, (("dzien", "2026-12-15"), ("wartosc", "")), (odmowa,))
    assert html.count("Brakuje") == 1
    assert 'name="dzien" value="2026-12-15"' in html


def test_ekran_pcc_nie_liczy_podatku() -> None:
    # Podatek i ślad liczy usługa, więc ekran nie ma arytmetyki ani własnych kwot
    zrodlo = Path(pcc_czynnosc.__file__).read_text(encoding="utf-8")
    assert "Decimal" not in zrodlo
    assert "sum(" not in zrodlo
    assert "decimal" not in zrodlo
