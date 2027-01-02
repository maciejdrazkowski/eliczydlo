"""Podstawa zeznania PIT-36 na skali: dochody po zwolnieniach, odliczenia, małżonek i podatek przed ulgami."""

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
    Rozliczenie,
    ZrodloSkali,
)
from eliczydlo.moduly.pit.podstawy import (
    PIT_6_2,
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
from eliczydlo.moduly.pit.reguly import PODATEK_ROCZNY
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_ryczalt, brak_spolka
from eliczydlo.moduly.pit.reguly_wspolne_rozliczenie import PODATEK_ROCZNY_WSPOLNY
from eliczydlo.moduly.pit.reguly_zagranica import PODATEK_Z_ZAGRANICY, sprawdz_kraje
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

# Ulgi liczone razem z B+R nie mogą przekroczyć dochodu z działalności (poz. 212 PIT-36).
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
    wynik: list[Kwota] = []
    dochod_dzialalnosci, strata_dzialalnosci = _dzialalnosc(r, d, wynik)
    dochody_pozostale = _pozostale_zrodla(r, d, wynik)
    w_podstawie = _dochod_dzialalnosci_w_podstawie(r, d, dochod_dzialalnosci, wynik)
    _sprawdz_kraje(d, w_podstawie)
    dochod_podatnika = r.suma(
        "dochod_podatnika", "Dochód wchodzący do podstawy", w_podstawie, *dochody_pozostale, przepisy=(PIT_9_2,)
    )
    wynik.append(dochod_podatnika)
    po_odliczeniach = _odliczenia(r, d, dochod_podatnika, w_podstawie, wynik)
    doliczenie_dochodu = r.dana(
        "doliczenie_dochodu", "Zwroty i doliczenie IP Box do dochodu", d.odliczenia.doliczenie_dochodu, _ZLOTE
    )
    doliczenia_ulg = r.dana("doliczenia_ulg", "Doliczenia ulg", d.odliczenia.doliczenia_ulg, _ZLOTE)
    po_ulgach = r.suma(
        "podstawa_po_ulgach", "Podstawa po ulgach i doliczeniach", po_odliczeniach, doliczenie_dochodu, doliczenia_ulg,
        przepisy=(PIT_9_2,),
    )
    wynik.append(po_ulgach)
    po_dlugach, strata_do_odliczenia = _po_dlugach(r, d.odliczenia.dlugi, strata_dzialalnosci, po_ulgach, wynik)
    podstawa_podatnika = r.suma("podstawa_podatnika", "Podstawa podatnika", po_dlugach)
    dochod_malzonka, podstawa_malzonka = _malzonek(r, d, wynik)
    podstawa_laczna = r.suma(
        "podstawa_laczna", "Podstawa łączna obu osób", podstawa_podatnika, podstawa_malzonka
    )
    dochod_laczny = r.suma("dochod_laczny", "Dochód łączny obu osób", dochod_podatnika, dochod_malzonka)
    odliczenie = _odliczenie_zagraniczne(r, d, podstawa_laczna, dochod_laczny)
    obliczony = _podatek_obliczony(r, d.rozliczenie, podstawa_podatnika, podstawa_malzonka)
    zwrot = r.dana("zwrot_od_podatku", "Zwrot kwot odliczonych od podatku", d.zwrot_od_podatku, _ZLOTE)
    z_zwrotem = r.suma("podatek_z_zwrotem", "Podatek z kwotą zwrotu", obliczony, zwrot)
    po_zagranicy = r.roznica("podatek_po_zagranicy", "Podatek po odliczeniu zagranicznym", z_zwrotem, odliczenie)
    zero = r.zero("podatek/zero", "Zero", "podatek nie może być ujemny", (PIT_27_1,))
    podatek = r.wieksza("podatek", "Podatek przed ulgami", po_zagranicy, zero, przepisy=(PIT_27_1,))
    podstawa = r.zaokraglij(
        "podstawa", "Podstawa w pełnych złotych", podstawa_laczna, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,)
    )
    wynik.extend(
        (
            podstawa_podatnika,
            strata_do_odliczenia,
            dochod_malzonka,
            podstawa_malzonka,
            podstawa_laczna,
            dochod_laczny,
            odliczenie,
            obliczony,
            zwrot,
            podatek,
            podstawa,
        )
    )
    return r.wynik(*wynik)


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
    for wpis in d.zrodla:
        if wpis.zrodlo in widziane:
            raise Odmowa(
                "pit.zrodlo_powtorzone",
                "To samo źródło dochodu jest podane dwa razy.",
                "Połącz kwoty jednego źródła.",
                pole="zrodla",
                przepisy=(PIT_9_2,),
            )
        widziane.add(wpis.zrodlo)


def _wpis_dzialalnosci(d: DanePodstawySkali) -> DochodZrodla | None:
    for wpis in d.zrodla:
        if wpis.zrodlo is ZrodloSkali.DZIALALNOSC:
            return wpis
    return None


def _dzialalnosc(r: Rachunek, d: DanePodstawySkali, wynik: list[Kwota]) -> tuple[Kwota, Kwota]:
    # Saldo działalności: IP Box odejmuje się, a doliczenie po zwolnieniu dodaje się dopiero po stracie.
    wpis = _wpis_dzialalnosci(d)
    dochod = r.dana(
        "zrodlo/dzialalnosc_dochod", "Dochód z działalności po zwolnieniach",
        wpis.dochod if wpis is not None else Decimal(0), _ZLOTE,
    )
    strata = r.dana(
        "zrodlo/dzialalnosc_strata", "Strata z działalności po zwolnieniach",
        wpis.strata if wpis is not None else Decimal(0), _ZLOTE,
    )
    ip = r.dana("ip_wylaczony", "Dochód wyłączony do IP Box", d.ip_wylaczony, _ZLOTE)
    doliczenie = r.dana("doliczenie_po_zwolnieniu", "Doliczenie po zwolnieniu", d.doliczenie_po_zwolnieniu, _ZLOTE)
    bez_doliczenia = r.roznica(
        "saldo/bez_doliczenia", "Dochód minus strata minus IP Box", dochod, strata, ip, przepisy=(PIT_9_2,)
    )
    saldo = r.suma("saldo/dzialalnosc", "Saldo działalności", bez_doliczenia, doliczenie, przepisy=(PIT_44_7F,))
    zero = r.zero("saldo/zero", "Zero", "Zero jako dolna granica dochodu i straty", (PIT_9_2,))
    przeciwne = r.roznica("saldo/przeciwne", "Saldo ze znakiem przeciwnym", zero, saldo, przepisy=(PIT_9_2,))
    dochod_wynik = r.wieksza("dochod/dzialalnosc", "Dochód z działalności", saldo, zero, przepisy=(PIT_9_2,))
    strata_wynik = r.wieksza("strata/dzialalnosc", "Strata z działalności", przeciwne, zero, przepisy=(PIT_9_2,))
    wynik.extend((dochod_wynik, strata_wynik))
    return dochod_wynik, strata_wynik


def _pozostale_zrodla(r: Rachunek, d: DanePodstawySkali, wynik: list[Kwota]) -> tuple[Kwota, ...]:
    # Strata jednego źródła nie zmniejsza dochodu innego, więc dochody i straty idą osobno.
    dochody: list[Kwota] = []
    for wpis in d.zrodla:
        if wpis.zrodlo is ZrodloSkali.DZIALALNOSC:
            continue
        nazwa = wpis.zrodlo.name.lower()
        dochod = r.dana(f"dochod/{nazwa}", f"Dochód ze źródła {nazwa}", wpis.dochod, _ZLOTE)
        strata = r.dana(f"strata/{nazwa}", f"Strata ze źródła {nazwa}", wpis.strata, _ZLOTE)
        wynik.extend((dochod, strata))
        dochody.append(dochod)
    return tuple(dochody)


def _dochod_dzialalnosci_w_podstawie(
    r: Rachunek, d: DanePodstawySkali, dochod: Kwota, wynik: list[Kwota]
) -> Kwota:
    strata_z_lat = d.odliczenia.strata_z_lat
    if strata_z_lat > dochod.wartosc:
        raise Odmowa(
            "pit.strata_ponad_dochod",
            "Odliczona strata z lat ubiegłych jest wyższa niż dochód roku.",
            "Zmniejsz odliczenie straty.",
            pole="strata_z_lat",
            przepisy=(PIT_9_3,),
        )
    odliczona = r.dana("odliczenia/strata_z_lat", "Strata z lat ubiegłych", strata_z_lat, _ZLOTE)
    po_stracie = r.roznica(
        "po_stracie", "Dochód z działalności po stracie z lat", dochod, odliczona, przepisy=(PIT_9_3,)
    )
    wynik.append(po_stracie)
    if d.rok_bez_zaliczek:
        # Dochodu z działalności nie łączy się z innymi źródłami, więc do podstawy wchodzi zero.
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
    wynik.append(w_podstawie)
    return w_podstawie


def _sprawdz_kraje(d: DanePodstawySkali, w_podstawie: Kwota) -> None:
    # Kraje są częścią dochodu z działalności, więc ich suma nie może go przekroczyć. Sprawdza to reguła zagraniczna.
    sprawdz_kraje(
        DanePodatkuZagranicy(
            podstawa=w_podstawie.wartosc,
            na_polowe=False,
            dochod_laczny=w_podstawie.wartosc,
            dochod_zwolniony=Decimal(0),
            kraje=d.kraje,
        ),
        PIT_27_9,
    )


def _odliczenia(
    r: Rachunek, d: DanePodstawySkali, dochod_podatnika: Kwota, w_podstawie: Kwota, wynik: list[Kwota]
) -> Kwota:
    o = d.odliczenia
    spoleczne = r.dana("odliczenia/spoleczne", "Składki na ubezpieczenia społeczne", o.spoleczne, _ZLOTE)
    pozostale = r.dana("odliczenia/pozostale", "Odliczenia osobiste po limitach", o.pozostale, _ZLOTE)
    ulga_br = r.dana("odliczenia/br", "Ulga badawczo-rozwojowa", o.ulga_br, _ZLOTE)
    odl_spoleczne = r.mniejsza(
        "odl_spoleczne", "Składki społeczne do odliczenia", spoleczne, dochod_podatnika, przepisy=(PIT_26_1_2A,)
    )
    po_spolecznych = r.roznica("dochod_po_spolecznych", "Dochód po składkach społecznych", dochod_podatnika, odl_spoleczne)
    odl_pozostale = r.mniejsza("odl_pozostale", "Odliczenia osobiste do odliczenia", pozostale, po_spolecznych)
    po_pozostalych = r.roznica("dochod_po_pozostalych", "Dochód po odliczeniach osobistych", po_spolecznych, odl_pozostale)
    odl_br = r.mniejsza(
        "odl_br", "Ulga B+R do odliczenia", ulga_br, po_pozostalych, w_podstawie, przepisy=(PIT_26E_1,)
    )
    po_br = r.roznica("dochod_po_br", "Dochód po uldze B+R", po_pozostalych, odl_br)
    ulgi = tuple(
        r.dana(f"odl_ulgi/{u.rodzaj.value}", f"Ulga {u.rodzaj.value} do odliczenia", u.odliczenie, _ZLOTE)
        for u in o.ulgi_firmowe
    )
    odl_ulgi = r.suma("odl_ulgi", "Ulgi firmowe do odliczenia", *ulgi, przepisy=(PIT_26E_1,))
    if odl_ulgi.wartosc > po_br.wartosc:
        raise _ulgi_ponad_dochod()
    razem_z_br = odl_br.wartosc + sum(
        (u.odliczenie for u in o.ulgi_firmowe if u.rodzaj in RODZAJE_Z_BR), Decimal(0)
    )
    if razem_z_br > w_podstawie.wartosc:
        raise _ulgi_ponad_dochod()
    po_odliczeniach = r.roznica("dochod_po_odliczeniach", "Dochód po odliczeniach", po_br, odl_ulgi)
    wynik.extend((spoleczne, pozostale, ulga_br, odl_spoleczne, odl_pozostale, odl_br, *ulgi, odl_ulgi, po_odliczeniach))
    return po_odliczeniach


def _ulgi_ponad_dochod() -> Odmowa:
    return Odmowa(
        "pit.odliczenie_ponad_dochod",
        "Ulgi są wyższe niż dochód, który został do odliczenia.",
        "Policz zeznanie jeszcze raz.",
        pole="ulgi_firmowe",
        przepisy=(PIT_26E_1,),
    )


def _po_dlugach(
    r: Rachunek,
    dlugi: RozliczenieDlugow | None,
    strata: Kwota,
    po_ulgach: Kwota,
    wynik: list[Kwota],
) -> tuple[Kwota, Kwota]:
    # Zwraca podstawę przed składkami małżonka i stratę do odliczenia w kolejnych latach.
    if dlugi is None:
        strata_do = r.suma("strata_do_odliczenia", "Strata do odliczenia w kolejnych latach", strata)
        return po_ulgach, strata_do
    zwiekszenie = r.dana("dlugi/zwiekszenie", "Zwiększenie z długów złych", dlugi.zwiekszenie, _ZLOTE)
    if strata.wartosc > 0:
        # Przy stracie z działalności zwiększenie dodaje się do podstawy, a strata zostaje po rozliczeniu długów.
        przed = r.suma("podstawa_przed_dlugami", "Podstawa przed długami", po_ulgach, zwiekszenie, przepisy=_PODSTAWA_DLUGOW)
        strata_po = r.dana("dlugi/strata_po", "Strata po długach złych", dlugi.strata_po, _ZLOTE)
        strata_do = r.suma("strata_do_odliczenia", "Strata do odliczenia w kolejnych latach", strata_po)
        wynik.extend((zwiekszenie, przed, strata_po))
        return przed, strata_do
    zmniejszenie_roku = r.dana("dlugi/zmniejszenie_roku", "Zmniejszenie z długów roku", dlugi.zmniejszenie_roku, _ZLOTE)
    zmniejszenie_z_lat = r.dana(
        "dlugi/zmniejszenie_z_lat", "Zmniejszenie z długów z lat ubiegłych", dlugi.zmniejszenie_z_lat, _ZLOTE
    )
    zero = r.zero("dlugi/zero", "Zero", "podstawa nie może być ujemna", _PODSTAWA_DLUGOW)
    po_zwiekszeniu = r.suma("dlugi/po_zwiekszeniu", "Podstawa po zwiększeniu z długów", po_ulgach, zwiekszenie)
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
        "strata_do_odliczenia", "Strata do odliczenia w kolejnych latach",
        "Przy braku straty z działalności nic nie zostaje do kolejnych lat.", _PODSTAWA_DLUGOW,
    )
    wynik.extend((zwiekszenie, zmniejszenie_roku, zmniejszenie_z_lat, po_roku, po_dlugach))
    return po_dlugach, strata_do


def _malzonek(r: Rachunek, d: DanePodstawySkali, wynik: list[Kwota]) -> tuple[Kwota, Kwota]:
    # Zwraca dochód małżonka po kosztach, potrzebny do dochodu łącznego, i jego podstawę po składkach.
    m = d.malzonek
    if m is None:
        dochod = r.zero("dochod_malzonka", "Dochód małżonka", "W tym rozliczeniu małżonka nie ma.", (PIT_6_2,))
        podstawa = r.zero("podstawa_malzonka", "Podstawa małżonka", "W tym rozliczeniu małżonka nie ma.", (PIT_6_2,))
        return dochod, podstawa
    przychod = r.dana("malzonek/przychod", "Przychód małżonka", m.przychod, _ZLOTE)
    koszty = r.dana("malzonek/koszty", "Koszty małżonka", m.koszty, _ZLOTE)
    spoleczne = r.dana("malzonek/spoleczne", "Składki społeczne małżonka", m.spoleczne, _ZLOTE)
    przychod_minus_koszty = r.roznica(
        "malzonek/przychod_minus_koszty", "Przychód minus koszty", przychod, koszty, przepisy=(PIT_6_2,)
    )
    zero = r.zero("malzonek/zero", "Zero", "dochód małżonka nie może być ujemny", (PIT_6_2,))
    dochod = r.wieksza("dochod_malzonka", "Dochód małżonka", przychod_minus_koszty, zero, przepisy=(PIT_6_2,))
    odliczone = r.mniejsza(
        "malzonek/spoleczne_odliczone", "Składki małżonka do odliczenia", spoleczne, dochod, przepisy=(PIT_6_2,)
    )
    po_skladkach = r.roznica("malzonek/po_skladkach", "Dochód małżonka po składkach", dochod, odliczone, przepisy=(PIT_6_2,))
    podstawa = r.suma("podstawa_malzonka", "Podstawa małżonka", po_skladkach, przepisy=(PIT_6_2,))
    wynik.extend((przychod, koszty, spoleczne, odliczone))
    return dochod, podstawa


def _odliczenie_zagraniczne(r: Rachunek, d: DanePodstawySkali, laczna: Kwota, dochod_laczny: Kwota) -> Kwota:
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
    # Podatek idzie przed zaokrągleniem, bo zaokrąglenie do złotych należy do kroku podatku należnego.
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
    return r.z_obliczenia(
        "podatek_obliczony", "Podatek przed zaokrągleniem", obliczenie, "podatek_przed_zaokragleniem"
    )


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
    # PIT-36 składa osoba na skali. Przy podatku liniowym odmowa wskazuje PIT-36L.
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
