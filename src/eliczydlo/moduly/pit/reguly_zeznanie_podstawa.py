"""Podstawa zeznania na skali PIT-36: dochody po zwolnieniach, odliczenia i małżonek, a z nich podatek przed ulgami."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.dane_ulgi_firmy import RodzajUlgi
from eliczydlo.moduly.pit.dane_wspolne import DaneWspolne, Sposob
from eliczydlo.moduly.pit.dane_zagranica import DanePodatkuZagranicy
from eliczydlo.moduly.pit.dane_zeznanie_liniowe import RozliczenieDlugow
from eliczydlo.moduly.pit.dane_zeznanie_skala import (
    DanePodstawySkali,
    DochodZrodla,
    MalzonekSkali,
    OdliczeniaPodatnika,
    Rozliczenie,
    ZrodloSkali,
)
from eliczydlo.moduly.pit.podstawy import (
    PIT_6_2,
    PIT_9_1A,
    PIT_9_2,
    PIT_9_3,
    PIT_26_1_2A,
    PIT_26E_1,
    PIT_26I_1,
    PIT_26I_2,
    PIT_26I_3,
    PIT_26I_4,
    PIT_26I_8,
    PIT_27_1,
    PIT_27_9,
    PIT_44_7E,
    PIT_44_7F,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_ryczalt, brak_spolka
from eliczydlo.moduly.pit.reguly_wspolne_rozliczenie import PODATEK_ROCZNY_WSPOLNY
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Regula, Stan, Wiersz, Wybor

# Stan prawny od 2026 r., tak jak w reguly.py. Rok 2025 i wcześniej nie ma reguły.
OD = date(2026, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.zeznanie_brak_malzonka",
    "pit.zeznanie_zbedny_malzonek",
    "pit.zrodlo_powtorzone",
    "pit.strata_ponad_dochod",
    "pit.odliczenie_ponad_dochod",
)

# Ulgi liczone razem z B+R nie mogą przekroczyć dochodu z działalności (schemat PIT-36, poz. 212).
RODZAJE_Z_BR: frozenset[RodzajUlgi] = frozenset(
    (
        RodzajUlgi.PROTOTYP,
        RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW,
        RodzajUlgi.SPORT_KULTURA_NAUKA,
        RodzajUlgi.TERMINAL,
        RodzajUlgi.WOT,
        RodzajUlgi.ROBOTYZACJA,
    )
)

_PODSTAWA_DLUGOW = (PIT_26I_1, PIT_26I_2, PIT_26I_3, PIT_26I_4, PIT_26I_8)
_ZLOTE = Jednostka.ZL


def zeznanie_skala_podstawa(r: Rachunek, d: DanePodstawySkali) -> Obliczenie:
    _sprawdz_malzonka(d)
    _sprawdz_zrodla(d)
    nazwane: list[Kwota] = []
    dochod_dzial, strata_dzial = _dzialalnosc(r, d, nazwane)
    dochody_inne = _pozostale_zrodla(r, d, nazwane)
    w_podstawie = _dochod_dzialalnosci_w_podstawie(r, d, dochod_dzial, nazwane)
    _sprawdz_kraje(d, w_podstawie)
    dochod_podatnika = r.suma(
        "dochod_podatnika", "Dochód wchodzący do podstawy", w_podstawie, *dochody_inne, przepisy=(PIT_9_1A,)
    )
    nazwane.append(dochod_podatnika)
    po_odliczeniach = _odliczenia_podatnika(r, d, dochod_podatnika, w_podstawie, nazwane)
    doliczenie_dochodu = r.dana(
        "doliczenie_dochodu", "Zwroty kwot odliczonych i doliczenie IP Box", d.odliczenia.doliczenie_dochodu, _ZLOTE
    )
    doliczenia_ulg = r.dana("doliczenia_ulg", "Doliczenia ulg", d.odliczenia.doliczenia_ulg, _ZLOTE)
    po_ulgach = r.suma(
        "podstawa_po_ulgach", "Podstawa po ulgach i doliczeniach", po_odliczeniach, doliczenie_dochodu, doliczenia_ulg
    )
    nazwane.append(po_ulgach)
    podstawa, strata_do_odliczenia = _po_dlugach(r, d.odliczenia.dlugi, strata_dzial, po_ulgach, nazwane)
    podstawa_podatnika = r.suma("podstawa_podatnika", "Podstawa podatnika", podstawa)
    dochod_malzonka, podstawa_malzonka = _malzonek(r, d, nazwane)
    laczna = r.suma("podstawa_laczna", "Podstawa łączna obu osób", podstawa_podatnika, podstawa_malzonka)
    dochod_laczny = r.suma("dochod_laczny", "Dochód łączny przed odliczeniami", dochod_podatnika, dochod_malzonka)
    odliczenie = _odliczenie_zagraniczne(r, d, laczna, dochod_laczny)
    obliczony = _podatek_obliczony(r, d.rozliczenie, podstawa_podatnika, podstawa_malzonka)
    zwrot = r.dana("zwrot_od_podatku", "Zwrot kwot odliczonych od podatku", d.zwrot_od_podatku, _ZLOTE)
    z_zwrotem = r.suma("podatek_z_zwrotem", "Podatek z kwotą zwrotu", obliczony, zwrot)
    po_zagranicy = r.roznica("podatek_po_zagranicy", "Podatek po odliczeniu zagranicznym", z_zwrotem, odliczenie)
    zero = r.zero("zero_podatku", "Zero", "podatek nie może być ujemny", (PIT_27_1,))
    podatek = r.wieksza("podatek", "Podatek przed ulgami", po_zagranicy, zero, przepisy=(PIT_27_1,))
    podstawa_wynik = r.zaokraglij(
        "podstawa", "Podstawa w pełnych złotych", laczna, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,)
    )
    nazwane.extend(
        (
            po_odliczeniach,
            doliczenie_dochodu,
            doliczenia_ulg,
            po_ulgach,
            podstawa_podatnika,
            strata_do_odliczenia,
            dochod_malzonka,
            podstawa_malzonka,
            laczna,
            dochod_laczny,
            podstawa_wynik,
            obliczony,
            zwrot,
            odliczenie,
            podatek,
        )
    )
    return r.wynik(*nazwane)


def _sprawdz_malzonka(d: DanePodstawySkali) -> None:
    match d.rozliczenie:
        case Rozliczenie.Z_MALZONKIEM | Rozliczenie.PO_SMIERCI_MALZONKA:
            if d.malzonek is None:
                raise Odmowa(
                    "pit.zeznanie_brak_malzonka",
                    "Do wspólnego rozliczenia brakuje danych małżonka.",
                    "Uzupełnij dane małżonka.",
                    pole="malzonek",
                    przepisy=(PIT_6_2,),
                )
        case Rozliczenie.SAMODZIELNIE | Rozliczenie.SAMOTNY_RODZIC:
            if d.malzonek is not None:
                raise Odmowa(
                    "pit.zeznanie_zbedny_malzonek",
                    "Przy tym sposobie rozliczenia nie podaje się małżonka.",
                    "Zmień sposób rozliczenia.",
                    pole="malzonek",
                    przepisy=(PIT_6_2,),
                )
        case _:
            assert_never(d.rozliczenie)


def _sprawdz_zrodla(d: DanePodstawySkali) -> None:
    widziane: set[ZrodloSkali] = set()
    for zrodlo in d.zrodla:
        if zrodlo.zrodlo in widziane:
            raise Odmowa(
                "pit.zrodlo_powtorzone",
                "To samo źródło dochodu jest podane dwa razy.",
                "Połącz kwoty jednego źródła.",
                pole="zrodla",
                przepisy=(PIT_27_1,),
            )
        widziane.add(zrodlo.zrodlo)


def _zrodlo(d: DanePodstawySkali, zrodlo: ZrodloSkali) -> DochodZrodla | None:
    for wpis in d.zrodla:
        if wpis.zrodlo is zrodlo:
            return wpis
    return None


def _dzialalnosc(r: Rachunek, d: DanePodstawySkali, nazwane: list[Kwota]) -> tuple[Kwota, Kwota]:
    # Dochód i strata z działalności liczą się z saldem, w którym IP Box odejmuje się, a doliczenie dodaje.
    wpis = _zrodlo(d, ZrodloSkali.DZIALALNOSC)
    dochod = r.dana(
        "dochod_zrodla/dzialalnosc",
        "Dochód z działalności po zwolnieniach",
        wpis.dochod if wpis is not None else Decimal(0),
        _ZLOTE,
    )
    strata = r.dana(
        "strata_zrodla/dzialalnosc",
        "Strata z działalności po zwolnieniach",
        wpis.strata if wpis is not None else Decimal(0),
        _ZLOTE,
    )
    ip = r.dana("ip_wylaczony", "Dochód wyłączony do IP Box", d.ip_wylaczony, _ZLOTE)
    doliczenie = r.dana("doliczenie_po_zwolnieniu", "Doliczenie po zwolnieniu", d.doliczenie_po_zwolnieniu, _ZLOTE)
    bez_doliczenia = r.roznica(
        "saldo/bez_doliczenia", "Dochód minus strata minus IP Box", dochod, strata, ip, przepisy=(PIT_9_2,)
    )
    saldo = r.suma("saldo/dzialalnosc", "Saldo działalności", bez_doliczenia, doliczenie, przepisy=(PIT_44_7F,))
    zero = r.zero("saldo/zero", "Zero", "dochód z działalności nie może być ujemny", (PIT_9_2,))
    ujemne = r.roznica("saldo/ujemne", "Saldo ze znakiem przeciwnym", zero, saldo, przepisy=(PIT_9_2,))
    dochod_wynik = r.wieksza("dochod/dzialalnosc", "Dochód z działalności", saldo, zero, przepisy=(PIT_9_2,))
    strata_wynik = r.wieksza("strata/dzialalnosc", "Strata z działalności", ujemne, zero, przepisy=(PIT_9_2,))
    nazwane.extend((dochod_wynik, strata_wynik))
    return dochod_wynik, strata_wynik


def _pozostale_zrodla(r: Rachunek, d: DanePodstawySkali, nazwane: list[Kwota]) -> tuple[Kwota, ...]:
    dochody: list[Kwota] = []
    for wpis in d.zrodla:
        if wpis.zrodlo is ZrodloSkali.DZIALALNOSC:
            continue
        nazwa = wpis.zrodlo.name.lower()
        dochod = r.dana(f"dochod/{nazwa}", f"Dochód ze źródła {nazwa}", wpis.dochod, _ZLOTE)
        strata = r.dana(f"strata/{nazwa}", f"Strata ze źródła {nazwa}", wpis.strata, _ZLOTE)
        nazwane.extend((dochod, strata))
        dochody.append(dochod)
    return tuple(dochody)


def _dochod_dzialalnosci_w_podstawie(
    r: Rachunek, d: DanePodstawySkali, dochod: Kwota, nazwane: list[Kwota]
) -> Kwota:
    o = d.odliczenia
    if o.strata_z_lat > dochod.wartosc:
        raise Odmowa(
            "pit.strata_ponad_dochod",
            "Odliczona strata z lat ubiegłych jest wyższa niż dochód roku.",
            "Zmniejsz odliczenie straty.",
            pole="strata_z_lat",
            przepisy=(PIT_9_3,),
        )
    strata_z_lat = r.dana("odliczenia/strata_z_lat", "Strata z lat ubiegłych", o.strata_z_lat, _ZLOTE)
    po_stracie = r.roznica(
        "dochod/dzialalnosc_po_stracie", "Dochód z działalności po stracie z lat", dochod, strata_z_lat,
        przepisy=(PIT_9_3,),
    )
    nazwane.append(po_stracie)
    if d.rok_bez_zaliczek:
        # Dochodu z działalności nie łączy się z innymi źródłami, więc do podstawy nie wchodzi wcale.
        w_podstawie = r.zero(
            "dochod/dzialalnosc_w_podstawie",
            "Dochód z działalności w podstawie",
            "Rok zwolnienia z zaliczek: dochodu z działalności nie łączy się z innymi źródłami.",
            (PIT_44_7E,),
        )
    else:
        w_podstawie = r.suma(
            "dochod/dzialalnosc_w_podstawie", "Dochód z działalności w podstawie", po_stracie, przepisy=(PIT_9_3,)
        )
    nazwane.append(w_podstawie)
    return w_podstawie


def _sprawdz_kraje(d: DanePodstawySkali, w_podstawie: Kwota) -> None:
    # Kraje są częścią dochodu z działalności, więc ich suma nie może go przekroczyć.
    suma = sum((kraj.dochod for kraj in d.kraje), Decimal(0))
    if suma > w_podstawie.wartosc:
        raise Odmowa(
            "pit.zagranica_ponad_dochod",
            "Dochody z zagranicy są wyższe niż dochód, w którym powinny się zawierać.",
            "Sprawdź kwoty z zagranicy.",
            pole="kraje",
            przepisy=(PIT_27_9,),
        )


def _odliczenia_podatnika(
    r: Rachunek, d: DanePodstawySkali, dochod: Kwota, w_podstawie: Kwota, nazwane: list[Kwota]
) -> Kwota:
    o = d.odliczenia
    spoleczne = r.dana("odliczenia/spoleczne", "Składki na ubezpieczenia społeczne", o.spoleczne, _ZLOTE)
    pozostale = r.dana("odliczenia/pozostale", "Odliczenia osobiste po limitach", o.pozostale, _ZLOTE)
    ulga_br = r.dana("odliczenia/br", "Ulga badawczo-rozwojowa", o.ulga_br, _ZLOTE)
    odl_spoleczne = r.mniejsza(
        "odl_spoleczne", "Składki społeczne do odliczenia", spoleczne, dochod, przepisy=(PIT_26_1_2A,)
    )
    po_spolecznych = r.roznica("dochod_po_spolecznych", "Dochód po składkach społecznych", dochod, odl_spoleczne)
    odl_pozostale = r.mniejsza("odl_pozostale", "Odliczenia osobiste do odliczenia", pozostale, po_spolecznych)
    po_pozostalych = r.roznica(
        "dochod_po_pozostalych", "Dochód po odliczeniach osobistych", po_spolecznych, odl_pozostale
    )
    odl_br = r.mniejsza(
        "odl_br", "Ulga B+R do odliczenia", ulga_br, po_pozostalych, w_podstawie, przepisy=(PIT_26E_1,)
    )
    po_br = r.roznica("dochod_po_br", "Dochód po uldze B+R", po_pozostalych, odl_br)
    if len({u.rodzaj for u in o.ulgi_firmowe}) != len(o.ulgi_firmowe):
        raise ValueError("Ta sama ulga firmowa jest w zeznaniu dwa razy.")
    ulgi = tuple(
        r.dana(f"odl_ulgi/{u.rodzaj.value}", f"Ulga {u.rodzaj.value} do odliczenia", u.odliczenie, _ZLOTE)
        for u in o.ulgi_firmowe
    )
    odl_ulgi = r.suma("odl_ulgi", "Ulgi firmowe do odliczenia", *ulgi)
    if odl_ulgi.wartosc > po_br.wartosc:
        raise _ulgi_ponad_dochod()
    razem_z_br = odl_br.wartosc + sum(
        (u.odliczenie for u in o.ulgi_firmowe if u.rodzaj in RODZAJE_Z_BR), Decimal(0)
    )
    if razem_z_br > w_podstawie.wartosc:
        raise _ulgi_ponad_dochod()
    po_odliczeniach = r.roznica("dochod_po_odliczeniach", "Dochód po odliczeniach", po_br, odl_ulgi)
    nazwane.extend((spoleczne, pozostale, ulga_br, odl_spoleczne, odl_pozostale, odl_br, odl_ulgi))
    nazwane.extend(ulgi)
    nazwane.append(po_odliczeniach)
    return po_odliczeniach


def _ulgi_ponad_dochod() -> Odmowa:
    return Odmowa(
        "pit.odliczenie_ponad_dochod",
        "Ulgi są wyższe niż dochód, który został do odliczenia.",
        "Policz zeznanie jeszcze raz.",
        pole="ulgi_firmowe",
    )


def _po_dlugach(
    r: Rachunek,
    dlugi: RozliczenieDlugow | None,
    strata: Kwota,
    po_ulgach: Kwota,
    nazwane: list[Kwota],
) -> tuple[Kwota, Kwota]:
    # Zwraca podstawę podatnika i stratę do odliczenia w kolejnych latach.
    if dlugi is None:
        strata_do = r.suma("strata_do_odliczenia", "Strata do odliczenia w kolejnych latach", strata)
        nazwane.append(strata_do)
        return po_ulgach, strata_do
    zwiekszenie = r.dana("dlugi/zwiekszenie", "Zwiększenie z długów złych", dlugi.zwiekszenie, _ZLOTE)
    if strata.wartosc > 0:
        # Przy stracie z działalności podstawą jest dochód po ulgach powiększony o zwiększenie, a strata zostaje z rozliczenia długów.
        przed = r.suma("podstawa_przed_dlugami", "Podstawa przed długami", po_ulgach, zwiekszenie, przepisy=_PODSTAWA_DLUGOW)
        strata_po = r.dana("dlugi/strata_po", "Strata po długach złych", dlugi.strata_po, _ZLOTE)
        strata_do = r.suma("strata_do_odliczenia", "Strata do odliczenia w kolejnych latach", strata_po)
        nazwane.extend((zwiekszenie, przed, strata_po, strata_do))
        return przed, strata_do
    zmniejszenie_roku = r.dana("dlugi/zmniejszenie_roku", "Zmniejszenie z długów w roku", dlugi.zmniejszenie_roku, _ZLOTE)
    zmniejszenie_z_lat = r.dana(
        "dlugi/zmniejszenie_z_lat", "Zmniejszenie z długów z lat ubiegłych", dlugi.zmniejszenie_z_lat, _ZLOTE
    )
    przed = r.suma("podstawa_przed_dlugami", "Podstawa przed długami", po_ulgach, przepisy=_PODSTAWA_DLUGOW)
    zero = r.zero("dlugi/zero", "Zero", "podstawa nie może być ujemna", _PODSTAWA_DLUGOW)
    po_zwiekszeniu = r.suma("dlugi/po_zwiekszeniu", "Podstawa po zwiększeniu z długów", przed, zwiekszenie)
    po_roku_surowa = r.roznica(
        "dlugi/po_roku_surowa", "Podstawa po zmniejszeniu z długów roku", po_zwiekszeniu, zmniejszenie_roku
    )
    po_roku = r.wieksza(
        "podstawa_po_dlugach_roku", "Podstawa po długach roku", po_roku_surowa, zero, przepisy=_PODSTAWA_DLUGOW
    )
    po_latach_surowa = r.roznica(
        "dlugi/po_latach_surowa", "Podstawa po zmniejszeniu z lat ubiegłych", po_roku, zmniejszenie_z_lat
    )
    po_dlugach = r.wieksza(
        "podstawa_po_dlugach", "Podstawa po długach złych", po_latach_surowa, zero, przepisy=_PODSTAWA_DLUGOW
    )
    strata_do = r.zero(
        "strata_do_odliczenia", "Strata do odliczenia w kolejnych latach", "Bez straty z działalności nic nie zostaje.",
        _PODSTAWA_DLUGOW,
    )
    nazwane.extend((zwiekszenie, przed, zmniejszenie_roku, zmniejszenie_z_lat, po_roku, po_dlugach, strata_do))
    return po_dlugach, strata_do


def _malzonek(r: Rachunek, d: DanePodstawySkali, nazwane: list[Kwota]) -> tuple[Kwota, Kwota]:
    # Zwraca dochód małżonka przed składkami, potrzebny do dochodu łącznego, i jego podstawę po składkach.
    m = d.malzonek
    if m is None:
        dochod = r.zero("dochod_malzonka", "Dochód małżonka", "W tym rozliczeniu małżonka nie ma.", (PIT_6_2,))
        podstawa = r.zero("podstawa_malzonka", "Podstawa małżonka", "W tym rozliczeniu małżonka nie ma.", (PIT_6_2,))
        return dochod, podstawa
    przychod = r.dana("malzonek/przychod", "Przychód małżonka", m.przychod, _ZLOTE)
    koszty = r.dana("malzonek/koszty", "Koszty małżonka", m.koszty, _ZLOTE)
    spoleczne = r.dana("malzonek/spoleczne", "Składki społeczne małżonka", m.spoleczne, _ZLOTE)
    bez_zera = r.roznica("malzonek/przychod_minus_koszty", "Przychód minus koszty", przychod, koszty, przepisy=(PIT_6_2,))
    zero = r.zero("malzonek/zero", "Zero", "dochód małżonka nie może być ujemny", (PIT_6_2,))
    dochod = r.wieksza("dochod_malzonka", "Dochód małżonka przed składkami", bez_zera, zero, przepisy=(PIT_6_2,))
    odliczone = r.mniejsza("malzonek/spoleczne_odliczone", "Składki małżonka do odliczenia", spoleczne, dochod, przepisy=(PIT_6_2,))
    po_skladkach = r.roznica("malzonek/po_skladkach", "Dochód małżonka po składkach", dochod, odliczone, przepisy=(PIT_6_2,))
    podstawa = r.suma("podstawa_malzonka", "Podstawa małżonka", po_skladkach, przepisy=(PIT_6_2,))
    nazwane.extend((przychod, koszty, spoleczne, odliczone))
    return dochod, podstawa


def _odliczenie_zagraniczne(r: Rachunek, d: DanePodstawySkali, laczna: Kwota, dochod_laczny: Kwota) -> Kwota:
    # Import w funkcji, bo reguly.py składa wybory z tego modułu, a reguly_zagranica.py importuje reguly.py.
    from eliczydlo.moduly.pit.reguly_zagranica import PODATEK_Z_ZAGRANICY

    dane = DanePodatkuZagranicy(
        podstawa=laczna.wartosc,
        na_polowe=d.rozliczenie is not Rozliczenie.SAMODZIELNIE,
        dochod_laczny=dochod_laczny.wartosc,
        dochod_zwolniony=d.dochod_zwolniony,
        kraje=d.kraje,
    )
    zagraniczny = r.policz(PODATEK_Z_ZAGRANICY, dane)
    return r.z_obliczenia(
        "odliczenie_zagraniczne", "Podatek zapłacony za granicą do odliczenia", zagraniczny, "odliczenie_zagraniczne"
    )


def _podatek_obliczony(
    r: Rachunek, rozliczenie: Rozliczenie, podstawa_podatnika: Kwota, podstawa_malzonka: Kwota
) -> Kwota:
    # Import w funkcji, bo reguly.py składa wybory z tego modułu.
    from eliczydlo.moduly.pit.reguly import PODATEK_ROCZNY

    if rozliczenie is Rozliczenie.SAMODZIELNIE:
        obliczenie = r.policz(
            PODATEK_ROCZNY,
            DanePodatku(dochod=podstawa_podatnika.wartosc, inne_dochody=Decimal(0), odliczenia=Decimal(0)),
        )
    else:
        obliczenie = r.policz(
            PODATEK_ROCZNY_WSPOLNY,
            DaneWspolne(
                sposob=_sposob(rozliczenie),
                dochod=podstawa_podatnika.wartosc,
                odliczenia=Decimal(0),
                dochod_malzonka=podstawa_malzonka.wartosc,
                odliczenia_malzonka=Decimal(0),
            ),
        )
    # Podatek zostaje przed zaokrągleniem, bo zaokrągla go dopiero zeznanie w kroku podatku należnego.
    return r.z_obliczenia("podatek_obliczony", "Podatek od podstawy przed zaokrągleniem", obliczenie, "podatek_przed_zaokragleniem")


def _sposob(rozliczenie: Rozliczenie) -> Sposob:
    match rozliczenie:
        case Rozliczenie.Z_MALZONKIEM:
            return Sposob.MALZONKOWIE
        case Rozliczenie.PO_SMIERCI_MALZONKA:
            return Sposob.PO_SMIERCI_MALZONKA
        case Rozliczenie.SAMOTNY_RODZIC:
            return Sposob.SAMOTNY_RODZIC
        case Rozliczenie.SAMODZIELNIE:
            raise ValueError("Samodzielne rozliczenie nie dzieli podstawy na pół.")
        case _:
            assert_never(rozliczenie)


def f_skala[D](od: date, regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    # PIT-36 składa osoba na skali, więc przy podatku liniowym odmowa wskazuje PIT-36L.
    return (
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), regula, Okno(od, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="pit.zeznanie_inna_forma",
            komunikat="Ta osoba rozlicza się liniowo, więc nie składa PIT-36.",
            co_dalej="Otwórz zeznanie PIT-36L.",
            okno=Okno(od, None),
        ),
        brak_ryczalt(od),
        brak_spolka(od),
        brak_nie_osoba(od),
    )


ZEZNANIE_SKALA_PODSTAWA = Wybor[DanePodstawySkali](
    klucz="pit.zeznanie_skala_podstawa",
    od=OD,
    wiersze=f_skala(OD, zeznanie_skala_podstawa),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DanePodstawySkali], ...] = (ZEZNANIE_SKALA_PODSTAWA,)
