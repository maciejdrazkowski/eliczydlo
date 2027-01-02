"""Usługa sprawdzania kontrahenta w wykazie VAT i w VIES.

Zapytania idą przez porty poza transakcją, bo sieć nie może trzymać blokady bazy. Wynik zapisuje się w jednej
transakcji razem z dziennikiem, a błąd portu zapisuje się jako wynik bez odpowiedzi.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.bank import baza_sprawdzenie as baza
from eliczydlo.moduly.bank import usluga_odczyt, usluga_rachunek
from eliczydlo.moduly.bank.dane_rachunek import ZrodloRachunku
from eliczydlo.moduly.bank.dane_sprawdzenie import (
    HistoriaSprawdzen,
    PokazSprawdzenia,
    RodzajSprawdzenia,
    SprawdzKontrahenta,
    SprawdzVies,
    WynikSprawdzenia,
    WynikVies,
)
from eliczydlo.moduly.bank.numer import znormalizuj
from eliczydlo.moduly.rdzen import usluga_firma
from eliczydlo.moduly.rdzen.numery import sprawdz_nip
from eliczydlo.moduly.vat import usluga as vat
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import BladPortu, OdpowiedzRachunku, OdpowiedzVies, OdpowiedzWykazu
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "kontrahent_sprawdzenie"
_BLAD_SPRAWDZENIA = "Nie udało się sprawdzić. Spróbuj ponownie."


def sprawdz_kontrahenta(k: Kontekst, p: SprawdzKontrahenta) -> WynikSprawdzenia:
    if not sprawdz_nip(p.nip):
        raise _odmowa_nip()
    _sprawdz_dzien(k, p.dzien)
    rachunek = _rachunek(p.rachunek)
    podmiot, blad_podmiotu = _podmiot(k, p.nip, p.dzien)
    odpowiedz_rachunku: OdpowiedzRachunku | None = None
    blad_rachunku: str | None = None
    if rachunek is not None:
        odpowiedz_rachunku, blad_rachunku = _rachunek_w_wykazie(k, p.nip, rachunek, p.dzien)

    vat_czynny = None if podmiot is None else podmiot.czynny is True
    w_wykazie = None if odpowiedz_rachunku is None else odpowiedz_rachunku.przypisany
    teraz = chwila_utc(k.zegar.teraz())
    dzien = p.dzien.isoformat()
    with transakcja(k.conn):
        id_statusu = baza.wstaw(
            k.conn,
            rodzaj=RodzajSprawdzenia.STATUS_VAT.value,
            nip=p.nip,
            rachunek_podany=p.rachunek,
            rachunek=None,
            na_dzien=dzien,
            wynik=_wynik_liczbowy(vat_czynny),
            id_zapytania=None if podmiot is None else podmiot.id_zapytania,
            chwila=_chwila(None if podmiot is None else podmiot.chwila, teraz),
            blad=blad_podmiotu,
            faktura_zakupu_id=p.faktura_zakupu_id,
            utworzono=teraz,
        )
        dziennik.zapisz(k, "bank.kontrahent_sprawdz", _TABELA, id_statusu, None, p)
        id_wyniku = id_statusu
        if rachunek is not None:
            id_rachunku = baza.wstaw(
                k.conn,
                rodzaj=RodzajSprawdzenia.RACHUNEK.value,
                nip=p.nip,
                rachunek_podany=p.rachunek,
                rachunek=rachunek,
                na_dzien=dzien,
                wynik=_wynik_liczbowy(w_wykazie),
                id_zapytania=None if odpowiedz_rachunku is None else odpowiedz_rachunku.id_zapytania,
                chwila=_chwila(None if odpowiedz_rachunku is None else odpowiedz_rachunku.chwila, teraz),
                blad=blad_rachunku,
                faktura_zakupu_id=p.faktura_zakupu_id,
                utworzono=teraz,
            )
            dziennik.zapisz(k, "bank.kontrahent_sprawdz", _TABELA, id_rachunku, None, p)
            id_wyniku = id_rachunku
            # Kartoteka dostaje tylko rachunek potwierdzony w wykazie, z nazwą podmiotu, którą wykaz podał.
            przypisany = odpowiedz_rachunku is not None and odpowiedz_rachunku.przypisany
            if przypisany and podmiot is not None and podmiot.nazwa:
                usluga_rachunek.dopisz_rachunek_kontrahenta_w_transakcji(
                    k, p.nip, podmiot.nazwa, rachunek, None, ZrodloRachunku.WYKAZ, p.dzien
                )
    blad = blad_podmiotu is not None or blad_rachunku is not None
    return WynikSprawdzenia(
        id=id_wyniku,
        nip=p.nip,
        dzien=p.dzien,
        vat_czynny=vat_czynny,
        w_wykazie=w_wykazie,
        nazwa=None if podmiot is None else podmiot.nazwa,
        adres=None if podmiot is None else podmiot.adres,
        zdanie=_zdanie_sprawdzenia(p.dzien, vat_czynny, w_wykazie, blad),
    )


def sprawdz_vies(k: Kontekst, p: SprawdzVies) -> WynikVies:
    numer = p.numer.strip().upper()
    # Bez dwóch liter kraju port nie wie, do którego państwa zapytać, więc odmowa idzie przed siecią.
    if len(numer) < 3 or not all("A" <= znak <= "Z" for znak in numer[:2]):
        raise Odmowa(
            "bank.zly_numer_ue",
            "Numer VAT UE zaczyna się od dwóch liter kraju.",
            "Popraw numer, na przykład DE123456789.",
            pole="numer",
        )
    nip = _nip_firmy(k)
    dzien = k.zegar.dzis()
    odpowiedz, blad = _vies(k, numer, nip)
    wazny = None if odpowiedz is None else odpowiedz.wazny
    teraz = chwila_utc(k.zegar.teraz())
    with transakcja(k.conn):
        id_wyniku = baza.wstaw(
            k.conn,
            rodzaj=RodzajSprawdzenia.VIES.value,
            nip=numer,
            rachunek_podany=None,
            rachunek=None,
            na_dzien=dzien.isoformat(),
            wynik=_wynik_liczbowy(wazny),
            id_zapytania=None if odpowiedz is None else odpowiedz.id_zapytania,
            chwila=teraz,
            blad=blad,
            faktura_zakupu_id=None,
            utworzono=teraz,
        )
        dziennik.zapisz(k, "bank.vies_sprawdz", _TABELA, id_wyniku, None, p)
    return WynikVies(
        id=id_wyniku,
        numer=numer,
        dzien=dzien,
        wazny=wazny,
        nazwa=None if odpowiedz is None else odpowiedz.nazwa,
        adres=None if odpowiedz is None else odpowiedz.adres,
        zdanie=_zdanie_vies(dzien, wazny),
    )


def pokaz_sprawdzenia(k: Kontekst, p: PokazSprawdzenia) -> HistoriaSprawdzen:
    if not sprawdz_nip(p.nip):
        raise _odmowa_nip()
    wiersze = usluga_odczyt.historia_sprawdzen(k, p.nip)
    uwagi = () if wiersze else ("Tego kontrahenta jeszcze nie sprawdzano.",)
    return HistoriaSprawdzen(wiersze=wiersze, uwagi=uwagi)


def _odmowa_nip() -> Odmowa:
    return Odmowa("bank.zly_nip", "Numer NIP jest niepoprawny.", "Przepisz NIP z faktury.", pole="nip")


def _sprawdz_dzien(k: Kontekst, dzien: date) -> None:
    if dzien > k.zegar.dzis():
        raise Odmowa(
            "bank.dzien_z_przyszlosci",
            "Nie można sprawdzić dnia, którego jeszcze nie było.",
            "Wybierz dzisiaj albo dzień wcześniejszy.",
            pole="dzien",
        )
    # Wykaz pokazuje tylko dni od jego początku, więc odmowę za stare dni daje reguła VAT.
    vat.sprawdz_dzien_wykazu(k, dzien)


def _rachunek(surowy: str | None) -> str | None:
    if surowy is None:
        return None
    return znormalizuj(surowy) or None


def _podmiot(k: Kontekst, nip: str, dzien: date) -> tuple[OdpowiedzWykazu | None, str | None]:
    try:
        return k.porty.wykaz_vat.podmiot(nip, dzien), None
    except BladPortu as blad:
        return None, str(blad)


def _rachunek_w_wykazie(
    k: Kontekst, nip: str, rachunek: str, dzien: date
) -> tuple[OdpowiedzRachunku | None, str | None]:
    try:
        return k.porty.wykaz_vat.rachunek(nip, rachunek, dzien), None
    except BladPortu as blad:
        return None, str(blad)


def _nip_firmy(k: Kontekst) -> str:
    nip = usluga_firma.dane_firmy(k, k.zegar.dzis()).nip
    if not nip:
        raise Odmowa(
            "bank.brak_nip_firmy",
            "Do sprawdzenia w VIES potrzebny jest NIP firmy.",
            "Uzupełnij NIP w danych firmy.",
        )
    return nip


def _vies(k: Kontekst, numer: str, nip: str) -> tuple[OdpowiedzVies | None, str | None]:
    try:
        return k.porty.vies.sprawdz(numer[:2], numer[2:], nip), None
    except BladPortu as blad:
        return None, str(blad)


def _chwila(chwila_serwera: str | None, teraz: str) -> str:
    # Bez chwili serwera zapis dostaje chwilę programu, żeby każdy wiersz miał czas zapytania.
    return teraz if chwila_serwera is None else chwila_serwera


def _wynik_liczbowy(wartosc: bool | None) -> int | None:
    # Kolumna `wynik` to 0 albo 1, a NULL znaczy, że zapytanie się nie udało.
    if wartosc is None:
        return None
    return 1 if wartosc else 0


def _zdanie_sprawdzenia(dzien: date, vat_czynny: bool | None, w_wykazie: bool | None, blad: bool) -> str:
    data = f"{dzien:%d.%m.%Y}"
    if blad:
        return _BLAD_SPRAWDZENIA
    if not vat_czynny:
        return f"Nie jest czynnym podatnikiem VAT na {data}."
    if w_wykazie is None:
        return f"Czynny podatnik VAT na {data}."
    if w_wykazie:
        return f"Czynny podatnik VAT. Rachunek jest w wykazie na {data}."
    return f"Rachunku nie ma w wykazie na {data}."


def _zdanie_vies(dzien: date, wazny: bool | None) -> str:
    if wazny is None:
        return _BLAD_SPRAWDZENIA
    data = f"{dzien:%d.%m.%Y}"
    if wazny:
        return f"Numer VAT UE jest ważny na {data}."
    return f"Numer VAT UE nie jest ważny na {data}."
