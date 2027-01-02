"""Operacje poprawki, zmniejszenia i nabywcy ewidencji ryczałtu: formularze z deklaracji, bez reguł i SQL.

Liczy i zapisuje `usluga`. Zmniejszenie otwiera się z wiersza ewidencji na ekranie `/ryczalt/zmniejsz`.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import Never

from eliczydlo.moduly.ryczalt import usluga
from eliczydlo.moduly.ryczalt.dane_ewidencja import WynikWpisu
from eliczydlo.moduly.ryczalt.dane_poprawki import (
    PodgladPoprawki,
    PodgladZmniejszenia,
    PoprawPrzychod,
    UzupelnijNabywce,
    ZmniejszPrzychod,
)
from eliczydlo.moduly.ryczalt.operacje_ewidencja import _NAZWY_PUNKTU, _NAZWY_ZRODLA, _adres_miesiaca
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst

_COFNIECIE_WPISU = "Wpis poprawisz stornem. Pierwotny zapis zostaje w ewidencji."


def _zdanie(w: WynikWpisu) -> str:
    return f"Zapisano zmianę w ewidencji. Wierszy: {len(w.wpisy)}, razem {kwota_tekst(w.kwota_razem)} zł."


def _wynik() -> WynikKarta[WynikWpisu]:
    return WynikKarta(
        zdanie=_zdanie,
        pola=(KolumnaWyniku(nazwa="miesiac", naglowek="Pokaż miesiąc", adres=_adres_miesiaca),),
    )


def _pytanie_poprawy(p: PodgladPoprawki) -> str:
    wpis = p.wpis
    opis = (
        f"Wpis z {wpis.data_uzyskania:%d.%m.%Y}, dowód {wpis.numer_dowodu}, "
        f"kwota {kwota_tekst(wpis.kwota)} zł, stawka {wpis.stawka}."
    )
    return " ".join((opis, *p.skutki))


def _pytanie_zmniejszenia(p: PodgladZmniejszenia) -> str:
    wpisy = "; ".join(
        f"z {w.data_uzyskania:%d.%m.%Y}, dowód {w.numer_dowodu}, kwota {kwota_tekst(w.kwota)} zł, stawka {w.stawka}"
        for w in p.wpisy
    )
    razem = f"Zmniejszenie z dnia {p.data_zapisu:%d.%m.%Y} obniża przychód razem o {kwota_tekst(-p.razem)} zł: {wpisy}."
    return " ".join((razem, *p.skutki))


def _bez_pustych(p: ZmniejszPrzychod) -> ZmniejszPrzychod:
    # Formularz pokazuje wiersz na każdy wpis z dowodu. Wiersz bez kwoty to wpis, którego użytkownik nie zmniejsza,
    # więc do polecenia nie trafia.
    return dataclasses.replace(p, pozycje=tuple(poz for poz in p.pozycje if poz.kwota is not None))


def _zmniejsz(k: Kontekst, p: ZmniejszPrzychod) -> WynikWpisu:
    return usluga.zmniejsz_przychod(k, _bez_pustych(p))


def _podglad_zmniejsz(k: Kontekst, p: ZmniejszPrzychod) -> PodgladZmniejszenia:
    return usluga.podglad_zmniejsz(k, _bez_pustych(p))


def _dzien_dokumentu(p: ZmniejszPrzychod) -> date:
    return p.dzien_dokumentu


type OperacjaPoprawy = Operacja[PoprawPrzychod, WynikWpisu, Never, PodgladPoprawki]
type OperacjaZmniejszenia = Operacja[ZmniejszPrzychod, WynikWpisu, Never, PodgladZmniejszenia]
type OperacjaNabywcy = Operacja[UzupelnijNabywce, WynikWpisu, Never, Never]

OPERACJA_POPRAWY: OperacjaPoprawy = Operacja(
    klucz="ryczalt.przychod_popraw",
    nazwa="Popraw wpis",
    opis="Błąd rachunkowy albo omyłka we wpisie. Program stornuje wpis i zapisuje poprawkę z tą samą datą.",
    skutek=Skutek.ZAPIS,
    polecenie=PoprawPrzychod,
    wykonaj=usluga.popraw_przychod,
    pola=(
        PoleWejscia(nazwa="wpis_id", etykieta="Wpis", ukryte=True),
        PoleWejscia(nazwa="powod", etykieta="Powód poprawki"),
        PoleWejscia(
            nazwa="kwota",
            etykieta="Kwota z dowodu w złotych z groszami. Puste znaczy samo storno",
            nieobowiazkowe=True,
        ),
        PoleWejscia(nazwa="vat_nalezny", etykieta="VAT należny w złotych z groszami", nieobowiazkowe=True),
        PoleWejscia(nazwa="punkt", etykieta="Punkt", nazwy=_NAZWY_PUNKTU, nieobowiazkowe=True),
        PoleWejscia(nazwa="powiazany", etykieta="Podmiot powiązany", nieobowiazkowe=True),
        PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodu", nazwy=_NAZWY_ZRODLA, nieobowiazkowe=True),
        PoleWejscia(nazwa="kontrahent_kraj", etykieta="Kraj nabywcy", nieobowiazkowe=True),
        PoleWejscia(nazwa="kontrahent_numer", etykieta="Numer nabywcy", nieobowiazkowe=True),
    ),
    wynik=_wynik(),
    potwierdzenie=KrokPotwierdzenia(
        podglad=usluga.podglad_popraw,
        pytanie=_pytanie_poprawy,
        dane=(),
        przycisk="Popraw wpis",
    ),
    cofniecie=_COFNIECIE_WPISU,
)

OPERACJA_ZMNIEJSZENIA: OperacjaZmniejszenia = Operacja(
    klucz="ryczalt.przychod_zmniejsz",
    nazwa="Zmniejsz przychód",
    opis="Zwrot, rabat albo korekta innej treści. Jeden dokument może obniżać kilka wpisów.",
    skutek=Skutek.ZAPIS,
    polecenie=ZmniejszPrzychod,
    wykonaj=_zmniejsz,
    pola=(
        PoleWejscia(nazwa="faktura_sprzedazy_id", etykieta="Faktura", ukryte=True),
        PoleWejscia(nazwa="numer_dokumentu", etykieta="Numer dokumentu"),
        PoleWejscia(nazwa="dzien_dokumentu", etykieta="Data dokumentu"),
        PoleWejscia(
            nazwa="pozycje",
            etykieta="Wpisy z dowodu",
            pozycje=(
                PoleWejscia(nazwa="wpis_id", etykieta="Wpis", ukryte=True),
                PoleWejscia(
                    nazwa="kwota",
                    etykieta="Kwota z dowodu w złotych z groszami. Puste znaczy, że wpisu nie zmniejszasz",
                    nieobowiazkowe=True,
                ),
                PoleWejscia(nazwa="vat_nalezny", etykieta="VAT należny w złotych z groszami", nieobowiazkowe=True),
                PoleWejscia(nazwa="punkt_reszty", etykieta="Punkt dla reszty", nazwy=_NAZWY_PUNKTU, nieobowiazkowe=True),
            ),
        ),
    ),
    wynik=_wynik(),
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_zmniejsz,
        pytanie=_pytanie_zmniejszenia,
        dane=(),
        przycisk="Zapisz zmniejszenie",
    ),
    cofniecie=_COFNIECIE_WPISU,
    dzien=_dzien_dokumentu,
    dostepnosc=usluga.dostepnosc_ewidencji,
    ekran="/ryczalt/zmniejsz",
)

OPERACJA_NABYWCY: OperacjaNabywcy = Operacja(
    klucz="ryczalt.nabywca_uzupelnij",
    nazwa="Uzupełnij nabywcę",
    opis="Dane nabywcy wpisu, których brakowało przy zapisie. Kwoty ani wiersza nie zmienia.",
    skutek=Skutek.ZAPIS,
    polecenie=UzupelnijNabywce,
    wykonaj=usluga.uzupelnij_nabywce,
    pola=(
        PoleWejscia(nazwa="wpis_id", etykieta="Wpis", ukryte=True),
        PoleWejscia(nazwa="kontrahent_kraj", etykieta="Kraj nabywcy"),
        PoleWejscia(nazwa="kontrahent_numer", etykieta="Numer nabywcy"),
        PoleWejscia(nazwa="nr_ksef", etykieta="Numer KSeF", nieobowiazkowe=True),
    ),
    wynik=_wynik(),
    cofniecie="Zły numer nabywcy zmienisz poprawką wpisu.",
)

OPERACJE_POPRAWKI: tuple[OperacjaPoprawy | OperacjaZmniejszenia | OperacjaNabywcy, ...] = (
    OPERACJA_POPRAWY,
    OPERACJA_ZMNIEJSZENIA,
    OPERACJA_NABYWCY,
)
