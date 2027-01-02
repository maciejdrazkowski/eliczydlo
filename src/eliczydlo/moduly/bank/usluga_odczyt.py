"""Odczyty rachunków dla innych modułów. Plik importuje tylko silnik i własne pliki modułu, bez innych modułów."""

from __future__ import annotations

from datetime import date, datetime

from eliczydlo.moduly.bank import baza_rachunek as baza
from eliczydlo.moduly.bank import baza_sprawdzenie, baza_wyciag
from eliczydlo.moduly.bank.dane_rachunek import RachunekFirmy, RodzajRachunku
from eliczydlo.moduly.bank.dane_sprawdzenie import RodzajSprawdzenia, SprawdzenieKontrahenta, StanRachunku
from eliczydlo.moduly.bank.numer import znormalizuj
from eliczydlo.silnik.kontekst import Kontekst


def rachunki(k: Kontekst) -> tuple[RachunekFirmy, ...]:
    """Rachunki firmy z podaną walutą, także wycofane. Wycofany rachunek ma dzień wycofania jako `do`."""
    wynik: list[RachunekFirmy] = []
    for w in baza.rachunki_firmy(k.conn):
        waluta = w[7]
        if waluta is None:
            continue
        rodzaj = RodzajRachunku.INNY if w[8] is None else RodzajRachunku(w[8])
        koniec = w[13] if w[13] is not None else w[14]
        wynik.append(
            RachunekFirmy(
                id=w[0],
                numer=w[5],
                waluta=waluta,
                nazwa=w[3],
                rodzaj=rodzaj,
                od=None if w[12] is None else date.fromisoformat(w[12]),
                do=None if koniec is None else date.fromisoformat(koniec),
            )
        )
    return tuple(wynik)


def rachunek_zaplaty(k: Kontekst, zaplata_id: int) -> str | None:
    """Rachunek kontrahenta z pozycji wskazanej przez zapłatę, także wystornowanej. Bez pozycji albo numeru to `None`."""
    return baza_wyciag.kontrahent_rachunek_zaplaty(k.conn, zaplata_id)


def status_vat_na_dzien(k: Kontekst, nip: str, dzien: date) -> bool | None:
    """Czy kontrahent był czynnym podatnikiem VAT na ten dzień. Bez wyniku na ten dzień to `None`."""
    wiersz = baza_sprawdzenie.najnowszy_wynik(k.conn, RodzajSprawdzenia.STATUS_VAT.value, nip, None, dzien.isoformat())
    return None if wiersz is None else wiersz[5] == 1


def rachunek_na_dzien(k: Kontekst, nip: str, rachunek: str, dzien: date) -> StanRachunku:
    """Stan kontrahenta i jego rachunku w wykazie na ten dzień. Wynik z innego dnia się nie liczy."""
    wiersz = baza_sprawdzenie.najnowszy_wynik(
        k.conn, RodzajSprawdzenia.RACHUNEK.value, nip, znormalizuj(rachunek), dzien.isoformat()
    )
    return StanRachunku(
        vat_czynny=status_vat_na_dzien(k, nip, dzien),
        w_wykazie=None if wiersz is None else wiersz[5] == 1,
    )


def vies_na_dzien(k: Kontekst, numer: str, dzien: date) -> bool | None:
    """Czy numer VAT UE był ważny na ten dzień. Bez wyniku na ten dzień to `None`."""
    wiersz = baza_sprawdzenie.najnowszy_wynik(k.conn, RodzajSprawdzenia.VIES.value, numer, None, dzien.isoformat())
    return None if wiersz is None else wiersz[5] == 1


def historia_sprawdzen(k: Kontekst, nip: str) -> tuple[SprawdzenieKontrahenta, ...]:
    """Wszystkie zapytania o ten NIP, od najnowszego."""
    return tuple(
        SprawdzenieKontrahenta(
            id=w[0],
            rodzaj=RodzajSprawdzenia(w[1]),
            na_dzien=date.fromisoformat(w[4]),
            rachunek=w[3],
            wynik=None if w[5] is None else w[5] == 1,
            id_zapytania=w[6],
            chwila=None if w[7] is None else datetime.fromisoformat(w[7]),
            blad=w[8],
        )
        for w in baza_sprawdzenie.historia(k.conn, nip)
    )
