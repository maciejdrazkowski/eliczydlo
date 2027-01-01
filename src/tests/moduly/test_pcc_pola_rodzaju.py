"""Pola czynności PCC: zapis przyjmuje tylko te, które `pola_przyjmowane` podaje, a formularz pokazuje te z `pola_pytane`.

Dla każdego rodzaju i każdego pola opcjonalnego sprawdzam, czy zapis odmawia z `pcc.pole_nie_dotyczy` dokładnie
wtedy, gdy pola nie ma w `pola_przyjmowane`. Zegar jest przed dniem czynności, więc odmowy daty nie wchodzą w grę.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.pcc import reguly, usluga
from eliczydlo.moduly.pcc.dane import (
    CzasUzywania,
    DeklaracjaRodziny,
    FormaUmowy,
    Pozyczkodawca,
    Rodzaj,
    RodzajZmiany,
    ZapiszCzynnosc,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa

DZIEN_CZYNNOSCI = date(2026, 11, 1)
DZIS = date(2026, 11, 10)

WARTOSCI_POL: dict[str, object] = {
    "pozyczkodawca": Pozyczkodawca.I_GRUPA,
    "oprocentowana": True,
    "forma_umowy": FormaUmowy.PISEMNA,
    "oplaty": Decimal("0"),
    "rodzaj_zmiany": RodzajZmiany.WKLAD,
    "czas_uzywania": CzasUzywania.OKRESLONY,
    "czesc_zwolniona": Decimal("0"),
    "dzien_umowy": date(2026, 10, 1),
    "wczesniej_od_tej_osoby": Decimal("0"),
    "akt_notarialny": True,
    "osoba_z_art_4a": True,
    "pieniadze_na_rachunek": True,
    "deklaracja": DeklaracjaRodziny.ZLOZONA_W_TERMINIE,
    "podatek_zaplacony": True,
    "przewidziane_w_umowie": True,
}
POZYCZKI = (Rodzaj.POZYCZKA_ZACIAGNIETA, Rodzaj.POZYCZKA_UJAWNIONA)
POLA_OSOBY = frozenset(
    {"wczesniej_od_tej_osoby", "akt_notarialny", "osoba_z_art_4a", "pieniadze_na_rachunek", "deklaracja"}
)


class _Zegar:
    def dzis(self) -> date:
        return DZIS


def _kontekst(forma_firmy: Forma) -> Kontekst:
    firma = SimpleNamespace(na_dzien=lambda dzien: SimpleNamespace(forma=forma_firmy))
    return cast(Kontekst, SimpleNamespace(zegar=_Zegar(), firma=firma))


ZOO = Forma.SPOLKA_ZOO
CYWILNA = Forma.SPOLKA_CYWILNA
KONTEKST = _kontekst(ZOO)


def _czynnosc(rodzaj: Rodzaj, pole: str) -> ZapiszCzynnosc:
    pola: dict[str, object] = {pole: WARTOSCI_POL[pole]}
    # Pola osoby z I grupy zapis przyjmuje tylko przy pożyczce od takiej osoby, więc dla nich ustawiam ją
    if pole in POLA_OSOBY and rodzaj in POZYCZKI:
        pola["pozyczkodawca"] = Pozyczkodawca.I_GRUPA
    # Przewidziane podwyższenie pyta się tylko przy podwyższeniu w formie pisemnej spółki z o.o., więc dla zmiany umowy ustawiam i formę, i rodzaj
    if pole == "przewidziane_w_umowie" and rodzaj is Rodzaj.ZMIANA_UMOWY_SPOLKI:
        pola["forma_umowy"] = FormaUmowy.PISEMNA
        pola["rodzaj_zmiany"] = RodzajZmiany.PODWYZSZENIE_KAPITALU
    return ZapiszCzynnosc(rodzaj, DZIEN_CZYNNOSCI, Decimal("1000.00"), **pola)  # type: ignore[arg-type]


def _pole_nie_dotyczy(p: ZapiszCzynnosc, k: Kontekst = KONTEKST) -> str | None:
    try:
        usluga._sprawdz_zapis(k, p)
    except Odmowa as odmowa:
        return odmowa.pole if odmowa.kod == "pcc.pole_nie_dotyczy" else None
    return None


@pytest.mark.parametrize("rodzaj", list(Rodzaj))
def test_zapis_przyjmuje_dokladnie_pola_z_pola_przyjmowane(rodzaj: Rodzaj) -> None:
    for pole in WARTOSCI_POL:
        p = _czynnosc(rodzaj, pole)
        widoczne = usluga.pola_przyjmowane(ZOO, rodzaj, p.forma_umowy, p.rodzaj_zmiany)
        odrzucone = _pole_nie_dotyczy(p)
        przyjete = odrzucone != pole
        assert przyjete == (pole in widoczne), f"{rodzaj.name}: pole {pole}"


def test_pola_osoby_tylko_przy_pozyczkach() -> None:
    for rodzaj in Rodzaj:
        pytane = usluga.pola_pytane(ZOO, rodzaj, None, None)
        if rodzaj in POZYCZKI:
            assert POLA_OSOBY <= pytane, rodzaj.name
        else:
            assert not POLA_OSOBY & pytane, rodzaj.name


def test_zmiana_zoo_pyta_o_przewidziane_tylko_przy_podwyzszeniu_pisemnym() -> None:
    zmiana = Rodzaj.ZMIANA_UMOWY_SPOLKI
    pisemna = usluga.pola_pytane(ZOO, zmiana, FormaUmowy.PISEMNA, RodzajZmiany.PODWYZSZENIE_KAPITALU)
    akt = usluga.pola_pytane(ZOO, zmiana, FormaUmowy.AKT_NOTARIALNY, RodzajZmiany.PODWYZSZENIE_KAPITALU)
    wklad = usluga.pola_pytane(ZOO, zmiana, FormaUmowy.PISEMNA, RodzajZmiany.WKLAD)
    assert "przewidziane_w_umowie" in pisemna
    assert "przewidziane_w_umowie" not in akt
    assert "przewidziane_w_umowie" not in wklad
    # Część zwolniona pyta się przy każdym podwyższeniu, a opłaty przy każdej zmianie, bo reguła je czyta
    assert {"czesc_zwolniona", "oplaty"} <= akt
    assert "czesc_zwolniona" not in wklad
    assert "oplaty" in wklad
    assert "czas_uzywania" not in usluga.pola_przyjmowane(ZOO, zmiana, FormaUmowy.PISEMNA, RodzajZmiany.WKLAD)


def test_spolka_cywilna_nie_pyta_o_oplaty_w_pisemnej_ale_przyjmuje_je() -> None:
    umowa = Rodzaj.UMOWA_SPOLKI
    assert "oplaty" not in usluga.pola_pytane(CYWILNA, umowa, FormaUmowy.PISEMNA, None)
    assert "oplaty" in usluga.pola_pytane(CYWILNA, umowa, FormaUmowy.AKT_NOTARIALNY, None)
    assert "oplaty" in usluga.pola_przyjmowane(CYWILNA, umowa, FormaUmowy.PISEMNA, None)
    # Zapis przyjmuje opłatę w pisemnej, więc odmowa `oplaty_bez_odliczenia` zapada w regule, a nie jako `pole_nie_dotyczy`
    platna = ZapiszCzynnosc(umowa, DZIEN_CZYNNOSCI, Decimal("1000.00"), forma_umowy=FormaUmowy.PISEMNA, oplaty=Decimal("50"))
    assert _pole_nie_dotyczy(platna, _kontekst(CYWILNA)) is None
    with pytest.raises(Odmowa) as blad:
        reguly._oplaty_bez_odliczenia(Decimal("50"), FormaUmowy.PISEMNA, uzywanie=False)
    assert blad.value.kod == "pcc.oplaty_bez_odliczenia"


# Od formy zależy płatnik (art. 10 ust. 2), a opłat nie odlicza się także przy akcie (art. 6 ust. 9 pkt 1).
@pytest.mark.parametrize("forma", [None, FormaUmowy.PISEMNA, FormaUmowy.AKT_NOTARIALNY])
def test_spolka_cywilna_uzywanie_pyta_o_czas_i_forme_bez_oplat(forma: FormaUmowy | None) -> None:
    pytane = usluga.pola_pytane(CYWILNA, Rodzaj.ZMIANA_UMOWY_SPOLKI, forma, RodzajZmiany.UZYWANIE_NIEODPLATNE)
    assert pytane == {"rodzaj", "dzien", "wartosc", "forma_umowy", "rodzaj_zmiany", "czas_uzywania"}
    # Czas nie wchodzi do zmiany zoo, więc tam zapis go odrzuca
    czas = ZapiszCzynnosc(
        Rodzaj.ZMIANA_UMOWY_SPOLKI, DZIEN_CZYNNOSCI, Decimal("1000.00"), czas_uzywania=CzasUzywania.OKRESLONY
    )
    assert _pole_nie_dotyczy(czas) == "czas_uzywania"


def test_akt_przy_pozyczce_od_innej_osoby_przyjety_a_pola_i_grupy_odmawiaja() -> None:
    # Akt notarialny pytany jest też przy pożyczce od osoby innej niż I grupa, więc zapis go przyjmuje.
    # Pola osoby z I grupy przy tej pożyczce nadal odmawiają.
    akt = ZapiszCzynnosc(
        Rodzaj.POZYCZKA_ZACIAGNIETA,
        DZIEN_CZYNNOSCI,
        Decimal("1000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        akt_notarialny=True,
    )
    assert _pole_nie_dotyczy(akt) is None
    wczesniej = ZapiszCzynnosc(
        Rodzaj.POZYCZKA_ZACIAGNIETA,
        DZIEN_CZYNNOSCI,
        Decimal("1000.00"),
        pozyczkodawca=Pozyczkodawca.INNY,
        wczesniej_od_tej_osoby=Decimal("0"),
    )
    assert _pole_nie_dotyczy(wczesniej) == "wczesniej_od_tej_osoby"
