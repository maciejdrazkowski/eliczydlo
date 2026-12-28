"""Środowisko KSeF: nazwy środowisk, opis dla człowieka i tytuł okna.

Środowisko pokazuje nagłówek programu (plakietka KSeF) i pas stanu (opis
środowiska testowego). Ten moduł nie decyduje, jakie jest środowisko: dostaje
nazwę (`"test"`/`"prod"`) z `gui.stan_aplikacji.StanAplikacji`.

Pomyłka w nazwie środowiska nie może wyglądać jak test: wszystko poza `"test"`
traktuje się jak produkcję.
"""

from __future__ import annotations

#: Nazwy środowisk, tak jak są w `config.toml` i w `StanAplikacji`.
SRODOWISKO_TEST = "test"
SRODOWISKO_PROD = "prod"

#: Opis środowiska dla człowieka, pokazywany na pasie stanu.
OPIS_SRODOWISKA = {
    SRODOWISKO_TEST: "ŚRODOWISKO: TEST (ksef-test.mf.gov.pl) — żadna wysyłka stąd nie trafia do prawdziwego KSeF",
    SRODOWISKO_PROD: "ŚRODOWISKO: PRODUKCJA — wysyłki są NIEODWRACALNE",
}


def tytul_okna(nazwa_firmy: str, srodowisko: str) -> str:
    """Tytuł głównego okna — wymaga środowiska widocznego
    RÓWNIEŻ w pasku tytułu, nie tylko w nagłówku."""
    return f"{nazwa_firmy} — księgowość [{srodowisko.upper()}]"
