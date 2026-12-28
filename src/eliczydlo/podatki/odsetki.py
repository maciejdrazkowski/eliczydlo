"""Odsetki za zwłokę: jeden rachunek dla zaległości, planu rat i dnia bez odsetek.

Zaległości (`uslugi.zaleglosci`), karty sytuacji i plan rat liczą przez te same funkcje,
więc nie ma drugiego rachunku, który mógłby się rozjechać z programem. Stawka dnia
(art. 56 § 1 OP), progi i ułamki są w rejestrze reguł, nie w tym module.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.podatki import rejestr_regul

#: Po tylu dniach bez przekroczenia progu program przestaje szukać dnia, od którego odsetki są większe od zera.
_LIMIT_DNI_BEZ_ODSETEK = 3650


@dataclass(frozen=True)
class KosztRat:
    """Koszt odroczenia albo planu rat: odsetki do wniosku, opłata za raty i odsetki bez decyzji, w złotych."""

    odsetki_do_wniosku: Decimal
    oplata: Decimal
    bez_decyzji: Decimal


def okna_za_dni(termin: date, do_dnia: date) -> list[tuple[rejestr_regul.Regula, int]]:
    """Okna stawki przecięte przez dni od dnia po `termin` do `do_dnia` włącznie, z liczbą dni w każdym.

    Stawka jest stała w oknie reguły, więc liczy się okna, nie dni: rejestr czyta się
    kilka razy na pozycję, a nie raz na dzień. Dzień bez reguły to odmowa z
    `obowiazujaca` (brak okna w rejestrze), nie zero."""
    okna: list[tuple[rejestr_regul.Regula, int]] = []
    dzien = termin + timedelta(days=1)
    while dzien <= do_dnia:
        regula = rejestr_regul.obowiazujaca(rejestr_regul.ODSETKI_ZA_ZWLOKE_STAWKA, dzien)
        koniec = do_dnia if regula.obowiazuje_do is None else min(regula.obowiazuje_do, do_dnia)
        okna.append((regula, (koniec - dzien).days + 1))
        dzien = koniec + timedelta(days=1)
    return okna


def suma_stawek_za_dni(termin: date, do_dnia: date) -> Decimal:
    """Suma stawka razy dni po każdym oknie od dnia po `termin` do `do_dnia` włącznie. Naliczanie
    przechodzące przez zmianę stopy dostaje dni z obu okien, każde po swojej stawce."""
    return sum((regula.wartosc * dni for regula, dni in okna_za_dni(termin, do_dnia)), Decimal("0"))


def odsetki_od_transz(
    transze: Sequence[tuple[date, Decimal]],
    do_dnia: date,
    *,
    mnoznik: Decimal = Decimal("1"),
    skladki: bool = False,
) -> Decimal:
    """Odsetki od transz do `do_dnia`: kwota × suma stawek za dni × mnożnik, suma przez 365, zaokrąglona raz do złotego.

    Wynik nie większy od progu daje 0. Składki mają próg z 1% minimalnego wynagrodzenia (art. 23 ust. 1a ustawy
    o SUS), podatki trójkrotność opłaty za polecenie (art. 54 § 1 pkt 5 OP)."""
    suma = sum(
        (kwota * suma_stawek_za_dni(termin, do_dnia) * mnoznik for termin, kwota in transze),
        Decimal("0"),
    )
    odsetki = _zaokraglij(suma / Decimal(365))
    return Decimal("0") if odsetki <= _prog(skladki, do_dnia) else odsetki


def odsetki_od_kwoty(
    kwota: Decimal,
    termin: date,
    do_dnia: date,
    *,
    mnoznik: Decimal = Decimal("1"),
    skladki: bool = False,
) -> Decimal:
    """Odsetki od jednej kwoty z terminem, patrz `odsetki_od_transz`. Kwota nie większa od zera daje 0."""
    if kwota <= 0:
        return Decimal("0")
    return odsetki_od_transz(((termin, kwota),), do_dnia, mnoznik=mnoznik, skladki=skladki)


def ostatni_dzien_bez_odsetek(kwota: Decimal, termin: date, *, skladki: bool = False) -> date:
    """Ostatni dzień, w którym odsetki od kwoty są równe 0: program sprawdza kolejne dni od `termin` + 1."""
    for dni in range(1, _LIMIT_DNI_BEZ_ODSETEK + 1):
        dzien = termin + timedelta(days=dni)
        if odsetki_od_kwoty(kwota, termin, dzien, skladki=skladki) > 0:
            return dzien - timedelta(days=1)
    raise NieprawidloweDaneError(
        "Dla tej kwoty odsetki nie przekroczą progu przez 10 lat, więc program nie podaje dnia.",
        kod="odsetki.brak_dnia",
    )


def odsetki_stale(kwota: Decimal, stopa: Decimal, od: date, do: date) -> Decimal:
    """Odsetki od kwoty po stopie podanej przez człowieka albo kartę: kwota × stopa × dni / 365, do grosza, bez progu.

    To nie jest drugi rachunek odsetek podatkowych. Odsetki za zwłokę z rejestru liczą zaległości, plan rat i dzień
    bez odsetek przez `odsetki_od_transz`, z oknami stawki, progiem i zaokrągleniem do złotego. Ta funkcja nie zna okien
    stawki, progu opłaty za polecenie ani zaokrąglenia do złotego: stopę dostaje wprost i liczy według niej.
    Dni liczą się od dnia po `od` do `do` włącznie. Koniec przed początkiem to błąd danych, a nie zero dni."""
    if do < od:
        raise NieprawidloweDaneError("Koniec liczenia odsetek jest przed ich początkiem.", kod="odsetki.zakres_dat")
    if kwota <= 0:
        return Decimal("0")
    return _do_grosza(kwota * stopa * Decimal((do - od).days) / Decimal(365))


def dzienny_koszt(kwota: Decimal, na_dzien: date) -> Decimal:
    """Koszt jednego dnia zwłoki od kwoty po stawce odsetek za zwłokę z rejestru obowiązującej na `na_dzien`,
    do grosza. Stawka ta sama co w rachunku zaległości, bez progu, bo to tylko koszt jednego dnia."""
    stawka = rejestr_regul.wartosc(rejestr_regul.ODSETKI_ZA_ZWLOKE_STAWKA, na_dzien)
    return _do_grosza(kwota * stawka / Decimal(365))


def koszt_planu(
    kwota: Decimal,
    termin: date,
    wniosek: date,
    raty: Sequence[tuple[date, Decimal]],
    *,
    skladki: bool = False,
) -> KosztRat:
    """Koszt planu rat: odsetki do wniosku o plan, opłata prolongacyjna za raty i odsetki bez decyzji.

    Opłata prolongacyjna (art. 57 § 2 i 3 OP) to obniżona stawka odsetek za zwłokę, a jej wysokość liczy się
    stawką z dnia decyzji (art. 57 § 3 OP). Funkcja nie zna dnia decyzji, więc bierze jedną stawką z dnia
    `max(termin, wniosek)`, czyli z dnia wniosku. To szacunek: decyzja może przyjąć stawkę z innego dnia.
    Każda rata: kwota × stawka × dni od tego dnia do raty × ułamek / 365, zaokrąglona do pełnego złotego
    (art. 63 § 1 OP), bez progu.
    Odsetki bez decyzji: cała należność od terminu, próg raz na dzień ostatniej raty.

    Raty muszą mieć kwoty dodatnie, rosnące terminy i sumę równą należności."""
    _sprawdz_raty(kwota, raty)
    odsetki_do_wniosku = odsetki_od_kwoty(kwota, termin, wniosek, skladki=skladki)

    poczatek = max(termin, wniosek)
    stawka = rejestr_regul.wartosc(rejestr_regul.ODSETKI_ZA_ZWLOKE_STAWKA, poczatek)
    ulamek = rejestr_regul.wartosc(rejestr_regul.ODSETKI_OBNIZONE_ULAMEK, poczatek)
    oplata = sum(
        (
            _zaokraglij(
                kwota_raty * stawka * Decimal(max(0, (dzien - poczatek).days)) * ulamek / Decimal(365)
            )
            for dzien, kwota_raty in raty
        ),
        Decimal("0"),
    )

    suma_bez_decyzji = sum(
        (kwota_raty * suma_stawek_za_dni(termin, dzien) for dzien, kwota_raty in raty),
        Decimal("0"),
    )
    bez_decyzji = _zaokraglij(suma_bez_decyzji / Decimal(365))
    if bez_decyzji <= _prog(skladki, raty[-1][0]):
        bez_decyzji = Decimal("0")

    return KosztRat(odsetki_do_wniosku=odsetki_do_wniosku, oplata=oplata, bez_decyzji=bez_decyzji)


def _sprawdz_raty(kwota: Decimal, raty: Sequence[tuple[date, Decimal]]) -> None:
    if not raty:
        raise NieprawidloweDaneError("Plan rat nie ma żadnej raty. Podaj raty.", kod="odsetki.brak_rat")
    for _dzien, kwota_raty in raty:
        if kwota_raty <= 0:
            raise NieprawidloweDaneError("Każda rata musi być większa od zera. Popraw raty.", kod="odsetki.kwota_raty")
    for (poprzedni, _), (nastepny, _) in zip(raty, raty[1:]):
        if nastepny <= poprzedni:
            raise NieprawidloweDaneError("Terminy rat muszą rosnąć.", kod="odsetki.kolejnosc_rat")
    suma = sum((kwota_raty for _dzien, kwota_raty in raty), Decimal("0"))
    if suma != kwota:
        raise NieprawidloweDaneError(
            f"Raty dają {formatuj_kwote(suma)} zł, a należność {formatuj_kwote(kwota)} zł. Popraw raty.",
            kod="odsetki.suma_rat",
        )


def _prog(skladki: bool, do_dnia: date) -> Decimal:
    if skladki:
        return rejestr_regul.prog_odsetek_zus(do_dnia)
    return Decimal("3") * rejestr_regul.wartosc(rejestr_regul.OPLATA_ZA_POLECENIE, do_dnia)


def _do_grosza(kwota: Decimal) -> Decimal:
    return kwota.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _zaokraglij(kwota: Decimal) -> Decimal:
    return kwota.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
