"""Operacje próbnego odtworzenia kopii i sprawdzenia integralności bazy."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_odtworzenie
from eliczydlo.moduly.rdzen.dane_odtworzenie import (
    SprawdzBaze,
    SprawdzKopie,
    SprawdzPlikKopii,
    WynikIntegralnosci,
    WynikOdtworzenia,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta, Zakres
from eliczydlo.silnik.zegar import WARSZAWA

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaOdtworzenia = (
    Operacja[SprawdzKopie, WynikOdtworzenia, Never, Never]
    | Operacja[SprawdzPlikKopii, WynikOdtworzenia, Never, Never]
    | Operacja[SprawdzBaze, WynikIntegralnosci, Never, Never]
)


def _zdanie_odtworzenia(w: WynikOdtworzenia) -> str:
    czesci = [
        f"Kopia {w.nazwa} przeszła próbne odtworzenie."
        if w.udane
        else f"Kopia {w.nazwa} nie przeszła próbnego odtworzenia."
    ]
    if not w.porownano:
        czesci.append("Nie porównano jej z księgami.")
    czesci.append(f"Zastosowanych migracji: {w.migracji}.")
    if w.roznice:
        czesci.append(
            "Różnice informacyjne: "
            + " ".join(f"{r.tabela}: w kopii {r.w_kopii}, w księgach {r.w_ksiegach}." for r in w.roznice)
        )
    if w.pominiete_tabele:
        czesci.append(f"Pominięte tabele, których kopia nie ma: {', '.join(w.pominiete_tabele)}.")
    czesci.extend(f"{usterka.rstrip('.')}." for usterka in w.usterki)
    if w.ostatni_wpis is not None:
        czesci.append(f"Ostatni wpis w kopii: {w.ostatni_wpis.astimezone(WARSZAWA):%d.%m.%Y %H:%M}.")
    if w.nip is not None:
        czesci.append(f"NIP w kopii: {w.nip}.")
    return " ".join(czesci)


def _zdanie_integralnosci(w: WynikIntegralnosci) -> str:
    if w.udane:
        return "Baza jest spójna."
    return " ".join([f"Baza ma usterki: {'; '.join(w.usterki)}.", w.co_dalej])


OPERACJE_ODTWORZENIA: tuple[OperacjaOdtworzenia, ...] = (
    Operacja(
        klucz="rdzen.kopia_sprawdz",
        nazwa="Sprawdź kopię",
        opis="Odtwarza kopię firmy w katalogu roboczym i porównuje ją z księgami. Kopia ani księgi się nie zmieniają.",
        skutek=Skutek.ZAPIS,
        polecenie=SprawdzKopie,
        wykonaj=usluga_odtworzenie.sprawdz_kopie,
        pola=(
            PoleWejscia(
                "nazwa",
                "Nazwa kopii",
                podpowiedz="Bez nazwy sprawdzana jest najnowsza kopia na dysku",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_odtworzenia),
        cofniecie="Sprawdzenie nie zmienia ksiąg.",
    ),
    Operacja(
        klucz="rdzen.kopia_sprawdz_plik",
        nazwa="Sprawdź plik kopii",
        opis="Odtwarza wskazany plik kopii w katalogu tymczasowym. Nie otwiera bazy firmy i niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzPlikKopii,
        wykonaj=usluga_odtworzenie.sprawdz_plik_kopii,
        zakres=Zakres.PROGRAM,
        pola=(PoleWejscia("sciezka", "Plik kopii"),),
        wynik=WynikKarta(zdanie=_zdanie_odtworzenia),
    ),
    Operacja(
        klucz="rdzen.baza_sprawdz",
        nazwa="Sprawdź bazę",
        opis="Sprawdza spójność bazy firmy i zapisuje wynik. Księgi się nie zmieniają.",
        skutek=Skutek.ZAPIS,
        polecenie=SprawdzBaze,
        wykonaj=usluga_odtworzenie.sprawdz_baze,
        pola=(),
        wynik=WynikKarta(zdanie=_zdanie_integralnosci),
        cofniecie="Sprawdzenie nie zmienia ksiąg.",
    ),
)
