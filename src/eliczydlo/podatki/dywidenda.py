"""Dywidenda, zaliczka na dywidendę i odsetki od pożyczki wspólnika: sprawdzenie wpisu i podatek.

Spółka wypłaca wspólnikowi pieniądze, a płatnik pobiera od nich 19 % przy wypłacie
(PIT art. 30a ust. 1 pkt 4 i pkt 1, art. 41 ust. 4). Stawki trzyma rejestr reguł. Tu są
reguły wpisu z Kodeksu spółek handlowych i arytmetyka, z której korzysta usługa.

- KSH art. 193 § 3: dzień dywidendy wyznacza się w ciągu dwóch miesięcy od uchwały.
- KSH art. 193 § 4: dywidenda wypłacana w dniu z uchwały; wypłata przed dniem dywidendy
  to błąd wpisu.
- KSH art. 231 § 1 i § 2 pkt 2: uchwałę o podziale zysku podejmuje zwyczajne zgromadzenie po
  zakończeniu roku obrotowego, więc dywidendy za rok, który trwa, nie ma. Zaliczka (art. 194) może
  być wypłacona wcześniej.
- KSH art. 194 i art. 195 § 1: zaliczka na poczet dywidendy, najwyżej połowa zysku.
  Podstawę (zysk po pomniejszeniach z art. 195 § 1) wpisuje człowiek, program sprawdza
  tylko granicę.
- DU/2026/1585 od 1.01.2027 zmienia art. 30a ust. 19a, czyli pomniejszenie z ust. 19 przy
  zysku z ryczałtu od dochodów spółek. Stawka 19 % się nie zmienia. Pomniejszenie liczy usługa
  z należnego ryczałtu podziału, a łączne pomniejszenie wspólnika z jednego podziału nie przekracza
  tego, co należy się od całego podziału.

Podstawę dywidendy zaokrągla się najpierw do pełnych złotych, a dopiero z niej liczy się 19 %
(Ordynacja podatkowa, art. 63 § 1: końcówki poniżej 50 groszy pomija się, 50 groszy i więcej
podwyższa). Odsetki od pożyczki (art. 30a ust. 1 pkt 1) zaokrągla się w górę do grosza
(art. 63 § 1a), tak jak wiersze 14–16 w `podatki.pit8ar`.
"""

from __future__ import annotations

import calendar
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError

RODZAJ_DYWIDENDA = "dywidenda"
RODZAJ_ZALICZKA = "zaliczka"
RODZAJE = (RODZAJ_DYWIDENDA, RODZAJ_ZALICZKA)

#: Dzień dywidendy: w ciągu tylu miesięcy od uchwały (KSH art. 193 § 3).
MIESIECY_NA_DZIEN_DYWIDENDY = 2


def podstawa_zlote(kwota: Decimal) -> Decimal:
    """Podstawa dywidendy w pełnych złotych: końcówka 50 groszy i więcej w górę, mniej w dół (art. 63 § 1 OP)."""
    return kwota.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def dodaj_miesiace(dzien: date, miesiace: int) -> date:
    """Dzień tyle miesięcy później. Gdy dnia brak w miesiącu docelowym (31 sierpnia + 2 miesiące),
    wypada ostatni dzień tego miesiąca."""
    miesiac = dzien.month - 1 + miesiace
    rok = dzien.year + miesiac // 12
    miesiac = miesiac % 12 + 1
    ostatni = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, min(dzien.day, ostatni))


def sprawdz_wpis(
    *,
    rodzaj: str,
    rok_obrotowy: int,
    poczatek_roku: date | None,
    koniec_roku: date,
    uchwala: date,
    dzien_dywidendy: date | None,
    podstawa_zaliczki_grosze: int | None,
    kwota_grosze: int,
    data_wyplaty: date | None,
    zaliczki_roku_grosze: int,
) -> date:
    """Odmowa, gdy wpis narusza przepis albo brakuje daty, bez której nie ma podatku.

    `rok_obrotowy` to rok, za który wypłata, a `zaliczki_roku_grosze` to suma zaliczek wszystkich
    wspólników za ten okres ksiąg, zapisanych wcześniej (usługa sumuje je po okresie, nie po numerze roku).
    `poczatek_roku` i `koniec_roku` to okres ksiąg wyznaczony przez usługę. `poczatek_roku` jest None, gdy ksiąg
    za ten rok nie ma: wtedy koniec to 31.12.
    Zwraca dzień wypłaty po sprawdzeniu. Każdy komunikat mówi, co trzeba poprawić. Program nie
    wypełnia brakującej daty wartością domyślną, bo wtedy wypłata i termin wpłaty byłyby zgadnięte."""
    if rodzaj not in RODZAJE:
        raise NieprawidloweDaneError(
            f"Rodzaj {rodzaj!r} nie jest dywidendą ani zaliczką.", kod="dywidenda.rodzaj"
        )
    if kwota_grosze <= 0:
        raise NieprawidloweDaneError("Kwota wypłaty musi być dodatnia.", kod="dywidenda.kwota")
    if data_wyplaty is None:
        raise NieprawidloweDaneError(
            "Brak daty wypłaty: bez niej nie ma podatku ani terminu wpłaty. Dzień wypłaty "
            "jest w uchwale wspólników (KSH art. 193 § 4); wpisz go i zapisz wypłatę ponownie.",
            kod="dywidenda.brak_daty_wyplaty",
        )
    if data_wyplaty < uchwala:
        raise NieprawidloweDaneError(
            f"Wypłata {data_wyplaty.isoformat()} jest przed uchwałą {uchwala.isoformat()}.",
            kod="dywidenda.wyplata",
        )

    if rodzaj == RODZAJ_DYWIDENDA:
        if uchwala <= koniec_roku:
            if poczatek_roku is None:
                okres = (
                    f"Ksiąg za rok obrotowy {rok_obrotowy} nie ma, więc przyjęto koniec roku {koniec_roku:%d.%m.%Y}."
                )
            else:
                okres = (
                    f"Okres ksiąg za ten rok trwa od {poczatek_roku:%d.%m.%Y} do {koniec_roku:%d.%m.%Y}."
                )
            raise NieprawidloweDaneError(
                f"Dywidenda za rok obrotowy {rok_obrotowy} wymaga uchwały po końcu tego roku, "
                f"a uchwała jest z {uchwala.isoformat()}. {okres} Uchwała o podziale zysku zapada po "
                "zakończeniu roku obrotowego (KSH art. 231 § 1 i § 2 pkt 2); za rok, który trwa, wpisz zaliczkę.",
                kod="dywidenda.uchwala_przed_koncem_roku",
            )
        if dzien_dywidendy is None:
            raise NieprawidloweDaneError(
                "Dywidenda wymaga dnia dywidendy (KSH art. 193 § 3), którego program nie zgaduje.",
                kod="dywidenda.dzien",
            )
        najpozniej = dodaj_miesiace(uchwala, MIESIECY_NA_DZIEN_DYWIDENDY)
        if not uchwala <= dzien_dywidendy <= najpozniej:
            raise NieprawidloweDaneError(
                f"Dzień dywidendy {dzien_dywidendy.isoformat()} nie mieści się w ciągu dwóch "
                f"miesięcy od uchwały {uchwala.isoformat()} (do {najpozniej.isoformat()}, "
                "KSH art. 193 § 3).",
                kod="dywidenda.dzien",
            )
        if data_wyplaty < dzien_dywidendy:
            raise NieprawidloweDaneError(
                f"Wypłata {data_wyplaty.isoformat()} jest przed dniem dywidendy "
                f"{dzien_dywidendy.isoformat()} (KSH art. 193 § 4).",
                kod="dywidenda.wyplata",
            )
        if podstawa_zaliczki_grosze is not None:
            raise NieprawidloweDaneError(
                "Podstawa zaliczki dotyczy tylko zaliczki (KSH art. 195 § 1), nie dywidendy.",
                kod="dywidenda.podstawa",
            )
        return data_wyplaty

    # Zaliczka: bez dnia dywidendy, z podstawą, której połowa jest górną granicą.
    if dzien_dywidendy is not None:
        raise NieprawidloweDaneError(
            "Zaliczka nie ma dnia dywidendy: ten dzień dotyczy dywidendy (KSH art. 193 § 3).",
            kod="dywidenda.dzien",
        )
    if podstawa_zaliczki_grosze is None:
        raise NieprawidloweDaneError(
            "Zaliczka wymaga podstawy: zysku, od którego liczy się połowę (KSH art. 195 § 1). "
            "Program nie zgaduje tej kwoty.",
            kod="dywidenda.podstawa",
        )
    polowa = podstawa_zaliczki_grosze // 2
    razem = zaliczki_roku_grosze + kwota_grosze
    if razem * 2 > podstawa_zaliczki_grosze:
        okres = ""
        if poczatek_roku is not None and (poczatek_roku, koniec_roku) != (
            date(rok_obrotowy, 1, 1),
            date(rok_obrotowy, 12, 31),
        ):
            okres = (
                f" Okres ksiąg za rok obrotowy {rok_obrotowy} trwa od {poczatek_roku:%d.%m.%Y} "
                f"do {koniec_roku:%d.%m.%Y}."
            )
        raise NieprawidloweDaneError(
            f"Zaliczki za ten rok obrotowy razem z tą kwotą ({razem / 100:.2f} zł) przekroczyłyby połowę podstawy "
            f"({polowa / 100:.2f} zł). Najwyżej połowa zysku, łącznie ze wszystkimi wspólnikami (KSH art. 195 § 1)."
            f"{okres}",
            kod="dywidenda.zaliczka_limit",
        )
    return data_wyplaty
