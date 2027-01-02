"""Składka zdrowotna właściciela: zwolnienia z art. 82 ust. 8 do 9b, składka kwotowa za osobę współpracującą i wspólnika spółki z o.o. oraz składka ryczałtowa."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.zus.dane_zdrowotna import (
    DaneKwotowe,
    DaneSkladkiDochodowej,
    DaneSkladkiRyczaltowej,
    DaneZwolnienia,
    MiesiacDochodu,
    PrzychodyRyczaltu,
    StopienNiepelnosprawnosci,
)
from eliczydlo.moduly.zus.podstawy import UZ_79_1
from eliczydlo.moduly.zus.podstawy_zdrowotna import (
    ROZP_5_2,
    UZ_66_1,
    UZ_79A_1,
    UZ_81_2C,
    UZ_81_2D,
    UZ_81_2E,
    UZ_81_2F,
    UZ_81_2G,
    UZ_81_2H,
    UZ_81_2YA,
    UZ_81_2ZA,
    UZ_81_2ZD,
    UZ_82_8,
    UZ_82_8_PKT1,
    UZ_82_9A,
    UZ_82_10_PKT1,
    UZ_82_9B,
    UZ_82_9_PKT1,
    ZM_ART_3,
    ZM_ART_4_1_A,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Od 1.01.2025 obowiązują zwolnienia z art. 82 ust. 8 do 9b oraz składka kwotowa z art. 81 ust. 2ya i 2za.
OD = date(2025, 1, 1)


class _Zwolnienie:
    """Odczyty jednej oceny zwolnienia. Każdą kwotę czyta się raz, a kolejne warunki z niej korzystają."""

    def __init__(self, r: Rachunek, d: DaneZwolnienia) -> None:
        self._r = r
        self._d = d
        self._przychod: Kwota | None = None
        self._dwa: Kwota | None = None
        self._polowa_emerytury: Kwota | None = None

    def przychod(self) -> Kwota:
        if self._przychod is None:
            if self._d.przychod is None:
                # Bez przychodu nie ma oceny, bo każdy warunek zwolnienia zależy od jego wysokości.
                raise Odmowa(
                    "zus.zdrowotna_przychod_nieznany",
                    f"Nie wiadomo, jaki był przychód z działalności za {self._d.miesiac.od:%m.%Y}, "
                    "więc nie da się ocenić zwolnienia.",
                    "Uzupełnij przychody za ten miesiąc.",
                    pole="przychod",
                    przepisy=(UZ_82_8_PKT1,),
                )
            self._przychod = self._r.dana(
                "przychod", "Przychód z działalności za miesiąc", self._d.przychod, Jednostka.ZL
            )
        return self._przychod

    def dwa(self) -> Kwota:
        if self._dwa is None:
            self._dwa = self._r.dana("dwa", "Połowa", Decimal(2), Jednostka.SZTUKI)
        return self._dwa

    def polowa_emerytury(self) -> Kwota:
        if self._polowa_emerytury is None:
            emerytura = self._r.przepis("rdzen.najnizsza_emerytura", self._d.miesiac.od)
            self._polowa_emerytury = self._r.iloraz(
                "polowa_emerytury", "Połowa najniższej emerytury", emerytura, self.dwa(), przepisy=(UZ_82_8_PKT1,)
            )
        return self._polowa_emerytury


def _zasilek(r: Rachunek, d: DaneZwolnienia) -> bool:
    # Zasiłek ocenia się sam, bez przychodu, więc brak zasiłku nie jest ani tak, ani nie.
    if d.zasilek is None:
        return False
    zasilek = r.dana("zasilek", "Zasiłek macierzyński za miesiąc", d.zasilek, Jednostka.ZL)
    prog = r.przepis("rdzen.swiadczenie_rodzicielskie", d.miesiac.od)
    return r.porownaj(
        "zasilek_w_limicie",
        "Zasiłek mieści się w kwocie świadczenia rodzicielskiego",
        zasilek,
        Relacja.NIE_WIEKSZE,
        prog,
        (UZ_82_9A,),
    )


def _swiadczenie(r: Rachunek, ocena: _Zwolnienie, d: DaneZwolnienia) -> bool:
    if d.swiadczenie is None:
        return False
    swiadczenie = r.dana("swiadczenie", "Emerytura albo renta za miesiąc", d.swiadczenie, Jednostka.ZL)
    minimum = r.przepis("rdzen.minimalne_wynagrodzenie", d.miesiac.od)
    if not r.porownaj(
        "swiadczenie_w_limicie",
        "Świadczenie mieści się w minimalnym wynagrodzeniu",
        swiadczenie,
        Relacja.NIE_WIEKSZE,
        minimum,
        (UZ_82_8, UZ_82_8_PKT1),
    ):
        return False
    return r.porownaj(
        "przychod_w_polowie_emerytury",
        "Przychód mieści się w połowie najniższej emerytury",
        ocena.przychod(),
        Relacja.NIE_WIEKSZE,
        ocena.polowa_emerytury(),
        (UZ_82_8_PKT1,),
    )


def _stopien(r: Rachunek, ocena: _Zwolnienie, d: DaneZwolnienia) -> bool:
    # Stopień lekki nie daje zwolnienia z tego ustępu, więc warunek nie dotyczy takiej osoby.
    if d.stopien not in (StopienNiepelnosprawnosci.UMIARKOWANY, StopienNiepelnosprawnosci.ZNACZNY):
        return False
    return r.porownaj(
        "przychod_niepelnosprawny_w_limicie",
        "Przychód mieści się w połowie najniższej emerytury przy niepełnosprawności",
        ocena.przychod(),
        Relacja.NIE_WIEKSZE,
        ocena.polowa_emerytury(),
        (UZ_82_9_PKT1,),
    )


def _etat(r: Rachunek, ocena: _Zwolnienie, d: DaneZwolnienia) -> bool:
    if d.podstawa_etatu is None:
        return False
    etat = r.dana("etat", "Podstawa składek społecznych z etatu", d.podstawa_etatu, Jednostka.ZL)
    # Minimum liczy się od 1 stycznia roku, a nie od miesiąca, więc klucz musi być inny niż minimum miesiąca.
    minimum = r.przepis(
        "rdzen.minimalne_wynagrodzenie",
        date(d.miesiac.od.year, 1, 1),
        jako="rdzen.minimalne_wynagrodzenie_stycznia",
    )
    if not r.porownaj(
        "etat_w_limicie",
        "Podstawa z etatu mieści się w minimalnym wynagrodzeniu z 1 stycznia",
        etat,
        Relacja.NIE_WIEKSZE,
        minimum,
        (UZ_82_9B,),
    ):
        return False
    polowa_minimum = r.iloraz(
        "polowa_minimalnego", "Połowa minimalnego wynagrodzenia", minimum, ocena.dwa(), przepisy=(UZ_82_9B,)
    )
    return r.porownaj(
        "przychod_w_polowie_minimalnego",
        "Przychód mieści się w połowie minimalnego wynagrodzenia",
        ocena.przychod(),
        Relacja.NIE_WIEKSZE,
        polowa_minimum,
        (UZ_82_9B,),
    )


def _zwolnij(r: Rachunek, podstawa: Podstawa) -> Obliczenie:
    r.ustal(
        "zwolnienie",
        "Zwolnienie ze składki zdrowotnej",
        True,
        f"Osoba jest zwolniona z składki zdrowotnej, {podstawa.jednostka}.",
        (podstawa,),
    )
    r.ustal(
        "zwolnienie_przepis",
        "Przepis zwolnienia",
        podstawa.jednostka,
        f"Zwolnienie wynika z {podstawa.jednostka}.",
        (podstawa,),
    )
    return r.wynik()


def _nie_zwolniony(r: Rachunek, podstawy: tuple[Podstawa, ...] = ()) -> Obliczenie:
    r.ustal(
        "zwolnienie",
        "Zwolnienie ze składki zdrowotnej",
        False,
        "Żaden warunek zwolnienia z art. 82 nie jest spełniony.",
        podstawy,
    )
    r.ustal("zwolnienie_przepis", "Przepis zwolnienia", "nie dotyczy", "Bez zwolnienia nie ma przepisu.", podstawy)
    return r.wynik()


def _zwolnienie(r: Rachunek, d: DaneZwolnienia, *, ryczalt: bool) -> Obliczenie:
    # Pierwszy spełniony warunek kończy ocenę. Niespełniony nie zamyka reszty, bo każda podstawa zwolnienia jest osobna.
    ocena = _Zwolnienie(r, d)
    if _zasilek(r, d):
        return _zwolnij(r, UZ_82_9A)
    if _swiadczenie(r, ocena, d):
        return _zwolnij(r, UZ_82_8_PKT1)
    if _stopien(r, ocena, d):
        return _zwolnij(r, UZ_82_9_PKT1)
    if ryczalt and _etat(r, ocena, d):
        return _zwolnij(r, UZ_82_9B)
    return _nie_zwolniony(r)


def zwolnienie_ryczalt(r: Rachunek, d: DaneZwolnienia) -> Obliczenie:
    return _zwolnienie(r, d, ryczalt=True)


def zwolnienie_dochod(r: Rachunek, d: DaneZwolnienia) -> Obliczenie:
    return _zwolnienie(r, d, ryczalt=False)


def zwolnienie_zasilek(r: Rachunek, d: DaneZwolnienia) -> Obliczenie:
    # Osoba współpracująca i wspólnik spółki z o.o. mają zwolnienie tylko z zasiłku, bo przychodu ich tytuł nie ustala.
    if _zasilek(r, d):
        return _zwolnij(r, UZ_82_9A)
    # Brak zwolnienia z ust. 9a wynika z tego samego przepisu, więc ślad niesie jego podstawę.
    return _nie_zwolniony(r, (UZ_82_9A,))


def _skladka_kwotowa(r: Rachunek, d: DaneKwotowe, udzial_klucz: str | None, podstawa: Podstawa) -> Obliczenie:
    if d.zwolniony:
        return r.wynik(
            r.zero("podstawa_zdrowotna", "Podstawa składki zdrowotnej", d.powod_zwolnienia, (podstawa,)),
            r.zero("skladka_zdrowotna", "Składka zdrowotna", d.powod_zwolnienia, (podstawa,)),
        )
    # Przeciętne i udział czyta się na pierwszy dzień miesiąca, tak samo jak stawkę.
    if udzial_klucz is None:
        # Wspólnik spółki z o.o. płaci od pełnego przeciętnego, bez udziału (ust. 2za).
        surowa = r.przepis("rdzen.przecietne_iv_kwartal", d.miesiac.od, jako="podstawa_surowa")
    else:
        przecietne = r.przepis("rdzen.przecietne_iv_kwartal", d.miesiac.od)
        udzial = r.przepis(udzial_klucz, d.miesiac.od)
        surowa = r.iloczyn(
            "podstawa_surowa", "Podstawa składki przed zaokrągleniem", przecietne, udzial, przepisy=(podstawa,)
        )
    podstawa_zdrowotna = r.zaokraglij(
        "podstawa_zdrowotna", "Podstawa składki zdrowotnej", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (podstawa,)
    )
    stawka = r.przepis("rdzen.zdrowotna_stawka", d.miesiac.od)
    skladka_surowa = r.iloczyn(
        "skladka_surowa", "Składka przed zaokrągleniem", podstawa_zdrowotna, stawka, przepisy=(UZ_79_1,)
    )
    skladka = r.zaokraglij(
        "skladka_zdrowotna", "Składka zdrowotna", skladka_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_79_1, ROZP_5_2)
    )
    return r.wynik(podstawa_zdrowotna, skladka)


def skladka_wspolpracujacego(r: Rachunek, d: DaneKwotowe) -> Obliczenie:
    return _skladka_kwotowa(r, d, "zus.zdrowotna_wspolpracujacy_udzial", UZ_81_2YA)


def skladka_wspolnika_spolki(r: Rachunek, d: DaneKwotowe) -> Obliczenie:
    return _skladka_kwotowa(r, d, None, UZ_81_2ZA)


ZDROWOTNA_ZWOLNIENIE = Wybor[DaneZwolnienia](
    klucz="zus.zdrowotna_zwolnienie",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), regula=zwolnienie_ryczalt, okno=Okno(OD, None)),
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            regula=zwolnienie_dochod,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW, Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.zdrowotna_nie_firma",
            komunikat="Spółka nie płaci składki zdrowotnej, płacą ją jej wspólnicy.",
            co_dalej="Wybierz wspólnika.",
            okno=Okno(OD, None),
            przepisy=(UZ_66_1,),
        ),
    ),
)

ZDROWOTNA_ZWOLNIENIE_KWOTOWE = Wybor[DaneZwolnienia](
    klucz="zus.zdrowotna_zwolnienie_kwotowe",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=zwolnienie_zasilek, okno=Okno(OD, None)),),
)

ZDROWOTNA_KWOTOWA = Wybor[DaneKwotowe](
    klucz="zus.zdrowotna_kwotowa",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            regula=skladka_wspolpracujacego,
            okno=Okno(OD, None),
        ),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=skladka_wspolnika_spolki, okno=Okno(OD, None)),
    ),
)


def _wybor_przychodu(r: Rachunek, d: DaneSkladkiRyczaltowej) -> PrzychodyRyczaltu:
    # Przychód poprzedniego roku wchodzi do progów tylko po oświadczeniu z art. 81 ust. 2h.
    if d.poprzedni_rok is None:
        r.ustal(
            "rok_przychodu",
            "Rok, z którego liczy się przychód do progów",
            "biezacy",
            "Bez oświadczenia z art. 81 ust. 2h liczy się przychód bieżącego roku.",
            (UZ_81_2F,),
        )
        return d.biezace
    r.ustal(
        "rok_przychodu",
        "Rok, z którego liczy się przychód do progów",
        "poprzedni",
        "Oświadczenie z art. 81 ust. 2h: liczy się przychód poprzedniego roku.",
        (UZ_81_2H,),
    )
    return d.poprzedni_rok


def _do_progow(r: Rachunek, p: PrzychodyRyczaltu) -> Kwota:
    # Wyłączenia i składki odejmuje się od przychodu, a wynik nie schodzi poniżej zera.
    wylaczenia = r.suma(
        "wylaczenia",
        "Wyłączenia i składki odejmowane od przychodu",
        r.dana("zbycie", "Przychody ze zbycia", p.zbycie, Jednostka.ZL),
        r.dana("zawieszenie", "Przychody z okresu zawieszenia", p.zawieszenie, Jednostka.ZL),
        r.dana("miesiace_zwolnione", "Przychody z miesięcy zwolnionych", p.miesiace_zwolnione, Jednostka.ZL),
        r.dana("bez_podatku", "Przychody wolne od podatku", p.bez_podatku, Jednostka.ZL),
        r.dana("skladki", "Składki społeczne nieodliczone gdzie indziej", p.skladki, Jednostka.ZL),
        # Zbycie odejmuje się od 1.01.2025, bo od tej daty obowiązuje nowe brzmienie art. 81 ust. 2zd.
        przepisy=(UZ_81_2ZD, UZ_81_2G, ZM_ART_3),
    )
    przychody = r.dana("przychody", "Przychody od 1 stycznia", p.przychody, Jednostka.ZL)
    po_wylaczeniach = r.roznica(
        "przychod_po_wylaczeniach", "Przychód po wyłączeniach i składkach", przychody, wylaczenia, przepisy=(UZ_81_2G,)
    )
    zero = r.dana("zero", "Zero", Decimal(0), Jednostka.ZL)
    return r.wieksza(
        "przychod_do_progow", "Przychód do progów, nie mniej niż zero", po_wylaczeniach, zero, przepisy=(UZ_81_2G,)
    )


def skladka_ryczaltowa(r: Rachunek, d: DaneSkladkiRyczaltowej) -> Obliczenie:
    if d.zwolniony:
        return r.wynik(
            r.zero("podstawa_zdrowotna", "Podstawa składki zdrowotnej", d.powod_zwolnienia, (UZ_81_2F,)),
            r.zero("skladka_zdrowotna", "Składka zdrowotna", d.powod_zwolnienia, (UZ_81_2F,)),
        )
    do_progow = _do_progow(r, _wybor_przychodu(r, d))
    # Próg liczy się z przychodu narastająco do końca miesiąca, więc tabelę czyta się na ten dzień.
    wiersz = r.wiersz_tabeli("zus.zdrowotna_ryczalt_progi", kwota=do_progow)
    udzial = wiersz.kwota("udzial")
    # Przeciętne wynagrodzenie czyta się na pierwszy dzień miesiąca, tak samo jak w składce kwotowej.
    przecietne = r.przepis("rdzen.przecietne_iv_kwartal", d.miesiac.od)
    surowa = r.iloczyn(
        "podstawa_surowa", "Podstawa składki przed zaokrągleniem", przecietne, udzial, przepisy=(UZ_81_2F,)
    )
    podstawa = r.zaokraglij(
        "podstawa_zdrowotna", "Podstawa składki zdrowotnej", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_81_2F,)
    )
    stawka = r.przepis("rdzen.zdrowotna_stawka", d.miesiac.od)
    skladka_surowa = r.iloczyn(
        "skladka_surowa", "Składka przed zaokrągleniem", podstawa, stawka, przepisy=(UZ_79_1,)
    )
    skladka = r.zaokraglij(
        "skladka_zdrowotna", "Składka zdrowotna", skladka_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_79_1, ROZP_5_2)
    )
    return r.wynik(podstawa, skladka)


# Składka miesięczna właściciela na skali i podatku liniowym (art. 79, 79a ust. 1, 81 ust. 2c i 2d, 82 ust. 10).
ZDROWOTNA_STAWKA_LINIOWA = "zus.zdrowotna_stawka_liniowa"
ZDROWOTNA_MINIMUM_UDZIAL = "zus.zdrowotna_minimum_udzial"
ZDROWOTNA_BEZ_ZBYCIA = "zus.zdrowotna_bez_zbycia"


def _rok_skladkowy_start(dzien: date) -> date:
    # Rok składkowy zaczyna się 1 lutego, więc styczeń należy jeszcze do roku poprzedniego.
    rok = dzien.year if dzien.month >= 2 else dzien.year - 1
    return date(rok, 2, 1)


def _klucz_miesiaca(okres: Okres) -> str:
    return f"{okres.od.year:04d}-{okres.od.month:02d}"


def _miesiac_po_wylaczeniach(r: Rachunek, m: MiesiacDochodu, bez_zbycia: bool) -> tuple[Kwota, Kwota, Kwota, Kwota]:
    """Przychody, koszty, remanent i składki miesiąca po wyłączeniach z art. 81 ust. 2zd."""
    k = _klucz_miesiaca(m.miesiac)
    if m.zwolniony:
        # Miesiąc zwolniony z art. 82 ust. 8 do 9a nie wchodzi do dochodu ani do składek.
        powod = "Miesiąc zwolniony z art. 82 ust. 8 do 9a, więc nie wchodzi do dochodu."
        return (
            r.zero(f"przychody_podstawy.{k}", "Przychody miesiąca zwolnionego", powod, (UZ_81_2ZD,)),
            r.zero(f"koszty_podstawy.{k}", "Koszty miesiąca zwolnionego", powod, (UZ_81_2ZD,)),
            r.zero(f"roznica_remanentu.{k}", "Remanent miesiąca zwolnionego", powod, (UZ_81_2ZD,)),
            r.zero(f"skladki.{k}", "Składki miesiąca zwolnionego", powod, (UZ_81_2ZD,)),
        )
    wylaczone_przychody = [
        r.dana(f"przychody_zawieszenia.{k}", "Przychody z okresu zawieszenia", m.przychody_zawieszenia, Jednostka.ZL),
        r.dana(f"przychody_bez_podatku.{k}", "Przychody wolne od podatku", m.przychody_bez_podatku, Jednostka.ZL),
    ]
    # Zbycie wypada z podstawy dopiero od składki za luty 2025, bo wtedy zaczyna działać nowe brzmienie ust. 2zd.
    if bez_zbycia:
        wylaczone_przychody.append(
            r.dana(f"przychody_zbycia.{k}", "Przychody ze zbycia środków trwałych", m.przychody_zbycia, Jednostka.ZL)
        )
    przychody = r.dana(f"przychody.{k}", "Przychody w miesiącu", m.przychody, Jednostka.ZL)
    po_wylaczeniach = r.roznica(
        f"przychody_po_wylaczeniach.{k}", "Przychody po wyłączeniach", przychody, *wylaczone_przychody,
        przepisy=(UZ_81_2ZD,),
    )
    inne_przychody = r.dana(f"inne_przychody.{k}", "Przychody z innych działalności tej osoby", m.inne_przychody, Jednostka.ZL)
    przychody_podstawy = r.suma(
        f"przychody_podstawy.{k}", "Przychody do dochodu miesiąca", po_wylaczeniach, inne_przychody, przepisy=(UZ_81_2ZD,)
    )

    wylaczone_koszty = [
        r.dana(f"koszty_zawieszenia.{k}", "Koszty z okresu zawieszenia", m.koszty_zawieszenia, Jednostka.ZL),
        r.dana(f"koszty_bez_podatku.{k}", "Koszty wolne od podatku", m.koszty_bez_podatku, Jednostka.ZL),
    ]
    if bez_zbycia:
        wylaczone_koszty.append(
            r.dana(f"koszty_zbycia.{k}", "Koszty zbycia środków trwałych", m.koszty_zbycia, Jednostka.ZL)
        )
    koszty = r.dana(f"koszty.{k}", "Koszty w miesiącu", m.koszty, Jednostka.ZL)
    koszty_po_wylaczeniach = r.roznica(
        f"koszty_po_wylaczeniach.{k}", "Koszty po wyłączeniach", koszty, *wylaczone_koszty, przepisy=(UZ_81_2ZD,)
    )
    inne_koszty = r.dana(f"inne_koszty.{k}", "Koszty innych działalności tej osoby", m.inne_koszty, Jednostka.ZL)
    dodatki: list[Kwota] = [inne_koszty]
    if not bez_zbycia:
        # Przed składką za luty 2025 zbycie zostaje w dochodzie, więc odpisy sprzed 2022 r. odejmuje się od niego.
        dodatki.append(
            r.dana(f"odpisy_sprzed_2022.{k}", "Odpisy zbytych środków sprzed 2022 r.", m.odpisy_sprzed_2022, Jednostka.ZL)
        )
    koszty_podstawy = r.suma(
        f"koszty_podstawy.{k}", "Koszty do dochodu miesiąca", koszty_po_wylaczeniach, *dodatki, przepisy=(UZ_81_2ZD,)
    )
    remanent = r.dana(f"roznica_remanentu.{k}", "Różnica remanentu", m.roznica_remanentu, Jednostka.ZL)
    skladki = r.dana(f"skladki.{k}", "Składki zapłacone w miesiącu, nieujęte w kosztach", m.skladki, Jednostka.ZL)
    return przychody_podstawy, koszty_podstawy, remanent, skladki


def _dochod_poprzedniego_miesiaca(r: Rachunek, d: DaneSkladkiDochodowej, bez_zbycia: bool) -> Kwota:
    # Dochód narastająco minus dochody poprzednich miesięcy, nie mniej niż zero (art. 81 ust. 2c pkt 3 i 4).
    zero = r.dana("zero_dochodu", "Zero", Decimal(0), Jednostka.ZL)
    bazy: list[Kwota] = []
    dochody: list[Kwota] = []
    for m in d.miesiace:
        k = _klucz_miesiaca(m.miesiac)
        przychody, koszty, remanent, skladki = _miesiac_po_wylaczeniach(r, m, bez_zbycia)
        z_remanentem = r.suma(f"przychody_z_remanentem.{k}", "Przychody z remanentem", przychody, remanent)
        bazy.append(
            r.roznica(
                f"baza_miesiaca.{k}", "Dochód miesiąca przed narastaniem", z_remanentem, koszty, skladki,
                przepisy=(UZ_81_2C,),
            )
        )
        od_poczatku = r.suma(
            f"dochod_od_poczatku_roku.{k}", "Dochód od początku roku przed odliczeniem poprzednich miesięcy", *bazy,
            przepisy=(UZ_81_2C,),
        )
        narastajaco = r.roznica(
            f"narastajaco.{k}", "Dochód narastająco", od_poczatku, *dochody, przepisy=(UZ_81_2C,)
        )
        dochody.append(
            r.wieksza(
                f"dochod_miesiaca.{k}", "Dochód miesiąca, nie mniej niż zero", narastajaco, zero, przepisy=(UZ_81_2C,)
            )
        )
    return dochody[-1] if dochody else zero


# Udział 75 % w roku składkowym od 1.02.2025 do 31.01.2026 wynika z art. 4 pkt 1 lit. a ustawy z 6.12.2024 (DU/2024/1915).
_UDZIAL_75_OD = date(2025, 2, 1)
_UDZIAL_75_DO = date(2026, 2, 1)


def _minimum(r: Rachunek, dzien: date) -> Kwota:
    # Minimum i udział czyta się pierwszego dnia roku składkowego (art. 79a ust. 1 pkt 1 i art. 81 ust. 2d).
    start = _rok_skladkowy_start(dzien)
    wynagrodzenie = r.przepis("rdzen.minimalne_wynagrodzenie", start)
    udzial = r.przepis(ZDROWOTNA_MINIMUM_UDZIAL, start)
    przepisy = (UZ_79A_1, UZ_81_2D, ZM_ART_4_1_A) if _UDZIAL_75_OD <= start < _UDZIAL_75_DO else (UZ_79A_1, UZ_81_2D)
    return r.iloczyn("minimum", "Minimalna podstawa składki za miesiąc", wynagrodzenie, udzial, przepisy=przepisy)


def _podstawa(r: Rachunek, d: DaneSkladkiDochodowej) -> tuple[Kwota, Kwota]:
    bez_zbycia = r.obowiazuje(ZDROWOTNA_BEZ_ZBYCIA, d.miesiac.od)
    dochod = _dochod_poprzedniego_miesiaca(r, d, bez_zbycia)
    minimum = _minimum(r, d.miesiac.od)
    r.porownaj("ponizej_minimum", "Dochód poniżej minimum", dochod, Relacja.MNIEJSZE, minimum, (UZ_81_2D,))
    wieksza = r.wieksza(
        "podstawa_przed_zaokragleniem", "Podstawa składki przed zaokrągleniem", dochod, minimum, przepisy=(UZ_81_2D,)
    )
    podstawa = r.zaokraglij(
        "podstawa_zdrowotna", "Podstawa składki zdrowotnej", wieksza, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_81_2D,)
    )
    return podstawa, minimum


def _zwolniona_miesiac(r: Rachunek, d: DaneSkladkiDochodowej) -> Obliczenie:
    return r.wynik(
        r.zero("podstawa_zdrowotna", "Podstawa składki zdrowotnej", d.powod_zwolnienia, (UZ_81_2ZD,)),
        r.zero("skladka_zdrowotna", "Składka zdrowotna", d.powod_zwolnienia, (UZ_81_2ZD,)),
    )


def skladka_skala(r: Rachunek, d: DaneSkladkiDochodowej) -> Obliczenie:
    if d.zwolniony:
        return _zwolniona_miesiac(r, d)
    podstawa, _minimum_kwota = _podstawa(r, d)
    stawka = r.przepis("rdzen.zdrowotna_stawka", d.miesiac.od)
    surowa = r.iloczyn("skladka_surowa", "Składka przed zaokrągleniem", podstawa, stawka, przepisy=(UZ_79_1,))
    if d.limit_zaliczki is None:
        skladka = r.zaokraglij(
            "skladka_zdrowotna", "Składka zdrowotna", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_79_1, ROZP_5_2)
        )
    else:
        # Na skali składka nie przekracza zaliczki narastającej, bo tak stanowi art. 82 ust. 10 pkt 1.
        przed_limitem = r.zaokraglij(
            "skladka_przed_limitem", "Składka zdrowotna przed limitem zaliczki", surowa, Zaokraglenie.GROSZ_OD_POLOWY,
            (UZ_79_1, ROZP_5_2),
        )
        limit = r.dana("limit_zaliczki", "Limit zaliczki na podatek", d.limit_zaliczki, Jednostka.ZL)
        skladka = r.mniejsza(
            "skladka_zdrowotna", "Składka zdrowotna po limicie zaliczki", przed_limitem, limit,
            przepisy=(UZ_82_10_PKT1,),
        )
    return r.wynik(podstawa, skladka)


def skladka_liniowa(r: Rachunek, d: DaneSkladkiDochodowej) -> Obliczenie:
    if d.zwolniony:
        return _zwolniona_miesiac(r, d)
    if d.limit_zaliczki is not None:
        # Limit zaliczki dotyczy tylko skali, więc podany przy liniowym to błąd wywołania, a nie dane użytkownika.
        raise ValueError("Limit zaliczki podano przy podatku liniowym, a ten podatek go nie ma.")
    podstawa, minimum = _podstawa(r, d)
    stawka = r.przepis(ZDROWOTNA_STAWKA_LINIOWA, d.miesiac.od)
    wedlug_stawki = r.iloczyn(
        "skladka_wedlug_stawki", "Składka według stawki liniowej", podstawa, stawka, przepisy=(UZ_79A_1,)
    )
    stawka_ogolna = r.przepis("rdzen.zdrowotna_stawka", d.miesiac.od)
    minimalna = r.iloczyn(
        "skladka_minimalna", "Składka minimalna: 9 % minimum", minimum, stawka_ogolna, przepisy=(UZ_79A_1,)
    )
    surowa = r.wieksza(
        "skladka_przed_zaokragleniem", "Składka przed zaokrągleniem", wedlug_stawki, minimalna, przepisy=(UZ_79A_1,)
    )
    skladka = r.zaokraglij(
        "skladka_zdrowotna", "Składka zdrowotna", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_79A_1, ROZP_5_2)
    )
    return r.wynik(podstawa, skladka)


ZDROWOTNA_MIESIAC = Wybor[DaneSkladkiDochodowej](
    klucz="zus.zdrowotna_miesiac",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), regula=skladka_skala, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.LINIOWY,)), regula=skladka_liniowa, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.zdrowotna_od_przychodu",
            komunikat="Składkę przy ryczałcie liczy się od progów przychodu.",
            co_dalej="Wybierz składkę zdrowotną ryczałtu.",
            okno=Okno(OD, None),
            przepisy=(UZ_81_2E,),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW, Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.zdrowotna_nie_firma",
            komunikat="Spółka nie płaci składki zdrowotnej, płacą ją jej wspólnicy.",
            co_dalej="Wybierz wspólnika.",
            okno=Okno(OD, None),
            przepisy=(UZ_66_1,),
        ),
    ),
)


ZDROWOTNA_MIESIAC_RYCZALT = Wybor[DaneSkladkiRyczaltowej](
    klucz="zus.zdrowotna_miesiac_ryczalt",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), regula=skladka_ryczaltowa, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.zdrowotna_od_dochodu",
            komunikat="Składkę przy skali i podatku liniowym liczy się od dochodu.",
            co_dalej="Wybierz składkę zdrowotną od dochodu.",
            okno=Okno(OD, None),
            przepisy=(UZ_81_2E,),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW, Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.zdrowotna_nie_firma",
            komunikat="Spółka nie płaci składki zdrowotnej, płacą ją jej wspólnicy.",
            co_dalej="Wybierz wspólnika.",
            okno=Okno(OD, None),
            przepisy=(UZ_66_1,),
        ),
    ),
)
