"""Operacje PCC: zapis, wycofanie i lista czynności cywilnoprawnych. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Never

from eliczydlo.moduly.pcc import usluga
from eliczydlo.moduly.pcc.dane import (
    CzasUzywania,
    Czynnosc,
    DeklaracjaRodziny,
    FormaUmowy,
    ListaCzynnosci,
    Pozyczkodawca,
    Rodzaj,
    RodzajZmiany,
    WycofajCzynnosc,
    WynikCzynnosci,
    ZapiszCzynnosc,
)
from eliczydlo.moduly.pcc.operacje_zaplata import OPERACJE_ZAPLATY, OperacjaZaplaty
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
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
from eliczydlo.silnik.wybor import Stan


@dataclass(frozen=True, slots=True)
class Czynnosci:
    """Lista czynności nie ma pól, więc polecenie jest puste."""


_NAZWY_RODZAJU = tuple((rodzaj, usluga.nazwa_rodzaju(rodzaj)) for rodzaj in Rodzaj)
_NAZWY_POZYCZKODAWCY = (
    (Pozyczkodawca.WSPOLNIK, "Wspólnik"),
    (Pozyczkodawca.I_GRUPA, "Osoba z I grupy podatkowej"),
    (Pozyczkodawca.INNY, "Inna osoba"),
    (Pozyczkodawca.PODATNIK_VAT, "Podatnik VAT"),
)
_NAZWY_FORMY_UMOWY = (
    (FormaUmowy.S24, "Umowa w S24"),
    (FormaUmowy.AKT_NOTARIALNY, "Akt notarialny"),
    (FormaUmowy.PISEMNA, "Forma pisemna"),
)
_NAZWY_RODZAJU_ZMIANY = (
    (RodzajZmiany.WKLAD, "Wkład do spółki osobowej"),
    (RodzajZmiany.PODWYZSZENIE_KAPITALU, "Podwyższenie kapitału"),
    (RodzajZmiany.DOPLATA, "Dopłata"),
    (RodzajZmiany.UZYWANIE_NIEODPLATNE, "Nieodpłatne używanie rzeczy albo prawa"),
)
_NAZWY_DEKLARACJI = (
    (DeklaracjaRodziny.ZLOZONA_W_TERMINIE, "Złożona w terminie 14 dni"),
    (DeklaracjaRodziny.DO_ZLOZENIA, "Do złożenia, termin jeszcze trwa"),
    (DeklaracjaRodziny.PO_TERMINIE, "Nie złożono w terminie"),
)
_NAZWY_CZASU_UZYWANIA = (
    (CzasUzywania.OKRESLONY, "Na czas określony"),
    (CzasUzywania.NIEOKRESLONY_10_LAT, "Na czas nieokreślony, podstawa za 10 lat"),
    (CzasUzywania.NIEOKRESLONY_W_MIARE, "Na czas nieokreślony, w miarę wykonywania umowy"),
)


def _dzien_zapisu(p: ZapiszCzynnosc) -> date:
    return p.dzien


def _zdanie(w: WynikCzynnosci) -> str:
    return w.zdanie


def _wybory_rodzajow(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    # Formularz pokazuje tylko rodzaje, które da się zapisać na ten dzień dla tej firmy.
    return tuple(
        (dostepny.rodzaj.name, usluga.nazwa_rodzaju(dostepny.rodzaj))
        for dostepny in usluga.rodzaje(k, dzien)
        if dostepny.dostepnosc.stan is Stan.LICZY
    )


def _bez_blokady(_: Czynnosc) -> str:
    return ""


def _lista(k: Kontekst, _: Czynnosci) -> ListaCzynnosci:
    # Typ wyniku rejestr czyta z adnotacji funkcji, więc wykonawca nie może być lambdą.
    return usluga.lista_czynnosci(k)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPcc = (
    Operacja[ZapiszCzynnosc, WynikCzynnosci, Never, Never]
    | Operacja[WycofajCzynnosc, WynikCzynnosci, Never, Never]
    | Operacja[Czynnosci, ListaCzynnosci, Czynnosc, Never]
    | OperacjaZaplaty
)

OPERACJE: tuple[OperacjaPcc, ...] = (
    Operacja(
        klucz="pcc.czynnosc_zapisz",
        nazwa="Zapisz czynność",
        opis="Zakup rzeczy bez VAT, pożyczka albo umowa spółki. Program liczy podatek i termin",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszCzynnosc,
        wykonaj=usluga.zapisz_czynnosc,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj czynności", nazwy=_NAZWY_RODZAJU, wybory=_wybory_rodzajow),
            PoleWejscia(
                nazwa="dzien",
                etykieta="Dzień czynności",
                podpowiedz="Zawarcia umowy; przy podwyższeniu kapitału dzień uchwały; przy pożyczce ujawnionej dzień powołania się na umowę",
            ),
            PoleWejscia(nazwa="wartosc", etykieta="Wartość czynności w złotach z groszami"),
            PoleWejscia(
                nazwa="pozyczkodawca",
                etykieta="Kto pożycza",
                nazwy=_NAZWY_POZYCZKODAWCY,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="oprocentowana",
                etykieta="Czy pożyczka jest oprocentowana, dla pożyczki udzielonej, zaciągniętej i ujawnionej od podatnika VAT",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="forma_umowy",
                etykieta="Forma umowy spółki",
                nazwy=_NAZWY_FORMY_UMOWY,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="oplaty",
                etykieta="Opłaty od umowy spółki w złotach z groszami",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="rodzaj_zmiany",
                etykieta="Co zmieniono w umowie spółki",
                nazwy=_NAZWY_RODZAJU_ZMIANY,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="czas_uzywania",
                etykieta="Na jak długo oddano rzecz do nieodpłatnego używania",
                nazwy=_NAZWY_CZASU_UZYWANIA,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="czesc_zwolniona",
                etykieta="Część podwyższenia zwolniona od PCC w złotach z groszami, tylko przy podwyższeniu kapitału",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="przewidziane_w_umowie",
                etykieta="Czy dotychczasowa umowa przewiduje to podwyższenie (maksymalną wysokość i termin), tylko przy podwyższeniu w formie pisemnej",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dzien_umowy",
                etykieta="Dzień zawarcia pożyczki, tylko przy pożyczce ujawnionej",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wczesniej_od_tej_osoby",
                etykieta="Suma pożyczek i darowizn od tej osoby w tym roku i w 5 latach przed nim, gdy nie było, 0",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="akt_notarialny",
                etykieta="Czy umowę zawarto w formie aktu notarialnego, przy pożyczce od wspólnika spółki cywilnej albo ponad kwotę wolną od osoby z I grupy albo od innej osoby lub podatnika VAT bez odsetek",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="osoba_z_art_4a",
                etykieta="Czy ta osoba to członek najbliższej rodziny z art. 4a, tylko przy pożyczce od osoby z I grupy",
                podpowiedz=(
                    "Pożycza małżonek, dziecko, wnuk i dalsi zstępni, rodzic, dziadek i dalsi wstępni, pasierb, brat, "
                    "siostra, ojczym albo macocha. Za dziecko liczy się też przysposobione oraz osoba, która przebywa "
                    "lub przebywała w rodzinie zastępczej, rodzinnym domu dziecka albo placówce opiekuńczo-wychowawczej "
                    "lub regionalnej placówce opiekuńczo-terapeutycznej. Za rodzica liczy się też przysposabiający oraz "
                    "osoba tworząca rodzinę zastępczą, prowadząca rodzinny dom dziecka albo pracująca z dziećmi w "
                    "placówce opiekuńczo-wychowawczej albo regionalnej placówce opiekuńczo-terapeutycznej. Ty masz "
                    "obywatelstwo polskie albo państwa UE lub EFTA, albo masz miejsce zamieszkania w Polsce lub w takim "
                    "państwie, w chwili nabycia, czyli w dniu umowy. Zięć, synowa i teściowie to „nie”."
                ),
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="pieniadze_na_rachunek",
                etykieta="Czy pieniądze wpłynęły na twój rachunek albo przekazem pocztowym, z dowodem",
                podpowiedz=(
                    "Tak, gdy pożyczka jest w pieniądzu i masz dowód, że pieniądze wpłynęły na twój rachunek płatniczy "
                    "(konto do przelewów), na inny rachunek w banku albo w SKOK, albo przekazem pocztowym. "
                    "Gotówka do ręki to „nie”."
                ),
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="deklaracja",
                etykieta="Stan deklaracji PCC-3 przy pożyczce od najbliższej rodziny",
                nazwy=_NAZWY_DEKLARACJI,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="podatek_zaplacony",
                etykieta="Czy cały podatek zapłacono przed powołaniem się na pożyczkę, tylko przy pożyczce ujawnionej",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wycofanie czynności: pcc.czynnosc_wycofaj z jej numerem i powodem.",
        dzien=_dzien_zapisu,
        # Wycofanie czyta numer z wyniku zapisu, bez niego nie da się cofnąć czynności z listy.
        cofa_operacja=CofaOperacja(operacja="pcc.czynnosc_wycofaj", pole_polecenia="czynnosc_id", pole_wyniku="id"),
        # Ekran pokazuje tylko pola wybranego rodzaju i jest drogą z listy `pcc.czynnosci` (przycisk dodania)
        ekran="/pcc/czynnosc",
    ),
    Operacja(
        klucz="pcc.czynnosc_wycofaj",
        nazwa="Wycofaj czynność",
        opis="Wycofanie zostawia zapis w dzienniku i zdejmuje czynność z listy",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajCzynnosc,
        wykonaj=usluga.wycofaj_czynnosc,
        pola=(
            PoleWejscia(nazwa="czynnosc_id", etykieta="Numer czynności"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wycofania nie cofa się: czynność znika z listy, a jej zapis zostaje w dzienniku.",
    ),
    Operacja(
        klucz="pcc.czynnosci",
        nazwa="Czynności cywilnoprawne",
        opis="Lista czynności PCC bez wycofanych",
        skutek=Skutek.ODCZYT,
        polecenie=Czynnosci,
        wykonaj=_lista,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="dzien", naglowek="Dzień"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="podatek", naglowek="Podatek"),
                KolumnaWyniku(nazwa="termin_tekst", naglowek="Termin zapłaty"),
                # Uwaga jest tylko przy czynności przeniesionej, bez niej pole jest puste.
                KolumnaWyniku(nazwa="zdanie_o_podatku", naglowek="Uwaga", brak=""),
            ),
            pusto="Nie ma czynności cywilnoprawnych.",
            dodaj="pcc.czynnosc_zapisz",
            # Zapłacono i Zostało nie mieszczą się w sześciu kolumnach tabeli, więc idą do panelu.
            panel=(
                KolumnaWyniku(nazwa="zaplacono", naglowek="Zapłacono"),
                KolumnaWyniku(nazwa="zostalo", naglowek="Zostało"),
            ),
            czynnosci=(
                CzynnoscWiersza(
                    operacja="pcc.czynnosc_wycofaj",
                    z_wiersza=(("czynnosc_id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        menu=Menu("Podatki", 20),
    ),
    *OPERACJE_ZAPLATY,
)
