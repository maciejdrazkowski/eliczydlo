"""Zasada zapisu końca obowiązku podatków lokalnych i wskazówka, od którego roku go zapisać.

Tekst czyta pomoc parsera CLI (`podatki-lokalne koniec`), karta skrzynki pracy, strona, okno
i łącze zdalne. Moduł nie importuje nic ciężkiego: budowa parsera CLI, także przy `--version`,
nie może ładować bibliotek PDF i podpisu, a `uslugi.podatki_lokalne` ciągnie je przez
`uslugi.ksiegi_dokumenty`.
"""

from __future__ import annotations

#: Zakres zapisu ustania: to samo zdanie w karcie skrzynki, na stronie, w oknie i w pomocy CLI.
ZASADA_KONCA = (
    "Zapis dotyczy sytuacji po sprzedaży ostatniego lokalu albo pojazdu tego rodzaju; "
    "zapisany koniec wyłącza cały podatek tego rodzaju, nie jeden przedmiot."
)


def wskazowka_konca(rok: int) -> str:
    """Od którego roku zapisać koniec, gdy sprzedaż zdarzyła się w `rok`. Sprzedaż w trakcie roku kończy obowiązek
    od miesiąca sprzedaży, a podatek za ten rok liczy się do tego miesiąca, więc decyzję albo deklarację za `rok`
    trzeba wpisać, a gdy wpis już jest, skorygować, przed końcem od `rok + 1`."""
    return (
        f"{ZASADA_KONCA} Sprzedaż przed 1 stycznia {rok} r.: koniec od {rok} r. "
        f"Sprzedaż w {rok} r.: najpierw wpisz albo skoryguj decyzję lub deklarację za {rok} r. "
        f"(korekta, jeśli wpis już jest; podatek liczy się do miesiąca sprzedaży), potem koniec od {rok + 1} r."
    )
