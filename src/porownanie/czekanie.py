"""Pytania, na które nowa strona nie odpowie, bo czekają na moduł, którego jeszcze nie ma.

Taka odmowa nie jest różnicą z starym programem ani zgodnością, więc porównanie nie liczy jej do żadnej z tych grup.
Wypisuje ją osobno jako „czeka na moduł”. Gdy wskazany moduł pojawi się w kodzie, wpis przestaje być ważny i test
to zgłasza, żeby stan nie został w tabeli po dodaniu modułu.
"""

from dataclasses import dataclass
from pathlib import Path

import eliczydlo


@dataclass(frozen=True, slots=True)
class Czekanie:
    przypadek: str
    czeka_na: str
    powod: str


CZEKANIA: tuple[Czekanie, ...] = (
    Czekanie(
        przypadek="firma:F07/pcc/001",
        czeka_na="cit",
        powod="spółka z o.o. ma profil CIT, a profil przenosi dopiero moduł cit",
    ),
)


def modul_dodany(modul: str) -> bool:
    """Moduł jest w kodzie, gdy ma pakiet z usługą. Sam katalog bez usługi nie zalicza się."""
    return (Path(eliczydlo.__file__).resolve().parent / "moduly" / modul / "usluga.py").is_file()


def czeka(przypadek: str) -> Czekanie | None:
    """Wpis czekania dla przypadku, o ile jego moduł jeszcze nie jest w kodzie."""
    for wpis in CZEKANIA:
        if wpis.przypadek == przypadek and not modul_dodany(wpis.czeka_na):
            return wpis
    return None
