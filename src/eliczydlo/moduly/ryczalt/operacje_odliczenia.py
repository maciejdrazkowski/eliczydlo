"""Operacje odliczeń ryczałtu: zapis kwoty odliczenia za rok. Bez reguł, SQL i sieci; liczy to `reguly_odliczenia`."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ryczalt import usluga_odliczenia
from eliczydlo.moduly.ryczalt.dane_odliczenia import TytulOsobisty, WynikOdliczenia, ZapiszOdliczenie
from eliczydlo.operacje.deklaracja import CofaOperacja, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_TYTULU = (
    (TytulOsobisty.SKLADKI_ZAGRANICZNE, "Składki zapłacone za granicą"),
    (TytulOsobisty.ZWROT_SWIADCZEN, "Zwrot świadczeń"),
)

type OperacjaOdliczen = Operacja[ZapiszOdliczenie, WynikOdliczenia, Never, Never]

OPERACJE_ODLICZENIA: tuple[OperacjaOdliczen, ...] = (
    Operacja(
        klucz="ryczalt.odliczenie_zapisz",
        nazwa="Zapisz odliczenie od przychodu",
        opis="Kwota odliczenia za cały rok. Reguła odliczeń od przychodu ryczałtu liczy z niej wynik przy rozliczeniu.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszOdliczenie,
        wykonaj=usluga_odliczenia.zapisz_odliczenie,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik, tylko w spółce cywilnej",
                podpowiedz="Bez wskazania odliczenie dotyczy firmy.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="tytul", etykieta="Tytuł odliczenia", nazwy=_NAZWY_TYTULU),
            PoleWejscia(
                nazwa="kwota",
                etykieta="Kwota za rok w złotych z groszami",
                podpowiedz="Bez składek i darowizn wpisanych w odliczeniach PIT.",
            ),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Cofnij wpis na liście wpisów firmy. Zapis zostaje w dzienniku.",
        cofa_operacja=CofaOperacja("rdzen.wpis_cofnij", "wpis_id", "id", (("tabela", "tabela"),)),
    ),
)
