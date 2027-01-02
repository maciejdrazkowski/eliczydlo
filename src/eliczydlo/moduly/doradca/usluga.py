"""Usługi modułu doradca: katalog kart, „Sprawdź pomysł” i „Zmiany w prawie”. Kody odmów tych części składa ten plik."""

from __future__ import annotations

from eliczydlo.moduly.doradca.usluga_pomysly import KODY_ODMOW as KODY_ODMOW_POMYSLY
from eliczydlo.moduly.doradca.usluga_pomysly import karty_firmy as karty_firmy
from eliczydlo.moduly.doradca.usluga_pomysly import pomysl as pomysl
from eliczydlo.moduly.doradca.usluga_pomysly import pomysly as pomysly
from eliczydlo.moduly.doradca.usluga_zmiany import zmiany_na_miesiac as zmiany_na_miesiac
from eliczydlo.moduly.doradca.usluga_zmiany import zmiany_prawa as zmiany_prawa

KODY_ODMOW: tuple[str, ...] = ("doradca.brak_karty", *KODY_ODMOW_POMYSLY)
