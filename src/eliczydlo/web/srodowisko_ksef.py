"""Środowisko KSeF wybrane na stronie (odpowiednik `StanAplikacji.ksef_srodowisko`
z okna, które trzyma je w `QSettings`).

Źródłem prawdy o środowisku domyślnym jest `config.toml [ksef]
srodowisko_domyslne` (reguła 5: brak klucza albo wartość spoza `test`/`prod`
to odmowa 503, nigdy zgadywanie). Wybór właściciela żyje w danych sesji
(`web.db`, klucz `ksef_srodowisko_<NIP>`), osobno dla każdego podmiotu,
więc zmiana w sesji podmiotu A nie przenosi się na podmiot B, a nowe
logowanie zaczyna od środowiska domyślnego z configu.

Kontrakt dla ekranów zlecających operację sieciową (KSeF, wysyłka JPK):
`srodowisko` jest PARAMETREM ZADANIA w kolejce — trasa odczytuje je tutaj w
chwili zlecenia i wkłada do `kolejka.zlec(..., {"srodowisko": …})`. Worker
wykonuje zadanie na środowisku zapisanym w zadaniu, nie na tym, które sesja
ma w chwili wykonania."""

from __future__ import annotations

from fastapi import HTTPException

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.konta import magazyn
from eliczydlo.web.ustawienia import UstawieniaWeb
from eliczydlo.web.zaleznosci import baza_kont

SRODOWISKA = ("test", "prod")


def _klucz(cfg: Konfiguracja) -> str:
    return "ksef_srodowisko_" + "".join(znak for znak in cfg.firma_nip if znak.isalnum())


def srodowisko_domyslne(cfg: Konfiguracja) -> str:
    try:
        wartosc = cfg.ksef_srodowisko_domyslne
    except KonfiguracjaError as blad:
        raise HTTPException(
            status_code=503,
            detail="config.toml nie ma [ksef] srodowisko_domyslne albo jest pusty — strona nie zgaduje środowiska KSeF.",
        ) from blad
    if wartosc not in SRODOWISKA:
        raise HTTPException(
            status_code=503,
            detail=f"config.toml [ksef] srodowisko_domyslne = {wartosc!r}: dozwolone {', '.join(SRODOWISKA)}.",
        )
    return wartosc


def srodowisko_ksef(sesja: magazyn.Sesja, cfg: Konfiguracja) -> str:
    """Środowisko KSeF tej sesji dla podmiotu `cfg`: wybór z sesji albo
    domyślne z configu."""
    wybrane = sesja.dane.get(_klucz(cfg))
    if wybrane is None:
        return srodowisko_domyslne(cfg)
    if wybrane not in SRODOWISKA:
        raise HTTPException(status_code=503, detail="Zapisane w sesji środowisko KSeF jest nieprawidłowe.")
    return str(wybrane)


def ustaw_srodowisko_ksef(ust: UstawieniaWeb, sesja: magazyn.Sesja, cfg: Konfiguracja, srodowisko: str) -> None:
    """Zapisuje wybór w sesji (`json_set`, bez nadpisywania innych kluczy).
    Ślad w dzienniku zdarzeń robi wołająca trasa przez
    `polecenia.zmien_srodowisko_ksef`."""
    if srodowisko not in SRODOWISKA:
        raise HTTPException(status_code=400, detail=f"Środowisko KSeF: dozwolone {', '.join(SRODOWISKA)}.")
    with baza_kont(ust) as web:
        if not magazyn.ustaw_dana_sesji(web, sesja.skrot_tokenu, _klucz(cfg), srodowisko):
            raise HTTPException(status_code=409, detail="Sesja już nie istnieje — zaloguj się ponownie.")
