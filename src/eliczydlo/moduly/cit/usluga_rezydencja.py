"""Usługa rezydencji odbiorcy: kartoteka certyfikatów, odczyt rezydencji na dzień wypłaty i zapis wpisu."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.cit import baza_zrodlo
from eliczydlo.moduly.cit.dane_zrodlo import (
    DaneCertyfikatu,
    RekordRezydencji,
    RezydencjaOsoby,
    ZapiszRezydencje,
    ZapisanaRezydencja,
)
from eliczydlo.moduly.cit.reguly_zrodlo import WYBOR_CERTYFIKAT_REZYDENCJI
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "rezydencja_odbiorcy"


def rekord_kontrahenta(k: Kontekst, kontrahent_id: int, dzien: date) -> RekordRezydencji | None:
    return baza_zrodlo.rekord_rezydencji(k.conn, "kontrahent_id", kontrahent_id, dzien)


def rekord_osoby(k: Kontekst, osoba_id: int, dzien: date) -> RekordRezydencji | None:
    return baza_zrodlo.rekord_rezydencji(k.conn, "osoba_id", osoba_id, dzien)


def rezydencja_kontrahenta(k: Kontekst, kontrahent_id: int, dzien: date) -> RezydencjaOsoby | None:
    rekord = rekord_kontrahenta(k, kontrahent_id, dzien)
    return None if rekord is None else _rezydencja(k, rekord, dzien)


def rezydencja_osoby(k: Kontekst, osoba_id: int, dzien: date) -> RezydencjaOsoby | None:
    rekord = rekord_osoby(k, osoba_id, dzien)
    return None if rekord is None else _rezydencja(k, rekord, dzien)


def _rezydencja(k: Kontekst, rekord: RekordRezydencji, dzien: date) -> RezydencjaOsoby:
    # Uwzględnienie certyfikatu liczy tylko reguła, żeby 12 miesięcy i zmiana siedziby były w jednym miejscu.
    obliczenie = policz(
        WYBOR_CERTYFIKAT_REZYDENCJI,
        DaneCertyfikatu(
            dzien_certyfikatu=rekord.certyfikat_od,
            certyfikat_wazny_do=rekord.certyfikat_do,
            zmiana_siedziby_od=rekord.zmiana_siedziby_od,
        ),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    uwzgledniany = obliczenie.ustalenie("certyfikat").wartosc
    if not isinstance(uwzgledniany, bool):
        raise ValueError("Reguła certyfikatu nie zwróciła prawdy albo fałszu. To błąd programu.")
    return RezydencjaOsoby(
        kraj=rekord.kraj,
        certyfikat_od=rekord.certyfikat_od,
        certyfikat_do=rekord.certyfikat_do,
        certyfikat_uwzgledniany=uwzgledniany,
    )


def zapisz(k: Kontekst, p: ZapiszRezydencje) -> ZapisanaRezydencja:
    if (p.kontrahent_id is None) == (p.osoba_id is None):
        raise Odmowa(
            kod="cit.rezydencja_podmiot",
            komunikat="Wpis dotyczy kontrahenta albo osoby, nie obu i nie żadnego.",
            co_dalej="Wybierz kontrahenta albo osobę.",
            pole="kontrahent_id",
        )
    if len(p.kraj) != 2 or not p.kraj.isalpha() or p.kraj != p.kraj.upper():
        raise Odmowa(
            kod="cit.rezydencja_kraj",
            komunikat="Kraj podaje się dwiema wielkimi literami, np. DE.",
            co_dalej="Wpisz kod kraju.",
            pole="kraj",
        )
    if p.certyfikat_od is not None and p.certyfikat_do is not None and p.certyfikat_do < p.certyfikat_od:
        raise Odmowa(
            kod="cit.rezydencja_okres",
            komunikat="Koniec certyfikatu jest przed jego początkiem.",
            co_dalej="Popraw daty certyfikatu.",
            pole="certyfikat_do",
        )
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        rezydencja_id = baza_zrodlo.dodaj_rezydencje(
            k.conn, p.kontrahent_id, p.osoba_id, p.kraj, p.certyfikat_od, p.certyfikat_do, p.zmiana_siedziby_od, teraz
        )
        dziennik.zapisz(k, "cit.rezydencja_zapisz", _TABELA, rezydencja_id, None, p)
    return ZapisanaRezydencja(id=rezydencja_id, kraj=p.kraj)
