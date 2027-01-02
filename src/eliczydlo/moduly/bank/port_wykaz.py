"""Port wykazu podatników VAT: zapytania GET do wykazu Ministerstwa Finansów. Nic nie zapisuje.

Połączenie powstaje tylko wtedy, gdy ktoś zleca sprawdzenie kontrahenta. Awaria sieci i odpowiedź bez czytelnych
danych to `BladPortu`, a nie zgadnięty wynik.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

import httpx

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.porty import BladPortu, OdpowiedzRachunku, OdpowiedzWykazu

_URL = "https://wykazpodatnikowvat.mf.gov.pl/api"
# Krótki limit, bo sprawdzenie nie może zatrzymać programu na długo. Ponowień nie ma, użytkownik ponawia sam.
_LIMIT_S = 15.0
_BLAD_SIECI = "Nie udało się połączyć z wykazem podatników VAT. Spróbuj ponownie."
_BLAD_ODPOWIEDZI = "Wykaz podatników VAT nie podał czytelnej odpowiedzi. Spróbuj ponownie."


@dataclass(frozen=True, slots=True)
class PortWykazVatHttp:
    # Transport podmienia się tylko w testach, żeby nie łączyć się z siecią.
    transport: httpx.BaseTransport | None = None

    def podmiot(self, nip: str, dzien: date) -> OdpowiedzWykazu:
        wynik = self._pobierz(f"/search/nip/{nip}", dzien)
        id_zapytania = _tekst(wynik.get("requestId"))
        chwila = _chwila(wynik.get("requestDateTime"))
        podmiot = wynik.get("subject")
        # Brak podmiotu w wykazie to zwykła odpowiedź, a nie awaria: firma nie jest czynnym podatnikiem.
        if not isinstance(podmiot, dict):
            return OdpowiedzWykazu(
                znaleziono=False,
                czynny=False,
                nazwa=None,
                adres=None,
                rachunki=(),
                id_zapytania=id_zapytania,
                chwila=chwila,
            )
        rachunki = podmiot.get("accountNumbers")
        return OdpowiedzWykazu(
            znaleziono=True,
            czynny=podmiot.get("statusVat") == "Czynny",
            nazwa=_tekst(podmiot.get("name")),
            adres=_tekst(podmiot.get("workingAddress")) or _tekst(podmiot.get("residenceAddress")),
            rachunki=tuple(numer for numer in rachunki if isinstance(numer, str)) if isinstance(rachunki, list) else (),
            id_zapytania=id_zapytania,
            chwila=chwila,
        )

    def rachunek(self, nip: str, numer: str, dzien: date) -> OdpowiedzRachunku:
        wynik = self._pobierz(f"/check/nip/{nip}/bank-account/{numer}", dzien)
        przypisany = wynik.get("accountAssigned")
        # Każda inna wartość niż TAK albo NIE to nieczytelna odpowiedź, a nie odpowiedź „nie”.
        if przypisany not in ("TAK", "NIE"):
            raise BladPortu(_BLAD_ODPOWIEDZI)
        return OdpowiedzRachunku(
            przypisany=przypisany == "TAK",
            id_zapytania=_tekst(wynik.get("requestId")),
            chwila=_chwila(wynik.get("requestDateTime")),
        )

    def _pobierz(self, sciezka: str, dzien: date) -> dict[str, object]:
        try:
            with httpx.Client(transport=self.transport, timeout=_LIMIT_S) as klient:
                odpowiedz = klient.get(f"{_URL}{sciezka}", params={"date": dzien.isoformat()})
                odpowiedz.raise_for_status()
                dane: object = odpowiedz.json()
        except (httpx.HTTPError, ValueError) as blad:
            raise BladPortu(_BLAD_SIECI) from blad
        wynik = dane.get("result") if isinstance(dane, dict) else None
        if not isinstance(wynik, dict):
            raise BladPortu(_BLAD_ODPOWIEDZI)
        return wynik


def _tekst(pole: object) -> str | None:
    return pole if isinstance(pole, str) and pole else None


def _chwila(pole: object) -> str | None:
    # Zapis w bazie ma jeden format UTC, więc chwila serwera wchodzi do bazy po sprowadzeniu do niego.
    if not isinstance(pole, str):
        return None
    try:
        return chwila_utc(datetime.fromisoformat(pole))
    except ValueError:
        return None
