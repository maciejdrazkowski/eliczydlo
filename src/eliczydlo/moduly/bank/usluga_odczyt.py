"""Odczyty rachunków dla innych modułów. Plik importuje tylko rdzen, silnik i własne pliki modułu, bez innych modułów."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.bank import baza_odczyt
from eliczydlo.moduly.bank import baza_rachunek as baza
from eliczydlo.moduly.bank import baza_sprawdzenie, baza_wyciag
from eliczydlo.moduly.bank.dane_odczyt import RachunekKontrahenta
from eliczydlo.moduly.bank.dane_rachunek import RachunekFirmy, RodzajRachunku, ZrodloRachunku
from eliczydlo.moduly.bank.dane_sprawdzenie import RodzajSprawdzenia, SprawdzenieKontrahenta, StanRachunku
from eliczydlo.moduly.bank.numer import znormalizuj
from eliczydlo.moduly.rdzen.dane_dokumenty import CelDokumentu, SzukajWpisu, TrafienieWpisu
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


def rachunki_kontrahenta(k: Kontekst, nip: str) -> tuple[RachunekKontrahenta, ...]:
    """Czynne rachunki kontrahenta z tym NIP, po id. Sprawdzenie w wykazie to najnowszy wynik dla tego rachunku."""
    return tuple(
        RachunekKontrahenta(
            id=w[0],
            numer=w[1],
            waluta=w[2],
            nazwa=w[3],
            zrodlo=ZrodloRachunku(w[4]),
            zrodlo_dzien=None if w[5] is None else date.fromisoformat(w[5]),
            w_wykazie=None if w[6] is None else w[6] == 1,
            sprawdzono=None if w[7] is None else date.fromisoformat(w[7]),
        )
        for w in baza_odczyt.rachunki_kontrahenta(k.conn, nip)
    )


def wpisy_do_dokumentu(k: Kontekst, p: SzukajWpisu) -> tuple[TrafienieWpisu, ...]:
    """Pozycje wyciągu do wskazania w wpisie, uszeregowane i obcięte do `p.limit`. Nic nie odpada poza ustawieniem kolejności."""
    _sprawdz_cel(p.cel)
    zaksiegowane = baza_odczyt.zaksiegowane_pozycje(k.conn, None)
    pary = [(w, _trafienie(w, zaksiegowane)) for w in baza_odczyt.pozycje_wyciagu(k.conn, None)]
    pary.sort(key=lambda para: _klucz(p, para[0], para[1]))
    return tuple(trafienie for _, trafienie in pary[: p.limit])


def wpis_dokumentu(k: Kontekst, cel: CelDokumentu, wiersz_id: int) -> TrafienieWpisu | None:
    """Ta sama pozycja co w wyszukiwaniu. Brak pozycji to `None`."""
    _sprawdz_cel(cel)
    wiersze = baza_odczyt.pozycje_wyciagu(k.conn, wiersz_id)
    if not wiersze:
        return None
    return _trafienie(wiersze[0], baza_odczyt.zaksiegowane_pozycje(k.conn, wiersz_id))


def _sprawdz_cel(cel: CelDokumentu) -> None:
    if cel is not CelDokumentu.WYCIAG:
        raise ValueError(f"Wpis typu {cel.value} czyta inny krok: błąd programu.")


def _trafienie(w: baza_odczyt.WierszPozycji, zaksiegowane: set[int]) -> TrafienieWpisu:
    wiersz_id, referencja, kontrahent, opis, data_waluty, kwota_wal, waluta = w
    # Kwota jest tylko w złotych. Przy innej albo nieznanej walucie wyszukiwanie po kwocie nie ma podstaw.
    return TrafienieWpisu(
        cel=CelDokumentu.WYCIAG,
        wiersz_id=wiersz_id,
        numer=referencja or "",
        opis=kontrahent or opis,
        dzien=date.fromisoformat(data_waluty),
        kwota=abs(Decimal(kwota_wal)) if waluta == "PLN" else None,
        zaksiegowany=wiersz_id in zaksiegowane,
    )


def _klucz(
    p: SzukajWpisu, w: baza_odczyt.WierszPozycji, trafienie: TrafienieWpisu
) -> tuple[int, int, int, Decimal, int, int]:
    # Kolejność: numer równy tekstowi, numer zawiera tekst, różnica kwoty, różnica dni, id. Brak kryterium daje stałą wartość.
    # Tekst szuka w referencji, opisie i nazwie kontrahenta, bo wyciąg nie ma osobnego numeru dokumentu.
    _, referencja, kontrahent, opis, _, _, _ = w
    tekst = p.tekst
    numer_rowny = 0 if tekst is None or referencja == tekst else 1
    zawiera = 0 if tekst is None or any(tekst in (pole or "") for pole in (referencja, opis, kontrahent)) else 1
    if p.kwota is None or trafienie.kwota is None:
        brak_kwoty, roznica_kwoty = 1, Decimal(0)
    else:
        brak_kwoty, roznica_kwoty = 0, abs(trafienie.kwota - p.kwota)
    roznica_dni = 0
    if p.dzien is not None and trafienie.dzien is not None:
        roznica_dni = abs((trafienie.dzien - p.dzien).days)
    return numer_rowny, zawiera, brak_kwoty, roznica_kwoty, roznica_dni, w[0]
