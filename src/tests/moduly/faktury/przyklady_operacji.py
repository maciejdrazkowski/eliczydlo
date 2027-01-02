"""Przykłady operacji modułu faktury dla wspólnego testu wejść.

Komunikaty KSeF i kary za fakturę poza KSeF. Wiersze wstępne dopisuje przygotowanie przykładu usługą komunikatów,
więc komunikat o numerze 1 istnieje wtedy, gdy przykład na niego wskazuje. Kary i sankcje tylko liczą. Firma
z przykładów to JDG, więc odmowy przypisanej do spółki z o.o. nie da się tu pokazać.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.faktury.baza import RodzajKomunikatu
from eliczydlo.moduly.faktury.usluga_komunikaty import (
    CofnijKomunikat,
    DodajKomunikat,
    ListaKomunikatow,
    WynikKomunikatu,
    cofnij,
    dodaj,
)
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Operacja bez komunikatu w bazie nie ma czego czytać ani zmieniać, więc przykład nie przygotowuje stanu."""


def _komunikat_bez_konca(k: Kontekst) -> None:
    # Awaria od 1 grudnia bez dnia zakończenia, czyli komunikat, który trwa i dostanie numer 1.
    dodaj(
        k,
        DodajKomunikat(
            rodzaj=RodzajKomunikatu.AWARIA,
            zamieszczono=date(2026, 12, 1),
            zakonczono=None,
            zrodlo="Biuletyn Informacji Publicznej",
        ),
    )


def _cofniety_komunikat(k: Kontekst) -> None:
    _komunikat_bez_konca(k)
    cofnij(k, CofnijKomunikat(komunikat_id=1, powod="Pomyłka w dacie."))


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="faktury.komunikaty",
        opis="Brak czynnych komunikatów KSeF: lista jest pusta, bez uwag.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=ListaKomunikatow(wiersze=(), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="faktury.komunikat_dodaj",
        opis="Awaria KSeF od 1 grudnia bez dnia zakończenia: komunikat zostaje zapisany pod numerem 1.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "AWARIA"),
            ("zamieszczono", "2026-12-01"),
            ("zrodlo", "Biuletyn Informacji Publicznej"),
        ),
        wynik=WynikKomunikatu(id=1, zdanie="Zapisano komunikat: awaria KSeF od 2026-12-01."),
    ),
    PrzykladOperacji(
        klucz="faktury.komunikat_dodaj",
        opis="Dzień zakończenia w przyszłości: odmowa, ministerstwo jeszcze nie ogłosiło zakończenia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "AWARIA"),
            ("zamieszczono", "2026-12-01"),
            ("zakonczono", "2027-01-05"),
            ("zrodlo", "Biuletyn Informacji Publicznej"),
        ),
        wynik=None,
        kod_odmowy="faktury.komunikat_z_przyszlosci",
    ),
    PrzykladOperacji(
        klucz="faktury.komunikat_dodaj",
        opis="Zakończenie przed początkiem awarii: odmowa, daty trzeba poprawić.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "AWARIA"),
            ("zamieszczono", "2026-12-01"),
            ("zakonczono", "2026-11-20"),
            ("zrodlo", "Biuletyn Informacji Publicznej"),
        ),
        wynik=None,
        kod_odmowy="faktury.koniec_przed_poczatkiem",
    ),
    PrzykladOperacji(
        klucz="faktury.komunikat_zakoncz",
        opis="Trwająca awaria nr 1 kończy się 15 grudnia: zakończenie zostaje zapisane, a wynik podaje numer.",
        przygotuj=_komunikat_bez_konca,
        teksty=(("komunikat_id", "1"), ("zakonczono", "2026-12-15")),
        wynik=WynikKomunikatu(id=1, zdanie="Komunikat nr 1 zakończono 2026-12-15."),
    ),
    PrzykladOperacji(
        klucz="faktury.komunikat_zakoncz",
        opis="Komunikat o numerze 999 nie istnieje: odmowa, nic nie zostaje zakończone.",
        przygotuj=_bez_stanu,
        teksty=(("komunikat_id", "999"), ("zakonczono", "2026-12-15")),
        wynik=None,
        kod_odmowy="faktury.komunikat_brak",
    ),
    PrzykladOperacji(
        klucz="faktury.komunikat_zakoncz",
        opis="Zakończenie w przyszłości dla awarii nr 1: odmowa, dzień zakończenia jeszcze nie nadszedł.",
        przygotuj=_komunikat_bez_konca,
        teksty=(("komunikat_id", "1"), ("zakonczono", "2027-01-05")),
        wynik=None,
        kod_odmowy="faktury.komunikat_z_przyszlosci",
    ),
    PrzykladOperacji(
        klucz="faktury.komunikat_cofnij",
        opis="Błędnie wpisana awaria nr 1 zostaje cofnięta z powodem: wynik podaje numer cofniętego komunikatu.",
        przygotuj=_komunikat_bez_konca,
        teksty=(("komunikat_id", "1"), ("powod", "Pomyłka w dacie.")),
        wynik=WynikKomunikatu(id=1, zdanie="Cofnięto komunikat nr 1."),
    ),
    PrzykladOperacji(
        klucz="faktury.komunikat_cofnij",
        opis="Komunikat o numerze 999 nie istnieje: odmowa, nic nie zostaje cofnięte.",
        przygotuj=_bez_stanu,
        teksty=(("komunikat_id", "999"), ("powod", "Pomyłka w dacie.")),
        wynik=None,
        kod_odmowy="faktury.komunikat_brak",
    ),
    PrzykladOperacji(
        klucz="faktury.komunikat_cofnij",
        opis="Komunikat nr 1 jest już cofnięty: odmowa, nic nie trzeba cofać drugi raz.",
        przygotuj=_cofniety_komunikat,
        teksty=(("komunikat_id", "1"), ("powod", "Pomyłka w dacie.")),
        wynik=None,
        kod_odmowy="faktury.komunikat_juz_cofniety",
    ),
    PrzykladOperacji(
        klucz="faktury.kara_oblicz",
        opis="Naruszenie z KSeF na fakturze wystawionej w awarii: odmowa, ta para się nie zgadza.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-12-31"),
            ("naruszenie", "NIE_WYSTAWIONO_W_KSEF"),
            ("sposob", "AWARIA"),
            ("podatek", "230.00"),
            ("naleznosc", "1230.00"),
        ),
        wynik=None,
        kod_odmowy="faktury.naruszenie_niezgodne",
    ),
    PrzykladOperacji(
        klucz="faktury.kara_oblicz",
        opis="Faktura poza KSeF z podatkiem ujemnym: odmowa, kwoty podaje się z faktury pierwotnej.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-12-31"),
            ("naruszenie", "NIE_WYSTAWIONO_W_KSEF"),
            ("sposob", "POZA_KSEF"),
            ("podatek", "-1.00"),
            ("naleznosc", "1230.00"),
        ),
        wynik=None,
        kod_odmowy="faktury.kwota_ujemna",
    ),
    PrzykladOperacji(
        klucz="faktury.sankcja_oblicz",
        opis="Dodatkowe zobowiązanie nabywcy w firmie zwolnionej z VAT: odmowa bez ewidencji, zanim sprawdzi się kwotę.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-12-31"),
            ("naruszenie", "tak"),
            ("podatek", "-1.00"),
            ("odpowiada_karnie", "nie"),
        ),
        wynik=None,
        kod_odmowy="faktury.bez_ewidencji_vat",
    ),
)
