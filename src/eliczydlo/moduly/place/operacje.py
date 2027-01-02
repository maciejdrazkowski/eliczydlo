"""Operacje umów płacowych: lista za miesiąc, dodanie umowy i zmiana warunków od dnia. Bez reguł, SQL i sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.place import usluga_platnik as platnik_usluga
from eliczydlo.moduly.place import usluga_umowy as usluga
from eliczydlo.moduly.place.dane_platnik import DaneWyplacajacego, PolecenieKtoWyplaca, Wyplacajacy
from eliczydlo.moduly.place.operacje_choroba import OPERACJE_CHOROBY, OperacjaChoroby
from eliczydlo.moduly.place.operacje_nieobecnosci import OPERACJE_NIEOBECNOSCI, OperacjaNieobecnosci
from eliczydlo.moduly.place.operacje_ekwiwalent import OPERACJE_EKWIWALENTU, OperacjaEkwiwalentu
from eliczydlo.moduly.place.operacje_kadry import OPERACJE_KADRY, OperacjaKadry
from eliczydlo.moduly.place.operacje_ppk import OPERACJE_PPK, OperacjaPpk
from eliczydlo.moduly.place.operacje_zfss import OPERACJE_ZFSS
from eliczydlo.moduly.place.operacje_terminy_zgloszen import OPERACJE_TERMINOW_ZGLOSZEN, OperacjaTerminowZgloszen
from eliczydlo.moduly.place.operacje_kedu_zgloszenia import OPERACJE_KEDU_ZGLOSZENIA, OperacjaKedu
from eliczydlo.moduly.place.operacje_odnotowanie import OPERACJE_ODNOTOWANIA, OperacjaOdnotowania
from eliczydlo.moduly.place.dane_umowa import (
    DodajUmowe,
    InnyTytul,
    Kup,
    ListaUmow,
    PokazUmowy,
    RodzajUmowy,
    WierszUmowy,
    ZapisanaUmowa,
    ZmienUmowe,
    ZwolnienieFp,
)
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_RODZAJU = (
    (RodzajUmowy.UMOWA_O_PRACE, "Umowa o pracę"),
    (RodzajUmowy.UMOWA_ZLECENIA, "Umowa zlecenia"),
    (RodzajUmowy.POWOLANIE, "Powołanie"),
    (RodzajUmowy.UMOWA_O_DZIELO, "Umowa o dzieło"),
)
_NAZWY_KUP = (
    (Kup.PODSTAWOWE, "Podstawowe"),
    (Kup.PODWYZSZONE, "Podwyższone"),
    (Kup.PROCENT20, "20 %"),
    (Kup.TWORCA, "Twórcy"),
    (Kup.BRAK, "Brak"),
)
_NAZWY_INNEGO_TYTULU = (
    (InnyTytul.STUDENT_DO_26, "Student do 26. roku życia"),
    (InnyTytul.ZBIEG_Z_ETATEM, "Zbieg z etatem"),
)
_NAZWY_ZWOLNIENIA_FP = (
    (ZwolnienieFp.POWROT_Z_URLOPU, "Powrót z urlopu"),
    (ZwolnienieFp.BEZROBOTNY_50, "Bezrobotny powyżej 50 lat"),
    (ZwolnienieFp.BEZROBOTNY_DO_30, "Bezrobotny do 30 lat"),
)
_NAZWY_SKLADEK = (
    (Skladka.EMERYTALNE, "Emerytalne"),
    (Skladka.RENTOWE, "Rentowe"),
    (Skladka.WYPADKOWE, "Wypadkowe"),
    (Skladka.CHOROBOWE, "Chorobowe"),
    (Skladka.ZDROWOTNE, "Zdrowotne"),
)


def _kto_wyplaca(k: Kontekst, p: PolecenieKtoWyplaca) -> Obliczenie:
    dane = DaneWyplacajacego(
        po_ustaniu=p.po_ustaniu,
        zus_od_poprzedniego_roku=p.zus_od_poprzedniego_roku,
        liczba_ubezpieczonych=p.liczba_ubezpieczonych,
    )
    return platnik_usluga.kto_wyplaca(k, p.umowa_id, p.dzien, dane)


def _zdanie_kto_wyplaca(o: Obliczenie) -> str:
    if o.ustalenie("wyplaca").wartosc == Wyplacajacy.PLATNIK.value:
        return "Zasiłek wypłaca płatnik składek."
    return "Zasiłek wypłaca ZUS."


def _pola_warunkow() -> tuple[PoleWejscia, ...]:
    # Kolejność jak w formularzu: najpierw to, co każdy zna, potem oświadczenia i wymiar, na końcu składki.
    return (
        PoleWejscia(nazwa="wynagradzany", etykieta="Czy umowa jest wynagradzana"),
        PoleWejscia(nazwa="kup", etykieta="Koszt uzyskania przychodu", nazwy=_NAZWY_KUP),
        PoleWejscia(nazwa="pit2", etykieta="Czy jest PIT-2"),
        PoleWejscia(nazwa="pit2_platnikow", etykieta="Liczba płatników przy PIT-2", nieobowiazkowe=True),
        PoleWejscia(nazwa="wniosek_31c", etykieta="Czy złożono wniosek PIT-31c"),
        PoleWejscia(
            nazwa="inny_tytul",
            etykieta="Oświadczenie o innym tytule, tylko przy zleceniu",
            nazwy=_NAZWY_INNEGO_TYTULU,
            nieobowiazkowe=True,
        ),
        PoleWejscia(
            nazwa="inny_tytul_data",
            etykieta="Data oświadczenia o innym tytule",
            nieobowiazkowe=True,
        ),
        PoleWejscia(
            nazwa="zarzad_inny_platnik",
            etykieta="Czy zarząd ma inny tytuł u płatnika, tylko przy powołaniu",
            nieobowiazkowe=True,
        ),
        PoleWejscia(nazwa="wymiar_licznik", etykieta="Wymiar etatu, licznik", nieobowiazkowe=True),
        PoleWejscia(nazwa="wymiar_mianownik", etykieta="Wymiar etatu, mianownik", nieobowiazkowe=True),
        PoleWejscia(
            nazwa="norma_dobowa",
            etykieta="Norma dobowa w godzinach, tylko przy umowie o pracę",
            nieobowiazkowe=True,
        ),
        PoleWejscia(
            nazwa="dzielo_na_rzecz_pracodawcy",
            etykieta="Czy dzieło jest dla pracodawcy, u którego osoba ma etat",
            nieobowiazkowe=True,
        ),
        PoleWejscia(
            nazwa="zwolnienie_fp",
            etykieta="Zwolnienie z Funduszu Pracy, tylko przy umowie o pracę",
            nazwy=_NAZWY_ZWOLNIENIA_FP,
            nieobowiazkowe=True,
        ),
        PoleWejscia(nazwa="zwolnienie_fp_data", etykieta="Data zwolnienia z Funduszu Pracy", nieobowiazkowe=True),
        PoleWejscia(
            nazwa="naleznosc_umowy",
            etykieta="Należność z umowy w złotych z groszami",
            nieobowiazkowe=True,
        ),
        PoleWejscia(nazwa="naleznosc_nieokreslona", etykieta="Czy należność jest nieokreślona"),
        PoleWejscia(
            nazwa="dzialalnosc_oswiadczenie_data",
            etykieta="Data oświadczenia o działalności, tylko przy zleceniu i dziele",
            nieobowiazkowe=True,
        ),
        PoleWejscia(nazwa="skladki", etykieta="Składki objęte umową", nazwy=_NAZWY_SKLADEK),
    )


def _zdanie(w: ZapisanaUmowa) -> str:
    return " ".join((f"Zapisano umowę nr {w.umowa_id}.", *w.uwagi))


def _dzien_od(p: DodajUmowe) -> date:
    return p.od


def _dzien_zmiany(p: ZmienUmowe) -> date:
    return p.zmiana_od


def _bez_blokady(_: WierszUmowy) -> str:
    return ""


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPlace = (
    Operacja[PokazUmowy, ListaUmow, WierszUmowy, Never]
    | Operacja[DodajUmowe, ZapisanaUmowa, Never, Never]
    | Operacja[ZmienUmowe, ZapisanaUmowa, Never, Never]
    | Operacja[PolecenieKtoWyplaca, Obliczenie, Never, Never]
    | OperacjaKadry
    | OperacjaEkwiwalentu
    | OperacjaPpk
    | OperacjaTerminowZgloszen
    | OperacjaKedu
    | OperacjaOdnotowania
    | OperacjaChoroby
    | OperacjaNieobecnosci
)

OPERACJE: tuple[OperacjaPlace, ...] = (
    Operacja(
        klucz="place.umowy",
        nazwa="Umowy płacowe",
        opis="Umowy z warunkami na ostatni dzień miesiąca, z tytułem ubezpieczeń",
        skutek=Skutek.ODCZYT,
        polecenie=PokazUmowy,
        wykonaj=usluga.lista_umow,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok"),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc"),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="osoba", naglowek="Osoba"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="od", naglowek="Od"),
                KolumnaWyniku(nazwa="do", naglowek="Do", brak=""),
                KolumnaWyniku(nazwa="wymiar", naglowek="Wymiar", brak=""),
                KolumnaWyniku(nazwa="tytul", naglowek="Tytuł", brak=""),
            ),
            pusto="Nie ma umów płacowych w tym miesiącu.",
            dodaj="place.umowa_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="place.umowa_zmien",
                    z_wiersza=(("umowa_id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        menu=Menu("Płace", 10),
    ),
    Operacja(
        klucz="place.umowa_dodaj",
        nazwa="Dodaj umowę",
        opis="Nowa umowa płacowa z warunkami od dnia początku. Program pokaże tytuł ubezpieczeń",
        skutek=Skutek.ZAPIS,
        polecenie=DodajUmowe,
        wykonaj=usluga.dodaj_umowe,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Numer osoby"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj umowy", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(
                nazwa="kontrakt_menedzerski",
                etykieta="Czy to umowa o zarządzanie albo kontrakt menedżerski",
            ),
            PoleWejscia(nazwa="od", etykieta="Pierwszy dzień umowy"),
            PoleWejscia(nazwa="do", etykieta="Ostatni dzień umowy", nieobowiazkowe=True),
            *_pola_warunkow(),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Umowę dodaną przez pomyłkę zakończysz dniem jej początku.",
        dzien=_dzien_od,
    ),
    Operacja(
        klucz="place.umowa_zmien",
        nazwa="Zmień umowę",
        opis="Nowe warunki umowy od wskazanego dnia. Stosunek prawny i jego numer zostają",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienUmowe,
        wykonaj=usluga.zmien_umowe,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
            PoleWejscia(nazwa="zmiana_od", etykieta="Dzień, od którego obowiązują nowe warunki"),
            *_pola_warunkow(),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zmień umowę jeszcze raz od tego samego dnia.",
        dzien=_dzien_zmiany,
        # Formularz ma więcej niż osiem pól, więc pokazuje go osobny ekran, a nie generyczny formularz.
        ekran="/place/umowa",
    ),
    Operacja(
        klucz="place.kto_wyplaca_zasilki",
        nazwa="Kto wypłaca zasiłki",
        opis="Czy zasiłek wypłaca płatnik, czy ZUS, przy liczbie ubezpieczonych z umów i osób. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PolecenieKtoWyplaca,
        wykonaj=_kto_wyplaca,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
            PoleWejscia(nazwa="dzien", etykieta="Pierwszy dzień zasiłku"),
            PoleWejscia(nazwa="po_ustaniu", etykieta="Zasiłek za okres po ustaniu ubezpieczenia"),
            PoleWejscia(
                nazwa="zus_od_poprzedniego_roku",
                etykieta="ZUS wypłacał zasiłek przed 31 grudnia",
            ),
            PoleWejscia(
                nazwa="liczba_ubezpieczonych",
                etykieta="Liczba ubezpieczonych, puste znaczy policz",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_kto_wyplaca),
    ),
    *OPERACJE_KADRY,
    *OPERACJE_EKWIWALENTU,
    *OPERACJE_PPK,
    *OPERACJE_ZFSS,
    *OPERACJE_TERMINOW_ZGLOSZEN,
    *OPERACJE_KEDU_ZGLOSZENIA,
    *OPERACJE_ODNOTOWANIA,
    *OPERACJE_CHOROBY,
    *OPERACJE_NIEOBECNOSCI,
)
