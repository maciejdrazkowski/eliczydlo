"""Reguła zatorów płatniczych ryczałtu: zmniejszenie i zwiększenie przychodu z wierzytelności i zobowiązań.

Reguła nic nie zapisuje i nie czyta bazy. Stan z poprzednich okresów wchodzi w `PozycjaZatoru.stan`, a wynik niesie kwoty,
które usługa zapisze. `uzyte.<klucz>.<rok>` to część prawa odliczona w tym okresie, a `reszta.<klucz>.<rok>` to część,
która zostaje na następne lata albo przepada po końcu okresu.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_zatory import DaneZatorow, PozycjaZatoru, RodzajZatoru, StanZatoru
from eliczydlo.moduly.ryczalt.podstawy import (
    RYCZ_11_4,
    RYCZ_11_5,
    RYCZ_11_6,
    RYCZ_11_7,
    RYCZ_11_8,
    RYCZ_11_9,
    RYCZ_11_10,
    RYCZ_11_11,
    RYCZ_11_12,
    RYCZ_11_13,
    RYCZ_11_14,
    RYCZ_11_15,
    RYCZ_11_16,
    RYCZ_11_17,
    RYCZ_11_20,
    RYCZ_11_21,
    RYCZ_21_3F,
)
from eliczydlo.moduly.ryczalt.reguly_wspolne import OD, PozycjaPodzialu, _podziel, formy_ryczaltu
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

KLUCZ_WYBORU = "ryczalt.zatory"
_KLUCZ_DNI = "ryczalt.zatory_dni"
_KLUCZ_PRZENIESIENIA = "ryczalt.zatory_przeniesienie"
_KLUCZ_WIEKU = "ryczalt.zatory_wiek_dokumentu"

KODY_ODMOW: tuple[str, ...] = (
    "ryczalt.zator_brak_odpowiedzi",
    "ryczalt.zator_nadplata",
    "ryczalt.zator_brak_stawki",
)

_POWOD_BRAK_PRAWA = "Prawo do zmniejszenia albo zwiększenia nie powstaje w tym okresie."
_POWOD_BRAK_STANU = "Pozycja nie była ujęta w poprzednim okresie, więc nic nie zmienia przychodu."
_POWOD_STAN = "Kwota nie powstaje w tym okresie, bo prawo powstało wcześniej."
_POWOD_NOWE_PRAWO = "Zapłaty są już uwzględnione w kwocie powstałej w tym okresie."
_POWOD_ZOBOWIAZANIE_STAN = "Zobowiązanie zwiększyło przychód wcześniej, a w tym okresie tylko zmniejsza."
_POWOD_WIERZYTELNOSC_NOWA = "Wierzytelność w okresie powstania prawa tylko zmniejsza przychód."


@dataclass(frozen=True, slots=True)
class _Zmniejszenie:
    # Zmniejszenie albo reszta czekająca na wykorzystanie. Wykorzystuje się je po roku, dniu prawa i kluczu.
    klucz: str
    rok: int
    dzien: date
    kwota: Kwota
    # Ostatni dzień odliczenia reszty z lat poprzednich. Zmniejszenie z tego okresu go nie ma.
    ostatni_dzien: date | None = None


@dataclass(frozen=True, slots=True)
class _Rozliczenie:
    uzyte: Kwota
    reszta: Kwota
    zostaje: bool


@dataclass(frozen=True, slots=True)
class _Wklad:
    # `nowe` to zmniejszenie powstałe w tym okresie, a `stare` to pary (rok prawa, reszta) z poprzednich lat.
    klucz: str
    dzien: date
    ujeto: Kwota
    splaty: Kwota
    zwiekszenie: Kwota
    nowe: Kwota | None
    stare: tuple[tuple[int, Kwota], ...]


def zatory_platnicze(r: Rachunek, d: DaneZatorow) -> Obliczenie:
    if len(d.wagi) != len(d.czesci):
        raise ValueError("Każda część przychodu ma jedną wagę, więc wagi i części mają tę samą długość.")
    if len({p.klucz for p in d.pozycje}) != len(d.pozycje):
        raise ValueError("Klucze pozycji zatorów nie mogą się powtarzać.")
    dni = r.przepis(_KLUCZ_DNI)
    lata_przeniesienia = r.przepis(_KLUCZ_PRZENIESIENIA)
    lata_wieku = r.przepis(_KLUCZ_WIEKU)

    kolejnosc = sorted(range(len(d.pozycje)), key=lambda i: d.pozycje[i].klucz)
    wklady = tuple(_pozycja(r, d, i, d.pozycje[i], dni, lata_wieku) for i in kolejnosc)

    rok_okresu = d.okres.od.year
    nowe = tuple(_Zmniejszenie(w.klucz, rok_okresu, w.dzien, w.nowe) for w in wklady if w.nowe is not None)
    stare = tuple(_Zmniejszenie(w.klucz, rok, w.dzien, kwota) for w in wklady for rok, kwota in w.stare)
    wazne, niewazne = _waznosc(r, d, stare, lata_przeniesienia)

    indeksy_d = tuple(i for i, czesc in enumerate(d.czesci) if czesc.zrodlo is ZrodloPrzychodu.DZIALALNOSC)
    zwiekszenia = r.suma("zwiekszenia", "Zwiększenie przychodu", *(w.zwiekszenie for w in wklady))
    if zwiekszenia.wartosc > 0 and sum((d.wagi[i] for i in indeksy_d), Decimal(0)) == 0:
        raise Odmowa(
            "ryczalt.zator_brak_stawki",
            "W tym roku nie ma przychodu, więc nie wiadomo, jaką stawką objąć zwiększenie.",
            "Ustal stawkę z doradcą.",
        )
    wagi = tuple(
        r.dana(f"waga.{czesc.kod}", f"Waga części: {czesc.kod}", d.wagi[i], Jednostka.ZL)
        for i, czesc in enumerate(d.czesci)
    )
    przychody = tuple(
        r.dana(f"przychod.{czesc.kod}", f"Przychód części: {czesc.kod}", czesc.przychod, Jednostka.ZL)
        for czesc in d.czesci
    )

    # Zwiększenie dzieli się tylko na części działalności, bez granic (art. 11 ust. 13a).
    zw_czesci = _podziel(
        r, "zwiekszenia_czesci", "Zwiększenie przychodu", zwiekszenia,
        tuple(PozycjaPodzialu(d.czesci[i].kod, wagi[i], None) for i in indeksy_d),
    )
    zwiekszenia_d = dict(zip(indeksy_d, zw_czesci, strict=True))
    dostepne = {
        i: r.suma(
            f"dostepne.{d.czesci[i].kod}", f"Pozostało do odliczeń: {d.czesci[i].kod}",
            przychody[i], zwiekszenia_d[i],
        )
        for i in indeksy_d
    }
    dostepne_suma = r.suma("dostepne_dzialalnosci", "Pozostało do odliczeń z działalności", *dostepne.values())

    zmniejszenia = r.suma("zmniejszenia", "Zmniejszenie przychodu z zatorów", *(z.kwota for z in nowe))
    zmniejszenia_uzyte = r.mniejsza(
        "zmniejszenia_uzyte", "Zmniejszenie przychodu", zmniejszenia, dostepne_suma, przepisy=(RYCZ_21_3F,)
    )
    rozl_nowe = _wykorzystaj(r, d.okres.do, zmniejszenia_uzyte, nowe)

    # Reszty z poprzednich lat idą po zmniejszeniach z tego okresu, a tylko te, które jeszcze nie wygasły.
    reszty_wazne = r.suma("reszty_wazne", "Reszta z poprzednich lat ważna w tym okresie", *(z.kwota for z in wazne))
    po_zmniejszeniach = r.roznica(
        "dostepne_po_zmniejszeniach", "Pozostało po zmniejszeniach", dostepne_suma, zmniejszenia_uzyte
    )
    reszty_uzyte = r.mniejsza(
        "reszty_uzyte", "Odliczona reszta z poprzednich lat", reszty_wazne, po_zmniejszeniach
    )
    rozl_stare = _wykorzystaj(r, d.okres.do, reszty_uzyte, wazne)

    zmn_czesci = _podziel(
        r, "zmniejszenia_czesci", "Zmniejszenie przychodu", zmniejszenia_uzyte,
        tuple(PozycjaPodzialu(d.czesci[i].kod, wagi[i], dostepne[i]) for i in indeksy_d),
    )
    zmn_d = dict(zip(indeksy_d, zmn_czesci, strict=True))
    # Granica reszt to to, co zostało w części po zmniejszeniach z tego okresu.
    po_zmn = {
        i: r.roznica(
            f"po_zmniejszeniu.{d.czesci[i].kod}", f"Pozostało po zmniejszeniu: {d.czesci[i].kod}",
            dostepne[i], zmn_d[i],
        )
        for i in indeksy_d
    }
    reszty_czesci = _podziel(
        r, "reszty_czesci", "Odliczona reszta z poprzednich lat", reszty_uzyte,
        tuple(PozycjaPodzialu(d.czesci[i].kod, wagi[i], po_zmn[i]) for i in indeksy_d),
    )
    reszty_d = dict(zip(indeksy_d, reszty_czesci, strict=True))

    po_zatorach: list[Kwota] = []
    for i, czesc in enumerate(d.czesci):
        nazwa = f"Przychód po zatorach, stawka {wartosc_tekst(czesc.stawka, Jednostka.ULAMEK)}"
        if i in dostepne:
            po_zatorach.append(r.roznica(f"po_zatorach.{czesc.kod}", nazwa, dostepne[i], zmn_d[i], reszty_d[i]))
        else:
            # Części najmu prywatnego nie dotyczą zatorów, więc zostają bez zmian.
            po_zatorach.append(r.suma(f"po_zatorach.{czesc.kod}", nazwa, przychody[i]))

    wykorzystane = (*rozl_nowe, *rozl_stare)
    # Reszta, której ostatni dzień odliczenia nie jest późniejszy niż koniec okresu, przepada po nim i nie zostaje.
    nierozliczone = r.suma(
        "nierozliczone", "Zostaje na następne lata", *(rozl.reszta for rozl in wykorzystane if rozl.zostaje)
    )
    reszty_niewazne = tuple(
        r.roznica(f"reszta.{z.klucz}.{z.rok}", "Zostaje na następne lata", z.kwota) for z in niewazne
    )

    return r.wynik(
        *po_zatorach,
        zwiekszenia,
        zmniejszenia_uzyte,
        reszty_uzyte,
        nierozliczone,
        *(kwota for w in wklady for kwota in (w.ujeto, w.splaty, w.zwiekszenie)),
        *(kwota for rozl in wykorzystane for kwota in (rozl.uzyte, rozl.reszta)),
        *reszty_niewazne,
    )


def _pozycja(
    r: Rachunek, d: DaneZatorow, indeks: int, p: PozycjaZatoru, dni: Kwota, lata_wieku: Kwota
) -> _Wklad:
    k = p.klucz
    if p.rodzaj is RodzajZatoru.ZOBOWIAZANIE and not p.korzysta:
        raise ValueError(f"Zobowiązanie {k} zawsze jest objęte regułą, więc korzysta musi być True.")
    if sum((z.kwota for z in p.zaplaty), Decimal(0)) > p.brutto:
        raise Odmowa(
            "ryczalt.zator_nadplata",
            "Zapłaty są większe od kwoty dokumentu.",
            "Popraw kwotę zapłaty.",
            pole=f"pozycje.{indeks}.zaplaty",
        )
    kwota = r.dana(f"kwota.{k}", f"Kwota dokumentu: {p.numer}", p.kwota, Jednostka.ZL)
    brutto = r.dana(f"brutto.{k}", f"Cała kwota dokumentu: {p.numer}", p.brutto, Jednostka.ZL)
    zaplaty = tuple(
        r.dana(f"zaplata.{k}.{n}", f"Zapłata: {p.numer}", z.kwota, Jednostka.ZL) for n, z in enumerate(p.zaplaty)
    )
    licznik = r.dana(f"udzial.{k}.licznik", f"Udział, licznik: {p.numer}", p.udzial_licznik, Jednostka.ULAMEK)
    mianownik = r.dana(f"udzial.{k}.mianownik", f"Udział, mianownik: {p.numer}", p.udzial_mianownik, Jednostka.ULAMEK)

    # Dzień liczy się od dnia po terminie, więc przesunięcie o 90 dni daje 90. dzień (art. 11 ust. 11).
    dzien = r.przesun(
        f"dzien_prawa.{k}", f"Dzień powstania prawa: {p.numer}", p.termin_zaplaty, dni,
        (RYCZ_11_4, RYCZ_11_11, RYCZ_11_15),
    )
    if p.przychod_kasowy is True and p.dzien_przychodu_kasowego is not None:
        dzien = p.dzien_przychodu_kasowego
        r.ustal(
            f"dzien_prawa_kasowy.{k}", "Dzień przychodu kasowego", dzien,
            "Prawo powstaje w dniu przychodu kasowego.", (RYCZ_11_21,),
        )
    if d.koniec_rozliczen is not None and d.koniec_rozliczen < dzien:
        # Prawo powstaje dopiero po 90. dniu, który kończy się z upływem tego dnia (art. 11 ust. 4 i 11). Zeznanie złożone w tym dniu
        # go jeszcze nie obejmuje, więc 90. dzień musi być przed złożeniem (art. 11 ust. 13).
        # Jeśli nie, pozycji w tym zeznaniu nie ma; u dłużnika wynik ma uwagę, a korekta zeznania ujmie ją po 90 dniach.
        # Przy dniu przychodu kasowego (ust. 21) tej kontroli nie ma.
        jest_dzien_90 = p.przychod_kasowy is not True or p.dzien_przychodu_kasowego is None
        if jest_dzien_90 and not r.porownaj_dni(
            f"po_zlozeniu.{k}", "Dzień prawa przed złożeniem zeznania", dzien, Relacja.MNIEJSZE,
            d.dzien_zlozenia, (RYCZ_11_13,),
        ):
            if p.rodzaj is RodzajZatoru.ZOBOWIAZANIE:
                r.ustal(
                    f"uwaga.{k}", "Uwaga: trzeba poprawić zeznanie", "po_zlozeniu",
                    "W dniu zeznania nie minęło 90 dni. Gdy miną, popraw to zeznanie.", (RYCZ_11_4, RYCZ_11_13),
                )
            return _nieaktywna(
                r, k, dzien, "Prawo powstaje po złożeniu zeznania, więc w tym zeznaniu pozycji nie ma.",
            )
        dzien = d.koniec_rozliczen
        r.ustal(
            f"koniec_rozliczen.{k}", "Koniec rozliczeń", dzien,
            "Prawo powstaje najpóźniej na koniec rozliczeń.", (RYCZ_11_13,),
        )

    stan = p.stan
    if stan is not None and dzien >= d.okres.od:
        raise ValueError(
            f"Pozycja {k} ma stan z wcześniejszego okresu, a jej prawo powstaje {dzien:%d.%m.%Y}."
        )
    if dzien > d.okres.do:
        return _nieaktywna(r, k, dzien, _POWOD_BRAK_PRAWA)
    if dzien < d.okres.od:
        if stan is None:
            return _nieaktywna(r, k, dzien, _POWOD_BRAK_STANU)
        return _po_ujeciu(r, d, p, stan, dzien, kwota, brutto, zaplaty, licznik, mianownik)
    return _nowe_prawo(r, d, indeks, p, dzien, kwota, brutto, zaplaty, licznik, mianownik, lata_wieku)


def _nieaktywna(r: Rachunek, klucz: str, dzien: date, powod: str) -> _Wklad:
    return _Wklad(
        klucz=klucz,
        dzien=dzien,
        ujeto=r.zero(f"ujeto.{klucz}", "Nieuregulowana kwota", powod, ()),
        splaty=r.zero(f"splaty.{klucz}", "Zapłaty w tym okresie", powod, ()),
        zwiekszenie=r.zero(f"zwiekszenie.{klucz}", "Zwiększenie przychodu", powod, ()),
        nowe=None,
        stare=(),
    )


def _nowe_prawo(
    r: Rachunek,
    d: DaneZatorow,
    indeks: int,
    p: PozycjaZatoru,
    dzien: date,
    kwota: Kwota,
    brutto: Kwota,
    zaplaty: tuple[Kwota, ...],
    licznik: Kwota,
    mianownik: Kwota,
    lata_wieku: Kwota,
) -> _Wklad:
    k = p.klucz
    wierzytelnosc = p.rodzaj is RodzajZatoru.WIERZYTELNOSC
    if p.korzysta:
        _sprawdz_odpowiedzi(indeks, p, wierzytelnosc)
    pominiecie = _powod_pominiecia(r, d, p, dzien, lata_wieku, wierzytelnosc)
    if pominiecie is not None:
        powod, przepisy = pominiecie
        r.ustal(f"pomija.{k}", "Pozycja pominięta", powod, powod, przepisy)
        return _nieaktywna(r, k, dzien, powod)

    zaplacono = r.suma(
        f"zaplacono_do_zlozenia.{k}", "Zapłaty do dnia złożenia",
        *(zk for z, zk in zip(p.zaplaty, zaplaty, strict=True) if z.dzien <= d.dzien_zlozenia),
    )
    nieuregulowana = _nieuregulowana(r, k, kwota, brutto, zaplacono)
    ujeto = r.proporcja(f"ujeto.{k}", "Nieuregulowana kwota", nieuregulowana, licznik, mianownik, (RYCZ_11_14,))
    if wierzytelnosc:
        nowe = r.suma(
            f"nowe_zmniejszenie.{k}", "Zmniejszenie przychodu z wierzytelności", ujeto,
            przepisy=(RYCZ_11_4, RYCZ_11_6),
        )
        zwiekszenie = r.zero(
            f"zwiekszenie.{k}", "Zwiększenie przychodu", _POWOD_WIERZYTELNOSC_NOWA, (RYCZ_11_8,)
        )
        return _Wklad(
            klucz=k,
            dzien=dzien,
            ujeto=ujeto,
            splaty=r.zero(f"splaty.{k}", "Zapłaty w tym okresie", _POWOD_NOWE_PRAWO, ()),
            zwiekszenie=zwiekszenie,
            nowe=nowe,
            stare=(),
        )
    zwiekszenie = r.suma(f"zwiekszenie.{k}", "Zwiększenie przychodu", ujeto, przepisy=(RYCZ_11_4, RYCZ_11_7))
    return _Wklad(
        klucz=k,
        dzien=dzien,
        ujeto=ujeto,
        splaty=r.zero(f"splaty.{k}", "Zapłaty w tym okresie", _POWOD_NOWE_PRAWO, ()),
        zwiekszenie=zwiekszenie,
        nowe=None,
        stare=(),
    )


def _nieuregulowana(r: Rachunek, k: str, kwota: Kwota, brutto: Kwota, zaplacono: Kwota) -> Kwota:
    nazwa = "Nieuregulowana część dokumentu"
    if zaplacono.wartosc == 0:
        return r.roznica(f"nieuregulowana.{k}", nazwa, kwota)
    # Gdy kwota to cały dokument, odejmuje się zapłaty bez dzielenia, żeby nie dokładać zaokrągleń.
    if kwota.wartosc == brutto.wartosc:
        return r.roznica(f"nieuregulowana.{k}", nazwa, brutto, zaplacono)
    do_zaplaty = r.roznica(f"brutto_bez_zaplat.{k}", "Cała kwota bez zapłat", brutto, zaplacono)
    return r.proporcja(f"nieuregulowana.{k}", nazwa, kwota, do_zaplaty, brutto, (RYCZ_11_16,))


def _po_ujeciu(
    r: Rachunek,
    d: DaneZatorow,
    p: PozycjaZatoru,
    stan: StanZatoru,
    dzien: date,
    kwota: Kwota,
    brutto: Kwota,
    zaplaty: tuple[Kwota, ...],
    licznik: Kwota,
    mianownik: Kwota,
) -> _Wklad:
    k = p.klucz
    wierzytelnosc = p.rodzaj is RodzajZatoru.WIERZYTELNOSC
    # Zapłaty z tego okresu. To, co rozliczono wcześniej, jest w stan.splacono i ogranicza kwotę przez do_splaty (art. 11 ust. 8).
    # Zapłata przed złożeniem zeznania za rok odliczenia nie jest wliczona w to zeznanie, więc zwiększa przychód w roku zapłaty.
    # Po końcu rozliczeń nie ma następnego okresu, więc zapłaty do złożenia zeznania zostają w ostatnim okresie.
    gorna = d.okres.do
    if d.koniec_rozliczen is not None and d.okres.do >= d.koniec_rozliczen:
        gorna = max(d.okres.do, d.dzien_zlozenia)
    wplaty = tuple(
        zk for z, zk in zip(p.zaplaty, zaplaty, strict=True)
        if d.okres.od <= z.dzien <= gorna
    )
    zaplacono = r.suma(f"zaplacono_w_okresie.{k}", "Zapłaty w tym okresie", *wplaty)
    czesc_kwoty = r.proporcja(
        f"splaty_kwota.{k}", "Część kwoty odpowiadająca zapłatom", kwota, zaplacono, brutto, (RYCZ_11_16,)
    )
    udzial = r.proporcja(f"splaty_udzial.{k}", "Część kwoty po udziale", czesc_kwoty, licznik, mianownik, (RYCZ_11_14,))
    ujeto_stanu = r.dana(f"ujeto_stanu.{k}", "Kwota ujęta wcześniej", stan.ujeto, Jednostka.ZL)
    splacono_stanu = r.dana(f"splacono_stanu.{k}", "Część już rozliczona zapłatami", stan.splacono, Jednostka.ZL)
    do_splaty = r.roznica(f"do_splaty.{k}", "Pozostało do rozliczenia zapłatami", ujeto_stanu, splacono_stanu)
    splaty = r.mniejsza(f"splaty.{k}", "Zapłaty w tym okresie", udzial, do_splaty, przepisy=(RYCZ_11_16,))
    ujeto = r.zero(f"ujeto.{k}", "Nieuregulowana kwota", _POWOD_STAN, ())

    if wierzytelnosc:
        if len(stan.reszty) > 1:
            raise ValueError(f"Wierzytelność {k} ma więcej niż jedną resztę.")
        if stan.reszty:
            przed = r.dana(
                f"reszta_przed.{k}.{stan.reszty[0].rok_prawa}", f"Reszta z roku {stan.reszty[0].rok_prawa}",
                stan.reszty[0].kwota, Jednostka.ZL,
            )
        else:
            przed = r.zero(f"reszta_przed.{k}", "Reszta z poprzednich lat", "Nie ma reszty z poprzednich lat.", ())
        # Ustawa nie mówi, czego dotyczy zapłata części. Odczyt ostrożniejszy: najpierw oddaje się kwotę już odliczoną
        # (art. 11 ust. 8), a dopiero nadwyżka zdejmuje resztę.
        odliczone = r.roznica(f"odliczone.{k}", "Kwota odliczona wcześniej", do_splaty, przed)
        zwiekszenie = r.mniejsza(f"zwiekszenie.{k}", "Zwiększenie przychodu", splaty, odliczone, przepisy=(RYCZ_11_8,))
        zdjeta = r.roznica(f"reszta_zdjeta.{k}", "Reszta zdjęta zapłatą", splaty, zwiekszenie, przepisy=(RYCZ_11_8,))
        stare: tuple[tuple[int, Kwota], ...] = ()
        if stan.reszty:
            rok = stan.reszty[0].rok_prawa
            po_zaplatach = r.roznica(f"reszta_po_zaplatach.{k}.{rok}", "Reszta po zapłatach", przed, zdjeta)
            stare = ((rok, po_zaplatach),)
        return _Wklad(
            klucz=k, dzien=dzien, ujeto=ujeto, splaty=splaty, zwiekszenie=zwiekszenie, nowe=None, stare=stare,
        )

    zwiekszenie = r.zero(f"zwiekszenie.{k}", "Zwiększenie przychodu", _POWOD_ZOBOWIAZANIE_STAN, ())
    # Reszta z roku tego okresu idzie do `nowe` razem z zapłatami. W `stare` zostaje tylko inny rok, bo dwie pozycje z tym
    # samym rokiem prawa dawałyby ten sam klucz odliczenia.
    biezaca = tuple(z for z in stan.reszty if z.rok_prawa == d.okres.od.year)
    poprzednie = tuple(z for z in stan.reszty if z.rok_prawa != d.okres.od.year)
    reszta_biezaca = r.suma(
        f"reszta_biezaca.{k}",
        "Reszta z roku tego okresu",
        *(r.dana(f"reszta_przed.{k}.{z.rok_prawa}", f"Reszta z roku {z.rok_prawa}", z.kwota, Jednostka.ZL) for z in biezaca),
    )
    nowe = r.suma(
        f"nowe_zmniejszenie.{k}", "Zmniejszenie przychodu z zobowiązania", splaty, reszta_biezaca, przepisy=(RYCZ_11_9,)
    )
    stare = tuple(
        (z.rok_prawa, r.dana(f"reszta_przed.{k}.{z.rok_prawa}", f"Reszta z roku {z.rok_prawa}", z.kwota, Jednostka.ZL))
        for z in poprzednie
    )
    return _Wklad(klucz=k, dzien=dzien, ujeto=ujeto, splaty=splaty, zwiekszenie=zwiekszenie, nowe=nowe, stare=stare)


def _sprawdz_odpowiedzi(indeks: int, p: PozycjaZatoru, wierzytelnosc: bool) -> None:
    _odpowiedz(p.dluznik_w_postepowaniu, indeks, "dluznik_w_postepowaniu")
    _odpowiedz(p.dzialalnosc_w_polsce, indeks, "dzialalnosc_w_polsce")
    _odpowiedz(p.powiazani, indeks, "powiazani")
    if wierzytelnosc:
        _odpowiedz(p.w_kosztach_pit, indeks, "w_kosztach_pit")
        _odpowiedz(p.przychod_kasowy, indeks, "przychod_kasowy")
    else:
        _odpowiedz(p.zakup_towaru, indeks, "zakup_towaru")


def _odpowiedz(wartosc: bool | None, indeks: int, pole: str) -> None:
    if wartosc is None:
        raise Odmowa(
            "ryczalt.zator_brak_odpowiedzi",
            "Brakuje odpowiedzi potrzebnej do rozliczenia zatoru.",
            "Uzupełnij dane tej faktury.",
            pole=f"pozycje.{indeks}.{pole}",
        )


def _powod_pominiecia(
    r: Rachunek, d: DaneZatorow, p: PozycjaZatoru, dzien: date, lata_wieku: Kwota, wierzytelnosc: bool
) -> tuple[str, tuple[Podstawa, ...]] | None:
    if not p.korzysta:
        return "Podatnik nie korzysta z tej pozycji.", (RYCZ_11_4,)
    if p.powiazani:
        return "Strony są powiązane, więc zmniejszenie się nie stosuje.", (RYCZ_11_17,)
    if p.przychod_kasowy and p.dzien_przychodu_kasowego is None:
        return "Przychód kasowy nie ma dnia przychodu, więc pozycja odpada.", (RYCZ_11_20,)
    if p.dluznik_w_postepowaniu:
        return (
            "Dłużnik jest w postępowaniu restrukturyzacyjnym, upadłościowym albo w likwidacji.",
            (RYCZ_11_10,),
        )
    if not p.dzialalnosc_w_polsce:
        return "Działalność nie jest opodatkowana w Polsce.", (RYCZ_11_10,)
    if wierzytelnosc and p.w_kosztach_pit:
        return "Wierzytelność weszła do kosztów uzyskania przychodów.", (RYCZ_11_12,)
    if not wierzytelnosc and not p.zakup_towaru:
        return "Zobowiązanie nie dotyczy zakupu towaru.", (RYCZ_11_4,)
    # Przy dniu przychodu kasowego wiek dokumentu się nie sprawdza (art. 11 ust. 21 zdanie drugie).
    if p.dzien_przychodu_kasowego is None:
        koniec = r.koniec_roku(
            f"koniec_roku_dokumentu.{p.klucz}", "Koniec roku dokumentu", p.data_dokumentu, (RYCZ_11_10,)
        )
        wiek = r.przesun(f"wiek_dokumentu.{p.klucz}", "Wiek dokumentu", koniec, lata_wieku, (RYCZ_11_10,))
        lewy = d.dzien_zlozenia if wierzytelnosc else dzien
        if not r.porownaj_dni(
            f"wiek_ok.{p.klucz}", "Dokument nie jest za stary", lewy, Relacja.NIE_WIEKSZE, wiek, (RYCZ_11_10,)
        ):
            return "Minął wiek dokumentu.", (RYCZ_11_10,)
    return None


def _waznosc(
    r: Rachunek, d: DaneZatorow, stare: tuple[_Zmniejszenie, ...], lata: Kwota
) -> tuple[tuple[_Zmniejszenie, ...], tuple[_Zmniejszenie, ...]]:
    ostatni: dict[int, date] = {}
    wazne: list[_Zmniejszenie] = []
    niewazne: list[_Zmniejszenie] = []
    for z in stare:
        if z.rok not in ostatni:
            koniec = r.koniec_roku(
                f"koniec_roku_prawa.{z.rok}", "Koniec roku powstania prawa", date(z.rok, 1, 1), (RYCZ_11_5,)
            )
            ostatni[z.rok] = r.przesun(
                f"przeniesienie_do.{z.rok}", "Ostatni dzień odliczenia reszty", koniec, lata, (RYCZ_11_5,)
            )
        if r.porownaj_dni(
            f"wazna.{z.klucz}.{z.rok}", "Reszta jeszcze do odliczenia", d.okres.do, Relacja.NIE_WIEKSZE,
            ostatni[z.rok], (RYCZ_11_5,),
        ):
            wazne.append(replace(z, ostatni_dzien=ostatni[z.rok]))
        else:
            niewazne.append(z)
    return tuple(wazne), tuple(niewazne)


def _wykorzystaj(
    r: Rachunek, okres_do: date, pula: Kwota, pozycje: tuple[_Zmniejszenie, ...]
) -> tuple[_Rozliczenie, ...]:
    rozliczenia: list[_Rozliczenie] = []
    zostalo = pula
    for z in sorted(pozycje, key=lambda z: (z.rok, z.dzien, z.klucz)):
        uzyte = r.mniejsza(f"uzyte.{z.klucz}.{z.rok}", f"Odliczone z prawa {z.rok}: {z.klucz}", z.kwota, zostalo)
        # Reszta wygasa po ostatnim dniu odliczenia, więc zostaje tylko wtedy, gdy ten dzień przypada po końcu okresu.
        zostaje = z.ostatni_dzien is None or r.porownaj_dni(
            f"zostaje.{z.klucz}.{z.rok}", "Reszta zostaje po końcu okresu", okres_do, Relacja.MNIEJSZE,
            z.ostatni_dzien, (RYCZ_11_5,),
        )
        nazwa = "Zostaje na następne lata" if zostaje else "Przepada po końcu okresu"
        reszta = r.roznica(f"reszta.{z.klucz}.{z.rok}", nazwa, z.kwota, uzyte)
        zostalo = r.roznica(f"zostalo.{z.klucz}.{z.rok}", "Pozostało do odliczenia", zostalo, uzyte)
        rozliczenia.append(_Rozliczenie(uzyte, reszta, zostaje))
    return tuple(rozliczenia)


ZATORY = Wybor(
    klucz=KLUCZ_WYBORU,
    od=OD,
    wiersze=formy_ryczaltu(zatory_platnicze),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)
