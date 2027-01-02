"""Port VIES: jedno zapytanie POST o numer VAT UE kontrahenta. Nic nie zapisuje.

Odpowiedź VIES bez logicznego wyniku albo z komunikatem o błędzie to `BladPortu`. Brak odpowiedzi nie znaczy
„nieważny”, bo numer mógł po prostu nie zostać sprawdzony.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from eliczydlo.silnik.porty import BladPortu, OdpowiedzVies

_URL = "https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number"
_LIMIT_S = 15.0
# Kod kraju zgłaszającego to Polska, bo program sprawdza kontrahentów firmy z Polski.
_KRAJ_ZGLASZAJACEGO = "PL"
_BLAD_SIECI = "Nie udało się połączyć z VIES. Spróbuj ponownie."
_BLAD_ODPOWIEDZI = "VIES nie podał wyniku dla tego numeru. Spróbuj ponownie."


@dataclass(frozen=True, slots=True)
class PortViesHttp:
    # Transport podmienia się tylko w testach, żeby nie łączyć się z siecią.
    transport: httpx.BaseTransport | None = None

    def sprawdz(self, kraj: str, numer: str, nip_pytajacego: str) -> OdpowiedzVies:
        zapytanie = {
            "countryCode": kraj,
            "vatNumber": numer,
            "requesterMemberStateCode": _KRAJ_ZGLASZAJACEGO,
            "requesterNumber": nip_pytajacego,
        }
        try:
            with httpx.Client(transport=self.transport, timeout=_LIMIT_S) as klient:
                odpowiedz = klient.post(_URL, json=zapytanie)
                odpowiedz.raise_for_status()
                dane: object = odpowiedz.json()
        except (httpx.HTTPError, ValueError) as blad:
            raise BladPortu(_BLAD_SIECI) from blad
        if not isinstance(dane, dict):
            raise BladPortu(_BLAD_ODPOWIEDZI)
        if dane.get("actionSucceed") is False:
            raise BladPortu(_BLAD_ODPOWIEDZI)
        komunikat = dane.get("userError")
        if isinstance(komunikat, str) and komunikat.strip():
            raise BladPortu(_BLAD_ODPOWIEDZI)
        wazny = dane.get("valid")
        # Tekst VALID albo INVALID w polu `valid` nie jest logicznym wynikiem, więc to nieczytelna odpowiedź.
        if not isinstance(wazny, bool):
            raise BladPortu(_BLAD_ODPOWIEDZI)
        return OdpowiedzVies(
            wazny=wazny,
            nazwa=_tekst(dane.get("name")),
            adres=_tekst(dane.get("address")),
            id_zapytania=_tekst(dane.get("requestIdentifier")),
        )


def _tekst(pole: object) -> str | None:
    return pole if isinstance(pole, str) and pole else None
