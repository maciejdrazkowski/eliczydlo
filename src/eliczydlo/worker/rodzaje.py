"""Zamknięta mapa: rodzaj zadania kolejki -> adapter z `klienci/polecenia.py`.

Adapter jest wskazany NAZWĄ i rozwiązywany przy wykonaniu, a nie
importowany wprost: brak adaptera kończy wtedy jedno zadanie stanem
`blad` z czytelnym opisem, zamiast wywracać start całego workera.
Zupełność mapy (każdy rodzaj z `uslugi.kolejka.RODZAJE` i każdy adapter
sieciowy) pilnuje `tests/test_kolejka_zupelnosc.py`.
"""

from __future__ import annotations

from typing import Any, Callable, cast

from eliczydlo.klienci import polecenia

#: rodzaj -> nazwa funkcji w `eliczydlo.klienci.polecenia`.
ADAPTERY: dict[str, str] = {
    "ksef_pull": "wykonaj_ksef_pull",
    "faktura_wystaw": "wystaw_fakture_z_formularza",
    "ksef_rozstrzygnij_probe": "rozstrzygnij_probe_ksef",
    "jpk_wyslij_v7m": "wyslij_jpk_v7m",
    "kontrahent_sprawdz": "sprawdz_kontrahenta",
    "rachunek_dostawcy_sprawdz": "sprawdz_rachunek_dostawcy",
    "backup_wyslij": "wyslij_kopie_do_celow",
    "backup_pliki": "wyslij_pliki_do_celow",
    "edeklaracje_wyslij_test": "wyslij_zeznanie_testowo_edeklaracje",
    "edeklaracje_wyslij_test_z_konfiguracji": "wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji",
    "edeklaracje_status_test": "sprawdz_status_zeznania_testowo_edeklaracje",
}


class BrakAdapteraError(RuntimeError):
    """Rodzaj z kolejki bez adaptera w `klienci/polecenia.py`."""


def adapter(rodzaj: str) -> Callable[..., Any]:
    nazwa = ADAPTERY.get(rodzaj)
    if nazwa is None:
        raise BrakAdapteraError(f"Rodzaj zadania {rodzaj!r} nie ma adaptera w mapie workera.")
    funkcja = getattr(polecenia, nazwa, None)
    if not callable(funkcja):
        raise BrakAdapteraError(
            f"Adapter {nazwa!r} (rodzaj {rodzaj!r}) nie istnieje w klienci/polecenia.py."
        )
    # `getattr` zwraca `Any`, a `callable` go nie zawęża; `cast` nazywa
    # to, co sprawdzenie wyżej już udowodniło (obiekt jest wywoływalny).
    return cast(Callable[..., Any], funkcja)
