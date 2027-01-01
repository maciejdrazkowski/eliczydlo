"""Poświadczenia systemd: `$CREDENTIALS_DIRECTORY/<NIP>.<nazwa>`.

Katalog uzupełnia systemd przy starcie jednostki z `LoadCredentialEncrypted=`. Program niczego w nim nie zapisuje.
"""

from __future__ import annotations

import os
from pathlib import Path

from eliczydlo.silnik.odmowa import Odmowa

#: Zmienna, w której systemd podaje usłudze katalog odszyfrowanych poświadczeń.
ZMIENNA_KATALOGU = "CREDENTIALS_DIRECTORY"


def odczytaj(nip: str, nazwa: str, *, haslo: bool) -> bytes:
    """Zawartość poświadczenia `<NIP>.<nazwa>`. Przy `haslo=True` bajty są brane dosłownie.

    Znak nowej linii na końcu hasła to odmowa, nie obcięcie. `echo haslo | systemd-creds encrypt` go dokleja,
    a program nie zgaduje, czy należy do hasła.
    """
    surowa = os.environ.get(ZMIENNA_KATALOGU, "")
    if not surowa:
        raise Odmowa(
            kod="sekrety.brak_credentials_directory",
            komunikat=f"Proces nie ma zmiennej {ZMIENNA_KATALOGU}, więc nie ma skąd wziąć sekretu.",
            co_dalej="Uruchom program przez usługę systemd z LoadCredentialEncrypted= albo wybierz inne [sekrety] zrodlo.",
        )
    plik = Path(surowa) / f"{nip}.{nazwa}"
    if not plik.is_file():
        raise Odmowa(
            kod="sekrety.brak_wpisu",
            komunikat=f"Brak poświadczenia {plik.name}.",
            co_dalej=f"Dodaj poświadczenie {plik.name} do jednostki systemd.",
        )
    tresc = plik.read_bytes()
    if haslo and tresc.endswith(b"\n"):
        raise Odmowa(
            kod="sekrety.poswiadczenie_znak_nowej_linii",
            komunikat=f"Poświadczenie {plik.name} kończy się znakiem nowej linii, a hasło ma go nie mieć.",
            co_dalej="Zaszyfruj hasło bez znaku nowej linii: printf '%s' 'HASLO' | systemd-creds encrypt.",
        )
    return tresc
