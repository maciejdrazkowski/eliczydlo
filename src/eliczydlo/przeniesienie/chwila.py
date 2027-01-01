"""Chwila ze starej bazy w zapisie nowego programu: UTC z milisekundami i sufiksem `Z`.

Stara baza zapisuje chwilę bez strefy. Uznanie jej za UTC wolno tylko wtedy, gdy opis
tabeli podaje migrację, która tak zapisuje, więc bez tej migracji odmawiamy.
"""

from datetime import datetime

from eliczydlo.silnik.odmowa import Odmowa

_STARA = "%Y-%m-%d %H:%M:%S"
_NOWA = "%Y-%m-%dT%H:%M:%S"


def na_utc(tekst: str, migracja: str | None) -> str:
    """Zamienia chwilę bez strefy na UTC. `migracja` to migracja z `[tabela.chwile]` opisu."""
    if not migracja:
        raise Odmowa(
            kod="przeniesienie.stary_schemat",
            komunikat="Chwila bez strefy nie ma migracji, która ustala, że jest w UTC.",
            co_dalej="Podaj w opisie tabeli migrację, od której czas jest zapisany w UTC.",
        )
    chwila = datetime.strptime(tekst, _STARA)
    return chwila.strftime(_NOWA) + ".000Z"
