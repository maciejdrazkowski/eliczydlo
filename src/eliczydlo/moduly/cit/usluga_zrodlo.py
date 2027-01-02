"""Usługa podatku u źródła: wypłata z zapisem podatku, storno, lista wypłat roku i zobowiązanie za miesiąc poboru."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit import baza_zrodlo, usluga_rezydencja
from eliczydlo.moduly.cit.dane_zrodlo import (
    RODZAJ_OPINIA,
    RODZAJ_OSWIADCZENIE_PLATNIKA,
    RODZAJ_WCZESNIEJ,
    TYTULY_Z_PROGIEM,
    CofnietaWyplata,
    DaneWyplatyZrodlo,
    ListaWyplat,
    PozycjaWyplaty,
    StornujWyplate,
    WyplacZrodlo,
    WyplatyZrodla,
    ZapisanaWyplata,
)
from eliczydlo.moduly.cit.podstawy import OD_ROKU_PODATKOWEGO
from eliczydlo.moduly.cit.reguly_zrodlo import WYBOR_PODATEK_U_ZRODLA
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy
from eliczydlo.moduly.ordynacja.dane_decyzja import Zobowiazanie67a
from eliczydlo.moduly.ordynacja.dane_zaliczenie import WplataNaDlug
from eliczydlo.moduly.ordynacja.usluga import decyzje_ulgi, objete_decyzja
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import stan_dlugu
from eliczydlo.moduly.rdzen import baza_zapisy, usluga_kontrahent, usluga_kurs, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajWplaty, RodzajZapisu, Wplata
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KLUCZ_ZOBOWIAZANIA = "cit.zrodlo_wplata"
ENCJA_ZOBOWIAZANIA = "cit_wyplata_zrodlo"
_TABELA = "cit_wyplata_zrodlo"
# Wpis sumy sprzed programu idzie przez `kwota_wpisana`, a dziennik pokazuje go pod tą samą operacją co wypłatę.
_OP_WCZESNIEJ = "cit.wyplata_zrodlo_dodaj"


def suma_wyplat(k: Kontekst, kontrahent_id: int, okres: Okres) -> Decimal:
    """Wypłaty tego odbiorcy z tytułami z progiem w roku podatkowym, razem z kwotą sprzed programu.

    Próg z art. 26 ust. 2e liczy się w roku podatkowym płatnika, który nie zawsze jest rokiem kalendarzowym,
    więc usługa przyjmuje okres, a nie numer roku. Wypłaty cofnięte do sumy nie wchodzą.
    """
    program = sum(
        (
            z_groszy(wiersz.kwota_gr)
            for wiersz in baza_zrodlo.w_okresie(k.conn, okres)
            if not wiersz.cofnieta and wiersz.kontrahent_id == kontrahent_id and wiersz.tytul in TYTULY_Z_PROGIEM
        ),
        Decimal(0),
    )
    poza = usluga_zapisy.kwota_wpisana(k, RODZAJ_WCZESNIEJ, str(kontrahent_id), okres)
    return program if poza is None else program + poza


def _przelicz(k: Kontekst, p: WyplacZrodlo) -> tuple[Decimal, Decimal, Decimal]:
    """Kwota w złotych z groszami, kurs i kwota w walucie. Kurs z ostatniego dnia roboczego przed wypłatą, art. 26 ust. 2k."""
    if p.waluta == "PLN":
        return z_groszy(na_grosze(p.kwota)), Decimal(1), p.kwota
    dzien_kursu = date.fromordinal(p.dzien.toordinal() - 1)
    kurs = usluga_kurs.kurs_nbp(k, p.waluta, dzien_kursu).kurs
    return z_groszy(na_grosze(p.kwota * kurs)), kurs, p.kwota


def _wymaga_sumy_wczesniejszej(k: Kontekst, p: WyplacZrodlo, okres: Okres) -> bool:
    """Suma sprzed programu jest potrzebna, gdy rok zaczął się przed ewidencją albo przed pierwszą wypłatą w programie."""
    if p.tytul not in TYTULY_Z_PROGIEM:
        return False
    pierwsza = baza_zrodlo.najwczesniejsza_wyplata(k.conn)
    granica = p.dzien if pierwsza is None else pierwsza
    return okres.od < OD_ROKU_PODATKOWEGO or okres.od < granica


def _wazna(k: Kontekst, rodzaj: str, kontrahent_id: int, dzien: date) -> bool:
    """Opinia albo oświadczenie przypisane do odbiorcy, w kodzie jest jego id, obowiązujące w dniu wypłaty."""
    return any(
        wpis.rodzaj == rodzaj
        and wpis.kod == str(kontrahent_id)
        and wpis.od <= dzien
        and (wpis.do is None or dzien <= wpis.do)
        for wpis in baza_zapisy.oswiadczenia_czynne(k.conn)
    )


def _miesiace_roku(okres: Okres) -> int:
    """Liczba rozpoczętych miesięcy roku podatkowego, art. 26 ust. 2i. Rok od marca ma 10 miesięcy."""
    return (okres.do.year - okres.od.year) * 12 + okres.do.month - okres.od.month + 1


def zapisz_wyplate(k: Kontekst, p: WyplacZrodlo) -> ZapisanaWyplata:
    """Liczy podatek od wypłaty i zapisuje ją razem z obliczeniem w jednej transakcji."""
    if p.kwota <= 0:
        raise Odmowa(
            kod="cit.zrodlo_kwota_zero",
            komunikat="Kwota wypłaty musi być większa od zera.",
            co_dalej="Popraw kwotę.",
            pole="kwota",
        )
    kontrahent = usluga_kontrahent.kontrahent(k, p.kontrahent_id)
    okres = rok_podatkowy(k, p.dzien)
    kwota_zl, kurs, kwota_wal = _przelicz(k, p)
    rekord = usluga_rezydencja.rekord_kontrahenta(k, kontrahent.id, p.dzien)
    kraj = kontrahent.kraj if rekord is None else rekord.kraj

    zapisana = usluga_zapisy.kwota_wpisana(k, RODZAJ_WCZESNIEJ, str(kontrahent.id), okres)
    wymaga = zapisana is None and _wymaga_sumy_wczesniejszej(k, p, okres)
    if wymaga and p.wyplacono_poza_programem is None:
        raise Odmowa(
            kod="cit.zrodlo_brak_sumy_wczesniejszej",
            komunikat="Program nie zna wypłat dla tego odbiorcy z początku roku.",
            co_dalej="Wpisz ich sumę, także 0.",
            pole="wyplacono_poza_programem",
        )
    poza = p.wyplacono_poza_programem if wymaga else None
    wyplacono_wczesniej = suma_wyplat(k, kontrahent.id, okres)
    if poza is not None:
        wyplacono_wczesniej += poza

    dane = DaneWyplatyZrodlo(
        tytul=p.tytul,
        kwota=kwota_zl,
        odbiorca_nierezydent=kraj != "PL",
        powiazany=kontrahent.powiazany,
        wyplacono_wczesniej=wyplacono_wczesniej,
        rozpoczete_miesiace_roku=_miesiace_roku(okres),
        preferencja=p.preferencja,
        stawka_umowna=p.stawka_umowna,
        dzien_certyfikatu=None if rekord is None else rekord.certyfikat_od,
        certyfikat_wazny_do=None if rekord is None else rekord.certyfikat_do,
        zmiana_siedziby_od=None if rekord is None else rekord.zmiana_siedziby_od,
        opinia_wazna=_wazna(k, RODZAJ_OPINIA, kontrahent.id, p.dzien),
        oswiadczenie_platnika=_wazna(k, RODZAJ_OSWIADCZENIE_PLATNIKA, kontrahent.id, p.dzien),
    )
    obliczenie = policz(
        WYBOR_PODATEK_U_ZRODLA,
        dane,
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    termin = obliczenie.termin(KLUCZ_ZOBOWIAZANIA)
    if termin is None:
        raise ValueError("Reguła podatku u źródła nie ustaliła terminu wpłaty. To błąd programu.")
    podatek = obliczenie.kwota("podatek").wartosc
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        if poza is not None:
            usluga_zapisy.wpisz_kwote(k, RODZAJ_WCZESNIEJ, str(kontrahent.id), okres, poza, _OP_WCZESNIEJ)
        obliczenie_id = zapisz_obliczenie(
            k.conn, obliczenie, rodzaj=WYBOR_PODATEK_U_ZRODLA.klucz, okres=Okres(p.dzien, p.dzien), teraz=teraz
        )
        naglowek: dict[str, int | str | None] = {
            "kontrahent_id": kontrahent.id,
            "tytul": p.tytul.value,
            "dzien": p.dzien.isoformat(),
            "kwota_gr": na_grosze(kwota_zl),
            "podstawa_gr": na_grosze(obliczenie.kwota("podstawa").wartosc),
            "waluta": p.waluta,
            "kwota_wal": str(kwota_wal),
            "kurs": str(kurs),
            "w_tym_nadwyzka_gr": na_grosze(obliczenie.kwota("nadwyzka").wartosc),
            "podatek_gr": na_grosze(podatek),
            "preferencja": p.preferencja.value,
            "stawka_umowna": None if p.stawka_umowna is None else str(p.stawka_umowna),
            "obliczenie_id": obliczenie_id,
            "rodzaj_zapisu": "pierwotny",
            "koryguje_id": None,
            "powod_korekty": None,
        }
        wyplata_id = baza_zrodlo.dodaj_wyplate(k.conn, naglowek, teraz)
        dziennik.zapisz(k, "cit.wyplata_zrodlo_dodaj", _TABELA, wyplata_id, None, p)
    return ZapisanaWyplata(
        id=wyplata_id,
        podstawa=obliczenie.kwota("podstawa").wartosc,
        podatek=podatek,
        do_wyplaty=obliczenie.kwota("do_wyplaty").wartosc,
        termin=termin.dzien,
    )


def wyplac(k: Kontekst, p: WyplacZrodlo) -> int:
    return zapisz_wyplate(k, p).id


def stornuj_wyplate(k: Kontekst, wyplata_id: int, powod: str) -> CofnietaWyplata:
    """Cofa wypłatę osobnym wierszem. Wypłata zostaje, a suma odbiorcy w roku przelicza się bez niej."""
    if not powod.strip():
        raise Odmowa(
            kod="cit.wyplata_bez_powodu",
            komunikat="Cofnięcie wypłaty wymaga powodu.",
            co_dalej="Wpisz powód cofnięcia.",
            pole="powod",
        )
    wiersz = baza_zrodlo.wczytaj(k.conn, wyplata_id)
    if wiersz is None:
        raise Odmowa(
            kod="cit.wyplata_brak",
            komunikat="Nie ma takiej wypłaty.",
            co_dalej="Wybierz wypłatę z listy.",
            pole="wyplata_id",
        )
    if wiersz.cofnieta:
        raise Odmowa(
            kod="cit.wyplata_cofnieta",
            komunikat="Ta wypłata jest już cofnięta.",
            co_dalej="Wybierz czynną wypłatę.",
            pole="wyplata_id",
        )
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        cofniecie_id = baza_zrodlo.stornuj_wyplate(k.conn, wyplata_id, powod, teraz)
        dziennik.zapisz(
            k, "cit.wyplata_zrodlo_storno", _TABELA, cofniecie_id, None, StornujWyplate(wyplata_id, powod)
        )
    return CofnietaWyplata(wyplata_id=wyplata_id, cofniecie_id=cofniecie_id)


def wyplaty_roku(k: Kontekst, p: WyplatyZrodla) -> ListaWyplat:
    wiersze = tuple(
        PozycjaWyplaty(
            id=wiersz.id,
            kontrahent_id=wiersz.kontrahent_id,
            tytul=wiersz.tytul,
            dzien=wiersz.dzien,
            kwota=z_groszy(wiersz.kwota_gr),
            podatek=z_groszy(wiersz.podatek_gr),
        )
        for wiersz in baza_zrodlo.w_okresie(k.conn, Okres.rok(p.rok))
        if not wiersz.cofnieta
    )
    return ListaWyplat(wiersze=wiersze, uwagi=())


def _wplaty_miesiaca(k: Kontekst, rok: int, miesiac: int) -> tuple[Wplata, ...]:
    # Storno i wpłata, którą storno cofnął, nie liczą się do długu.
    wiersze = usluga_zapisy.wplaty(k, RodzajWplaty.CIT_ZRODLO.value, rok)
    stornujace = {wiersz.koryguje_id for wiersz in wiersze if wiersz.rodzaj_zapisu is RodzajZapisu.STORNO}
    klucz = f"{rok:04d}-{miesiac:02d}"
    return tuple(
        wiersz
        for wiersz in wiersze
        if wiersz.okres == klucz and wiersz.rodzaj_zapisu is not RodzajZapisu.STORNO and wiersz.id not in stornujace
    )


def _zalatwiono(k: Kontekst, kwota: Decimal, termin: date, wplaty: tuple[Wplata, ...]) -> date | None:
    # Dzień pierwszej wpłaty, po której nic nie zostaje do zapłaty. Gdy zostaje, sprawa nie jest załatwiona.
    for dzien in sorted({wplata.data for wplata in wplaty}):
        do_dnia = tuple(
            WplataNaDlug(dzien=wplata.data, kwota=wplata.kwota) for wplata in wplaty if wplata.data <= dzien
        )
        if stan_dlugu(k, kwota, termin, do_dnia, dzien).pozostalo == 0:
            return dzien
    return None


def _stan_miesiaca(
    k: Kontekst, rok: int, miesiac: int, kwota: Decimal, termin: date, wplaty: tuple[Wplata, ...]
) -> tuple[Decimal | None, date | None, OpisOdmowy | None]:
    """Zostało do zapłaty, dzień załatwienia i powód braku kwoty dla miesiąca poboru.

    Część podatku objęta decyzją o ratach albo odroczeniu nie jest długiem w `stan_dlugu`, bo raty pokazuje `zobowiazania_rat`.
    """
    okres = Okres.miesiac(rok, miesiac)
    try:
        objete = objete_decyzja(k, Zobowiazanie67a.CIT_ZRODLO, okres)
    except Odmowa as blad:
        # Bez podziału raty nie wiadomo, która część podatku jest w decyzji, więc nie wiadomo, co zostało.
        return None, None, blad.opis()
    dlug = max(Decimal(0), kwota - objete)
    if dlug == 0:
        # Decyzja obejmuje cały podatek, więc załatwia go dzień wydania, a wpłaty nie zmieniają już zostało.
        ulgi = decyzje_ulgi(k, Zobowiazanie67a.CIT_ZRODLO, okres)
        return Decimal(0), (ulgi[0].wydano if ulgi else None), None
    zostalo = stan_dlugu(
        k,
        dlug,
        termin,
        tuple(WplataNaDlug(dzien=wplata.data, kwota=wplata.kwota) for wplata in wplaty),
        k.zegar.dzis(),
    ).pozostalo
    return zostalo, _zalatwiono(k, dlug, termin, wplaty), None


def zobowiazania_zrodlo(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Jeden wiersz `cit.zrodlo_wplata` na miesiąc poboru: kwota to podatek miesiąca, termin 7. dzień następnego miesiąca.

    Część objęta decyzją o ratach albo odroczeniu zmniejsza dług, a gdy decyzja obejmuje całość, sprawa jest załatwiona.
    """
    czynne = baza_zrodlo.czynne(k.conn)
    miesiace = sorted({(wiersz.dzien.year, wiersz.dzien.month) for wiersz in czynne})
    wynik: list[Zobowiazanie] = []
    for rok, miesiac in miesiace:
        termin = k.przepisy.termin(KLUCZ_ZOBOWIAZANIA, date(rok, miesiac, 1))
        if not okres.od <= termin.dzien <= okres.do:
            continue
        kwota = z_groszy(
            sum(
                (wiersz.podatek_gr for wiersz in czynne if (wiersz.dzien.year, wiersz.dzien.month) == (rok, miesiac)),
                0,
            )
        )
        if kwota == 0:
            continue
        wplaty = _wplaty_miesiaca(k, rok, miesiac)
        zostalo, zalatwiono, powod = _stan_miesiaca(k, rok, miesiac, kwota, termin.dzien, wplaty)
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZOBOWIAZANIA,
                nazwa=f"Podatek u źródła za {miesiac:02d}.{rok}",
                kwota=kwota,
                termin=termin,
                encja=ENCJA_ZOBOWIAZANIA,
                encja_id=f"{rok:04d}-{miesiac:02d}",
                zostalo=zostalo,
                zalatwiono=zalatwiono,
                powod_braku_kwoty=powod,
            )
        )
    return tuple(wynik)
