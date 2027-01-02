"""Operacje rozstrzygania duplikatów: lista par, odpowiedź z potwierdzeniem, lista odpowiedzi i cofnięcie. Bez reguł i SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_duplikaty
from eliczydlo.moduly.rdzen.dane_duplikaty import (
    CofnijRozstrzygniecie,
    ListaPar,
    ListaRozstrzygnietych,
    ParaDokumentow,
    PodgladPary,
    PokazPary,
    PokazRozstrzygniete,
    PowodPary,
    Rozstrzygniecie,
    RozstrzygnietaPara,
    RozstrzygnijPare,
    WynikPary,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_ROZSTRZYGNIECIA = (
    (Rozstrzygniecie.DUPLIKAT, "Duplikat"),
    (Rozstrzygniecie.NIE_DUPLIKAT, "Nie duplikat"),
)
_NAZWY_POWODU = (
    (PowodPary.NUMER_KSEF, "Ten sam numer KSeF"),
    (PowodPary.NUMER_I_KONTRAHENT, "Ten sam numer i NIP"),
    (PowodPary.NUMER_I_KWOTA, "Ten sam numer i kwota, gdy choć jeden bez NIP-u"),
    (PowodPary.KONTRAHENT_KWOTA_I_DATA, "Ten sam NIP, kwota i data"),
)


def _pytanie_rozstrzygniecia(p: PodgladPary) -> str:
    rozne = ", ".join(usluga_duplikaty.rozne_pola(p.a, p.b)) or "brak"
    return " ".join((*p.skutki, f"Różne pola: {rozne}."))


def _zdanie_rozstrzygniecia(w: WynikPary) -> str:
    return " ".join(("Odpowiedź została zapisana.", *w.uwagi))


type OperacjaDuplikatow = (
    Operacja[PokazPary, ListaPar, ParaDokumentow, Never]
    | Operacja[RozstrzygnijPare, WynikPary, Never, PodgladPary]
    | Operacja[PokazRozstrzygniete, ListaRozstrzygnietych, RozstrzygnietaPara, Never]
    | Operacja[CofnijRozstrzygniecie, None, Never, Never]
)

OPERACJE_DUPLIKATOW: tuple[OperacjaDuplikatow, ...] = (
    Operacja(
        klucz="rdzen.duplikaty",
        nazwa="Duplikaty dokumentów",
        opis="Pary dokumentów, które wyglądają na ten sam zakup: ten sam numer KSeF, numer z NIP-em, kwota albo data.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPary,
        wykonaj=usluga_duplikaty.pary_duplikatow,
        pola=(PoleWejscia("okres", "Okres", nieobowiazkowe=True),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("pierwszy", "Pierwszy dokument"),
                KolumnaWyniku("drugi", "Drugi dokument"),
                KolumnaWyniku("powod", "Powód podobieństwa", nazwy=_NAZWY_POWODU),
                KolumnaWyniku("rozne_tekst", "Różne pola"),
            ),
            pusto="Nie ma par do rozstrzygnięcia.",
        ),
    ),
    Operacja(
        klucz="rdzen.duplikat_rozstrzygnij",
        nazwa="Rozstrzygnij parę duplikatów",
        opis="Zapisuje odpowiedź dla pary: duplikat albo nie duplikat. Potwierdzenie pokazuje oba dokumenty i skutek.",
        skutek=Skutek.ZAPIS,
        polecenie=RozstrzygnijPare,
        wykonaj=usluga_duplikaty.rozstrzygnij,
        pola=(
            PoleWejscia("dokument_a_id", "Numer pierwszego dokumentu"),
            PoleWejscia("dokument_b_id", "Numer drugiego dokumentu"),
            PoleWejscia("rozstrzygniecie", "Odpowiedź", nazwy=_NAZWY_ROZSTRZYGNIECIA),
        ),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_duplikaty.podglad_rozstrzygnij,
            pytanie=_pytanie_rozstrzygniecia,
            dane=(
                KolumnaWyniku("pierwszy", "Pierwszy dokument"),
                KolumnaWyniku("drugi", "Drugi dokument"),
            ),
            przycisk="Zapisz odpowiedź",
        ),
        wynik=WynikKarta(zdanie=_zdanie_rozstrzygniecia),
        cofniecie="Cofnij odpowiedź na liście rozstrzygniętych par.",
        cofa_operacja=CofaOperacja("rdzen.duplikat_cofnij", "rozstrzygniecie_id", "id"),
    ),
    Operacja(
        klucz="rdzen.duplikaty_rozstrzygniete",
        nazwa="Rozstrzygnięte pary duplikatów",
        opis="Pary, na które odpowiedziano, z tą odpowiedzią. Odpowiedź cofa się z tej listy.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazRozstrzygniete,
        wykonaj=usluga_duplikaty.rozstrzygniete,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("pierwszy", "Pierwszy dokument"),
                KolumnaWyniku("drugi", "Drugi dokument"),
                KolumnaWyniku("rozstrzygniecie", "Odpowiedź", nazwy=_NAZWY_ROZSTRZYGNIECIA),
            ),
            pusto="Nie ma rozstrzygniętych par.",
            czynnosci=(CzynnoscWiersza("rdzen.duplikat_cofnij", (("rozstrzygniecie_id", "id"),), lambda _para: ""),),
        ),
    ),
    Operacja(
        klucz="rdzen.duplikat_cofnij",
        nazwa="Cofnij odpowiedź na parę",
        opis="Cofa czynną odpowiedź dla pary, z powodem. Para i dokumenty wracają na listy.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijRozstrzygniecie,
        wykonaj=usluga_duplikaty.cofnij_rozstrzygniecie,
        pola=(
            PoleWejscia("rozstrzygniecie_id", "Numer odpowiedzi"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=lambda _nic: "Odpowiedź została cofnięta."),
        cofniecie="Rozstrzygnij parę jeszcze raz.",
    ),
)
