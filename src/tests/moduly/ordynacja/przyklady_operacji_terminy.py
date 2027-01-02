"""Przykłady operacji terminów, zaliczenia wpłat i pism modułu ordynacji.

Dane są fikcyjne. Termin zapłaty w umowie ma tylko odmowy: wynik niesie obliczenie, którego przykład nie zbuduje. Oznaczenia
terminów szukają wskazania, którego nie ma. Pisma i żądanie JPK z datą przed przepisami dostają odmowę o braku reguły.
"""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.dane_e_us import PotwierdzonyMonitoring
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odczyty i odmowy nie potrzebują stanu firmy: wpis tworzy się sam albo szuka numeru, którego nie ma."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ordynacja.termin_zaplaty_sprawdz",
        opis="Umowa bez oceny długszego terminu: odmowa, program pyta, czy termin uzgodniono.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zawarcie", "2027-03-01"),
            ("dluznik", "NIEPUBLICZNY"),
            ("duzy_wobec_mniejszego", "nie"),
            ("otrzymanie", "2027-03-11"),
            ("doreczenie", "2027-03-11"),
            ("termin_umowny", "2027-05-11"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.termin_bez_oceny",
    ),
    PrzykladOperacji(
        klucz="ordynacja.termin_zaplaty_sprawdz",
        opis="Badanie zakończone przed otrzymaniem faktury: odmowa, badanie nie może skończyć się przed dostawą.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zawarcie", "2027-03-01"),
            ("dluznik", "NIEPUBLICZNY"),
            ("duzy_wobec_mniejszego", "nie"),
            ("otrzymanie", "2027-03-11"),
            ("doreczenie", "2027-03-11"),
            ("badanie_zakonczone", "2027-03-10"),
            ("termin_umowny", "2027-05-10"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.badanie_przed_otrzymaniem",
    ),
    PrzykladOperacji(
        klucz="ordynacja.termin_zaplaty_sprawdz",
        opis="Dłużnik publiczny, który jest też dużym podmiotem wobec mniejszego: odmowa, te dwa pola się wykluczają.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zawarcie", "2027-03-01"),
            ("dluznik", "PUBLICZNY"),
            ("duzy_wobec_mniejszego", "tak"),
            ("otrzymanie", "2027-03-11"),
            ("doreczenie", "2027-03-11"),
            ("termin_umowny", "2027-05-10"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.sprzeczny_dluznik",
    ),
    PrzykladOperacji(
        klucz="ordynacja.termin_zaplaty_sprawdz",
        opis="Umowa zawarta 31.12.2019, przed założeniem firmy: odmowa, firma nie ma cech w tym dniu.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zawarcie", "2019-12-31"),
            ("dluznik", "NIEPUBLICZNY"),
            ("duzy_wobec_mniejszego", "nie"),
            ("otrzymanie", "2020-01-02"),
            ("doreczenie", "2020-01-02"),
            ("termin_umowny", "2027-05-10"),
        ),
        wynik=None,
        kod_odmowy="firma.brak_cech",
    ),
    PrzykladOperacji(
        klucz="ordynacja.termin_zalatw",
        opis="Oznaczenie terminu, którego nie ma na liście: odmowa, nic nie zostaje oznaczone.",
        przygotuj=_bez_stanu,
        teksty=(("wskazanie", "VAT-2026-03-nieznany"), ("wykonano", "2026-03-01")),
        wynik=None,
        kod_odmowy="ordynacja.termin_nieznany",
    ),
    PrzykladOperacji(
        klucz="ordynacja.termin_cofnij",
        opis="Cofnięcie oznaczenia terminu, którego nie ma na liście: odmowa, nic nie wraca na listę.",
        przygotuj=_bez_stanu,
        teksty=(("wskazanie", "VAT-2026-03-nieznany"), ("powod", "Pomyłka przy oznaczeniu.")),
        wynik=None,
        kod_odmowy="ordynacja.termin_nieznany",
    ),
    PrzykladOperacji(
        klucz="ordynacja.zaliczenie",
        opis="Wpłata zerowa: odmowa, wpłata musi być większa od zera.",
        przygotuj=_bez_stanu,
        teksty=(
            ("wplata", "0.00"),
            ("dzien", "2026-04-01"),
            ("koszty_upomnienia", "0.00"),
            ("dlugi.0.id", "A"),
            ("dlugi.0.podatek", "VAT"),
            ("dlugi.0.termin", "2026-02-25"),
            ("dlugi.0.kwota", "1000.00"),
            ("dlugi.0.odsetki", "50.00"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.wplata_niedodatnia",
    ),
    PrzykladOperacji(
        klucz="ordynacja.zaliczenie",
        opis="Ten sam dług A wpisany dwa razy: odmowa, każdy dług ma inny numer.",
        przygotuj=_bez_stanu,
        teksty=(
            ("wplata", "525.00"),
            ("dzien", "2026-04-01"),
            ("koszty_upomnienia", "0.00"),
            ("dlugi.0.id", "A"),
            ("dlugi.0.podatek", "VAT"),
            ("dlugi.0.termin", "2026-02-25"),
            ("dlugi.0.kwota", "1000.00"),
            ("dlugi.0.odsetki", "50.00"),
            ("dlugi.1.id", "A"),
            ("dlugi.1.podatek", "VAT"),
            ("dlugi.1.termin", "2026-02-25"),
            ("dlugi.1.kwota", "1000.00"),
            ("dlugi.1.odsetki", "50.00"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.dlug_powtorzony",
    ),
    PrzykladOperacji(
        klucz="ordynacja.zaliczenie",
        opis="Koszty upomnienia minus 16 zł: odmowa, kwota nie może być ujemna.",
        przygotuj=_bez_stanu,
        teksty=(
            ("wplata", "525.00"),
            ("dzien", "2026-04-01"),
            ("koszty_upomnienia", "-16.00"),
            ("dlugi.0.id", "A"),
            ("dlugi.0.podatek", "VAT"),
            ("dlugi.0.termin", "2026-02-25"),
            ("dlugi.0.kwota", "1000.00"),
            ("dlugi.0.odsetki", "50.00"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.kwota_ujemna",
    ),
    PrzykladOperacji(
        klucz="ordynacja.termin_zachowany",
        opis="Pismo e-Doręczeń bez dowodu otrzymania: odmowa, bez dowodu pismo nie wchodzi w termin.",
        przygotuj=_bez_stanu,
        teksty=(
            ("droga", "E_DORECZENIA"),
            ("termin", "2026-04-27"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.brak_dowodu_otrzymania",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pismo_automatyczne",
        opis="Pismo automatyczne w e-US z 2026 r.: przepisy o pismach automatycznych są od 1.01.2027, odmowa.",
        przygotuj=_bez_stanu,
        teksty=(
            ("termin_zlozenia", "2026-04-27"),
            ("pelne_dane", "tak"),
            ("zatwierdzono", "2026-04-20"),
            ("odrzucono", "nie"),
            ("zlozono_inaczej", "nie"),
        ),
        wynik=None,
        kod_odmowy="przepisy.brak_reguly",
    ),
    PrzykladOperacji(
        klucz="ordynacja.wplata_po_akceptacji",
        opis="Wpłata po akceptacji pisma z 2026 r.: przepisy są od 1.01.2027, odmowa o braku reguły.",
        przygotuj=_bez_stanu,
        teksty=(("termin_platnosci", "2026-04-30"), ("zaakceptowane_automatycznie", "tak")),
        wynik=None,
        kod_odmowy="przepisy.brak_reguly",
    ),
    PrzykladOperacji(
        klucz="ordynacja.korekta_organu",
        opis="Korekta organu bez daty doręczenia i bez własnej korekty: odmowa, jedna z dat jest potrzebna.",
        przygotuj=_bez_stanu,
        teksty=(("termin_platnosci", "2027-04-30"), ("korekta_poprawia_blad_organu", "nie")),
        wynik=None,
        kod_odmowy="ordynacja.brak_doreczenia_korekty",
    ),
    PrzykladOperacji(
        klucz="ordynacja.zadanie_jpk",
        opis="Żądanie JPK z dnia 10.03.2025, przed założeniem firmy: odmowa, firma nie ma cech w tym dniu.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2025-03-10"),
            ("dokument", "KSIEGA"),
            ("prowadzone_programem", "tak"),
        ),
        wynik=None,
        kod_odmowy="firma.brak_cech",
    ),
    PrzykladOperacji(
        klucz="ordynacja.monitoring_potwierdz",
        opis="Potwierdzenie monitoringu publikacji PUB-2026-001 za rok 2026: pierwszy wpis dostaje numer 1.",
        przygotuj=_bez_stanu,
        teksty=(("identyfikator", "PUB-2026-001"), ("rok", "2026")),
        wynik=PotwierdzonyMonitoring(id=1, identyfikator="PUB-2026-001", rok=2026),
    ),
)
