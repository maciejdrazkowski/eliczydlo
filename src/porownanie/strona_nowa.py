"""Strona nowa porównania: baza zbudowana z kopii starego programu, odpowiedzi nowego silnika i zdarzenia po przełączeniu.

Budowę robi `zbuduj` z modułów, które mają opis i ładowanie. Tabela modułu bez gotowości zostaje
w `pominiete`, a jej dane nie wchodzą do nowej bazy.
"""

from datetime import datetime
from pathlib import Path

import eliczydlo
from eliczydlo.przeniesienie.budowa import zbuduj
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from porownanie import zamkniecie
from porownanie.model import Chwila, Pytanie, Srodowisko
from porownanie.nowe import POLUDNIE, wybory
from porownanie.strony import (
    PLIK_KOPII,
    PLIK_ODPOWIEDZI_NOWEGO,
    BladPrzygotowania,
    adapter,
    konfiguracja,
    odpowiedz_firmy,
    wczytaj_firme,
)
from porownanie.zapis import zapisz

PLIK_NOWEJ_BAZY = "nowa.sqlite"
LADOWANIE = Path(eliczydlo.__file__).resolve().parent / "przeniesienie" / "moduly"


def nowy(firma: str, katalog: Path) -> None:
    """Buduje nową bazę z kopii i zapisuje odpowiedzi nowego silnika do `nowy.json`.

    Pytania przy przełączeniu idą na bazie zbudowanej z kopii, a zdarzenia z dniem przełączenia
    albo późniejszym idą przed pytaniami na końcu. Kolejność pytań jest taka sama jak w `stary`.
    """
    dane, przelaczenie = wczytaj_firme(firma)
    kopia = katalog / PLIK_KOPII
    if not kopia.is_file():
        raise BladPrzygotowania(f"brak {PLIK_KOPII} w katalogu {katalog}, najpierw polecenie stary")
    config = konfiguracja(katalog)
    nowa = katalog / PLIK_NOWEJ_BAZY
    # Dzień porównania to dzień przełączenia, a południe chroni przed sąsiednim dniem w każdej strefie.
    zegar = Zegar(staly=datetime.combine(przelaczenie, POLUDNIE, tzinfo=WARSZAWA))
    try:
        raport = zbuduj(kopia, config, nowa, _gotowe_moduly(), wybory(firma), zegar, czesciowo=True)
    except Odmowa as blad:
        raise BladPrzygotowania(blad.komunikat) from blad
    if raport.sprawy:
        # Sprawa bez wyboru zostawia wiersz nierozstrzygnięty, więc nowa baza nie nadaje się do porównania.
        nowa.unlink(missing_ok=True)
        raise BladPrzygotowania(f"{len(raport.sprawy)} spraw bez wyboru, porównanie nie wybiera za użytkownika")

    s = Srodowisko(katalog=katalog, baza=nowa, config=config, dzien=przelaczenie)
    przed = _pytania(dane.pytania, Chwila.PRZY_PRZELACZENIU)
    na_koncu = _pytania(dane.pytania, Chwila.NA_KONCU)
    po = tuple(
        sorted((z for z in dane.zdarzenia if z.dzien >= przelaczenie), key=lambda z: (z.dzien, z.nr))
    )
    odpowiedzi = [odpowiedz_firmy(firma, q, adapter(q.modul, "nowy").odpowiedz(s, q)) for q in przed]
    for z in po:
        adapter(z.modul, "nowy").wykonaj(s, z)
    odpowiedzi.extend(
        odpowiedz_firmy(firma, q, adapter(q.modul, "nowy").odpowiedz(s, q)) for q in na_koncu
    )
    zapisz(katalog / PLIK_ODPOWIEDZI_NOWEGO, tuple(odpowiedzi))


def _pytania(pytania: tuple[Pytanie, ...], chwila: Chwila) -> tuple[Pytanie, ...]:
    return tuple(sorted((q for q in pytania if q.chwila is chwila), key=lambda q: q.nr))


def _gotowe_moduly() -> tuple[str, ...]:
    """Moduły z opisem losu i ładowaniem. Moduł bez któregoś z nich zostaje poza budową."""
    return tuple(
        modul
        for modul in zamkniecie.MODULY
        if (zamkniecie.OPISY / f"{modul}.toml").is_file() and (LADOWANIE / f"{modul}.py").is_file()
    )
