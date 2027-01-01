"""Operacje wystąpienia wspólnika: zapis z podglądem i cofnięcie wystąpienia. Żadnych reguł ani SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_wystapienie
from eliczydlo.moduly.rdzen.dane_wystapienie import CofnijWystapienie, PodgladWystapienia, Wystap, WynikWystapienia
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import kwota_tekst

# Nazwy muszą objąć wszystkie wartości wyliczenia, bo deklaracja operacji tego wymaga.
_NAZWY_OPODATKOWANIA: tuple[tuple[Opodatkowanie, str], ...] = (
    (Opodatkowanie.SKALA, "Skala podatkowa"),
    (Opodatkowanie.LINIOWY, "Podatek liniowy"),
    (Opodatkowanie.RYCZALT, "Ryczałt"),
    (Opodatkowanie.CIT, "CIT"),
    (Opodatkowanie.CIT_ESTONSKI, "CIT estoński"),
    (Opodatkowanie.U_WSPOLNIKOW, "U wspólników"),
)


def _zdanie_wystapienia(w: WynikWystapienia) -> str:
    czesci = [f"Przychód {kwota_tekst(w.przychod)} zł, dochód {kwota_tekst(w.dochod)} zł."]
    czesci.extend(w.uwagi)
    return " ".join(czesci)


def _pytanie_zapisu(p: PodgladWystapienia) -> str:
    return f"Zapisać wystąpienie {p.osoba} z przychodem {kwota_tekst(p.przychod)} zł?"


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaWystapienia = (
    Operacja[Wystap, WynikWystapienia, Never, PodgladWystapienia]
    | Operacja[CofnijWystapienie, None, Never, Never]
)

OPERACJE_WYSTAPIENIA: tuple[OperacjaWystapienia, ...] = (
    Operacja(
        klucz="rdzen.wspolnik_wystapil",
        nazwa="Wystąpienie wspólnika",
        opis="Wspólnik spółki cywilnej występuje: program liczy przychód i dochód z wypłaty i zmienia skład wspólników.",
        skutek=Skutek.ZAPIS,
        polecenie=Wystap,
        wykonaj=usluga_wystapienie.wystap,
        pola=(
            PoleWejscia("wspolnik_id", "Numer wspólnika"),
            PoleWejscia("ostatni_dzien", "Ostatni dzień wspólnika w spółce"),
            PoleWejscia("dzien_otrzymania", "Dzień otrzymania pieniędzy"),
            PoleWejscia("jedna_wyplata", "Cała kwota w jednej wypłacie"),
            PoleWejscia("srodki", "Środki otrzymane za wystąpienie, w złotych z groszami"),
            PoleWejscia(
                "nadwyzka",
                "Udział w nadwyżce przychodów nad kosztami od przystąpienia, ujemny przy stracie",
            ),
            PoleWejscia("wyplaty", "Pobrane wypłaty zysku, w złotych z groszami"),
            PoleWejscia(
                "wydatki_niekosztowe",
                "Część wydatków niebędących kosztem uzyskania przychodów, w złotych z groszami",
            ),
            PoleWejscia("wydatki_na_udzial", "Wydatki na udział nieujęte w kosztach, w złotych z groszami"),
            PoleWejscia(
                "pozostali",
                "Pozostali wspólnicy z nowymi udziałami, puste gdy zostaje jeden wspólnik",
                nieobowiazkowe=True,
                pozycje=(
                    PoleWejscia("osoba_id", "Numer osoby"),
                    PoleWejscia("licznik", "Licznik udziału"),
                    PoleWejscia("mianownik", "Mianownik udziału"),
                    PoleWejscia("forma", "Opodatkowanie", nazwy=_NAZWY_OPODATKOWANIA),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wystapienia),
        cofniecie="Cofnij wystąpienie operacją rdzen.wystapienie_cofnij.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_wystapienie.podglad_wystap,
            pytanie=_pytanie_zapisu,
            dane=(
                KolumnaWyniku("osoba", "Wspólnik"),
                KolumnaWyniku("ostatni_dzien", "Ostatni dzień"),
                KolumnaWyniku("dzien_otrzymania", "Dzień wypłaty"),
                KolumnaWyniku("przychod", "Przychód"),
                KolumnaWyniku("dochod", "Dochód"),
            ),
            przycisk="Zapisz wystąpienie",
        ),
        dostepnosc=usluga_osoby.dostepnosc_spolki_cywilnej,
        dzien=lambda polecenie: polecenie.ostatni_dzien,
        ekran="/firma/wspolnicy/wystapienie",
    ),
    Operacja(
        klucz="rdzen.wystapienie_cofnij",
        nazwa="Cofnij wystąpienie",
        opis="Cofa kwoty wystąpienia wspólnika i przywraca skład wspólników z dnia jego ostatniego dnia.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijWystapienie,
        wykonaj=usluga_wystapienie.cofnij_wystapienie,
        pola=(
            PoleWejscia("wspolnik_id", "Numer wspólnika"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(lambda _nic: "Wystąpienie zostało cofnięte."),
        cofniecie="Zapisz wystąpienie jeszcze raz.",
    ),
)
