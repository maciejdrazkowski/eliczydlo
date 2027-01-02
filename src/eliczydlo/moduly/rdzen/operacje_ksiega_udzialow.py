"""Operacje księgi udziałów: wspólnicy, objęcie i zbycie udziałów, cofnięcie ruchu i lista wspólników.

Żadnych reguł i SQL. Operacje tylko wołają usługę.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_ksiega_udzialow as usluga
from eliczydlo.moduly.rdzen.dane_ksiega_udzialow import (
    CofnijRuch,
    DodajUdzialowca,
    FormaZbycia,
    ListaWspolnikow,
    ObejmijUdzialy,
    PokazWspolnikow,
    PowiazUdzialowca,
    WierszWspolnikow,
    WycofajUdzialowca,
    ZbyjUdzialy,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_FORMY: tuple[tuple[FormaZbycia, str], ...] = (
    (FormaZbycia.PODPISY_POSWIADCZONE, "Podpisy poświadczone przez notariusza"),
    (FormaZbycia.AKT_NOTARIALNY, "Akt notarialny"),
    (FormaZbycia.WZORZEC_S24, "Wzorzec S24 z systemu"),
    (FormaZbycia.ZWYKLA_PISEMNA, "Zwykła forma pisemna"),
)


def _zdanie_dodania(_id: int) -> str:
    return "Wspólnik został dodany do księgi udziałów."


def _zdanie_zapisu(_wynik: None) -> str:
    return "Zapisano w księdze udziałów."


def _zdanie_objecia(uwagi: tuple[str, ...]) -> str:
    return " ".join(("Udziały zostały objęte.", *uwagi))


type OperacjaUdzialow = (
    Operacja[DodajUdzialowca, int, Never, Never]
    | Operacja[PowiazUdzialowca, None, Never, Never]
    | Operacja[WycofajUdzialowca, None, Never, Never]
    | Operacja[ObejmijUdzialy, tuple[str, ...], Never, Never]
    | Operacja[ZbyjUdzialy, None, Never, Never]
    | Operacja[CofnijRuch, None, Never, Never]
    | Operacja[PokazWspolnikow, ListaWspolnikow, WierszWspolnikow, Never]
)

OPERACJE_KSIEGI_UDZIALOW: tuple[OperacjaUdzialow, ...] = (
    Operacja(
        klucz="rdzen.udzialowiec_dodaj",
        nazwa="Dodaj wspólnika",
        opis="Nowy wspólnik w księdze udziałów. Udziały zapisuje się osobno, przez objęcie albo zbycie.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajUdzialowca,
        wykonaj=usluga.dodaj_udzialowca,
        pola=(
            PoleWejscia("nazwa", "Nazwisko i imię albo firma (nazwa)"),
            PoleWejscia("osoba_fizyczna", "Wspólnik jest osobą fizyczną"),
            PoleWejscia("osoba_id", "Osoba z kartoteki", nieobowiazkowe=True),
            PoleWejscia("adres", "Adres albo adres do doręczeń elektronicznych"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dodania),
        cofniecie="Wycofaj wspólnika bez ruchów.",
    ),
    Operacja(
        klucz="rdzen.udzialowiec_powiaz",
        nazwa="Połącz wspólnika z osobą",
        opis="Wiąże wspólnika z osobą z kartoteki. Kolejne powiązanie poprawia poprzednie.",
        skutek=Skutek.ZAPIS,
        polecenie=PowiazUdzialowca,
        wykonaj=usluga.powiaz_udzialowca,
        pola=(
            PoleWejscia("udzialowiec_id", "Numer wspólnika"),
            PoleWejscia("osoba_id", "Numer osoby z kartoteki"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Połącz ponownie z właściwą osobą.",
    ),
    Operacja(
        klucz="rdzen.udzialowiec_wycofaj",
        nazwa="Wycofaj wspólnika",
        opis="Wspólnik bez zapisanych udziałów przestaje być w księdze. Zostaje w historii z powodem.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajUdzialowca,
        wykonaj=usluga.wycofaj_udzialowca,
        pola=(
            PoleWejscia("id", "Numer wspólnika"),
            PoleWejscia("powod", "Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Dodaj wspólnika ponownie.",
    ),
    Operacja(
        klucz="rdzen.udzialy_obejmij",
        nazwa="Objęcie udziałów",
        opis="Pierwsze objęcie albo nowe udziały wspólnika. Od dnia początku reguły sprawdza kapitał i strukturę.",
        skutek=Skutek.ZAPIS,
        polecenie=ObejmijUdzialy,
        wykonaj=usluga.obejmij_udzialy,
        pola=(
            PoleWejscia("dzien", "Dzień objęcia"),
            PoleWejscia("jeden_udzial_na_wspolnika", "Umowa: jeden udział na wspólnika"),
            PoleWejscia(
                "pozycje",
                "Objęte udziały",
                pozycje=(
                    PoleWejscia("udzialowiec_id", "Numer wspólnika"),
                    PoleWejscia("liczba", "Liczba udziałów"),
                    PoleWejscia("wartosc_nominalna", "Wartość nominalna w złotych z groszami"),
                    PoleWejscia("cena_objecia", "Cena objęcia w złotych z groszami"),
                    PoleWejscia("glosow_na_udzial", "Głosów na udział"),
                    PoleWejscia("mnoznik_dywidendy", "Mnożnik dywidendy"),
                    PoleWejscia("uprzywilejowanie_likwidacja", "Uprzywilejowanie przy likwidacji"),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_objecia),
        cofniecie="Cofnij objęcie na liście ruchów.",
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.udzialy_zbyj",
        nazwa="Zbycie udziałów",
        opis="Zbycie udziałów między wspólnikami. Bez skutecznego zawiadomienia spółki nic nie zapisuje.",
        skutek=Skutek.ZAPIS,
        polecenie=ZbyjUdzialy,
        wykonaj=usluga.zbyj_udzialy,
        pola=(
            PoleWejscia("zbywca_id", "Zbywca, numer wspólnika"),
            PoleWejscia("nabywca_id", "Nabywca, numer wspólnika"),
            PoleWejscia("forma", "Forma umowy", nazwy=_NAZWY_FORMY),
            PoleWejscia("dzien_umowy", "Dzień umowy"),
            PoleWejscia("dzien_zawiadomienia", "Dzień zawiadomienia spółki", nieobowiazkowe=True),
            PoleWejscia("dowod", "Zawiadomienie ma dowód zbycia"),
            PoleWejscia("liczba", "Liczba zbywanych udziałów"),
            PoleWejscia("wartosc_nominalna", "Wartość nominalna udziału w złotych z groszami"),
            PoleWejscia("glosow_na_udzial", "Głosów na udział"),
            PoleWejscia("mnoznik_dywidendy", "Mnożnik dywidendy"),
            PoleWejscia("uprzywilejowanie_likwidacja", "Uprzywilejowanie przy likwidacji"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wpis na liście ruchów.",
        dzien=lambda p: p.dzien_umowy,
    ),
    Operacja(
        klucz="rdzen.udzialy_cofnij",
        nazwa="Cofnij ruch udziałów",
        opis="Cofa ruch udziałów razem z zapisem, któremu należy, i jego zdarzenie. Wpis zostaje w historii.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijRuch,
        wykonaj=usluga.cofnij_ruch,
        pola=(
            PoleWejscia("ruch_id", "Numer ruchu"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz ruch ponownie.",
    ),
    Operacja(
        klucz="rdzen.lista_wspolnikow",
        nazwa="Wspólnicy i udziały",
        opis="Wspólnicy spółki z udziałami na dzień, z uwagą, gdy udziały nie zgadzają się z kapitałem.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazWspolnikow,
        wykonaj=usluga.lista_wspolnikow,
        pola=(PoleWejscia("dzien", "Dzień stanu"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("nazwa", "Wspólnik"),
                KolumnaWyniku("liczba", "Udziały"),
                KolumnaWyniku("wartosc_nominalna", "Wartość nominalna"),
                KolumnaWyniku("razem", "Razem"),
                KolumnaWyniku("glosy", "Głosy"),
            ),
            pusto="Nie ma wspólników na ten dzień.",
            dodaj="rdzen.udzialowiec_dodaj",
        ),
        menu=Menu("Firma", 30),
        dzien=lambda p: p.dzien,
    ),
)
