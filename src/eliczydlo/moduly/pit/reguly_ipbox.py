"""Reguła IP Box: kwalifikowany dochód z praw własności intelektualnej na stawce 5 % po stratach i B+R, art. 30ca i 30cb PIT."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pit.dane_ipbox import CzescPrawa, DaninaIp, IpBox, PrawoRoku, ResztaIp, RokUtraconego, UtrataPrawa
from eliczydlo.moduly.pit.podstawy import (
    PIT_8_2_2,
    PIT_26E_8,
    PIT_30CA_1,
    PIT_30CA_4,
    PIT_30CA_6,
    PIT_30CA_10,
    PIT_30CA_13,
    PIT_30CB_3,
    PIT_30H_2,
)
from eliczydlo.moduly.pit.reguly_br import br_wybor
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("pit.ip_box_bez_kosztow",)

# IP Box działa od 2019 r., więc od tej daty układ ma wiersze; wcześniej reguła nie ma zastosowania.
OD_IP_BOX = date(2019, 1, 1)


@dataclass(frozen=True, slots=True)
class _Czesc:
    przychod: Kwota
    koszt: Kwota
    netto: Kwota
    przychod_udzial: Kwota
    koszt_udzial: Kwota


@dataclass(frozen=True, slots=True)
class _NaStawce:
    # Prawo na stawce 5 %: jego wyniki wchodzą do sum i do załącznika.
    netto: Kwota
    dochod: Kwota
    poza_5: Kwota
    przychody: tuple[Kwota, ...]
    koszty: tuple[Kwota, ...]
    br: tuple[Kwota, ...]


@dataclass(frozen=True, slots=True)
class _Prawo:
    kwalifikowany: Kwota
    strata_zapis: Kwota
    # None: prawo poza stawką 5 %, jego dochód zostaje w podstawie skali albo na 19 %.
    na_stawce: _NaStawce | None


def ip_box(r: Rachunek, d: IpBox) -> Obliczenie:
    prawa = tuple(_prawo(r, indeks, prawo) for indeks, prawo in enumerate(d.prawa))
    stawki = tuple(s for s in (p.na_stawce for p in prawa) if s is not None)

    stawka = r.przepis("pit.ip_box_stawka")
    podstawa_surowa = r.suma(
        "podstawa_surowa", "Suma kwalifikowanych dochodów", *(p.kwalifikowany for p in prawa), przepisy=(PIT_30CA_1,)
    )
    podstawa = r.zaokraglij(
        "podstawa", "Podstawa podatku z IP Box", podstawa_surowa, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,)
    )
    podatek_surowy = r.iloczyn("podatek_surowy", "Podatek przed zaokrągleniem", podstawa, stawka, przepisy=(PIT_30CA_1,))
    podatek = r.zaokraglij("podatek", "Podatek z IP Box", podatek_surowy, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))

    dochod_poza_5 = _suma_do_grosza(r, "dochod_poza_5", "Dochód poza stawką 5 %", tuple(s.poza_5 for s in stawki))
    netto_suma = r.suma("netto_suma", "Suma wyników praw na stawce 5 %", *(s.netto for s in stawki))
    dochod_wylaczony = r.zaokraglij(
        "dochod_wylaczony",
        "Dochód wyłączony z podstawy",
        r.roznica("dochod_wylaczony_surowy", "Wyniki praw minus dochód poza stawką 5 %", netto_suma, dochod_poza_5),
        Zaokraglenie.GROSZ_OD_POLOWY,
        (PIT_30CA_1,),
    )

    przychod_razem = _suma_do_grosza(
        r, "przychod_razem", "Przychód praw na stawce 5 %", tuple(k for s in stawki for k in s.przychody)
    )
    koszt_razem = _suma_do_grosza(r, "koszt_razem", "Koszt praw na stawce 5 %", tuple(k for s in stawki for k in s.koszty))
    dochod_razem = _suma_do_grosza(r, "dochod_razem", "Dochód dodatni praw na stawce 5 %", tuple(s.dochod for s in stawki))
    br_razem = _suma_do_grosza(r, "br_razem", "Koszty B+R odliczone w IP Box", tuple(k for s in stawki for k in s.br))
    strata_razem = _suma_do_grosza(
        r, "strata_razem", "Strata tego roku z praw", tuple(p.strata_zapis for p in prawa)
    )

    return r.wynik(
        podstawa,
        podatek,
        dochod_wylaczony,
        dochod_poza_5,
        przychod_razem,
        koszt_razem,
        dochod_razem,
        br_razem,
        strata_razem,
    )


def _suma_do_grosza(r: Rachunek, klucz: str, nazwa: str, kwoty: tuple[Kwota, ...]) -> Kwota:
    suma = r.suma(f"{klucz}_suma", nazwa, *kwoty)
    return r.zaokraglij(klucz, nazwa, suma, Zaokraglenie.GROSZ_OD_POLOWY, ())


def _prawo(r: Rachunek, indeks: int, prawo: PrawoRoku) -> _Prawo:
    if not prawo.mozna_ustalic or prawo.utracone:
        return _poza_stawka(r, prawo)

    zero = r.zero(f"zero.{prawo.id}", "Zero", "Prawo nie ma wyniku do odliczenia.", (PIT_30CA_1,))
    czesci = tuple(_czesc(r, prawo.id, j, czesc) for j, czesc in enumerate(prawo.czesci))
    netto = r.suma(f"netto.{prawo.id}", "Wynik prawa po udziałach", *(c.netto for c in czesci))
    dochod = r.wieksza(f"dochod.{prawo.id}", "Dochód z prawa", netto, zero)
    minus_netto = r.roznica(f"strata_netto.{prawo.id}", "Wynik prawa ze znakiem przeciwnym", zero, netto)
    strata = r.wieksza(f"strata.{prawo.id}", "Strata z prawa", minus_netto, zero)
    strata_zapis = r.zaokraglij(
        f"strata_zapis.{prawo.id}", "Strata tego roku do zapisu", strata, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_30CA_10,)
    )

    # Kolejność jak w opisie: najpierw straty od najstarszej, potem reszty B+R, a na końcu bieżące B+R.
    wolny = dochod
    for reszta in prawo.straty:
        uzyto = _uzyj_reszty(r, reszta, wolny, prefiks="strata", przepis="pit.ip_box_lata_straty", podstawa=(PIT_30CA_10,))
        wolny = _wolne(r, f"wolne.strata.{reszta.id}", wolny, uzyto, zero)

    br_uzyte: list[Kwota] = []
    for reszta in prawo.br_reszty:
        uzyto = _uzyj_reszty(r, reszta, wolny, prefiks="br", przepis="pit.br_lata_odliczenia", podstawa=(PIT_26E_8,))
        br_uzyte.append(uzyto)
        wolny = _wolne(r, f"wolne.br.{reszta.id}", wolny, uzyto, zero)

    br_biezace = r.dana(f"br_biezace.{prawo.id}", "Koszty B+R prawa po udziale", prawo.br_biezace, Jednostka.ZL)
    limit_biezacy = r.mniejsza(
        f"br_biezace_limit.{prawo.id}", "B+R bieżące przed zaokrągleniem", br_biezace, wolny, przepisy=(PIT_26E_8,)
    )
    br_uzyto_biezace = r.zaokraglij(
        f"br_uzyto_biezace.{prawo.id}",
        "Użyte B+R bieżące",
        limit_biezacy,
        Zaokraglenie.GROSZ_OD_POLOWY,
        (PIT_26E_8,),
    )
    r.roznica(f"br_nieodliczone.{prawo.id}", "B+R nieodliczone w roku", br_biezace, br_uzyto_biezace, przepisy=(PIT_26E_8,))
    do_wskaznika = _wolne(r, f"do_wskaznika.{prawo.id}", wolny, br_uzyto_biezace, zero)

    if r.porownaj(
        f"do_wskaznika_dodatni.{prawo.id}",
        "Dochód do wskaźnika jest dodatni",
        do_wskaznika,
        Relacja.WIEKSZE,
        zero,
        przepisy=(PIT_30CA_4,),
    ):
        wskaznik = _wskaznik(r, indeks, prawo)
        kwalifikowany = r.iloczyn(
            f"kwalifikowany.{prawo.id}", "Kwalifikowany dochód prawa", do_wskaznika, wskaznik, przepisy=(PIT_30CA_1,)
        )
    else:
        kwalifikowany = r.zero(
            f"kwalifikowany.{prawo.id}", "Kwalifikowany dochód prawa", "Nie ma dochodu do wskaźnika.", (PIT_30CA_1,)
        )
    poza_5 = r.roznica(f"poza_5.{prawo.id}", "Dochód poza stawką 5 %", do_wskaznika, kwalifikowany, przepisy=(PIT_30CA_1,))

    return _Prawo(
        kwalifikowany=kwalifikowany,
        strata_zapis=strata_zapis,
        na_stawce=_NaStawce(
            netto=netto,
            dochod=dochod,
            poza_5=poza_5,
            przychody=tuple(c.przychod_udzial for c in czesci),
            koszty=tuple(c.koszt_udzial for c in czesci),
            br=(*br_uzyte, br_uzyto_biezace),
        ),
    )


def _poza_stawka(r: Rachunek, prawo: PrawoRoku) -> _Prawo:
    # Bez ustalonego dochodu albo przy utracie prawa IP Box nic nie liczy; dochód zostaje w zwykłej podstawie.
    przepisy: list[Podstawa] = []
    powody: list[str] = []
    if not prawo.mozna_ustalic:
        przepisy.append(PIT_30CB_3)
        powody.append("dochodu z tego prawa nie da się ustalić z ksiąg")
    if prawo.utracone:
        przepisy.append(PIT_30CA_13)
        powody.append("zgłoszenie albo wniosek wycofany, odrzucony albo odmowa prawa")
    r.ustal(
        f"poza.{prawo.id}",
        "Prawo poza stawką 5 %",
        True,
        "Dochód z tego prawa zostaje w podstawie skali albo na 19 %, bo " + " i ".join(powody) + ".",
        tuple(przepisy),
    )
    kwalifikowany = r.zero(
        f"kwalifikowany.{prawo.id}", "Kwalifikowany dochód prawa", "Prawo poza stawką 5 %.", tuple(przepisy)
    )
    strata_zapis = r.zero(f"strata_zapis.{prawo.id}", "Strata tego roku do zapisu", "Prawo poza stawką 5 %.", tuple(przepisy))
    return _Prawo(kwalifikowany=kwalifikowany, strata_zapis=strata_zapis, na_stawce=None)


def _czesc(r: Rachunek, prawo_id: int, j: int, czesc: CzescPrawa) -> _Czesc:
    przychod = r.dana(f"przychod.{prawo_id}.{j}", "Przychód części prawa", czesc.przychod, Jednostka.ZL)
    koszt = r.dana(f"koszt.{prawo_id}.{j}", "Koszt części prawa", czesc.koszt, Jednostka.ZL)
    licznik = r.dana(
        f"udzial_licznik.{prawo_id}.{j}", "Udział w części, licznik", Decimal(czesc.udzial_licznik), Jednostka.SZTUKI
    )
    mianownik = r.dana(
        f"udzial_mianownik.{prawo_id}.{j}", "Udział w części, mianownik", Decimal(czesc.udzial_mianownik), Jednostka.SZTUKI
    )
    wynik = r.roznica(f"wynik_czesci.{prawo_id}.{j}", "Przychód minus koszt części", przychod, koszt)
    return _Czesc(
        przychod=przychod,
        koszt=koszt,
        netto=r.proporcja(f"netto.{prawo_id}.{j}", "Wynik części po udziale", wynik, licznik, mianownik, (PIT_8_2_2,)),
        przychod_udzial=r.proporcja(
            f"przychod_udzial.{prawo_id}.{j}", "Przychód części po udziale", przychod, licznik, mianownik, (PIT_8_2_2,)
        ),
        koszt_udzial=r.proporcja(
            f"koszt_udzial.{prawo_id}.{j}", "Koszt części po udziale", koszt, licznik, mianownik, (PIT_8_2_2,)
        ),
    )


def _uzyj_reszty(
    r: Rachunek, reszta: ResztaIp, wolny: Kwota, *, prefiks: str, przepis: str, podstawa: tuple[Podstawa, ...]
) -> Kwota:
    # Reszta wygasa po tylu latach z przepisu, liczonych od 31.12 roku, w którym powstała. Ostatni dzień ważności się liczy.
    lata = r.przepis(przepis, jako=f"{prefiks}_lata.{reszta.id}")
    koniec = r.przesun(
        f"{prefiks}_koniec.{reszta.id}", "Koniec ważności reszty", date(reszta.rok, 12, 31), lata, podstawa
    )
    wazna = r.porownaj_dni(
        f"{prefiks}_wazna.{reszta.id}", "Reszta jeszcze ważna", r.dzien, Relacja.NIE_WIEKSZE, koniec, podstawa
    )
    if not wazna:
        return r.zero(f"{prefiks}_uzyto.{reszta.id}", "Reszta wygasła", "Termin ważności minął przed tym rokiem.", podstawa)
    kwota = r.dana(f"{prefiks}_reszta.{reszta.id}", "Reszta z lat poprzednich", reszta.kwota, Jednostka.ZL)
    limit = r.mniejsza(
        f"{prefiks}_limit.{reszta.id}", "Użycie reszty przed zaokrągleniem", kwota, wolny, przepisy=podstawa
    )
    return r.zaokraglij(f"{prefiks}_uzyto.{reszta.id}", "Użyto z reszty", limit, Zaokraglenie.GROSZ_OD_POLOWY, podstawa)


def _wolne(r: Rachunek, klucz: str, wolny: Kwota, uzyto: Kwota, zero: Kwota) -> Kwota:
    # Wolny dochód nie schodzi poniżej zera, bo zaokrąglenie w górę mogło zjeść więcej niż zostało.
    po_uzyciu = r.roznica(f"{klucz}_przed_zerem", "Wolny dochód po użyciu", wolny, uzyto)
    return r.wieksza(klucz, "Wolny dochód, nie mniej niż zero", po_uzyciu, zero)


def _wskaznik(r: Rachunek, indeks: int, prawo: PrawoRoku) -> Kwota:
    a = r.dana(f"nexus_a.{prawo.id}", "Koszty prac badawczo-rozwojowych, a", prawo.nexus_a, Jednostka.ZL)
    b = r.dana(f"nexus_b.{prawo.id}", "Nabycie wyników prac od podmiotu niepowiązanego, b", prawo.nexus_b, Jednostka.ZL)
    c = r.dana(f"nexus_c.{prawo.id}", "Nabycie wyników prac od podmiotu powiązanego, c", prawo.nexus_c, Jednostka.ZL)
    d = r.dana(f"nexus_d.{prawo.id}", "Nabycie prawa, d", prawo.nexus_d, Jednostka.ZL)
    mnoznik = r.przepis("pit.ip_box_mnoznik", jako=f"ip_box_mnoznik.{prawo.id}")
    maksimum = r.przepis("pit.ip_box_wskaznik_max", jako=f"ip_box_wskaznik_max.{prawo.id}")

    mianownik = r.suma(f"wskaznik_mianownik.{prawo.id}", "Mianownik wskaźnika, a + b + c + d", a, b, c, d, przepisy=(PIT_30CA_4,))
    if mianownik.wartosc == 0:
        raise Odmowa(
            "pit.ip_box_bez_kosztow",
            "Brakuje kosztów do wskaźnika dla tego prawa.",
            "Dopisz w ewidencji koszty prac nad tym prawem.",
            pole=f"prawa.{indeks}.nexus_a",
            przepisy=(PIT_30CA_4,),
        )
    licznik = r.iloczyn(
        f"wskaznik_licznik.{prawo.id}",
        "Licznik wskaźnika, (a + b) × mnożnik",
        r.suma(f"nexus_ab.{prawo.id}", "Koszty a i b", a, b, przepisy=(PIT_30CA_4,)),
        mnoznik,
        przepisy=(PIT_30CA_4,),
    )
    surowy = r.iloraz(f"wskaznik_surowy.{prawo.id}", "Wskaźnik przed limitem", licznik, mianownik, (PIT_30CA_4,))
    return r.mniejsza(
        f"wskaznik.{prawo.id}", "Wskaźnik nexus, najwyżej jeden", surowy, maksimum, przepisy=(PIT_30CA_6,)
    )


# Układ BR_WYBOR, a podstawa braku ryczałtu to art. 30cb ust. 3, bo ten przepis zna tylko art. 27 i 30c.
IP_BOX: Wybor[IpBox] = br_wybor(
    "pit.ip_box", ip_box, od=OD_IP_BOX, podstawa_ryczaltu=(PIT_30CB_3,)
)


@dataclass(frozen=True, slots=True)
class _RokUtraty:
    kwalifikowany: Kwota
    # None: rok bez dodatniej podstawy nie ma części, więc nie wchodzi do podatku.
    podatek: Kwota | None


def utrata(r: Rachunek, d: UtrataPrawa) -> Obliczenie:
    # Art. 30ca ust. 13 nie mówi o zaokrągleniu, więc kwoty idą bez zaokrąglenia.
    lata = tuple(_rok_utraty(r, rok) for rok in d.lata)
    kwalifikowane = r.suma(
        "kwalifikowane",
        "Kwalifikowane dochody z lat od zgłoszenia",
        *(rok.kwalifikowany for rok in lata),
        przepisy=(PIT_30CA_13,),
    )
    dochod = r.suma(
        "dochod_do_doliczenia",
        "Dochód do doliczenia w roku utraty",
        kwalifikowane,
        przepisy=(PIT_30CA_13,),
    )
    podatki = r.suma(
        "podatki_lat",
        "Podatki z lat od zgłoszenia",
        *(p for p in (rok.podatek for rok in lata) if p is not None),
        przepisy=(PIT_30CA_13,),
    )
    podatek = r.suma(
        "podatek_do_odliczenia",
        "Podatek do odliczenia w roku utraty",
        podatki,
        przepisy=(PIT_30CA_13,),
    )
    return r.wynik(dochod, podatek)


def _rok_utraty(r: Rachunek, rok: RokUtraconego) -> _RokUtraty:
    kwalifikowany = r.dana(
        f"kwalifikowany.{rok.rok}", f"Kwalifikowany dochód za {rok.rok} r.", rok.kwalifikowany, Jednostka.ZL
    )
    if rok.podstawa_surowa <= 0:
        return _RokUtraty(kwalifikowany=kwalifikowany, podatek=None)
    podstawa = r.dana(
        f"podstawa_surowa.{rok.rok}", f"Podstawa z IP Box za {rok.rok} r.", rok.podstawa_surowa, Jednostka.ZL
    )
    podatek_roku = r.dana(
        f"podatek_roku.{rok.rok}", f"Podatek z IP Box za {rok.rok} r.", rok.podatek, Jednostka.ZL
    )
    czesc = r.iloraz(
        f"czesc.{rok.rok}", f"Część dochodu za {rok.rok} r. w podstawie", kwalifikowany, podstawa, (PIT_30CA_13,)
    )
    # Część ponad jeden daje podatek ponad cały, więc zostaje mniejsza z obu kwot.
    podatek_czesci = r.iloczyn(
        f"podatek_czesci.{rok.rok}", f"Podatek za {rok.rok} r. w części", podatek_roku, czesc, przepisy=(PIT_30CA_13,)
    )
    podatek = r.mniejsza(
        f"podatek.{rok.rok}",
        f"Podatek za {rok.rok} r. do odliczenia",
        podatek_czesci,
        podatek_roku,
        przepisy=(PIT_30CA_13,),
    )
    return _RokUtraty(kwalifikowany=kwalifikowany, podatek=podatek)


# Przy ryczałcie przepis każe rozliczyć dawny dochód według art. 27 albo 30c, więc obowiązek zostaje, a program go nie liczy.
_UKLAD_UTRATY = br_wybor("pit.ip_box_utrata", utrata, od=OD_IP_BOX)
IP_UTRATA: Wybor[UtrataPrawa] = Wybor(
    klucz="pit.ip_box_utrata",
    od=OD_IP_BOX,
    wiersze=(
        _UKLAD_UTRATY.wiersze[0],
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
            stan=Stan.NIEOBSLUGIWANE,
            kod="pit.ip_box_utrata_ryczalt",
            komunikat="Trzeba rozliczyć podatek 5 % z wcześniejszych lat.",
            co_dalej="Program tego nie liczy przy ryczałcie. Ustal rozliczenie z doradcą.",
            okno=Okno(OD_IP_BOX, None),
            przepisy=(PIT_30CA_13,),
        ),
        *_UKLAD_UTRATY.wiersze[2:],
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)


def danina_do_2026(r: Rachunek, d: DaninaIp) -> Obliczenie:
    # Do końca 2026 r. art. 30h ust. 2 nie wymienia art. 30ca, więc dochód z IP Box nie wchodzi do podstawy daniny.
    return r.wynik(
        r.zero(
            "ip_box_danina",
            "Dochód z IP Box wliczany do sumy dla daniny",
            "Dochód z IP Box nie wchodzi do podstawy daniny przed 2027 r.",
            (PIT_30H_2,),
        )
    )


def danina_od_2027(r: Rachunek, d: DaninaIp) -> Obliczenie:
    # Od 2027 r. art. 30h ust. 2 wymienia art. 30ca ust. 3, więc cały dochód z IP Box wchodzi do podstawy daniny.
    podstawa = r.dana("podstawa", "Podstawa z IP Box", d.podstawa, Jednostka.ZL)
    return r.wynik(
        r.suma("ip_box_danina", "Dochód z IP Box wliczany do sumy dla daniny", podstawa, przepisy=(PIT_30H_2,))
    )


# Okna daniny zaczynają się 1.01.2022 jak układ B+R, bo tabela musi mieć wiersz w każdym dniu od swojego początku.
OD_DANINY = date(2022, 1, 1)
# Z tego układu bierzemy tylko odmowy dla form, bo dwa wiersze daniny zastępują jego wiersz z regułą.
_UKLAD_DANINY = br_wybor("pit.ip_box_do_daniny", danina_od_2027, od=OD_DANINY, podstawa_ryczaltu=(PIT_30H_2,))
IP_DO_DANINY: Wybor[DaninaIp] = Wybor(
    klucz="pit.ip_box_do_daniny",
    od=OD_DANINY,
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            regula=danina_do_2026,
            okno=Okno(OD_DANINY, date(2026, 12, 31)),
        ),
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            regula=danina_od_2027,
            okno=Okno(date(2027, 1, 1), None),
        ),
        *_UKLAD_DANINY.wiersze[1:],
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[IpBox] | Wybor[UtrataPrawa] | Wybor[DaninaIp], ...] = (IP_BOX, IP_UTRATA, IP_DO_DANINY)
