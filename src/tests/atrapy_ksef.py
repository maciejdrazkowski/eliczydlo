"""Atrapy `ksef.wyslij.wyslij_fakture` dla testów.

Prawdziwa wysyłka woła `przed_wyslaniem` po otwarciu sesji, tuż przed POST-em faktury. Tam powstaje próba
i numer sesji. Atrapa woła ten sam punkt, zanim odda wynik albo rzuci wyjątek, więc test widzi tę samą
kolejność zapisów co produkcja. Każda atrapa wysyłki w testach przechodzi przez `atrapa_wysylki`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

#: Numer sesji, który atrapa podaje funkcji zwrotnej, gdy test nie podaje własnego.
DOMYSLNA_SESJA = "SESJA-TEST"


def atrapa_wysylki(atrapa: Callable[..., Any], *, session_ref: str = DOMYSLNA_SESJA) -> Callable[..., Any]:
    """Opakowuje atrapę wysyłki: najpierw wola `przed_wyslaniem(session_ref)`, potem oddaje wynik atrapy albo
    rzuca jej wyjątek. Wyjątek po tym punkcie zostawia próbę otwartą, tak jak wysyłka po POST-cie."""

    def wyslij(*args: Any, przed_wyslaniem: Callable[[str], None], **kwargs: Any) -> Any:
        przed_wyslaniem(session_ref)
        return atrapa(*args, **kwargs)

    return wyslij


def odpowiedz_listy_sesji(sesja: str, numer_ksef: str, skrot_wyslanej: str | None) -> dict[str, Any]:
    """Odpowiedź `GET /sessions/{ref}/invoices` z jedną pozycją: numer KSeF i skrót wysłanej faktury (`invoiceHash`).

    Skrót pochodzi z POST-u tej faktury (`skrot_wyslanej`), a nie ze stałej, bo program dopasowuje numer po skrócie XML.
    `None` oznacza pozycję bez skrótu, czyli odpowiedź, której program nie może dopasować i nie zgaduje.
    `sesja` zostaje w sygnaturze dla czytelności wywołań i sprawdzenia, że atrapa odpowiada na właściwą sesję."""
    if not sesja:
        raise ValueError("odpowiedz_listy_sesji wymaga numeru sesji")
    pozycja: dict[str, Any] = {"ksefNumber": numer_ksef}
    if skrot_wyslanej is not None:
        pozycja["invoiceHash"] = skrot_wyslanej
    return {"invoices": [pozycja], "hasMore": False}
