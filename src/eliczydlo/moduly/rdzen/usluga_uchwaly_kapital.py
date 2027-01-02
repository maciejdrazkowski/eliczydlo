"""Sprawdzenie uchwały wspólników przed zmianą kapitału albo podziałem zysku: czy zapadła, czy dotyczy tej sprawy i czy ma kwotę."""

from __future__ import annotations

from eliczydlo.moduly.rdzen import usluga_uchwaly
from eliczydlo.moduly.rdzen.dane_uchwaly import RodzajUchwaly, Uchwala
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.uchwala_wycofana",
    "rdzen.uchwala_niepodjeta",
    "rdzen.uchwala_innego_rodzaju",
)

# Kwotę dla wspólników niesie tylko podział zysku. Ta sama zasada jest w regule uchwały (`rdzen.uchwala_bez_kwoty`).
_RODZAJE_Z_KWOTA = (RodzajUchwaly.PODZIAL_ZYSKU,)


def wymagaj_uchwaly(k: Kontekst, uchwala_id: int, rodzaj: RodzajUchwaly) -> Uchwala:
    uchwala = usluga_uchwaly.uchwala(k, uchwala_id)
    if uchwala.wycofano:
        raise Odmowa(
            "rdzen.uchwala_wycofana",
            "Ta uchwała jest wycofana.",
            "Wybierz inną uchwałę.",
            pole="uchwala_id",
        )
    if not uchwala.podjeta:
        raise Odmowa(
            "rdzen.uchwala_niepodjeta",
            "Ta uchwała nie zapadła.",
            "Wybierz uchwałę, która zapadła.",
            pole="uchwala_id",
        )
    if uchwala.rodzaj is not rodzaj:
        raise Odmowa(
            "rdzen.uchwala_innego_rodzaju",
            "Ta uchwała dotyczy innej sprawy.",
            "Wybierz uchwałę właściwego rodzaju.",
            pole="uchwala_id",
        )
    if rodzaj in _RODZAJE_Z_KWOTA and (uchwala.kwota is None or uchwala.kwota <= 0):
        raise Odmowa(
            "rdzen.uchwala_bez_kwoty",
            "W uchwale nie ma kwoty.",
            "Zapisz uchwałę ponownie z kwotą.",
            pole="uchwala_id",
        )
    return uchwala
