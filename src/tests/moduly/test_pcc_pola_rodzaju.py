"""Pola rodzaju czynności PCC: zapis przyjmuje tylko te, które `pola_rodzaju` podaje, a formularz pokazuje te same.

Dla każdego rodzaju i każdego pola opcjonalnego sprawdzam, czy zapis odmawia z `pcc.pole_nie_dotyczy` dokładnie
wtedy, gdy pola nie ma w `pola_rodzaju`. Zegar jest przed dniem czynności, więc odmowy daty nie wchodzą w grę.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.pcc import usluga
from eliczydlo.moduly.pcc.dane import (
    CzasUzywania,
    DeklaracjaRodziny,
    FormaUmowy,
    Pozyczkodawca,
    Rodzaj,
    RodzajZmiany,
    ZapiszCzynnosc,
)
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


KONTEKST = cast(Kontekst, SimpleNamespace(zegar=_Zegar()))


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


def _pole_nie_dotyczy(p: ZapiszCzynnosc) -> str | None:
    try:
        usluga._sprawdz_zapis(KONTEKST, p)
    except Odmowa as odmowa:
        return odmowa.pole if odmowa.kod == "pcc.pole_nie_dotyczy" else None
    return None


@pytest.mark.parametrize("rodzaj", list(Rodzaj))
def test_zapis_przyjmuje_dokladnie_pola_z_pola_rodzaju(rodzaj: Rodzaj) -> None:
    widoczne = usluga.pola_rodzaju(rodzaj)
    for pole in WARTOSCI_POL:
        odrzucone = _pole_nie_dotyczy(_czynnosc(rodzaj, pole))
        przyjete = odrzucone != pole
        assert przyjete == (pole in widoczne), f"{rodzaj.name}: pole {pole}"


def test_pola_osoby_tylko_przy_pozyczkach() -> None:
    for rodzaj in Rodzaj:
        if rodzaj in POZYCZKI:
            assert POLA_OSOBY <= usluga.pola_rodzaju(rodzaj), rodzaj.name
        else:
            assert not POLA_OSOBY & usluga.pola_rodzaju(rodzaj), rodzaj.name


def test_akt_przy_pozyczce_od_innej_osoby_przyjety_a_pola_i_grupy_odmawiaja() -> None:
    # Akt notarialny pytany jest też przy pożyczce od osoby innej niż I grupa (decyzja 144), więc zapis go przyjmuje.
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
