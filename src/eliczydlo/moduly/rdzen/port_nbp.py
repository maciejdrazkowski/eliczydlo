"""Prawdziwy port NBP: tabela A kursów średnich z api.nbp.pl. Jedyne miejsce, gdzie kursy idą do sieci."""

from __future__ import annotations

import urllib.error
import urllib.request
from datetime import date

from eliczydlo.silnik.odmowa import Odmowa

_ADRES = "https://api.nbp.pl/api/exchangerates/tables/A/{dzien}/?format=json"
# Bez limitu połączenie mogłoby wisieć w podglądzie, który ma odpowiadać od razu.
_LIMIT_S = 15


def _nie_odpowiada() -> Odmowa:
    return Odmowa(
        kod="rdzen.nbp_nie_odpowiada",
        komunikat="NBP nie odpowiedział. Nic nie zapisano.",
        co_dalej="Spróbuj ponownie albo wpisz kurs ręcznie.",
    )


class PortNbpHttp:
    """Pobiera tabelę A przez HTTPS bez uwierzytelnienia. Odpowiedź oddaje bajty, czyta je usługa."""

    __slots__ = ()

    def tabela_a(self, dzien: date) -> bytes | None:
        adres = _ADRES.format(dzien=dzien.isoformat())
        try:
            with urllib.request.urlopen(adres, timeout=_LIMIT_S) as odpowiedz:
                tresc: bytes = odpowiedz.read()
                return tresc
        except urllib.error.HTTPError as blad:
            # NBP odpowiada 404, gdy tego dnia nie ma tabeli (weekend, święto). To nie jest awaria sieci.
            if blad.code == 404:
                return None
            raise _nie_odpowiada() from blad
        except OSError as blad:
            # Brak połączenia, przerwanie i limit czasu są błędami tego samego rodzaju dla użytkownika.
            raise _nie_odpowiada() from blad
