"""Rozliczenie ulg roku: liczenie ulg z resztami i doliczeń, zapis odliczeń oraz cofnięcie rozliczenia roku."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_DOWN, Decimal

from eliczydlo.moduly.pit import baza, usluga_ulgi, usluga_ulgi_firmy
from eliczydlo.moduly.pit.dane_rozliczenie_ulg import (
    CofnijRozliczenieUlg,
    CzescDoliczenia,
    KwotaUlgi,
    LiczenieUlgi,
    PytanieDoliczen,
    PytanieUlgi,
    RozliczenieUlg,
)
from eliczydlo.moduly.pit.dane_ulgi import ResztaUlgi, Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    DaneAsi,
    DaneDoliczeniaTermo,
    DaneDoliczeniaZabytki,
    DaneEkspansja,
    DanePrototyp,
    DaneRobotyzacja,
    DaneSponsoring,
    DaneTerminal,
    DaneTermo,
    DaneWot,
    DaneWzrostu,
    DaneZabytki,
    DaneZbyciaAsi,
    DaneZbyciaRobota,
    KwotyDoliczeniaTermo,
    KwotyZwrotuZabytku,
    OdliczonoWRoku,
    PodatnikUlgi,
    RodzajUlgi,
    RodzajZgloszenia,
    ResztaUlgiZLat,
    TytulTerminala,
    WczesniejszeUlgi,
    Wielkosc,
    WydatekTermo,
    ZapisaneZgloszenie,
    Zgloszenie,
    ZgloszenieAsi,
    ZgloszenieDoliczeniaTermo,
    ZgloszenieDoliczeniaZabytki,
    ZgloszenieEkspansja,
    ZgloszeniePrototyp,
    ZgloszenieRobotyzacja,
    ZgloszenieSponsoring,
    ZgloszenieTerminal,
    ZgloszenieTermo,
    ZgloszenieWot,
    ZgloszenieWzrostu,
    ZgloszenieZabytki,
    ZgloszenieZbyciaAsi,
    ZgloszenieZbyciaRobota,
    typ_tresci,
    ulga_kwoty,
)
from eliczydlo.moduly.pit.reguly_ulgi_asi_terminal import DOLICZENIE_ASI, ULGA_ASI, ULGA_TERMINAL
from eliczydlo.moduly.pit.reguly_ulgi_domy import (
    DOLICZENIE_TERMOMODERNIZACJA,
    DOLICZENIE_ZABYTKI,
    ULGA_TERMOMODERNIZACJA,
    ULGA_ZABYTKI,
)
from eliczydlo.moduly.pit.reguly_ulgi_firmy import ULGA_PROTOTYP
from eliczydlo.moduly.pit.reguly_ulgi_przychody import (
    DOLICZENIE_ZWIEKSZENIE_PRZYCHODOW,
    ULGA_SPONSORING,
    ULGA_ZWIEKSZENIE_PRZYCHODOW,
)
from eliczydlo.moduly.pit.reguly_ulgi_wot_roboty import DOLICZENIE_ROBOTYZACJA, ULGA_ROBOTYZACJA, ULGA_WOT
from eliczydlo.silnik.kodek import z_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.wybor import Wybor

# Odmowy rozliczenia, każda jako trójka kod, komunikat, co dalej.
_DOCHOD_UJEMNY = (
    "pit.ulga_dochod_ujemny",
    "Dochód do ulgi nie może być ujemny.",
    "Przy stracie podaj 0.",
)
_UZYTA_POZNIEJ = (
    "pit.ulga_uzyta_pozniej",
    "Reszta tej ulgi jest już w późniejszym zeznaniu.",
    "Najpierw cofnij rozliczenie ulg z późniejszego roku.",
)
_ZMIANA_UDZIALU = (
    "pit.ulga_zmiana_udzialu",
    "W tym roku zmienił się udział w spółce.",
    "Wpisz udział, którym liczyć koszty. Gdy wpisujesz już swoją część, podaj 1/1.",
)
_BRAK_ZAKONCZENIA = (
    "pit.termo_brak_zakonczenia",
    "Minęły 3 lata na zakończenie termomodernizacji.",
    "Wpisz dzień zakończenia albo zaznacz, że prace trwają.",
)

KODY_ODMOW: tuple[str, ...] = (
    "pit.ulga_dochod_ujemny",
    "pit.ulga_uzyta_pozniej",
    "pit.ulga_zmiana_udzialu",
    "pit.ekspansja_brak_wzrostu",
    "pit.termo_brak_zakonczenia",
)

# Warunek wzrostu obowiązuje od 2026 r. Okres, który skończył się wcześniej, wchodzi bez sprawdzenia.
_OD_ROKU_WZROSTU = 2026
# Koszty zwiększenia przychodów są od 2026 r. Od 2027 r. zostają same reszty (art. 6 ust. 1 DU/2026/1541).
_OSTATNI_ROK_KOSZTOW_EKSPANSJI = 2026
_POWOD_PONOWNEGO_ROZLICZENIA = "ponowne rozliczenie roku"
_ZERO = Decimal(0)
_GROSZ = Decimal("0.01")
# Ulgi, które mają kwoty w `ulga_kwota`. Sponsoring nie ma reszty ani doliczenia, więc go tu nie ma.
_ULGI_FIRMY: tuple[Ulga, ...] = tuple(u for u in (ulga_kwoty(r) for r in RodzajUlgi) if u is not None)


def _brak_wzrostu(rok_powstania: int) -> tuple[str, str, str]:
    return (
        "pit.ekspansja_brak_wzrostu",
        f"Trzeba sprawdzić wzrost przychodów po uldze z {rok_powstania} roku.",
        "Wpisz przychody ze sprzedaży produktów.",
    )


def _dochod(kwota: Decimal, pole: str) -> Decimal:
    # Odliczenie nie może przekroczyć dochodu, więc ułamek grosza obcina się w dół.
    if kwota < 0:
        raise Odmowa(*_DOCHOD_UJEMNY, pole=pole)
    return kwota.quantize(_GROSZ, rounding=ROUND_DOWN)


def _policz[D](k: Kontekst, rok: int, podatnik: PodatnikUlgi, wybor: Wybor[D], dane: D) -> Obliczenie:
    return policz(wybor, dane, cechy=podatnik.cechy, na_dzien=date(rok, 12, 31), przepisy=k.przepisy)


def _udzial(podatnik: PodatnikUlgi, licznik: int | None, mianownik: int | None) -> tuple[int, int]:
    # Udział ze zgłoszenia został sprawdzony przy zapisie, więc tu zostaje tylko pusty udział, który bierze się z roku.
    if licznik is None or mianownik is None:
        if licznik is not None or mianownik is not None:
            raise ValueError("Udział ma oba pola albo żadnego; zapis zgłoszenia tego nie przepuszcza.")
        if len(set(podatnik.udzialy)) != 1:
            raise Odmowa(*_ZMIANA_UDZIALU, pole="udzial_licznik")
        return podatnik.udzialy[0]
    return licznik, mianownik


def _lata_zakonczenia(k: Kontekst, rok: int) -> int:
    # Liczba lat na zakończenie przedsięwzięcia jest w przepisie, tak jak w `usluga_ulgi_firmy.stan_termo`.
    return int(k.przepisy.wartosc("pit.termo_lata_zakonczenia", date(rok, 12, 31)).wartosc)


def _stan_przedsiewziecia(
    k: Kontekst, rok_liczenia: int, rok: int, podatnik: PodatnikUlgi
) -> usluga_ulgi_firmy.StanTermo:
    # Brak odpowiedzi po terminie to odmowa, bo bez niej nie wiadomo, czy ulga się należy.
    stan = usluga_ulgi_firmy.stan_termo(k, date(rok_liczenia, 12, 31), rok, podatnik.osoba_id)
    if stan is usluga_ulgi_firmy.StanTermo.BRAK_ODPOWIEDZI:
        raise Odmowa(*_BRAK_ZAKONCZENIA, pole="rok")
    return stan


def _pusty(rodzaj: RodzajUlgi, rok: int) -> Zgloszenie:
    # Bez zgłoszenia bieżące kwoty są zerem, a reszty z lat wcześniejszych dalej dostają limit i regułę.
    match rodzaj:
        case RodzajUlgi.PROTOTYP:
            return ZgloszeniePrototyp(
                rok=rok,
                wspolnik_id=None,
                koszty_produkcji=_ZERO,
                koszty_wprowadzenia=_ZERO,
                zwrocone_lub_odliczone=_ZERO,
                w_dochodzie_zwolnionym=_ZERO,
                produkt_z_prac_br=False,
                udzial_licznik=None,
                udzial_mianownik=None,
            )
        case RodzajUlgi.TERMOMODERNIZACJA:
            return ZgloszenieTermo(rok=rok, wspolnik_id=None, wczesniejsze=WczesniejszeUlgi.NIE_BYLO, pozycje=())
        case RodzajUlgi.ZABYTKI:
            return ZgloszenieZabytki(rok=rok, wspolnik_id=None, dzien_zlozenia_zeznania=date(rok, 12, 31), pozycje=())
        case RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW:
            return ZgloszenieEkspansja(
                rok=rok,
                wspolnik_id=None,
                koszty=_ZERO,
                zwrocone_lub_odliczone=_ZERO,
                w_dochodzie_zwolnionym=_ZERO,
                udzial_licznik=None,
                udzial_mianownik=None,
            )
        case RodzajUlgi.TERMINAL:
            # Początek ustawiony na 1 stycznia, bo reguła go wymaga, a zero wydatków daje zero ulgi.
            return ZgloszenieTerminal(
                rok=rok,
                wspolnik_id=None,
                tytul=TytulTerminala.ROZPOCZECIE,
                wydatki=_ZERO,
                dzien_poczatku=date(rok, 1, 1),
                zwolniony_z_kasy=False,
                terminal_w_12_miesiacach=False,
                maly_podatnik=False,
                rozliczenie_vat=None,
                okresy_zwrotu=None,
                udzial_licznik=None,
                udzial_mianownik=None,
            )
        case RodzajUlgi.WOT:
            return ZgloszenieWot(
                rok=rok,
                wspolnik_id=None,
                wielkosc=Wielkosc.INNA,
                pozycje=(),
                udzial_licznik=None,
                udzial_mianownik=None,
            )
        case RodzajUlgi.ROBOTYZACJA:
            return ZgloszenieRobotyzacja(
                rok=rok,
                wspolnik_id=None,
                koszty=_ZERO,
                koszty_wylaczone=_ZERO,
                zwrocone_lub_odliczone=_ZERO,
                w_dochodzie_zwolnionym=_ZERO,
                udzial_licznik=None,
                udzial_mianownik=None,
            )
        case _:
            # Sponsoring i ASI nie mają reszt, więc `liczenie_ulgi` nie pyta o zgłoszenie pusty.
            raise ValueError(f"Ulga {rodzaj.value} nie ma zgłoszenia pustego.")


def _pozycje_termo(
    k: Kontekst, rok: int, podatnik: PodatnikUlgi, pozycje: tuple[WydatekTermo, ...]
) -> tuple[WydatekTermo, ...]:
    # Przedsięwzięcie po terminie nie daje ulgi, więc jego wydatki nie wchodzą do rachunku. Kolejność od najstarszego.
    wynik: list[WydatekTermo] = []
    for pozycja in sorted(pozycje, key=lambda p: p.koniec_roku_pierwszego_wydatku):
        stan = _stan_przedsiewziecia(k, pozycja.koniec_roku_pierwszego_wydatku.year, rok, podatnik)
        if stan is not usluga_ulgi_firmy.StanTermo.PO_TERMINIE:
            wynik.append(pozycja)
    return tuple(wynik)


def _warunek_spelniony(ob: Obliczenie) -> bool:
    wartosc = ob.ustalenie("warunek_spelniony").wartosc
    if not isinstance(wartosc, bool):
        raise ValueError("Reguła wzrostu nie podaje warunku jako prawdy albo fałszu.")
    return wartosc


def _warunek_wzrostu(k: Kontekst, rok_powstania: int, podatnik: PodatnikUlgi) -> bool:
    # Prawda, gdy reszta zostaje: warunek wzrostu spełniony albo jego okres skończył się przed 2026 r.
    if rok_powstania + 1 < _OD_ROKU_WZROSTU:
        return True
    wiersz = baza.czynne_zgloszenie(
        k.conn, RodzajZgloszenia.DOLICZENIE.value, Ulga.ZWIEKSZENIE_PRZYCHODOW.value, rok_powstania + 1,
        podatnik.osoba_id,
    )
    if wiersz is None:
        raise Odmowa(*_brak_wzrostu(rok_powstania), pole="rok")
    return _warunek_spelniony(_doliczenie_wzrostu(k, wiersz, podatnik))


def _reszty(k: Kontekst, rodzaj: RodzajUlgi, rok: int, podatnik: PodatnikUlgi) -> tuple[ResztaUlgi, ...]:
    # Reszty bierze się z kwot sprzed roku. Sponsoring i ASI nie mają reszty.
    ulga = ulga_kwoty(rodzaj)
    if ulga is None or rodzaj is RodzajUlgi.ASI:
        return ()
    wynik: list[ResztaUlgi] = []
    for reszta in usluga_ulgi.reszty_ulgi(k, ulga, rok, podatnik.osoba_id):
        if reszta.reszta <= 0:
            continue
        if rodzaj is RodzajUlgi.TERMOMODERNIZACJA:
            if _stan_przedsiewziecia(k, reszta.rok_liczenia, rok, podatnik) is usluga_ulgi_firmy.StanTermo.PO_TERMINIE:
                continue
        if rodzaj is RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW and not _warunek_wzrostu(k, reszta.rok_powstania, podatnik):
            continue
        wynik.append(reszta)
    return tuple(wynik)


def _kwota_opcjonalna(ob: Obliczenie, klucz: str) -> Decimal | None:
    for kwota in ob.kwoty:
        if kwota.klucz == klucz:
            return kwota.wartosc
    return None


def _odliczenia_przed(k: Kontekst, kwoty: tuple[baza.KwotaUlgi, ...], rok: int) -> tuple[OdliczonoWRoku, ...]:
    # Odliczenia z lat przed rokiem, zsumowane po roku odliczenia.
    suma: dict[int, int] = {}
    for kwota in kwoty:
        for rok_odliczenia, gr in baza.odliczenia_kwoty_przed(k.conn, kwota.id, rok):
            suma[rok_odliczenia] = suma.get(rok_odliczenia, 0) + gr
    return tuple(OdliczonoWRoku(rok=rok_odliczenia, kwota=z_groszy(gr)) for rok_odliczenia, gr in sorted(suma.items()))


def _suma(odliczenia: tuple[OdliczonoWRoku, ...]) -> Decimal:
    return sum((o.kwota for o in odliczenia), _ZERO)


def _zgloszenia_do_roku(
    k: Kontekst, ulga: Ulga, osoba_id: int | None, rok: int
) -> tuple[baza.WierszZgloszenia, ...] | None:
    # Doliczenia w kolejności lat, bo każdy rok zużywa to, co wcześniejsze lata już doliczyły. None: brak zgłoszenia roku.
    wiersze = baza.czynne_zgloszenia(k.conn, RodzajZgloszenia.DOLICZENIE.value, ulga.value, osoba_id)
    if not any(wiersz.rok == rok for wiersz in wiersze):
        return None
    return tuple(sorted((w for w in wiersze if w.rok <= rok), key=lambda w: w.rok))


def _doliczenie_pozycji(ob: Obliczenie, i: int) -> Decimal:
    # Zwrot w roku daje `doliczenie.{i}`. Po terminie reguła nie ma takiego klucza i dolicza całą `pozostalo.{i}`.
    kwota = _kwota_opcjonalna(ob, f"doliczenie.{i}")
    if kwota is not None:
        return kwota
    return ob.kwota(f"pozostalo.{i}").wartosc


def _doliczenie_termo(k: Kontekst, rok: int, podatnik: PodatnikUlgi) -> Obliczenie | None:
    osoba_id = podatnik.osoba_id
    # Przedsięwzięcie, którego termin mija w tym roku, musi mieć odpowiedź w zgłoszeniu tego roku.
    rok_przedsiewziecia = rok - _lata_zakonczenia(k, rok)
    if baza.czynne_kwoty_ulgi(k.conn, Ulga.TERMOMODERNIZACJA.value, osoba_id, "rok_liczenia", rok_przedsiewziecia):
        _stan_przedsiewziecia(k, rok_przedsiewziecia, rok, podatnik)
    zgloszenia = _zgloszenia_do_roku(k, Ulga.TERMOMODERNIZACJA, osoba_id, rok)
    if zgloszenia is None:
        return None
    wczesniej: dict[date, Decimal] = {}
    for wiersz in zgloszenia:
        z = z_json(ZgloszenieDoliczeniaTermo, wiersz.tresc)
        pozycje: list[KwotyDoliczeniaTermo] = []
        for poz in z.pozycje:
            koniec = poz.koniec_roku_pierwszego_wydatku
            kwoty = baza.czynne_kwoty_ulgi(
                k.conn, Ulga.TERMOMODERNIZACJA.value, osoba_id, "rok_liczenia", koniec.year
            )
            odliczenia = _odliczenia_przed(k, kwoty, wiersz.rok)
            pozycje.append(
                KwotyDoliczeniaTermo(
                    koniec_roku_pierwszego_wydatku=koniec,
                    zwrot_w_roku=poz.zwrot_w_roku,
                    dzien_zakonczenia=poz.dzien_zakonczenia,
                    odliczono=_suma(odliczenia),
                    doliczono_wczesniej=poz.doliczono_poza_programem + wczesniej.get(koniec, _ZERO),
                    odliczenia=odliczenia,
                )
            )
        ob = _policz(k, wiersz.rok, podatnik, DOLICZENIE_TERMOMODERNIZACJA, DaneDoliczeniaTermo(pozycje=tuple(pozycje)))
        if wiersz.rok == rok:
            return ob
        for i, poz in enumerate(z.pozycje):
            klucz = poz.koniec_roku_pierwszego_wydatku
            wczesniej[klucz] = wczesniej.get(klucz, _ZERO) + _doliczenie_pozycji(ob, i)
    return None


def _doliczenie_zabytki(k: Kontekst, rok: int, podatnik: PodatnikUlgi) -> Obliczenie | None:
    osoba_id = podatnik.osoba_id
    zgloszenia = _zgloszenia_do_roku(k, Ulga.ZABYTKI, osoba_id, rok)
    if zgloszenia is None:
        return None
    wczesniej: dict[int, Decimal] = {}
    for wiersz in zgloszenia:
        z = z_json(ZgloszenieDoliczeniaZabytki, wiersz.tresc)
        pozycje: list[KwotyZwrotuZabytku] = []
        for poz in z.pozycje:
            kwoty = baza.czynne_kwoty_ulgi(k.conn, Ulga.ZABYTKI.value, osoba_id, "rok_powstania", poz.rok_odliczenia)
            odliczenia = _odliczenia_przed(k, kwoty, wiersz.rok)
            pozycje.append(
                KwotyZwrotuZabytku(
                    rok_odliczenia=poz.rok_odliczenia,
                    zwrot_wydatkow=poz.zwrot_wydatkow,
                    odliczono=_suma(odliczenia),
                    doliczono_wczesniej=poz.doliczono_poza_programem + wczesniej.get(poz.rok_odliczenia, _ZERO),
                )
            )
        ob = _policz(k, wiersz.rok, podatnik, DOLICZENIE_ZABYTKI, DaneDoliczeniaZabytki(pozycje=tuple(pozycje)))
        if wiersz.rok == rok:
            return ob
        for i, poz in enumerate(z.pozycje):
            wczesniej[poz.rok_odliczenia] = wczesniej.get(poz.rok_odliczenia, _ZERO) + ob.kwota(f"doliczenie.{i}").wartosc
    return None


def _doliczenie_wzrostu(k: Kontekst, wiersz: baza.WierszZgloszenia, podatnik: PodatnikUlgi) -> Obliczenie:
    # Odliczenie z roku poprzedzającego wzrost to to, co wraca, gdy warunek nie jest spełniony.
    z = z_json(ZgloszenieWzrostu, wiersz.tresc)
    odliczono = z_groszy(
        baza.suma_odliczen_ulgi_roku_gr(k.conn, Ulga.ZWIEKSZENIE_PRZYCHODOW.value, wiersz.rok - 1, podatnik.osoba_id)
    )
    dane = DaneWzrostu(
        przychody_bazowe=z.przychody_bazowe,
        przychody_rok_pierwszy=z.przychody_rok_pierwszy,
        przychody_rok_drugi=z.przychody_rok_drugi,
        nowe_produkty_rok_pierwszy=z.nowe_produkty_rok_pierwszy,
        nowe_produkty_rok_drugi=z.nowe_produkty_rok_drugi,
        koniec_roku_bazowego=date(wiersz.rok - 1, 12, 31),
        odliczono=odliczono,
    )
    return _policz(k, wiersz.rok, podatnik, DOLICZENIE_ZWIEKSZENIE_PRZYCHODOW, dane)


def _doliczenie_wzrostu_roku(k: Kontekst, rok: int, podatnik: PodatnikUlgi) -> Obliczenie | None:
    osoba_id = podatnik.osoba_id
    wiersz = baza.czynne_zgloszenie(
        k.conn, RodzajZgloszenia.DOLICZENIE.value, Ulga.ZWIEKSZENIE_PRZYCHODOW.value, rok, osoba_id
    )
    if wiersz is None:
        # Ekspansja z poprzedniego roku z odliczeniem wymaga wzrostu w tym roku, więc brak zgłoszenia to odmowa.
        odliczono = baza.suma_odliczen_ulgi_roku_gr(k.conn, Ulga.ZWIEKSZENIE_PRZYCHODOW.value, rok - 1, osoba_id)
        if rok >= _OD_ROKU_WZROSTU and odliczono > 0:
            raise Odmowa(*_brak_wzrostu(rok - 1), pole="rok")
        return None
    return _doliczenie_wzrostu(k, wiersz, podatnik)


def _doliczenie_zbycia(k: Kontekst, ulga: Ulga, rok: int, podatnik: PodatnikUlgi) -> Obliczenie | None:
    wiersz = baza.czynne_zgloszenie(k.conn, RodzajZgloszenia.DOLICZENIE.value, ulga.value, rok, podatnik.osoba_id)
    if wiersz is None:
        return None
    if ulga is Ulga.ASI:
        z_asi = z_json(ZgloszenieZbyciaAsi, wiersz.tresc)
        return _policz(k, rok, podatnik, DOLICZENIE_ASI, DaneZbyciaAsi(pozycje=z_asi.pozycje))
    z_robota = z_json(ZgloszenieZbyciaRobota, wiersz.tresc)
    return _policz(k, rok, podatnik, DOLICZENIE_ROBOTYZACJA, DaneZbyciaRobota(pozycje=z_robota.pozycje))


def _reszty_zlat(reszty: tuple[ResztaUlgi, ...]) -> tuple[ResztaUlgiZLat, ...]:
    return tuple(ResztaUlgiZLat(koniec_roku_liczenia=date(r.rok_liczenia, 12, 31), kwota=r.reszta) for r in reszty)


def _licz_zgloszenie(
    k: Kontekst,
    rok: int,
    podatnik: PodatnikUlgi,
    z: Zgloszenie,
    dochod: Decimal,
    dochod_z: Decimal,
    reszty: tuple[ResztaUlgiZLat, ...],
) -> tuple[Obliczenie, tuple[int, ...]]:
    # Reguła wynika z typu zgłoszenia. Zwraca obliczenie i rok liczenia każdej kwoty bieżącej, w kolejności `do_zapisu`.
    match z:
        case ZgloszeniePrototyp():
            licznik, mianownik = _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)
            dane_prototyp = DanePrototyp(
                koszty_produkcji=z.koszty_produkcji,
                koszty_wprowadzenia=z.koszty_wprowadzenia,
                zwrocone_lub_odliczone=z.zwrocone_lub_odliczone,
                w_dochodzie_zwolnionym=z.w_dochodzie_zwolnionym,
                produkt_z_prac_br=z.produkt_z_prac_br,
                udzial_licznik=licznik,
                udzial_mianownik=mianownik,
                dochod_dostepny=dochod,
                dochod_z_dzialalnosci=dochod_z,
                reszty=reszty,
            )
            return _policz(k, rok, podatnik, ULGA_PROTOTYP, dane_prototyp), (rok,)
        case ZgloszenieTermo():
            pozycje = _pozycje_termo(k, rok, podatnik, z.pozycje)
            zgloszono = z_groszy(
                baza.suma_kwot_ulgi_przed_gr(k.conn, Ulga.TERMOMODERNIZACJA.value, rok, podatnik.osoba_id)
            )
            dane_termo = DaneTermo(
                pozycje=pozycje,
                zgloszono_wczesniej=zgloszono,
                dochod_dostepny=dochod,
                dochod_z_dzialalnosci=dochod_z,
                reszty=reszty,
            )
            lata = tuple(p.koniec_roku_pierwszego_wydatku.year for p in pozycje)
            return _policz(k, rok, podatnik, ULGA_TERMOMODERNIZACJA, dane_termo), lata
        case ZgloszenieZabytki():
            dane_zabytki = DaneZabytki(
                dzien_zlozenia_zeznania=z.dzien_zlozenia_zeznania,
                pozycje=z.pozycje,
                dochod_dostepny=dochod,
                dochod_z_dzialalnosci=dochod_z,
                reszty=reszty,
            )
            return _policz(k, rok, podatnik, ULGA_ZABYTKI, dane_zabytki), (rok,)
        case ZgloszenieEkspansja():
            licznik, mianownik = _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)
            dane_ekspansja = DaneEkspansja(
                koszty=z.koszty,
                zwrocone_lub_odliczone=z.zwrocone_lub_odliczone,
                w_dochodzie_zwolnionym=z.w_dochodzie_zwolnionym,
                udzial_licznik=licznik,
                udzial_mianownik=mianownik,
                dochod_dostepny=dochod,
                dochod_z_dzialalnosci=dochod_z,
                reszty=reszty,
            )
            lata = (rok,) if rok <= _OSTATNI_ROK_KOSZTOW_EKSPANSJI else ()
            return _policz(k, rok, podatnik, ULGA_ZWIEKSZENIE_PRZYCHODOW, dane_ekspansja), lata
        case ZgloszenieSponsoring():
            licznik, mianownik = _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)
            dane_sponsoring = DaneSponsoring(
                zalozyciel_uczelni=z.zalozyciel_uczelni,
                pozycje=z.pozycje,
                udzial_licznik=licznik,
                udzial_mianownik=mianownik,
                dochod_dostepny=dochod,
                dochod_z_dzialalnosci=dochod_z,
            )
            return _policz(k, rok, podatnik, ULGA_SPONSORING, dane_sponsoring), ()
        case ZgloszenieAsi():
            dane_asi = DaneAsi(pozycje=z.pozycje, dochod_dostepny=dochod)
            return _policz(k, rok, podatnik, ULGA_ASI, dane_asi), (rok,)
        case ZgloszenieTerminal():
            licznik, mianownik = _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)
            dane_terminal = DaneTerminal(
                tytul=z.tytul,
                wydatki=z.wydatki,
                dzien_poczatku=z.dzien_poczatku,
                zwolniony_z_kasy=z.zwolniony_z_kasy,
                terminal_w_12_miesiacach=z.terminal_w_12_miesiacach,
                maly_podatnik=z.maly_podatnik,
                rozliczenie_vat=z.rozliczenie_vat,
                okresy_zwrotu=z.okresy_zwrotu,
                udzial_licznik=licznik,
                udzial_mianownik=mianownik,
                dochod_dostepny=dochod,
                dochod_z_dzialalnosci=dochod_z,
                reszty=reszty,
            )
            return _policz(k, rok, podatnik, ULGA_TERMINAL, dane_terminal), (rok,)
        case ZgloszenieWot():
            licznik, mianownik = _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)
            dane_wot = DaneWot(
                wielkosc=z.wielkosc,
                pozycje=z.pozycje,
                udzial_licznik=licznik,
                udzial_mianownik=mianownik,
                dochod_dostepny=dochod,
                dochod_z_dzialalnosci=dochod_z,
                reszty=reszty,
            )
            return _policz(k, rok, podatnik, ULGA_WOT, dane_wot), (rok,)
        case ZgloszenieRobotyzacja():
            licznik, mianownik = _udzial(podatnik, z.udzial_licznik, z.udzial_mianownik)
            dane_robota = DaneRobotyzacja(
                koszty=z.koszty,
                koszty_wylaczone=z.koszty_wylaczone,
                zwrocone_lub_odliczone=z.zwrocone_lub_odliczone,
                w_dochodzie_zwolnionym=z.w_dochodzie_zwolnionym,
                udzial_licznik=licznik,
                udzial_mianownik=mianownik,
                dochod_dostepny=dochod,
                dochod_z_dzialalnosci=dochod_z,
                reszty=reszty,
            )
            return _policz(k, rok, podatnik, ULGA_ROBOTYZACJA, dane_robota), (rok,)
        case _:
            raise ValueError("Zgłoszenie nie jest ulgą do rozliczenia w zeznaniu.")


def liczenie_ulgi(
    k: Kontekst,
    rodzaj: RodzajUlgi,
    rok: int,
    wspolnik_id: str | None,
    dochod_dostepny: Decimal,
    dochod_z_dzialalnosci: Decimal,
) -> LiczenieUlgi | None:
    """Liczy ulgę roku z resztami. None: brak zgłoszenia i brak reszt, więc ulga daje zero i nie ma czego zapisać."""
    dochod = _dochod(dochod_dostepny, "dochod_dostepny")
    dochod_z = _dochod(dochod_z_dzialalnosci, "dochod_z_dzialalnosci")
    podatnik = usluga_ulgi_firmy.podatnik_ulgi(k, rok, wspolnik_id)
    wiersz = baza.czynne_zgloszenie(k.conn, RodzajZgloszenia.ULGA.value, rodzaj.value, rok, podatnik.osoba_id)
    reszty = _reszty(k, rodzaj, rok, podatnik)
    if wiersz is None and not reszty:
        return None
    z: Zgloszenie = (
        _pusty(rodzaj, rok)
        if wiersz is None
        else z_json(typ_tresci(RodzajZgloszenia.ULGA, rodzaj), wiersz.tresc)
    )
    obliczenie, lata = _licz_zgloszenie(k, rok, podatnik, z, dochod, dochod_z, _reszty_zlat(reszty))
    return LiczenieUlgi(obliczenie=obliczenie, reszty=reszty, lata_kwot=lata)


def policz_ulge(k: Kontekst, p: PytanieUlgi) -> Obliczenie | None:
    liczenie = liczenie_ulgi(k, p.rodzaj, p.rok, p.wspolnik_id, p.dochod_dostepny, p.dochod_z_dzialalnosci)
    return None if liczenie is None else liczenie.obliczenie


def policz_doliczenia(k: Kontekst, p: PytanieDoliczen) -> tuple[Obliczenie, ...]:
    podatnik = usluga_ulgi_firmy.podatnik_ulgi(k, p.rok, p.wspolnik_id)
    wynik: list[Obliczenie] = []
    for ob in (
        _doliczenie_termo(k, p.rok, podatnik),
        _doliczenie_zabytki(k, p.rok, podatnik),
        _doliczenie_wzrostu_roku(k, p.rok, podatnik),
        _doliczenie_zbycia(k, Ulga.ASI, p.rok, podatnik),
        _doliczenie_zbycia(k, Ulga.ROBOTYZACJA, p.rok, podatnik),
    ):
        if ob is not None:
            wynik.append(ob)
    return tuple(wynik)


_PREFIKS_DOLICZENIA_ROKU = "doliczenie_rok."


def _rodzaj_doliczenia(regula: str) -> RodzajUlgi:
    # Nazwa reguły to `klucz:funkcja`, a klucz wybiera rodzaj ulgi. Reguła spoza tej listy to błąd programu.
    match regula.partition(":")[0]:
        case "pit.doliczenie_termomodernizacja":
            return RodzajUlgi.TERMOMODERNIZACJA
        case "pit.doliczenie_zabytki":
            return RodzajUlgi.ZABYTKI
        case "pit.doliczenie_zwiekszenie_przychodow":
            return RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW
        case "pit.doliczenie_asi":
            return RodzajUlgi.ASI
        case "pit.doliczenie_robotyzacja":
            return RodzajUlgi.ROBOTYZACJA
        case _:
            raise ValueError(f"Reguła {regula} nie jest doliczeniem ulgi.")


def czesci_doliczen(obliczenia: tuple[Obliczenie, ...]) -> tuple[CzescDoliczenia, ...]:
    """Kwoty `doliczenie_rok.{rok}.{powod}` z wyników reguł, w kolejności wyników. `powod` to `termin` albo `zwrot`."""
    wynik: list[CzescDoliczenia] = []
    for ob in obliczenia:
        rodzaj = _rodzaj_doliczenia(ob.regula)
        for klucz in ob.wyniki:
            if not klucz.startswith(_PREFIKS_DOLICZENIA_ROKU):
                continue
            rok, _, powod = klucz.removeprefix(_PREFIKS_DOLICZENIA_ROKU).partition(".")
            if powod not in ("termin", "zwrot"):
                raise ValueError(f"Klucz {klucz} nie ma powodu termin ani zwrot.")
            wynik.append(
                CzescDoliczenia(
                    rodzaj=rodzaj,
                    rok_odliczenia=int(rok),
                    kwota=ob.kwota(klucz).wartosc,
                    po_terminie=powod == "termin",
                )
            )
    return tuple(wynik)


def _sprawdz_rodzaje(r: RozliczenieUlg) -> None:
    rodzaje = [p.rodzaj for p in r.pozycje]
    if len(set(rodzaje)) != len(rodzaje):
        raise ValueError("Ta sama ulga dwa razy w rozliczeniu roku to błąd programu.")


def _ulgi_roku(k: Kontekst, rok: int, osoba_id: int | None, rodzaje: tuple[RodzajUlgi, ...]) -> tuple[Ulga, ...]:
    # Ulgi, których dotyka rozliczenie roku: te z pozycji i te, które mają kwoty albo odliczenia w tym roku.
    ulgi: set[Ulga] = set()
    for rodzaj in rodzaje:
        ulga = ulga_kwoty(rodzaj)
        if ulga is not None:
            ulgi.add(ulga)
    for ulga in _ULGI_FIRMY:
        if baza.czynne_kwoty_ulgi(k.conn, ulga.value, osoba_id, "rok_powstania", rok) or baza.odliczenia_ulgi_roku(
            k.conn, ulga.value, rok, osoba_id
        ):
            ulgi.add(ulga)
    return tuple(sorted(ulgi, key=lambda u: u.value))


def _sprawdz_pozniejsze(k: Kontekst, ulgi: tuple[Ulga, ...], rok: int, osoba_id: int | None) -> None:
    for ulga in ulgi:
        if baza.uzyto_pozniej(k.conn, ulga.value, rok, osoba_id):
            raise Odmowa(*_UZYTA_POZNIEJ, pole="rok")


def _cofnij_roku(k: Kontekst, rok: int, osoba_id: int | None, powod: str) -> None:
    # Najpierw odliczenia roku, potem kwoty roku, bo kwota z odliczeniem nie da się cofnąć.
    for ulga in _ULGI_FIRMY:
        for odliczenie_id in baza.odliczenia_ulgi_roku(k.conn, ulga.value, rok, osoba_id):
            usluga_ulgi.cofnij_odliczenie_ulgi(k, odliczenie_id, powod)
    for ulga in _ULGI_FIRMY:
        for kwota in baza.czynne_kwoty_ulgi(k.conn, ulga.value, osoba_id, "rok_powstania", rok):
            usluga_ulgi.cofnij_kwote_ulgi(k, kwota.id, powod)


def _zapisz_liczenie(k: Kontekst, rodzaj: RodzajUlgi, rok: int, osoba_id: int | None, liczenie: LiczenieUlgi) -> None:
    ob = liczenie.obliczenie
    ulga = ulga_kwoty(rodzaj)
    if ulga is not None:
        for j, rok_liczenia in enumerate(liczenie.lata_kwot):
            zapis = ob.kwota(f"do_zapisu.{j}").wartosc
            if zapis <= 0:
                continue
            # Dla termomodernizacji rok liczenia to rok pierwszego wydatku, dla pozostałych ulg rok zeznania.
            kwota_id = usluga_ulgi.zapisz_kwote_ulgi(k, ulga, rok, rok_liczenia, osoba_id, zapis)
            # ASI nie ma reszty, więc jej odliczenie bieżące to `odliczenie`, a pozostałe ulgi biorą `odliczenie_roku.{j}`.
            klucz = "odliczenie" if rodzaj is RodzajUlgi.ASI else f"odliczenie_roku.{j}"
            odliczenie = _kwota_opcjonalna(ob, klucz)
            if odliczenie is not None and odliczenie > 0:
                usluga_ulgi.zapisz_odliczenie_ulgi(k, kwota_id, rok, odliczenie)
    for i, reszta in enumerate(liczenie.reszty):
        odliczenie = ob.kwota(f"odliczenie_reszty.{i}").wartosc
        if odliczenie > 0:
            usluga_ulgi.zapisz_odliczenie_ulgi(k, reszta.ulga_kwota_id, rok, odliczenie)


def zapisz_rozliczenie_ulg(k: Kontekst, r: RozliczenieUlg) -> tuple[KwotaUlgi, ...]:
    """Zapisuje ulgi roku z resztami. Transakcja należy do wołającego, bo zeznanie zapisuje się razem z ulgami."""
    _sprawdz_rodzaje(r)
    wymagaj_aktywnej(k.conn, "pit.zapisz_rozliczenie_ulg")
    podatnik = usluga_ulgi_firmy.podatnik_ulgi(k, r.rok, r.wspolnik_id)
    osoba_id = podatnik.osoba_id
    rodzaje = tuple(p.rodzaj for p in r.pozycje)
    _sprawdz_pozniejsze(k, _ulgi_roku(k, r.rok, osoba_id, rodzaje), r.rok, osoba_id)
    _cofnij_roku(k, r.rok, osoba_id, _POWOD_PONOWNEGO_ROZLICZENIA)
    wyniki: list[KwotaUlgi] = []
    for pozycja in r.pozycje:
        liczenie = liczenie_ulgi(
            k, pozycja.rodzaj, r.rok, r.wspolnik_id, pozycja.dochod_dostepny, pozycja.dochod_z_dzialalnosci
        )
        if liczenie is None:
            wyniki.append(KwotaUlgi(rodzaj=pozycja.rodzaj, odliczenie=_ZERO))
            continue
        _zapisz_liczenie(k, pozycja.rodzaj, r.rok, osoba_id, liczenie)
        wyniki.append(KwotaUlgi(rodzaj=pozycja.rodzaj, odliczenie=liczenie.obliczenie.kwota("odliczenie").wartosc))
    return tuple(wyniki)


def cofnij_rozliczenie_ulg(k: Kontekst, c: CofnijRozliczenieUlg) -> ZapisaneZgloszenie:
    podatnik = usluga_ulgi_firmy.podatnik_ulgi(k, c.rok, c.wspolnik_id)
    osoba_id = podatnik.osoba_id
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "pit.ulgi_rozliczenie_cofnij")
        _sprawdz_pozniejsze(k, _ulgi_roku(k, c.rok, osoba_id, ()), c.rok, osoba_id)
        _cofnij_roku(k, c.rok, osoba_id, c.powod)
    # Cofnięcie rozliczenia nie tworzy zgłoszenia, więc identyfikator zostaje zerem.
    return ZapisaneZgloszenie(
        0,
        "Cofnięto rozliczenie ulg.",
        (f"Zeznanie za {c.rok} zapisz ponownie, żeby wróciły w nim ulgi.",),
    )
