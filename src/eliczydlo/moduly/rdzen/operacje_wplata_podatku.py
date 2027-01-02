"""Operacja zapisu wpłaty podatku w menu Podatki. Jedyna definicja klucza `rdzen.wplata_zapisz`."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_wplata_podatku
from eliczydlo.moduly.rdzen.dane_wplata_podatku import PodatekWplaty, ZapisanaWplata, ZapiszWplatePodatku
from eliczydlo.operacje.deklaracja import CofaOperacja, Menu, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.wybor import Gdy

_NAZWY_RODZAJU: tuple[tuple[PodatekWplaty, str], ...] = (
    (PodatekWplaty.PIT_ZALICZKA, "Zaliczka na PIT"),
    (PodatekWplaty.PIT_ROCZNY, "PIT roczny"),
    (PodatekWplaty.RYCZALT, "Zaliczka ryczałtu"),
    (PodatekWplaty.RYCZALT_ROCZNY, "Ryczałt roczny"),
    (PodatekWplaty.VAT, "VAT"),
    (PodatekWplaty.PIT4, "PIT-4"),
    (PodatekWplaty.PIT8AR, "PIT-8AR"),
    (PodatekWplaty.PIT_DANINA, "Danina PIT"),
    (PodatekWplaty.PIT_ZALICZKA_ODSETKI, "Odsetki od zaliczki PIT"),
    (PodatekWplaty.SRODOWISKO, "Opłata za środowisko"),
)


def _wybory_wspolnikow(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    # Wspólnik, który odszedł w trakcie roku, też płaci za swoją część, więc lista bierze okna zachodzące od 1 stycznia do dnia.
    # Jedna osoba ma jeden wiersz, nawet gdy ma kilka okien w roku.
    wybrane: dict[int, tuple[str, str]] = {}
    for wspolnik in usluga_osoby.wspolnicy_zachodzacy(k, date(dzien.year, 1, 1), dzien):
        if wspolnik.osoba_id is not None:
            wybrane.setdefault(wspolnik.osoba_id, (wspolnik.id, wspolnik.nazwa))
    return tuple(wybrane.values())


def _zdanie(w: ZapisanaWplata) -> str:
    return f"Wpłata za {w.okres} została zapisana."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaWplaty = Operacja[ZapiszWplatePodatku, ZapisanaWplata, Never, Never]

OPERACJE_WPLATA_PODATKU: tuple[OperacjaWplaty, ...] = (
    Operacja(
        klucz="rdzen.wplata_zapisz",
        nazwa="Zapisz wpłatę podatku",
        opis=(
            "Wpłata PIT, ryczałtu, VAT, PIT-4, PIT-8AR, daniny, odsetek od zaliczki PIT albo opłaty za środowisko. "
            "Program dobiera okres."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszWplatePodatku,
        wykonaj=usluga_wplata_podatku.zapisz_wplate_podatku,
        pola=(
            PoleWejscia(
                "rodzaj",
                "Rodzaj podatku",
                nazwy=_NAZWY_RODZAJU,
            ),
            PoleWejscia(
                "okres",
                "Okres",
                "Miesiąc, kwartał albo rok, którego dotyczy wpłata.",
            ),
            PoleWejscia("data", "Dzień zapłaty"),
            PoleWejscia("kwota", "Kwota w złotych z groszami"),
            PoleWejscia(
                "zwrot",
                "Zwrot z urzędu",
                "Tak: kwota zapisze się z minusem, jak zwrot.",
            ),
            PoleWejscia(
                "wspolnik_id",
                "Wspólnik, który płaci",
                "Tylko przy podatku, który płaci wspólnik. Przy VAT, PIT-4 i PIT-8AR zostaw puste.",
                gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)),
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia("uwagi", "Uwagi", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wpłatę cofa rdzen.wpis_cofnij z numerem wpłaty i powodem.",
        dzien=lambda polecenie: polecenie.okres.do,
        cofa_operacja=CofaOperacja("rdzen.wpis_cofnij", "wpis_id", "id", (("tabela", "tabela"),)),
        menu=Menu("Podatki", 15),
    ),
)
