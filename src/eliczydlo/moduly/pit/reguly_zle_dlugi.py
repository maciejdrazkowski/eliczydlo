"""Złe długi w PIT: prawo do zmniejszenia podstawy przy jednej pozycji, wynik roku z resztami
i kwota ulgi (art. 26i ustawy o PIT)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_zle_dlugi import DanePozycjiDlugu, DaneWarunkow, DaneZlychDlugow, ResztaDlugu, Strona
from eliczydlo.moduly.pit.podstawy import (
    PIT_26I_1,
    PIT_26I_2,
    PIT_26I_3,
    PIT_26I_4,
    PIT_26I_7,
    PIT_26I_8,
    PIT_26I_9,
    PIT_26I_10_1,
    PIT_26I_10_2,
    PIT_26I_10_3,
    PIT_26I_11,
    PIT_26I_13,
    PIT_26I_14,
    PIT_26I_17,
    PIT_26I_18,
    PIT_26I_20_1,
    PIT_26I_20_2,
    PIT_26I_21,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Przepisy o złych długach działają od 1 stycznia 2026 r., bo zaliczki za styczeń do marzec też ich potrzebują.
OD = date(2026, 1, 1)

# Zdania śladu, gdy ulga nie wchodzi do tego zeznania.
_INNY_ROK = "Prawo do ulgi przypada na inny rok."
_PO_ZEZNANIU = "W dniu zeznania nie minęło 90 dni. Gdy miną, popraw to zeznanie."

KODY_ODMOW: tuple[str, ...] = (
    "pit.zle_dlugi_ryczalt",
    "pit.zly_dlug_brak_odpowiedzi",
    "pit.zly_dlug_brak_daty",
    "pit.zly_dlug_bledna_kwota",
    "pit.kwota_ujemna",
)


def _brak_ryczalt() -> Brak:
    # Przy ryczałcie złe długi rozlicza ustawa o ryczałcie, więc podatek od dochodu ich nie obejmuje.
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.zle_dlugi_ryczalt",
        komunikat="Przy ryczałcie złe długi rozlicza ustawa o ryczałcie.",
        co_dalej="Rozlicz je w PIT-28.",
        okno=Okno(OD, None),
    )


def zly_dlug_warunki(r: Rachunek, d: DaneWarunkow) -> Obliczenie:
    _sprawdz_odpowiedzi(d)
    _sprawdz_kwote(d)
    _dzien_prawa(r, d)
    powod = _powod_braku_prawa(d)
    # Przy ustalonym przychodzie metody kasowej dwuletni warunek nie obowiązuje (art. 26i ust. 21).
    if powod is None and d.przychod_kasowy_ustalony is None and not _dwa_lata(r, d):
        powod = ("dwa_lata", PIT_26I_10_2)
    nazwa, brak, nazwa_powodu = _skutek(d)
    if powod is None:
        r.ustal("spelnione", nazwa, True, "Warunki art. 26i są spełnione.", (PIT_26I_1,))
        czesc = _czesc_dlugu(r, d)
    else:
        klucz_powodu, podstawa = powod
        r.ustal("spelnione", nazwa, False, brak, (podstawa,))
        r.ustal("powod", nazwa_powodu, klucz_powodu, "Jeden z warunków art. 26i nie jest spełniony.", (podstawa,))
        czesc = r.zero("czesc_dlugu", "Część długu objęta ulgą", "brak prawa do ulgi", (podstawa,))
    return r.wynik(czesc)


def zly_dlug_pozycja(r: Rachunek, d: DanePozycjiDlugu) -> Obliczenie:
    w = r.policz(ZLY_DLUG_WARUNKI, d.warunki)
    dzien_prawa = _data_ustalenia(w, "dzien_prawa")
    # Oba porównania niżej biorą dzień prawa z warunków, więc niosą podstawę, którą ten dzień ustalił.
    podstawa_dnia = _podstawa_dnia_prawa(d.warunki)
    if not r.porownaj_dni(
        "uplynelo_od_poczatku_roku",
        "Dzień prawa nie wcześniej niż 1 stycznia roku",
        dzien_prawa,
        Relacja.NIE_MNIEJSZE,
        date(r.dzien.year, 1, 1),
        (PIT_26I_1, podstawa_dnia),
    ):
        # Prawo powstało w roku wcześniejszym, więc ulgę poprawia korekta tamtego zeznania.
        return _brak_ulgi(r, "wczesniejszy_rok", PIT_26I_1, _INNY_ROK)
    # Ust. 14 nie mówi, co z prawem powstałym po dniu zeznania. Przy ostatnim roku formy zeznanie bierze prawa z dnia
    # zeznania, a późniejsze zostają do korekty.
    granica = d.dzien_zeznania if d.ostatni_rok_formy else r.dzien
    if not r.porownaj_dni(
        "uplynelo_do_granicy",
        "Dzień prawa nie później niż granica roku",
        dzien_prawa,
        Relacja.NIE_WIEKSZE,
        granica,
        (PIT_26I_14, podstawa_dnia),
    ):
        if d.ostatni_rok_formy:
            return _brak_ulgi(r, "po_zeznaniu", PIT_26I_14, _PO_ZEZNANIU)
        return _brak_ulgi(r, "pozniejszy_rok", PIT_26I_14, _INNY_ROK)
    # Kwota ulgi to część długu, a jej obliczenie przy częściowym uregulowaniu to ust. 17.
    czesc = w.kwota("czesc_dlugu")
    kwota_ulgi = r.suma("kwota_ulgi", "Kwota ulgi", czesc, przepisy=(PIT_26I_1, PIT_26I_17))
    return r.wynik(kwota_ulgi)


def _sprawdz_odpowiedzi(d: DaneWarunkow) -> None:
    odpowiedzi = (
        ("transakcja_handlowa", d.transakcja_handlowa),
        ("powiazany", d.powiazany),
        ("dluznik_w_postepowaniu", d.dluznik_w_postepowaniu),
        ("opodatkowane_w_polsce", d.opodatkowane_w_polsce),
    )
    for pole, odpowiedz in odpowiedzi:
        if odpowiedz is None:
            # Brak odpowiedzi nie jest „nie”, bo od niej zależy, czy prawo w ogóle istnieje.
            raise Odmowa(
                kod="pit.zly_dlug_brak_odpowiedzi",
                komunikat="Brakuje odpowiedzi, od której zależy rozliczenie długu.",
                co_dalej="Uzupełnij wskazane pole przy tej fakturze.",
                pole=pole,
            )


def _sprawdz_kwote(d: DaneWarunkow) -> None:
    # Dzielenie przez brutto wymaga dodatniej faktury, a kwota spoza przedziału to błąd danych, nie zero.
    if d.brutto <= 0 or not Decimal("0") <= d.nieuregulowane <= d.brutto:
        raise Odmowa(
            kod="pit.zly_dlug_bledna_kwota",
            komunikat="Kwota nieuregulowana musi być od zera do wartości faktury.",
            co_dalej="Popraw kwotę faktury albo zapłaty.",
            pole="nieuregulowane",
        )


def _skutek(d: DaneWarunkow) -> tuple[str, str, str]:
    # Wierzyciel może zmniejszyć podstawę (ust. 1 pkt 1), a dłużnik musi ją zwiększyć (ust. 1 pkt 2).
    if d.strona is Strona.WIERZYCIEL:
        return "Prawo do zmniejszenia podstawy", "Brak prawa do zmniejszenia podstawy.", "Powód braku prawa"
    return "Obowiązek zwiększenia podstawy", "Brak obowiązku zwiększenia podstawy.", "Powód braku obowiązku"


def _kasowa_ustalona(d: DaneWarunkow) -> bool:
    # Wierzyciel na metodzie kasowej z ustalonym przychodem liczy dzień prawa od dnia tego przychodu.
    return d.strona is Strona.WIERZYCIEL and d.metoda_kasowa and d.przychod_kasowy_ustalony is not None


def _podstawa_dnia_prawa(d: DaneWarunkow) -> Podstawa:
    # Dzień prawa z metody kasowej ma ust. 21, a dzień z 90 dni od terminu ma ust. 11.
    return PIT_26I_21 if _kasowa_ustalona(d) else PIT_26I_11


def _dzien_prawa(r: Rachunek, d: DaneWarunkow) -> None:
    przychod = d.przychod_kasowy_ustalony
    if przychod is not None and _kasowa_ustalona(d):
        # Przy metodzie kasowej prawo przypada w roku ustalenia przychodu, a nie po 90 dniach od terminu (art. 26i ust. 21).
        r.ustal(
            "dzien_prawa",
            "Dzień prawa",
            przychod,
            "Dzień ustalenia przychodu przy metodzie kasowej.",
            (PIT_26I_21,),
        )
    else:
        ile = r.przepis("pit.zly_dlug_dni")
        # Pierwszy dzień biegu to dzień po terminie, więc dzień 90. wypada w termin plus 90 dni (art. 26i ust. 11).
        r.przesun("dzien_prawa", "Dzień prawa", d.termin_zaplaty, ile, (PIT_26I_1, PIT_26I_11))


def _powod_braku_prawa(d: DaneWarunkow) -> tuple[str, Podstawa] | None:
    # Kolejność jak w przepisie. Każdy powód sam wyklucza prawo, więc pierwszy trafiony wystarcza.
    if d.powiazany:
        return ("powiazany", PIT_26I_18)
    if d.transakcja_handlowa is False:
        return ("nie_handlowa", PIT_26I_9)
    if d.dluznik_w_postepowaniu:
        return ("dluznik_w_postepowaniu", PIT_26I_10_1)
    if d.opodatkowane_w_polsce is False:
        return ("poza_polska", PIT_26I_10_3)
    if d.strona is Strona.WIERZYCIEL:
        if d.w_kosztach_inaczej:
            return ("w_kosztach_inaczej", PIT_26I_13)
        if d.metoda_kasowa and d.przychod_kasowy_ustalony is None:
            return ("metoda_kasowa", PIT_26I_20_1)
    elif d.metoda_kasowa:
        # Ust. 20 pkt 2 wyłącza koszty z art. 22 ust. 4a i 4b. Pole mówi, że dług jest takim kosztem.
        return ("metoda_kasowa", PIT_26I_20_2)
    return None


def _dwa_lata(r: Rachunek, d: DaneWarunkow) -> bool:
    daty = tuple(dzien for dzien in (d.data_faktury, d.data_umowy) if dzien is not None)
    if not daty:
        raise Odmowa(
            kod="pit.zly_dlug_brak_daty",
            komunikat="Brak daty faktury i umowy.",
            co_dalej="Podaj co najmniej jedną z nich.",
            pole="data_faktury",
        )
    # Liczy się późniejsza czynność, bo od jej końca roku biegną dwa lata (art. 26i ust. 10 pkt 2).
    koniec_roku = r.koniec_roku("koniec_roku_pozniejszej", "Koniec roku późniejszej czynności", max(daty), (PIT_26I_10_2,))
    lata = r.przepis("pit.zly_dlug_lata_od_faktury")
    koniec = r.przesun("koniec_dwoch_lat", "Koniec dwóch lat", koniec_roku, lata, (PIT_26I_10_2,))
    return r.porownaj_dni(
        "dwa_lata",
        "Dzień badania nie później niż koniec dwóch lat",
        d.dzien_badania,
        Relacja.NIE_WIEKSZE,
        koniec,
        (PIT_26I_10_2,),
    )


def _czesc_dlugu(r: Rachunek, d: DaneWarunkow) -> Kwota:
    wartosc = r.dana("wartosc_w_ksiedze", "Wartość w księdze", d.wartosc_w_ksiedze, Jednostka.ZL)
    brutto = r.dana("brutto", "Wartość faktury brutto", d.brutto, Jednostka.ZL)
    nieuregulowane = r.dana("nieuregulowane", "Kwota nieuregulowana", d.nieuregulowane, Jednostka.ZL)
    licznik = r.dana("udzial_licznik", "Udział, licznik", Decimal(d.udzial_licznik), Jednostka.SZTUKI)
    mianownik = r.dana("udzial_mianownik", "Udział, mianownik", Decimal(d.udzial_mianownik), Jednostka.SZTUKI)
    # Udział wchodzi w iloczyny przed dzieleniem, a dzieli się raz, więc zaokrąglenie do groszy nie zależy od kolejności.
    wartosc_udzialu = r.iloczyn(
        "wartosc_razy_licznik", "Wartość razy udział, licznik", wartosc, licznik, przepisy=(PIT_26I_17,)
    )
    brutto_udzialu = r.iloczyn(
        "brutto_razy_mianownik", "Brutto razy udział, mianownik", brutto, mianownik, przepisy=(PIT_26I_17,)
    )
    surowa = r.proporcja(
        "czesc_przed_zaokragleniem",
        "Część długu przed zaokrągleniem",
        wartosc_udzialu,
        nieuregulowane,
        brutto_udzialu,
        (PIT_26I_1, PIT_26I_17),
    )
    return r.zaokraglij(
        "czesc_dlugu", "Część długu objęta ulgą", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_26I_1, PIT_26I_17)
    )


def _brak_ulgi(r: Rachunek, powod: str, podstawa: Podstawa, zdanie: str) -> Obliczenie:
    r.ustal("powod", "Powód braku ulgi w tym roku", powod, zdanie, (podstawa,))
    return r.wynik(r.zero("kwota_ulgi", "Kwota ulgi", zdanie, (podstawa,)))


def _data_ustalenia(o: Obliczenie, klucz: str) -> date:
    wartosc = o.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie ma daty.")
    return wartosc


def zle_dlugi_roczne(r: Rachunek, d: DaneZlychDlugow) -> Obliczenie:
    _sprawdz_kwoty_roku(d)
    lata = r.przepis("pit.zly_dlug_lata_przeniesienia")
    podstawa = r.dana("podstawa_po_ulgach", "Podstawa po ulgach", d.podstawa_po_ulgach, Jednostka.ZL)
    strata = r.dana("strata_ze_zrodla", "Strata ze źródła", d.strata_ze_zrodla, Jednostka.ZL)
    wierzytelnosci = r.dana("wierzytelnosci", "Kwota ulgi z wierzytelności", d.wierzytelnosci, Jednostka.ZL)
    zobowiazania = r.dana("zobowiazania", "Kwota ulgi ze zobowiązań", d.zobowiazania, Jednostka.ZL)
    wierzytelnosci_uregulowane = r.dana(
        "wierzytelnosci_uregulowane", "Wierzytelności uregulowane w roku", d.wierzytelnosci_uregulowane, Jednostka.ZL
    )
    zobowiazania_uregulowane = r.dana(
        "zobowiazania_uregulowane", "Zobowiązania uregulowane w roku", d.zobowiazania_uregulowane, Jednostka.ZL
    )
    # Doliczenia (ust. 1 pkt 2, ust. 7) podnoszą podstawę albo zmniejszają stratę. Prawo roku (ust. 1 pkt 1, ust. 8)
    # zmniejsza podstawę albo zwiększa stratę (ust. 2 pkt 1).
    doliczenia = r.suma(
        "doliczenia",
        "Doliczenia: zobowiązania i uregulowane wierzytelności",
        zobowiazania,
        wierzytelnosci_uregulowane,
        przepisy=(PIT_26I_1, PIT_26I_7),
    )
    prawo_roku = r.suma(
        "prawo_roku",
        "Prawo roku: wierzytelności i uregulowane zobowiązania",
        wierzytelnosci,
        zobowiazania_uregulowane,
        przepisy=(PIT_26I_1, PIT_26I_8),
    )
    reszty_wazne = r.suma(
        "reszty_wazne", "Ważne reszty z lat poprzednich", *_wazne_reszty(r, d.reszty, lata), przepisy=(PIT_26I_3,)
    )
    if strata.wartosc == 0:
        # Bez straty prawo roku zmniejsza podstawę, a niewykorzystana jego część przechodzi dalej.
        zmniejszenie_roku = r.mniejsza(
            "zmniejszenie_roku", "Zmniejszenie podstawy z prawa roku", prawo_roku, podstawa,
            przepisy=(PIT_26I_1, PIT_26I_3),
        )
        zwiekszenie = r.suma(
            "zwiekszenie",
            "Zwiększenie podstawy z zobowiązań i uregulowanych wierzytelności",
            doliczenia,
            przepisy=(PIT_26I_1, PIT_26I_4, PIT_26I_7),
        )
        strata_po = r.zero("strata_po", "Strata po zmniejszeniach", "brak straty ze źródła", (PIT_26I_2,))
        prawo_niewykorzystane = r.roznica(
            "prawo_niewykorzystane", "Niewykorzystane prawo roku", prawo_roku, zmniejszenie_roku, przepisy=(PIT_26I_3,)
        )
    else:
        # Najpierw zwiększenie straty, potem jej zmniejszenie, tak jak stoi w ust. 2 pkt 1 i 2.
        strata_zwiekszona = r.suma(
            "strata_zwiekszona", "Strata zwiększona o prawo roku", strata, prawo_roku, przepisy=(PIT_26I_2, PIT_26I_8)
        )
        zmniejszenie_straty = r.mniejsza(
            "zmniejszenie_straty", "Zmniejszenie straty o doliczenia", doliczenia, strata_zwiekszona,
            przepisy=(PIT_26I_2, PIT_26I_7),
        )
        zwiekszenie = r.roznica(
            "zwiekszenie", "Różnica podnosząca podstawę z innych źródeł", doliczenia, zmniejszenie_straty,
            przepisy=(PIT_26I_4, PIT_26I_7),
        )
        strata_po = r.roznica(
            "strata_po", "Strata po zmniejszeniach", strata_zwiekszona, zmniejszenie_straty, przepisy=(PIT_26I_2,)
        )
        # Całe prawo roku weszło do straty, więc z podstawy nic nie odejmuje i nic nie zostaje.
        zmniejszenie_roku = r.zero(
            "zmniejszenie_roku", "Zmniejszenie podstawy z prawa roku", "całe prawo roku weszło do straty", (PIT_26I_2,)
        )
        prawo_niewykorzystane = r.zero(
            "prawo_niewykorzystane", "Niewykorzystane prawo roku", "całe prawo roku weszło do straty", (PIT_26I_2,)
        )
    podstawa_po_roku = r.roznica(
        "podstawa_po_zmniejszeniu_roku", "Podstawa po zmniejszeniu z prawa roku", podstawa, zmniejszenie_roku,
        przepisy=(PIT_26I_3,),
    )
    zmniejszenie_z_lat = r.mniejsza(
        "zmniejszenie_z_lat", "Zmniejszenie z ważnych reszt", reszty_wazne, podstawa_po_roku,
        przepisy=(PIT_26I_3, PIT_26I_8),
    )
    zmniejszenie = r.suma(
        "zmniejszenie", "Zmniejszenie podstawy razem", zmniejszenie_roku, zmniejszenie_z_lat, przepisy=(PIT_26I_3,)
    )
    reszta_wazna = r.roznica(
        "reszta_wazna_niewykorzystana", "Niewykorzystane ważne reszty", reszty_wazne, zmniejszenie_z_lat,
        przepisy=(PIT_26I_3,),
    )
    reszta_razem = r.suma(
        "reszta_razem", "Niewykorzystane prawo roku i ważne reszty", prawo_niewykorzystane, reszta_wazna,
        przepisy=(PIT_26I_3,),
    )
    return r.wynik(zmniejszenie_roku, zmniejszenie_z_lat, zmniejszenie, zwiekszenie, strata_po, reszta_razem)


def _sprawdz_kwoty_roku(d: DaneZlychDlugow) -> None:
    kwoty: list[tuple[str, Decimal]] = [
        ("podstawa_po_ulgach", d.podstawa_po_ulgach),
        ("strata_ze_zrodla", d.strata_ze_zrodla),
        ("wierzytelnosci", d.wierzytelnosci),
        ("zobowiazania", d.zobowiazania),
        ("wierzytelnosci_uregulowane", d.wierzytelnosci_uregulowane),
        ("zobowiazania_uregulowane", d.zobowiazania_uregulowane),
    ]
    kwoty.extend(("reszty", reszta.kwota) for reszta in d.reszty)
    for pole, kwota in kwoty:
        if kwota < 0:
            raise Odmowa(
                kod="pit.kwota_ujemna",
                komunikat="Kwota złego długu w roku nie może być ujemna.",
                co_dalej="Wpisz kwotę bez znaku minus.",
                pole=pole,
            )


def _wazne_reszty(r: Rachunek, reszty: tuple[ResztaDlugu, ...], lata: Kwota) -> tuple[Kwota, ...]:
    # Reszty z jednego roku mają tę samą ważność, więc zlicza się je razem pod jednym kluczem roku.
    po_roku: dict[int, Decimal] = {}
    for reszta in reszty:
        po_roku[reszta.rok_prawa] = po_roku.get(reszta.rok_prawa, Decimal(0)) + reszta.kwota
    wazne: list[Kwota] = []
    for rok, kwota in po_roku.items():
        reszta_roku = r.dana(f"reszta.{rok}", f"Nieodliczona reszta z roku {rok}", kwota, Jednostka.ZL)
        # Reszta wygasa po 3 latach od końca roku, w którym powstało prawo (art. 26i ust. 3 i 8).
        koniec = r.przesun(
            f"koniec_przeniesienia.{rok}", "Koniec okresu przeniesienia", date(rok, 12, 31), lata, (PIT_26I_3,)
        )
        if r.porownaj_dni(
            f"reszta_wazna.{rok}", "Reszta z roku nadal ważna", r.dzien, Relacja.NIE_WIEKSZE, koniec, (PIT_26I_3,)
        ):
            wazne.append(reszta_roku)
    return tuple(wazne)


ZLY_DLUG_WARUNKI = Wybor[DaneWarunkow](
    klucz="pit.zly_dlug_warunki",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)), zly_dlug_warunki, Okno(OD, None)),
        _brak_ryczalt(),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

ZLY_DLUG_POZYCJA = Wybor[DanePozycjiDlugu](
    klucz="pit.zly_dlug_pozycja",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)), zly_dlug_pozycja, Okno(OD, None)),
        _brak_ryczalt(),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

ZLE_DLUGI_ROCZNE = Wybor[DaneZlychDlugow](
    klucz="pit.zle_dlugi_roczne",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)), zle_dlugi_roczne, Okno(OD, None)),
        _brak_ryczalt(),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneWarunkow] | Wybor[DanePozycjiDlugu] | Wybor[DaneZlychDlugow], ...] = (
    ZLY_DLUG_WARUNKI,
    ZLY_DLUG_POZYCJA,
    ZLE_DLUGI_ROCZNE,
)
