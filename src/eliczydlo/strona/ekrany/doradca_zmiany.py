"""Ekran „Zmiany w prawie”: zdanie o dacie sprawdzenia, zmiany w grupach i wybrana zmiana w panelu.

Ekran nic nie liczy. Zdania, grupy i odsyłacze przychodzą z usługi, a zastrzeżenie stoi zawsze w szablonie.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from eliczydlo.moduly.doradca import usluga
from eliczydlo.moduly.doradca.dane_zmiany import PokazZmianyPrawa, WierszZmiany, WynikZmian
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import (
    Czynnosc,
    Grupa,
    Kolumna,
    Komorka,
    Komunikat,
    Pusto,
    PrzepisWidoku,
    Tabela,
    Ton,
    Wiersz,
)

if TYPE_CHECKING:
    from datetime import date

    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "doradca.zmiany_prawa"
ADRES = "/doradca/zmiany"
_WKROTCE = "wkrotce"
_OBOWIAZUJE = "obowiazuje"


@dataclass(frozen=True, slots=True)
class WybranaZmiana:
    # Tytuł to „Od” zmiany, a opis to jej zdanie z cytatami po rozwinięciu
    tytul: str
    opis: Komunikat
    odsylacze: tuple[Czynnosc, ...]


@dataclass(frozen=True, slots=True)
class EkranZmianPrawa:
    # Dane szablonu `ekrany/doradca_zmiany.html`; `baza.html` czyta `komunikat`
    komunikat: Komunikat | None
    zdanie: str
    tabela: Tabela | None
    wybrana: WybranaZmiana | None
    adres_listy: str
    stan_prawny: date


def widok(k: Kontekst, s: StanEkranu) -> WidokEkranu:
    wynik = usluga.zmiany_prawa(k, PokazZmianyPrawa(dzien=None))
    wybrany_id = _wybrany_id(s)
    return WidokEkranu(
        szablon="ekrany/doradca_zmiany.html",
        dane=EkranZmianPrawa(
            komunikat=None,
            zdanie=wynik.zdanie,
            tabela=_tabela(wynik, wybrany_id) if wynik.wiersze else None,
            wybrana=_wybrana(wynik, wybrany_id),
            adres_listy=ADRES,
            stan_prawny=k.przepisy.stan_prawny,
        ),
    )


def _wybrany_id(s: StanEkranu) -> int | None:
    wartosc = dict(s.parametry).get("zmiana", "")
    return int(wartosc) if wartosc.isdecimal() else None


def _tabela(wynik: WynikZmian, wybrany_id: int | None) -> Tabela:
    przyszle = [w for w in wynik.wiersze if w.przyszla]
    obowiazujace = [w for w in wynik.wiersze if not w.przyszla]
    grupy: list[Grupa] = []
    if przyszle:
        grupy.append(Grupa(klucz=_WKROTCE, nazwa="Wkrótce", liczba=len(przyszle)))
    if obowiazujace:
        grupy.append(Grupa(klucz=_OBOWIAZUJE, nazwa="Już obowiązuje", liczba=len(obowiazujace)))
    return Tabela(
        id="zmiany",
        podpis="Zmiany w prawie",
        kolumny=(Kolumna(klucz="od", naglowek="Od"), Kolumna(klucz="zdanie", naglowek="Co się zmienia")),
        wiersze=tuple(_wiersz(w, wybrany_id) for w in wynik.wiersze),
        pusto=Pusto(zdanie=wynik.zdanie),
        grupy=tuple(grupy),
        panel=True,
    )


def _wiersz(w: WierszZmiany, wybrany_id: int | None) -> Wiersz:
    return Wiersz(
        id=str(w.id),
        adres=f"{ADRES}?zmiana={w.id}",
        komorki=(Komorka(tekst=w.od_opis), Komorka(tekst=w.zdanie)),
        grupa=_WKROTCE if w.przyszla else _OBOWIAZUJE,
        wybrany=w.id == wybrany_id,
    )


def _wybrana(wynik: WynikZmian, wybrany_id: int | None) -> WybranaZmiana | None:
    w = next((z for z in wynik.wiersze if z.id == wybrany_id), None)
    if w is None:
        return None
    karty = tuple(Czynnosc(etykieta=f"Karta {karta.kod}: {karta.nazwa}", adres=karta.adres) for karta in w.karty)
    sposoby = tuple(Czynnosc(etykieta=f"Pomysł {kod}", adres=adres) for kod, adres in w.sposoby)
    return WybranaZmiana(
        tytul=w.od_opis,
        opis=Komunikat(
            ton=Ton.ZWYKLY,
            co_sie_stalo=w.zdanie,
            przepisy=tuple(PrzepisWidoku(nazwa=p.nazwa, tresc=p.tresc) for p in w.przepisy),
        ),
        odsylacze=(*karty, *sposoby),
    )


EKRAN = Ekran(
    adres=ADRES,
    nazwa="Zmiany w prawie",
    operacje=(OPERACJA,),
    widok=widok,
    menu=Menu("Doradca", 90),
)
