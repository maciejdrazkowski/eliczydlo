"""Reguły przychodu, zwolnienia i kosztów: samochód służbowy, zwolnienie z art. 21 ust. 1 PIT i koszty uzyskania przychodów."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place.dane import Plec
from eliczydlo.moduly.place.dane_przychod import DaneKosztow, DaneSamochodu, DaneZwolnienia, RodzajSamochodu
from eliczydlo.moduly.place.dane_umowa import Kup, RodzajUmowy
from eliczydlo.moduly.place.dane_kadry import PunktArt21
from eliczydlo.moduly.place.podstawy import (
    PIT_12_2B,
    PIT_12_2C,
    PIT_21_1_148,
    PIT_21_1_152,
    PIT_21_1_153,
    PIT_21_1_154,
    PIT_21_44,
    PIT_22_2,
    PIT_22_3B,
    PIT_22_9_3,
    PIT_22_9_4,
    PIT_22_9_5,
    PIT_22_9A,
    PIT_22_9AA,
    PIT_26_1_2,
    PIT_31A_8,
    PIT_32_6,
    ROZ_SKLADEK_5_2,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny od początku 2026 roku, tak jak w pozostałych wyborach płac.
OD = date(2026, 1, 1)

_PODSTAWY_148: tuple[Podstawa, ...] = (PIT_21_1_148, PIT_32_6)
_PODSTAWY_152: tuple[Podstawa, ...] = (PIT_21_1_152, PIT_31A_8)
_PODSTAWY_154: tuple[Podstawa, ...] = (PIT_21_1_154,)
_PODSTAWY_ZWOLNIENIA: tuple[Podstawa, ...] = (
    PIT_21_1_148, PIT_21_1_152, PIT_21_1_153, PIT_21_1_154, PIT_21_44,
)


def samochod_prywatnie(r: Rachunek, d: DaneSamochodu) -> Obliczenie:
    cena_miesiaca = r.wiersz_tabeli("place.samochod_ryczalt", kod=_kod_samochodu(d.rodzaj)).kwota("kwota")
    cena = cena_miesiaca if d.dni is None else _cena_za_dni(r, cena_miesiaca, d.dni)
    odplatnosc = r.dana("odplatnosc", "Odpłatność za prywatny użytek", d.odplatnosc, Jednostka.ZL)
    po_odplatnosci = r.roznica("po_odplatnosci", "Wartość po odpłatności", cena, odplatnosc, przepisy=(PIT_12_2C,))
    zero = r.zero("zero", "Zero", "Przychód nie jest ujemny, więc odpłatność większa od wartości daje zero.", (PIT_12_2C,))
    przychod = r.wieksza("przychod", "Przychód, nie mniej niż zero", po_odplatnosci, zero, przepisy=(PIT_12_2C,))
    return r.wynik(przychod)


def _kod_samochodu(rodzaj: RodzajSamochodu) -> str:
    match rodzaj:
        case RodzajSamochodu.DO_60_KW_ALBO_ELEKTRYCZNY:
            return "do_60_kw_albo_elektryczny"
        case RodzajSamochodu.POZOSTALE:
            return "pozostale"
        case _:
            assert_never(rodzaj)


def _cena_za_dni(r: Rachunek, cena_miesiaca: Kwota, dni: int) -> Kwota:
    calosc = r.przepis("place.samochod_dni_miesiaca")
    if dni < 1 or Decimal(dni) > calosc.wartosc:
        raise Odmowa(
            kod="place.samochod_dni",
            komunikat="Liczba dni musi być od 1 do 30.",
            co_dalej="Za cały miesiąc zostaw pole puste.",
            pole="dni",
            przepisy=(PIT_12_2B,),
        )
    dni_kwota = r.dana("dni", "Dni prywatnego użytku", Decimal(dni), Jednostka.DNI)
    surowa = r.proporcja(
        "cena_za_dni_surowa", "Cena za dni przed zaokrągleniem", cena_miesiaca, dni_kwota, calosc, (PIT_12_2B,),
    )
    # Kwota na liście płac jest w groszach, więc cena za dni wchodzi do listy po zaokrągleniu do grosza.
    return r.zaokraglij("cena_za_dni", "Cena za dni w groszach", surowa, Zaokraglenie.GROSZ_OD_POLOWY, ())


def zwolnienie_art21(r: Rachunek, d: DaneZwolnienia) -> Obliczenie:
    punkt = _punkt(r, d)
    r.ustal(
        "punkt", "Punkt zwolnienia z art. 21 ust. 1 PIT", "brak" if punkt is None else punkt.name,
        _opis_punktu(punkt), _podstawy_punktu(punkt),
    )
    if punkt is None:
        powod = "Żaden punkt zwolnienia nie obowiązuje, więc ta kwota nie jest zwolniona."
        zwolnione = r.zero("zwolnione_wynagrodzenie", "Wynagrodzenie zwolnione", powod, _PODSTAWY_ZWOLNIENIA)
        zasilek = r.zero("zwolniony_zasilek", "Zasiłek macierzyński zwolniony", powod, _PODSTAWY_ZWOLNIENIA)
        return r.wynik(zwolnione, zasilek)
    wynagrodzenie = r.dana("wynagrodzenie", "Wynagrodzenie zwolnionego stosunku", d.wynagrodzenie, Jednostka.ZL)
    zasilek_kwota = r.dana("zasilek_macierzynski", "Zasiłek macierzyński", d.zasilek_macierzynski, Jednostka.ZL)
    wykorzystano = r.dana("wykorzystano", "Zwolnienia osoby w roku wypłaty", d.wykorzystano, Jednostka.ZL)
    limit = r.przepis("rdzen.limit_przychodow_zwolnionych")
    zero = r.zero("zero", "Zero", "Wolny limit nie jest ujemny.", (PIT_21_44,))
    pozostalo = r.roznica("limit_pozostaly", "Limit pozostały w roku", limit, wykorzystano, przepisy=(PIT_21_44,))
    wolny = r.wieksza("wolny_limit", "Wolny limit, nie mniej niż zero", pozostalo, zero, przepisy=(PIT_21_44,))
    r.porownaj(
        "miesci_sie", "Wynagrodzenie mieści się w wolnym limicie", wynagrodzenie, Relacja.NIE_WIEKSZE, wolny,
        (PIT_21_44,),
    )
    # Najpierw zwalnia się wynagrodzenie, a resztę limitu dostaje zasiłek macierzyński.
    zwolnione = r.mniejsza("zwolnione_wynagrodzenie", "Wynagrodzenie zwolnione", wynagrodzenie, wolny, przepisy=(PIT_21_44,))
    reszta = r.roznica("reszta_limitu", "Limit po wynagrodzeniu", wolny, zwolnione, przepisy=(PIT_21_44,))
    zasilek = r.mniejsza(
        "zwolniony_zasilek", "Zasiłek macierzyński zwolniony", zasilek_kwota, reszta, przepisy=(PIT_21_44,),
    )
    return r.wynik(zwolnione, zasilek)


def _punkt(r: Rachunek, d: DaneZwolnienia) -> PunktArt21 | None:
    wiek_mlodych = r.przepis("rdzen.wiek_ulgi_mlodych")
    urodziny_26 = r.przesun("urodziny_26", "Dzień 26. urodzin", d.data_urodzenia, wiek_mlodych, _PODSTAWY_148)
    przed_26 = r.porownaj_dni(
        "przed_26_urodzinami", "Wypłata nie jest po dniu 26. urodzin", r.dzien, Relacja.NIE_WIEKSZE, urodziny_26,
        _PODSTAWY_148,
    )
    # Pkt 148 działa bez oświadczenia, o ile osoba nie zrezygnowała z niego (art. 32 ust. 6).
    if przed_26 and not d.rezygnacja_148:
        return PunktArt21.MLODZI_148
    oswiadczenie = d.oswiadczenie
    match oswiadczenie:
        case None | PunktArt21.MLODZI_148:
            return None
        case PunktArt21.POWROT_152:
            return PunktArt21.POWROT_152 if _powrot(r, d) else None
        case PunktArt21.RODZINA_153:
            return PunktArt21.RODZINA_153
        case PunktArt21.SENIOR_154:
            return PunktArt21.SENIOR_154 if _senior(r, d) else None
        case _:
            assert_never(oswiadczenie)


def _powrot(r: Rachunek, d: DaneZwolnienia) -> bool:
    rok_od = d.rok_od
    rok_do = d.rok_do
    if rok_od is None or rok_do is None:
        raise Odmowa(
            kod="place.powrot_bez_roku",
            komunikat="Zwolnienie po powrocie do Polski nie ma roku początku albo końca.",
            co_dalej="Wpisz w umowie oba lata z oświadczenia osoby.",
            pole="rok_od",
            przepisy=(PIT_31A_8,),
        )
    poczatek = date(rok_od, 1, 1)
    lata = r.przepis("rdzen.ulga_powrot_lata")
    koniec = r.przesun(
        "koniec_ulgi_powrotnej", "Pierwszy dzień, w którym ulga powrotna już nie działa", poczatek, lata, _PODSTAWY_152,
    )
    od_poczatku = r.porownaj_dni(
        "powrot_od", "Wypłata nie jest przed początkiem roku rok_od", r.dzien, Relacja.NIE_MNIEJSZE, poczatek,
        _PODSTAWY_152,
    )
    przed_koncem = r.porownaj_dni(
        "powrot_przed_koncem", "Wypłata jest przed końcem ulgi powrotnej", r.dzien, Relacja.MNIEJSZE, koniec,
        _PODSTAWY_152,
    )
    do_konca_roku = r.porownaj_dni(
        "powrot_do", "Wypłata nie jest po końcu roku rok_do", r.dzien, Relacja.NIE_WIEKSZE, date(rok_do, 12, 31),
        _PODSTAWY_152,
    )
    return od_poczatku and przed_koncem and do_konca_roku


def _senior(r: Rachunek, d: DaneZwolnienia) -> bool:
    wiek = r.przepis(_klucz_wieku_seniora(d.plec))
    ukonczenie = r.przesun(
        "ukonczenie_wieku_seniora", "Dzień ukończenia wieku seniora", d.data_urodzenia, wiek, _PODSTAWY_154,
    )
    # Pkt 154 obejmuje dni po ukończeniu wieku, więc sam dzień urodzin do niego nie wchodzi.
    return r.porownaj_dni(
        "po_ukonczeniu_wieku", "Wypłata jest po dniu ukończenia wieku seniora", r.dzien, Relacja.WIEKSZE, ukonczenie,
        _PODSTAWY_154,
    )


def _klucz_wieku_seniora(plec: Plec) -> str:
    match plec:
        case Plec.KOBIETA:
            return "rdzen.wiek_ulgi_seniora_kobiety"
        case Plec.MEZCZYZNA:
            return "rdzen.wiek_ulgi_seniora_mezczyzny"
        case _:
            assert_never(plec)


def _opis_punktu(punkt: PunktArt21 | None) -> str:
    if punkt is None:
        return "Żaden punkt nie obowiązuje na dzień wypłaty."
    return "Punkt obowiązuje na dzień wypłaty."


def _podstawy_punktu(punkt: PunktArt21 | None) -> tuple[Podstawa, ...]:
    match punkt:
        case None:
            return _PODSTAWY_ZWOLNIENIA
        case PunktArt21.MLODZI_148:
            return _PODSTAWY_148
        case PunktArt21.POWROT_152:
            return _PODSTAWY_152
        case PunktArt21.RODZINA_153:
            return (PIT_21_1_153,)
        case PunktArt21.SENIOR_154:
            return _PODSTAWY_154
        case _:
            assert_never(punkt)


def koszty(r: Rachunek, d: DaneKosztow) -> Obliczenie:
    _sprawdz_pare(d)
    zero = r.zero("zero", "Zero", "Koszt nie jest ujemny.", (PIT_22_3B,))
    przychod = r.dana("przychod", "Przychód z umowy", d.przychod, Jednostka.ZL)
    zwolniony = r.dana("przychod_zwolniony", "Przychód zwolniony z art. 21", d.przychod_zwolniony, Jednostka.ZL)
    opodatkowany = r.roznica("przychod_opodatkowany", "Przychód opodatkowany", przychod, zwolniony, przepisy=(PIT_26_1_2,))
    skladki = r.dana("skladki_ubezpieczonego", "Składki ubezpieczonego", d.skladki_ubezpieczonego, Jednostka.ZL)
    skladki_op, skladki_zw = _podziel_skladki(r, przychod, opodatkowany, skladki)
    if d.kup is Kup.BRAK:
        powod = "Umowa nie ma kosztu uzyskania przychodów."
        autorski = r.zero("kup_autorski", "Koszt z praw autorskich", powod, (PIT_22_3B,))
        kup = r.zero("kup", "Koszt uzyskania przychodów", powod, (PIT_22_3B,))
        return r.wynik(opodatkowany, skladki_op, skladki_zw, autorski, kup)
    if d.kup is Kup.TWORCA:
        przychod_autorski = r.dana("przychod_autorski", "Przychód z praw autorskich", d.przychod_autorski, Jednostka.ZL)
        autorski, reszta = _tworca(
            r, d, zero, zwolniony, przychod_autorski, opodatkowany, skladki_op, d.podwyzszone,
        )
    else:
        autorski = r.zero(
            "kup_autorski", "Koszt z praw autorskich",
            "Umowa nie jest z twórcą, więc nie ma kosztu z praw autorskich.", (PIT_22_9_3,),
        )
        reszta = _koszt_reszty(r, d, zero, opodatkowany, skladki_op, d.kup is Kup.PODWYZSZONE)
    razem = r.suma("kup_razem", "Koszty przed limitem przychodu", autorski, reszta, przepisy=(PIT_22_3B,))
    kup = r.mniejsza("kup", "Koszty nie wyższe niż przychód opodatkowany", razem, opodatkowany, przepisy=(PIT_22_3B,))
    return r.wynik(opodatkowany, skladki_op, skladki_zw, autorski, kup)


def _sprawdz_pare(d: DaneKosztow) -> None:
    # Koszt procentowy dotyczy zlecenia i dzieła, a koszt stały etatu i powołania. Inne pary nie mają podstawy w przepisach.
    staly = d.rodzaj in (RodzajUmowy.UMOWA_O_PRACE, RodzajUmowy.POWOLANIE)
    if d.kup is Kup.PROCENT20 and staly:
        raise ValueError("Koszt procentowy dotyczy zlecenia i dzieła, nie etatu ani powołania.")
    if d.kup in (Kup.PODSTAWOWE, Kup.PODWYZSZONE) and not staly:
        raise ValueError("Koszt stały dotyczy etatu i powołania, nie zlecenia ani dzieła.")


def _podziel_skladki(r: Rachunek, przychod: Kwota, opodatkowany: Kwota, skladki: Kwota) -> tuple[Kwota, Kwota]:
    if przychod.wartosc == 0:
        powod = "Przy przychodzie 0 zł nie ma składek do podziału."
        return (
            r.zero("skladki_opodatkowane", "Składki opodatkowane", powod, (PIT_26_1_2,)),
            r.zero("skladki_zwolnione", "Składki zwolnione", powod, (PIT_26_1_2,)),
        )
    # Proporcja przychodu jest założeniem, bo ustawa nie podaje wzoru podziału składek.
    surowa = r.proporcja(
        "skladki_opodatkowane_surowe", "Składki opodatkowane przed zaokrągleniem", skladki, opodatkowany, przychod,
        (PIT_26_1_2,),
    )
    opodatkowane = r.zaokraglij(
        "skladki_opodatkowane", "Składki opodatkowane w groszach", surowa, Zaokraglenie.GROSZ_OD_POLOWY,
        (ROZ_SKLADEK_5_2,),
    )
    zwolnione = r.roznica("skladki_zwolnione", "Składki zwolnione", skladki, opodatkowane, przepisy=(PIT_26_1_2,))
    return opodatkowane, zwolnione


def _tworca(
    r: Rachunek,
    d: DaneKosztow,
    zero: Kwota,
    zwolniony: Kwota,
    przychod_autorski: Kwota,
    opodatkowany: Kwota,
    skladki_op: Kwota,
    podwyzszony: bool,
) -> tuple[Kwota, Kwota]:
    czesc = r.mniejsza(
        "czesc_autorska", "Część autorska, nie więcej niż przychód opodatkowany", przychod_autorski, opodatkowany,
        przepisy=(PIT_22_9_3,),
    )
    skladki_czesci = _skladki_czesci(r, skladki_op, czesc, opodatkowany)
    netto = r.roznica("czesc_autorska_bez_skladek", "Część autorska bez składek", czesc, skladki_czesci, przepisy=(PIT_22_9_3,))
    stawka = r.przepis("place.kup_autorskie_stawka")
    surowy = r.iloczyn("kup_autorski_surowy", "Koszt z praw autorskich przed zaokrągleniem", netto, stawka, przepisy=(PIT_22_9_3,))
    koszt = r.zaokraglij(
        "kup_autorski_przed_limitem", "Koszt z praw autorskich w groszach przed limitem", surowy,
        Zaokraglenie.GROSZ_OD_POLOWY, (),
    )
    autorskie_w_roku = r.dana("kup_autorskie_w_roku", "Koszt z praw autorskich w roku", d.kup_autorskie_w_roku, Jednostka.ZL)
    zwolnione_w_roku = r.dana("zwolnione_etat_w_roku", "Przychód zwolniony z etatu w roku", d.zwolnione_etat_w_roku, Jednostka.ZL)
    odjemniki: tuple[Kwota, ...] = (autorskie_w_roku, zwolnione_w_roku)
    if d.rodzaj is RodzajUmowy.UMOWA_O_PRACE:
        # Przy etacie przychód zwolniony tej wypłaty też zajmuje roczny limit części autorskiej (art. 22 ust. 9a i 9aa).
        odjemniki = (*odjemniki, zwolniony)
    prog = r.wiersz_tabeli("pit.skala", kod="1", jako="prog_skali").kwota("do")
    pozostalo = r.roznica(
        "limit_autorski_pozostaly", "Limit autorski w roku po odliczeniach", prog, *odjemniki,
        przepisy=(PIT_22_9A, PIT_22_9AA),
    )
    wolny = r.wieksza(
        "limit_autorski", "Limit autorski, nie mniej niż zero", pozostalo, zero, przepisy=(PIT_22_9A, PIT_22_9AA),
    )
    r.porownaj(
        "ponad_limit_autorski", "Koszt z praw autorskich ponad limit roczny", koszt, Relacja.WIEKSZE, wolny,
        (PIT_22_9A, PIT_22_9AA),
    )
    autorski = r.mniejsza(
        "kup_autorski", "Koszt z praw autorskich po limicie", koszt, wolny, przepisy=(PIT_22_9A, PIT_22_9AA),
    )
    reszta_przychodu = r.roznica("reszta_przychodu", "Przychód poza częścią autorską", opodatkowany, czesc, przepisy=(PIT_22_9_3,))
    reszta_skladek = r.roznica("reszta_skladek", "Składki poza częścią autorską", skladki_op, skladki_czesci, przepisy=(PIT_26_1_2,))
    reszta = _koszt_reszty(r, d, zero, reszta_przychodu, reszta_skladek, podwyzszony)
    return autorski, reszta


def _skladki_czesci(r: Rachunek, skladki_op: Kwota, czesc: Kwota, opodatkowany: Kwota) -> Kwota:
    if opodatkowany.wartosc == 0:
        return r.zero(
            "skladki_czesci_autorskiej", "Składki części autorskiej",
            "Bez przychodu opodatkowanego nie ma składek do podziału.", (PIT_26_1_2,),
        )
    surowa = r.proporcja(
        "skladki_czesci_surowe", "Składki części autorskiej przed zaokrągleniem", skladki_op, czesc, opodatkowany,
        (PIT_26_1_2,),
    )
    return r.zaokraglij(
        "skladki_czesci_autorskiej", "Składki części autorskiej w groszach", surowa, Zaokraglenie.GROSZ_OD_POLOWY,
        (ROZ_SKLADEK_5_2,),
    )


def _koszt_reszty(
    r: Rachunek, d: DaneKosztow, zero: Kwota, przychod_reszty: Kwota, skladki_reszty: Kwota, podwyzszony: bool,
) -> Kwota:
    rodzaj = d.rodzaj
    match rodzaj:
        case RodzajUmowy.UMOWA_O_PRACE:
            klucz_miesieczny = "place.kup_dojazd_miesieczne" if podwyzszony else "place.kup_miesieczne"
            return _koszt_staly(
                r, d, zero, przychod_reszty, klucz_miesieczny, _klucz_roczny(d.wiele_stosunkow, podwyzszony),
                (PIT_22_2,),
            )
        case RodzajUmowy.POWOLANIE:
            # Powołanie nie ma kwoty podwyższonej, więc zawsze 250 zł miesięcznie.
            return _koszt_staly(
                r, d, zero, przychod_reszty, "place.kup_miesieczne", _klucz_roczny(d.wiele_stosunkow, False),
                (PIT_22_9_5,),
            )
        case RodzajUmowy.UMOWA_ZLECENIA | RodzajUmowy.UMOWA_O_DZIELO:
            return _procent(r, zero, przychod_reszty, skladki_reszty)
        case _:
            assert_never(rodzaj)


def _koszt_staly(
    r: Rachunek,
    d: DaneKosztow,
    zero: Kwota,
    przychod_reszty: Kwota,
    klucz_miesieczny: str,
    klucz_roczny: str,
    przepisy: tuple[Podstawa, ...],
) -> Kwota:
    w_miesiacu = r.dana("kup_w_miesiacu", "Koszt odliczony w miesiącu u tego stosunku", d.kup_w_miesiacu, Jednostka.ZL)
    stawka = r.przepis(klucz_miesieczny)
    miesieczny_surowy = r.roznica(
        "kup_miesieczny_surowy", "Koszt miesięczny minus odliczony w miesiącu", stawka, w_miesiacu, przepisy=przepisy,
    )
    miesieczny = r.wieksza("kup_miesieczny", "Koszt miesięczny, nie mniej niż zero", miesieczny_surowy, zero, przepisy=przepisy)
    w_roku = r.dana("kup_w_roku", "Koszt odliczony w roku u tego płatnika", d.kup_w_roku, Jednostka.ZL)
    limit = r.przepis(klucz_roczny)
    roczny_surowy = r.roznica("kup_roczny_surowy", "Roczny limit minus odliczony w roku", limit, w_roku, przepisy=przepisy)
    roczny = r.wieksza(
        "kup_roczny_pozostaly", "Roczny limit pozostały, nie mniej niż zero", roczny_surowy, zero, przepisy=przepisy,
    )
    r.porownaj(
        "ponad_limit_roczny", "Koszt miesięczny ponad roczny limit", miesieczny, Relacja.WIEKSZE, roczny, przepisy,
    )
    koszt = r.mniejsza("kup_stale", "Koszt stały w tej wypłacie", miesieczny, roczny, przepisy=przepisy)
    return r.mniejsza(
        "kup_reszty", "Koszt reszty, nie wyższy niż reszta przychodu", koszt, przychod_reszty, przepisy=(PIT_22_3B,),
    )


def _klucz_roczny(wiele_stosunkow: bool, podwyzszony: bool) -> str:
    if wiele_stosunkow:
        return "place.kup_wiele_dojazd_roczne" if podwyzszony else "place.kup_wiele_roczne"
    return "place.kup_dojazd_roczne" if podwyzszony else "place.kup_roczne"


def _procent(r: Rachunek, zero: Kwota, przychod_reszty: Kwota, skladki_reszty: Kwota) -> Kwota:
    netto = r.roznica(
        "przychod_bez_skladek", "Przychód bez składek ubezpieczonego", przychod_reszty, skladki_reszty,
        przepisy=(PIT_22_9_4,),
    )
    podstawa = r.wieksza("podstawa_kosztu_procentowego", "Podstawa kosztu, nie mniej niż zero", netto, zero, przepisy=(PIT_22_9_4,))
    stawka = r.przepis("place.kup_zlecenie_stawka")
    surowy = r.iloczyn("kup_procentowy_surowy", "Koszt procentowy przed zaokrągleniem", podstawa, stawka, przepisy=(PIT_22_9_4,))
    return r.zaokraglij(
        "kup_procentowy", "Koszt procentowy w groszach na liście płac", surowy, Zaokraglenie.GROSZ_OD_POLOWY, (),
    )


WYBOR_SAMOCHODU: Wybor[DaneSamochodu] = Wybor(
    klucz="place.samochod_prywatnie",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=samochod_prywatnie, okno=Okno(OD, None)),),
)

WYBOR_ZWOLNIENIA_ART21: Wybor[DaneZwolnienia] = Wybor(
    klucz="place.zwolnienie_art21",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=zwolnienie_art21, okno=Okno(OD, None)),),
)

WYBOR_KOSZTOW: Wybor[DaneKosztow] = Wybor(
    klucz="place.koszty",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=koszty, okno=Okno(OD, None)),),
)
