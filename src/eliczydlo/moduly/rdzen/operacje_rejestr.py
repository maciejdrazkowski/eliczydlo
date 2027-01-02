"""Operacje danych uzupełniających do urzędu i REGON: terminy po wpisie do KRS, zmiana wpisu w REGON i odnotowanie złożenia."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_rejestr
from eliczydlo.moduly.rdzen.dane_rejestr import (
    OdnotujRejestr,
    SprawdzDaneUzupelniajace,
    SprawdzZmianeRegon,
    WynikRejestru,
    WynikZlozenia,
    ZmianaRegon,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia
from eliczydlo.operacje.deklaracja import CofaOperacja, Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst

# Pole Enum wymienia wszystkie wartości, bo spis odrzuca Enum bez nazwy. Wybór zawęża `_wybory_kanalu`.
_NAZWY_KANALU: Nazwy = (
    (KanalZlozenia.URZAD, "Urząd skarbowy, NIP-8"),
    (KanalZlozenia.ZUS, "ZUS"),
    (KanalZlozenia.CEIDG, "CEIDG"),
    (KanalZlozenia.KRS, "KRS"),
    (KanalZlozenia.CRBR, "CRBR"),
    (KanalZlozenia.GUS, "GUS, dane do REGON"),
)
_KANALY_REJESTRU = {
    KanalZlozenia.URZAD: "Urząd skarbowy, NIP-8",
    KanalZlozenia.GUS: "GUS, dane do REGON",
}
_NAZWY_ZMIANY: Nazwy = (
    (ZmianaRegon.DANE_UZUPELNIAJACE, "Dane uzupełniające"),
    (ZmianaRegon.DANE_Z_KRS, "Dane z KRS"),
    (ZmianaRegon.SKRESLENIE, "Skreślenie"),
    (ZmianaRegon.INNE_DANE, "Inne dane"),
)

def _wybory_kanalu(_k: Kontekst, _dzien: date) -> tuple[tuple[str, str], ...]:
    # Dane uzupełniające idą tylko do urzędu skarbowego albo do GUS. Inne kanały odrzuca usługa.
    return tuple((kanal.name, _KANALY_REJESTRU[kanal]) for kanal in (KanalZlozenia.URZAD, KanalZlozenia.GUS))


type OperacjaRejestru = (
    Operacja[SprawdzDaneUzupelniajace, WynikRejestru, Never, Never]
    | Operacja[SprawdzZmianeRegon, WynikRejestru, Never, Never]
    | Operacja[OdnotujRejestr, WynikZlozenia, Never, Never]
)

OPERACJE_REJESTRU: tuple[OperacjaRejestru, ...] = (
    Operacja(
        klucz="rdzen.dane_uzupelniajace",
        nazwa="Dane uzupełniające do urzędu i REGON",
        opis=(
            "Pokazuje, do kiedy złożyć NIP-8 i dane do REGON po wpisie do KRS, "
            "oraz które części danych uzupełniających są jeszcze do przygotowania."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzDaneUzupelniajace,
        wykonaj=usluga_rejestr.dane_uzupelniajace,
        pola=(
            PoleWejscia("skrocona_nazwa", "Skrócona nazwa (firma) jest przygotowana"),
            PoleWejscia("rachunki", "Rachunki bankowe są przygotowane"),
            PoleWejscia("miejsca_dzialalnosci", "Adresy miejsc prowadzenia działalności są przygotowane"),
            PoleWejscia("prowadzacy_ksiegi", "Dane prowadzącego dokumentację są przygotowane"),
            PoleWejscia("miejsce_dokumentacji", "Miejsce przechowywania dokumentacji jest przygotowane"),
            PoleWejscia("kontakt", "Dane kontaktowe są przygotowane"),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
    ),
    Operacja(
        klucz="rdzen.regon_zmiana",
        nazwa="Zmiana w REGON",
        opis="Pokazuje termin zgłoszenia zmiany w REGON albo to, że zmianę przekazuje KRS lub CEIDG.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzZmianeRegon,
        wykonaj=usluga_rejestr.aktualizacja_regon,
        pola=(
            PoleWejscia("zmiana", "Rodzaj zmiany", nazwy=_NAZWY_ZMIANY),
            PoleWejscia("dzien", "Dzień zmiany"),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
        dzien=lambda p: p.dzien,
        dostepnosc=usluga_rejestr.dostepnosc_zmiany_regon,
    ),
    Operacja(
        klucz="rdzen.rejestr_zlozono",
        nazwa="Odnotuj złożenie do urzędu albo REGON",
        opis="Zapisuje złożenie NIP-8 do urzędu skarbowego albo danych uzupełniających do REGON po wpisie do KRS.",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujRejestr,
        wykonaj=usluga_rejestr.zlozono_rejestr,
        pola=(
            PoleWejscia("kanal", "Do kogo poszło", nazwy=_NAZWY_KANALU, wybory=_wybory_kanalu),
            PoleWejscia("dzien", "Dzień złożenia"),
            PoleWejscia("identyfikator", "Identyfikator z potwierdzenia", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
        dzien=lambda p: p.dzien,
        dostepnosc=usluga_rejestr.dostepnosc_danych,
        cofa_operacja=CofaOperacja(
            operacja="rdzen.zlozenie_cofnij",
            pole_polecenia="zlozenie_id",
            pole_wyniku="id",
        ),
    ),
)
