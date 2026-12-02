"""Koperta kontekstu operacji.

Każda operacja biznesowa przychodzi skądś i po coś. Do 
program tego nie wiedział: w dzienniku zdarzeń zostawał sam skutek, bez
odpowiedzi na pytania „które polecenie to zrobiło", „z CLI czy z okna"
i „w czyjej bazie". Przy jednym podmiocie i jednym użytkowniku brak tej
wiedzy nie boli — boli dokładnie w dniu, w którym trzeba odtworzyć, co
się stało.

Koperta niesie pięć rzeczy:

* `entity_id` — NIP podmiotu, w którego imieniu działamy. Warstwa usług
  porównuje go z wierszem `podmiot` w bazie i odmawia przy niezgodności.
  To jest jedyna obrona przed wpisaniem faktury do księgi innej firmy po
  wskazaniu złego pliku bazy.
* `command_id` — identyfikator JEDNEGO polecenia. Wszystkie wpisy
  dziennika powstałe w jego trakcie mają go wspólny, więc operację da się
  odtworzyć w całości, a nie po kawałku.
* `source` — `cli`, `gui`, `test`, `auto`, `web`
  (strona) albo `worker` (proces kolejki zadań strony).
* `reason` — po co, słowami człowieka. Puste jest dopuszczalne; przy
  operacjach nietypowych (storno, ręczne rozstrzygnięcie wysyłki) nie
  powinno być.
* `expected_version` — wersja stanu, na której wołający oparł decyzję.
  Dziś tylko przenoszona i zapisywana; miejsce na kontrolę współbieżności,
  gdy pojawi się drugi użytkownik. ŚWIADOMIE nie jest jeszcze
  egzekwowana — egzekwowanie bez drugiego użytkownika dałoby fałszywe
  poczucie ochrony i konflikty tam, gdzie ich nie ma.

Kontekst wędruje w sygnaturze funkcji `uslugi/` (jawnie, żeby nie dało
się go zgubić przez nieuwagę) i RÓWNOLEGLE w zmiennej kontekstowej, żeby
`core.dziennik` mógł ostemplować wpis bez przekazywania koperty przez
kilkanaście warstw wywołań, które jej nie potrzebują."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

ZrodloPolecenia = Literal["cli", "gui", "test", "auto", "web", "worker"]


@dataclass(frozen=True)
class Kontekst:
    entity_id: str
    command_id: str
    source: ZrodloPolecenia
    reason: str = ""
    expected_version: int | None = None

    @classmethod
    def nowy(
        cls,
        entity_id: str,
        source: ZrodloPolecenia,
        reason: str = "",
        expected_version: int | None = None,
    ) -> Kontekst:
        """Nowa koperta ze świeżym `command_id`.

        Jeden `command_id` na jedno polecenie użytkownika — nie na jedno
        wywołanie funkcji. Gdy jedno polecenie składa się z kilku
        wywołań warstwy usług, koperta ma być zbudowana RAZ i przekazana
        dalej, inaczej dziennik rozpadnie się na nieporównywalne kawałki.
        """
        return cls(
            entity_id=entity_id,
            command_id=str(uuid.uuid4()),
            source=source,
            reason=reason,
            expected_version=expected_version,
        )


_BIEZACY: ContextVar[Kontekst | None] = ContextVar(
    "eliczydlo_kontekst_biezacy", default=None
)


def biezacy() -> Kontekst | None:
    """Koperta aktualnie wykonywanej operacji albo `None`.

    `None` jest normalnym stanem dla odczytów i dla kodu wołanego poza
    warstwą usług — dlatego `dziennik` traktuje brak koperty jako brak
    danych do ostemplowania, a nie jako błąd."""
    return _BIEZACY.get()


@contextmanager
def ustaw(kontekst: Kontekst) -> Generator[Kontekst]:
    """Ustawia kopertę na czas bloku i przywraca poprzednią po wyjściu.

    Przywracanie przez `reset(token)`, nie przez zapamiętanie wartości —
    zagnieżdżone wywołania usług (jedna usługa woła drugą) mają wtedy
    poprawny stos, także przy wyjątku."""
    token = _BIEZACY.set(kontekst)
    try:
        yield kontekst
    finally:
        _BIEZACY.reset(token)
