"""Usługa danych z REGON: pobranie danych podmiotu po NIP-ie i wybór rejestru.

Pobranie idzie do sieci poza transakcją i niczego nie zapisuje. Wybór rejestru zapisuje się w ustawieniach od dziś.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_gus import DaneZRejestru, PobierzZRejestru, UstawZrodloGus
from eliczydlo.moduly.rdzen.numery import sprawdz_nip
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import OdpowiedzRegon, Porty, SrodowiskoRegon

# Ustawienie z wybranym rejestrem. Stan trwa do odwołania, więc zapis idzie od dziś.
KLUCZ_ZRODLA = "rdzen.gus_zrodlo"

# Kody, które ta usługa zgłasza, także przez port, bo wołający widzi je wszystkie razem.
KODY_ODMOW: tuple[str, ...] = (
    "rdzen.nip_bledny",
    "rdzen.gus_nie_ma",
    "rdzen.gus_brak_klucza",
    "rdzen.gus_zly_klucz",
    "rdzen.gus_brak_polaczenia",
    "rdzen.gus_zla_odpowiedz",
)


def dane_z_rejestru(k: Kontekst, p: PobierzZRejestru) -> DaneZRejestru:
    if not sprawdz_nip(p.nip):
        raise Odmowa("rdzen.nip_bledny", "Ten NIP jest nieprawidłowy.", "Sprawdź 10 cyfr numeru.", pole="nip")
    srodowisko = _srodowisko(k)
    odpowiedz = szukaj_w_rejestrze(k.porty, p.nip, srodowisko)
    if not odpowiedz.znaleziony:
        raise Odmowa(
            "rdzen.gus_nie_ma",
            "W rejestrze nie ma firmy z tym NIP.",
            "Sprawdź NIP albo wpisz dane ręcznie.",
            pole="nip",
        )
    return DaneZRejestru(
        nip=p.nip,
        srodowisko=srodowisko,
        nazwa=odpowiedz.nazwa,
        adres=odpowiedz.adres,
        regon=odpowiedz.regon,
        zakonczona=odpowiedz.zakonczona,
        uwagi=_uwagi(srodowisko, odpowiedz.zakonczona),
    )


def szukaj_w_rejestrze(porty: Porty, nip: str, srodowisko: SrodowiskoRegon) -> OdpowiedzRegon:
    """Jedno szukanie po NIP-ie. Nie potrzebuje bazy firmy, więc nie zależy od otwartej firmy."""
    return porty.regon.szukaj_po_nip(nip, srodowisko)


def ustaw_zrodlo_gus(k: Kontekst, p: UstawZrodloGus) -> None:
    usluga_zapisy.zmien_ustawienie(k, KLUCZ_ZRODLA, p.srodowisko.value, k.zegar.dzis())


def _srodowisko(k: Kontekst) -> SrodowiskoRegon:
    # Bez ustawienia działa rejestr prawdziwy, bo dane próbne mogłyby trafić do kartoteki.
    wartosc = usluga_zapisy.ustawienie_na(k, KLUCZ_ZRODLA, k.zegar.dzis())
    if wartosc is None:
        return SrodowiskoRegon.PRAWDZIWE
    return SrodowiskoRegon(wartosc)


def _uwagi(srodowisko: SrodowiskoRegon, zakonczona: date | None) -> tuple[str, ...]:
    uwagi: list[str] = []
    if srodowisko is SrodowiskoRegon.PROBNE:
        uwagi.append("To są dane próbne, nie z prawdziwego rejestru.")
    if zakonczona is not None:
        uwagi.append(f"Ta firma zakończyła działalność {zakonczona:%d.%m.%Y}.")
    return tuple(uwagi)
