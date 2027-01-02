"""Operacje zagranicznych jednostek kontrolowanych CIT: lista roku, zapis, cofnięcie i termin rejestru.

Żadnych reguł i SQL: to robi usługa. Formularz przenosi płaskie pola, więc zapis składa `ZapiszCfc` z nich tutaj.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_cfc as usluga
from eliczydlo.moduly.cit.operacje_pozyczki import dostepnosc_spolki
from eliczydlo.moduly.cit.dane_cfc import (
    CofnietyCfc,
    CofnijCfc,
    DaneStatusuCfc,
    DaneTerminuRejestrowCfc,
    DodajCfc,
    KwotyPodatkuCfc,
    ListaCfc,
    PanstwoCfc,
    PokazCfc,
    WierszCfc,
    ZapiszCfc,
    ZapisanyCfc,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin

_NAZWY_PANSTWA = (
    (PanstwoCfc.SZKODLIWE, "Państwo o szkodliwej konkurencji podatkowej"),
    (PanstwoCfc.BEZ_WYMIANY_INFORMACJI, "Państwo bez wymiany informacji podatkowych"),
    (PanstwoCfc.POZOSTALE, "Pozostałe państwo"),
)

_COFNIECIE_WPISU = "Wpis cofniesz na liście jednostek."
_COFA_DODANIE = CofaOperacja(operacja="cit.cfc_cofnij", pole_polecenia="cfc_id", pole_wyniku="id")


def _brak_blokady(w: WierszCfc) -> str:
    # Każda jednostka z listy da się cofnąć, bo cofnięcie zostawia wpis w dzienniku.
    return ""


def _data(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 3.11.2026.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _termin_rejestrow(k: Kontekst, p: DaneTerminuRejestrowCfc) -> Termin:
    return usluga.termin_rejestrow(k, p.otrzymano)


def _zapisz(k: Kontekst, p: DodajCfc) -> ZapisanyCfc:
    if p.rok_do < p.rok_od:
        raise Odmowa(
            kod=usluga.KOD_ROK,
            komunikat="Koniec roku jednostki musi być po jego początku.",
            co_dalej="Popraw daty roku jednostki.",
            pole="rok_do",
        )
    return usluga.zapisz_cfc(
        k,
        ZapiszCfc(
            nazwa=p.nazwa,
            kraj=p.kraj,
            rok=Okres(p.rok_od, p.rok_do),
            status=DaneStatusuCfc(
                panstwo=p.panstwo,
                udzial=p.udzial,
                kontrola_faktyczna=p.kontrola_faktyczna,
                przychody=p.przychody,
                przychody_pasywne=p.przychody_pasywne,
                podatek_zaplacony=p.podatek_zaplacony,
                podatek_polski_hipotetyczny=p.podatek_polski_hipotetyczny,
                aktywa=p.aktywa,
                aktywa_pasywne=p.aktywa_pasywne,
                aktywa_do_proporcji=p.aktywa_do_proporcji,
                dochod=p.dochod,
                koszty_zatrudnienia=p.koszty_zatrudnienia,
                umorzenie=p.umorzenie,
                przychody_od_niepowiazanych_w_panstwie=p.przychody_od_niepowiazanych_w_panstwie,
                istotna_dzialalnosc_ue=p.istotna_dzialalnosc_ue,
            ),
            podatek=KwotyPodatkuCfc(
                udzial_w_zysku=p.udzial_w_zysku,
                dni_kontroli=p.dni_kontroli,
                dni_roku=p.dni_roku,
                liczba_podatnikow=p.liczba_podatnikow,
                udzial_wykazany=p.udzial_wykazany,
                udzial_dowiedziony=p.udzial_dowiedziony,
                dywidenda=p.dywidenda,
                dochod_ze_zbycia=p.dochod_ze_zbycia,
                podatek_zagraniczny=p.podatek_zagraniczny,
                podatek_jednostki_zaleznej=p.podatek_jednostki_zaleznej,
            ),
        ),
    )


def _zdanie_zapisu(w: ZapisanyCfc) -> str:
    return f"Zapisano jednostkę {w.nazwa}. Status: {usluga.opis_statusu(w.status)}."


def _zdanie_cofniecia(w: CofnietyCfc) -> str:
    return f"Cofnięto jednostkę {w.nazwa}."


def _zdanie_terminu(w: Termin) -> str:
    return f"Rejestr zagranicznych jednostek złóż do {_data(w.dzien)}."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaCfc = (
    Operacja[PokazCfc, ListaCfc, WierszCfc, Never]
    | Operacja[DodajCfc, ZapisanyCfc, Never, Never]
    | Operacja[CofnijCfc, CofnietyCfc, Never, Never]
    | Operacja[DaneTerminuRejestrowCfc, Termin, Never, Never]
)

# Dzień, na który liczy się warunek spółki: dzień listy, koniec roku jednostki albo dzień otrzymania żądania.
def _dzien_listy(p: PokazCfc) -> date:
    return p.dzien


def _dzien_zapisu(p: DodajCfc) -> date:
    return p.rok_do


def _dzien_terminu(p: DaneTerminuRejestrowCfc) -> date:
    return p.otrzymano


OPERACJE_CFC: tuple[OperacjaCfc, ...] = (
    Operacja(
        klucz="cit.cfc",
        nazwa="Zagraniczne jednostki kontrolowane w roku",
        opis="Jednostki, których rok kończy się w roku podatkowym dnia, ze statusem. Cofnięta jednostka nie jest na liście",
        skutek=Skutek.ODCZYT,
        polecenie=PokazCfc,
        wykonaj=usluga.pokaz_cfc,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień w roku podatkowym"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="nazwa", naglowek="Jednostka"),
                KolumnaWyniku(nazwa="kraj", naglowek="Kraj"),
                KolumnaWyniku(nazwa="rok", naglowek="Rok jednostki"),
                KolumnaWyniku(nazwa="wynik", naglowek="Status"),
            ),
            pusto="Nie ma zagranicznych jednostek kontrolowanych w tym roku podatkowym.",
            dodaj="cit.cfc_zapisz",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="cit.cfc_cofnij",
                    z_wiersza=(("cfc_id", "id"),),
                    blokada=_brak_blokady,
                ),
            ),
        ),
        ekran="/cit/cfc",
        dzien=_dzien_listy,
        dostepnosc=dostepnosc_spolki,
    ),
    Operacja(
        klucz="cit.cfc_zapisz",
        nazwa="Dodaj zagraniczną jednostkę kontrolowaną",
        opis="Jednostka z państwa z danymi z art. 24a. Program liczy, czy jest kontrolowana, i zapisuje wpis w dzienniku",
        skutek=Skutek.ZAPIS,
        polecenie=DodajCfc,
        wykonaj=_zapisz,
        pola=(
            PoleWejscia(nazwa="nazwa", etykieta="Nazwa jednostki"),
            PoleWejscia(nazwa="kraj", etykieta="Kraj siedziby albo zarządu"),
            PoleWejscia(nazwa="rok_od", etykieta="Pierwszy dzień roku jednostki"),
            PoleWejscia(nazwa="rok_do", etykieta="Ostatni dzień roku jednostki"),
            PoleWejscia(nazwa="panstwo", etykieta="Państwo jednostki", nazwy=_NAZWY_PANSTWA),
            PoleWejscia(nazwa="udzial", etykieta="Udział w kapitale, głosach albo zysku, od 0 do 1"),
            PoleWejscia(nazwa="kontrola_faktyczna", etykieta="Kontrola faktyczna nad jednostką"),
            PoleWejscia(nazwa="przychody", etykieta="Przychody jednostki w złotych"),
            PoleWejscia(nazwa="przychody_pasywne", etykieta="Przychody pasywne w złotych"),
            PoleWejscia(nazwa="podatek_zaplacony", etykieta="Podatek faktycznie zapłacony w złotych"),
            PoleWejscia(
                nazwa="podatek_polski_hipotetyczny",
                etykieta="Podatek, gdyby płaciła polski CIT, w złotych",
            ),
            PoleWejscia(nazwa="aktywa", etykieta="Wartość bilansowa aktywów w złotych"),
            PoleWejscia(nazwa="aktywa_pasywne", etykieta="Aktywa pasywne w złotych"),
            PoleWejscia(nazwa="aktywa_do_proporcji", etykieta="Aktywa pasywne do proporcji w złotych"),
            PoleWejscia(nazwa="dochod", etykieta="Dochód jednostki w złotych"),
            PoleWejscia(nazwa="koszty_zatrudnienia", etykieta="Roczne koszty zatrudnienia w złotych"),
            PoleWejscia(nazwa="umorzenie", etykieta="Zakumulowane odpisy amortyzacyjne w złotych"),
            PoleWejscia(
                nazwa="przychody_od_niepowiazanych_w_panstwie",
                etykieta="Przychody od podmiotów niepowiązanych w tym państwie, w złotych",
            ),
            PoleWejscia(nazwa="istotna_dzialalnosc_ue", etykieta="Istotna rzeczywista działalność w UE albo EOG"),
            PoleWejscia(nazwa="udzial_w_zysku", etykieta="Prawo do uczestnictwa w zysku, od 0 do 1"),
            PoleWejscia(nazwa="dni_kontroli", etykieta="Dni kontroli w roku jednostki"),
            PoleWejscia(nazwa="dni_roku", etykieta="Dni roku jednostki"),
            PoleWejscia(nazwa="liczba_podatnikow", etykieta="Liczba polskich podatników razem ze spółką"),
            PoleWejscia(nazwa="udzial_wykazany", etykieta="Udział wykazany w zeznaniu"),
            PoleWejscia(
                nazwa="udzial_dowiedziony",
                etykieta="Udział dowiedziony, od 0 do 1 (jeśli jest)",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="dywidenda", etykieta="Dywidenda otrzymana od jednostki w złotych"),
            PoleWejscia(nazwa="dochod_ze_zbycia", etykieta="Dochód ze zbycia udziałów w złotych"),
            PoleWejscia(nazwa="podatek_zagraniczny", etykieta="Podatek zagraniczny w złotych"),
            PoleWejscia(
                nazwa="podatek_jednostki_zaleznej",
                etykieta="Podatek zapłacony przez jednostkę zależną w złotych",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE_WPISU,
        cofa_operacja=_COFA_DODANIE,
        ekran="/cit/cfc",
        dzien=_dzien_zapisu,
        dostepnosc=dostepnosc_spolki,
    ),
    # Bez `dostepnosc`: polecenie niesie tylko numer jednostki, a jej rok trzeba odczytać z bazy, więc dnia nie ma skąd wziąć.
    # Wiersz z odsyłaczem stoi na liście `cit.cfc`, która w JDG nie jest w menu.
    Operacja(
        klucz="cit.cfc_cofnij",
        nazwa="Cofnij jednostkę kontrolowaną",
        opis="Cofnięcie zostawia wpis w dzienniku i zdejmuje jednostkę z listy",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijCfc,
        wykonaj=usluga.cofnij_cfc,
        pola=(
            PoleWejscia(nazwa="cfc_id", etykieta="Numer jednostki"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="",
    ),
    Operacja(
        klucz="cit.cfc_termin_rejestrow",
        nazwa="Termin rejestru jednostek zagranicznych",
        opis="Dzień, do którego trzeba pokazać rejestr po żądaniu urzędu",
        skutek=Skutek.ODCZYT,
        polecenie=DaneTerminuRejestrowCfc,
        wykonaj=_termin_rejestrow,
        pola=(PoleWejscia(nazwa="otrzymano", etykieta="Dzień otrzymania żądania"),),
        wynik=WynikKarta(zdanie=_zdanie_terminu),
        dzien=_dzien_terminu,
        dostepnosc=dostepnosc_spolki,
    ),
)
