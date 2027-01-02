"""Usługi modułu doradca: katalog kart i „Sprawdź pomysł”. Kody odmów tych części składa ten plik."""

from __future__ import annotations

from eliczydlo.moduly.doradca.usluga_pomysly import KODY_ODMOW as KODY_ODMOW_POMYSLY
from eliczydlo.moduly.doradca.usluga_pomysly import karty_firmy as karty_firmy
from eliczydlo.moduly.doradca.usluga_pomysly import pomysl as pomysl
from eliczydlo.moduly.doradca.usluga_pomysly import pomysly as pomysly

KODY_ODMOW: tuple[str, ...] = ("doradca.brak_karty", *KODY_ODMOW_POMYSLY)
