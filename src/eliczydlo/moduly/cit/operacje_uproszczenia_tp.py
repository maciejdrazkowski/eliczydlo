"""Operacje uproszczeń cen transferowych: odczyt warunków usługi niskiej wartości i pożyczki. Nic nie zapisuje."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_uproszczenia_tp
from eliczydlo.moduly.cit.dane_uproszczenia_tp import DanePozyczkiTp, DaneUslugNiskiejWartosci
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie


def _zdanie_uslugi(w: Obliczenie) -> str:
    if w.ustalenie("uproszczenie").wartosc is True:
        return "Usługa spełnia warunki uproszczenia z art. 11f. Organ nie określa narzutu na tej usłudze."
    return "Usługa nie spełnia warunków uproszczenia. Niespełnione warunki są wypisane w śladzie obliczenia."


def _zdanie_pozyczki(w: Obliczenie) -> str:
    if w.ustalenie("uproszczenie").wartosc is True:
        return "Pożyczka spełnia warunki uproszczenia z art. 11g. Organ nie określa oprocentowania tej pożyczki."
    return "Pożyczka nie spełnia warunków uproszczenia. Niespełnione warunki są wypisane w śladzie obliczenia."


type OperacjaUproszczen = (
    Operacja[DaneUslugNiskiejWartosci, Obliczenie, Never, Never]
    | Operacja[DanePozyczkiTp, Obliczenie, Never, Never]
)

OPERACJE: tuple[OperacjaUproszczen, ...] = (
    Operacja(
        klucz="cit.uslugi_niskiej_wartosci",
        nazwa="Usługi niskiej wartości",
        opis="Sprawdza, czy usługa między podmiotami powiązanymi spełnia warunki uproszczenia z art. 11f. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneUslugNiskiejWartosci,
        wykonaj=usluga_uproszczenia_tp.uslugi_niskiej_wartosci,
        pola=(
            PoleWejscia("nabycie", "Czy usługa jest nabyciem (tak) czy świadczeniem (nie)"),
            PoleWejscia("narzut", "Narzut na kosztach usługi, np. 0,05 dla 5 %"),
            PoleWejscia("metoda_dopuszczalna", "Czy narzut ustalono metodą z art. 11d ust. 1 pkt 3 albo 4"),
            PoleWejscia(
                "uslugodawca_z_raju",
                "Czy usługodawca jest z kraju stosującego szkodliwą konkurencję podatkową",
                nieobowiazkowe=True,
            ),
            PoleWejscia("kalkulacja", "Czy usługobiorca ma kalkulację kosztów"),
            PoleWejscia("z_zalacznika_6", "Czy usługa jest z załącznika nr 6 do ustawy o CIT"),
            PoleWejscia("wspomagajace", "Czy usługa wspomaga działalność gospodarczą usługobiorcy"),
            PoleWejscia(
                "glowna_dzialalnosc_grupy",
                "Czy usługa jest głównym przedmiotem działalności grupy podmiotów powiązanych",
            ),
            PoleWejscia("wartosc_dla_obcych", "Wartość usług świadczonych na rzecz podmiotów niepowiązanych"),
            PoleWejscia("wartosc_lacznie", "Łączna wartość usług dla podmiotów powiązanych i niepowiązanych"),
            PoleWejscia("odsprzedaz", "Czy usługa jest przedmiotem dalszej odsprzedaży"),
            PoleWejscia("rok", "Rok podatkowy transakcji"),
        ),
        wynik=WynikKarta(_zdanie_uslugi),
    ),
    Operacja(
        klucz="cit.pozyczka_uproszczona",
        nazwa="Pożyczka niskiej wartości",
        opis="Sprawdza, czy pożyczka między podmiotami powiązanymi spełnia warunki uproszczenia z art. 11g. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DanePozyczkiTp,
        wykonaj=usluga_uproszczenia_tp.pozyczka_uproszczona,
        pola=(
            PoleWejscia("poczatek_roku", "Początek roku podatkowego"),
            PoleWejscia("dzien_umowy", "Dzień zawarcia umowy pożyczki"),
            PoleWejscia("dzien_splaty", "Dzień spłaty pożyczki"),
            PoleWejscia("oprocentowanie_z_obwieszczenia", "Czy oprocentowanie ustalono z obwieszczenia ministra finansów"),
            PoleWejscia(
                "stopa_zmienna_co_3_miesiace",
                "Czy stopę aktualizuje się co najmniej co 3 miesiące",
                nieobowiazkowe=True,
            ),
            PoleWejscia("inne_oplaty", "Czy przewidziano inne opłaty niż odsetki, np. prowizję"),
            PoleWejscia(
                "najwyzszy_poziom_w_roku",
                "Najwyższy łączny poziom pożyczek z podmiotami powiązanymi w roku w złotych",
            ),
            PoleWejscia(
                "pozyczkodawca_z_raju",
                "Czy pożyczkodawca jest z kraju stosującego szkodliwą konkurencję podatkową",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(_zdanie_pozyczki),
    ),
)
