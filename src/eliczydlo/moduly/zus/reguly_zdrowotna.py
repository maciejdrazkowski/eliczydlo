"""Składka zdrowotna właściciela: zwolnienia z art. 82 ust. 8 do 9b oraz składka kwotowa za osobę współpracującą i wspólnika spółki z o.o."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.zus.dane_zdrowotna import DaneKwotowe, DaneZwolnienia, StopienNiepelnosprawnosci
from eliczydlo.moduly.zus.podstawy import UZ_79_1
from eliczydlo.moduly.zus.podstawy_zdrowotna import (
    UZ_66_1,
    UZ_81_2YA,
    UZ_81_2ZA,
    UZ_82_8_PKT1,
    UZ_82_9A,
    UZ_82_9B,
    UZ_82_9_PKT1,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno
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
        (UZ_82_8_PKT1,),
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


def _nie_zwolniony(r: Rachunek) -> Obliczenie:
    r.ustal(
        "zwolnienie",
        "Zwolnienie ze składki zdrowotnej",
        False,
        "Żaden warunek zwolnienia z art. 82 nie jest spełniony.",
        (),
    )
    r.ustal("zwolnienie_przepis", "Przepis zwolnienia", "nie dotyczy", "Bez zwolnienia nie ma przepisu.", ())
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
    return _nie_zwolniony(r)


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
        "skladka_zdrowotna", "Składka zdrowotna", skladka_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (UZ_79_1,)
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
