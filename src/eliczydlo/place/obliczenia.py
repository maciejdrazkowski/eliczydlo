"""Liczenie pozycji listy płac: składki ubezpieczonego i płatnika, składka
zdrowotna, KUP, zaliczka PIT, netto i koszt pracodawcy.

Czyste funkcje na `Decimal`, bez `sqlite3`: odmowy (umowa nie obejmująca
miesiąca, brak stopy wypadkowej, brak reguły na rok, przekroczenie progów)
wydaje `uslugi.place` PRZED wywołaniem, więc ten moduł zawsze dostaje dane,
da się policzyć i zwraca kwoty.

Zaokrąglenia: każda kwota składki zaokrąglana jest OSOBNO do grosza
(ROUND_HALF_UP — końcówka od 0,5 grosza w górę), tak jak liczy je ZUS;
podstawa opodatkowania i zaliczka zaokrąglane są do pełnych złotych według
art. 63 § 1 Ordynacji podatkowej (końcówki poniżej 50 gr pomijane, 50 gr
i więcej w górę). Zaliczka nie wychodzi ujemna: kwota zmniejszająca obniża
ją najwyżej do zera, płatnik nie dopłaca za pracownika.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import NamedTuple

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul

GROSZ = Decimal("0.01")
ZLOTO = Decimal("1")
ZERO = Decimal("0.00")

#: Pary płci i progu wiekowego wyłączenia z FP/FS (art. 261 ustawy o rynku
#: pracy i służbach zatrudnienia, t.j. Dz.U. 2026 poz. 1575 — art. 261: „składki
#: na Fundusz Pracy opłaca się za osoby ..., które nie osiągnęły wieku wynoszącego
#: co najmniej 55 lat w przypadku kobiet i co najmniej 60 lat w przypadku
#: mężczyzn") i z FGŚP (art. 9b ust. 2 ustawy o ochronie roszczeń pracowniczych,
#: t.j. Dz.U. 2026 poz. 186 — „pracownikiem" jest tam też zleceniobiorca z
#: obowiązkowym E/R, art. 10, bez ustępu).
PROG_WIEKOWY: dict[str, int] = {"kobieta": 55, "mezczyzna": 60}


def _grosz(kwota: Decimal) -> Decimal:
    return kwota.quantize(GROSZ, rounding=ROUND_HALF_UP)


def dobrowolne_chorobowe(rodzaj: str, zakres: tuple[str, ...]) -> bool:
    """Dobrowolne chorobowe to zlecenie z chorobowym w zakresie. Kartoteka nie daje obowiązkowego chorobowego
    ze zlecenia, więc limit 250 % dotyczy tylko takiej umowy."""
    return rodzaj == "umowa_zlecenia" and "chorobowe" in zakres


def limit_chorobowej_250(pierwszy: date) -> Decimal:
    """Art. 20 ust. 3 u.s.u.s.: 250 % prognozowanego przeciętnego wynagrodzenia na miesiąc od `pierwszy`,
    zaokrąglone do grosza. Ten sam limit liczy zapis pozycji i odczyt RCA."""
    prognoza = rejestr_regul.wartosc(rejestr_regul.ZUS_PROGNOZOWANE_WYNAGRODZENIE, pierwszy)
    return (prognoza * Decimal("2.5")).quantize(GROSZ, rounding=ROUND_HALF_UP)


def podstawa_chorobowa_po_limicie(podstawa: Decimal, skladka: Decimal, limit: Decimal, pierwszy: date) -> Decimal | None:
    """Podstawa jedynej pozycji osoby w miesiącu, której składkę zapisano bez podstawy: niższa z podstawy i `limit`
    (250 % prognozy z miesiąca wypłaty, tak jak przy zapisie). Stawka idzie z miesiąca należności (`pierwszy`), tak jak
    składka. Zapisana składka musi się z niej zgadzać do grosza; inaczej None, bo policzono ją od innej kwoty."""
    przycieta = min(podstawa, limit)
    return przycieta if podstawa_chorobowa_zgodna_ze_skladka(przycieta, skladka, pierwszy) else None


def podstawa_chorobowa_zgodna_ze_skladka(podstawa: Decimal, skladka: Decimal, pierwszy: date) -> bool:
    """Czy podstawa chorobowa daje zapisaną składkę do grosza. Stawka z miesiąca należności (`pierwszy`), tak jak przy
    zapisie składki. Zgodność z groszem to jedyne sprawdzenie: kilka podstaw w tym samym groszu składki daje tę samą
    kwotę, więc program między nimi nie rozstrzyga."""
    stawka = rejestr_regul.wartosc(rejestr_regul.ZUS_STAWKA_CHOROBOWA, pierwszy)
    return _grosz(podstawa * stawka) == skladka


def zaliczka_ryczaltu_nierezydenta(przychod: Decimal, stawki: Stawki) -> Decimal:
    """Zaliczka 20 % z art. 29 ust. 1 pkt 1 PIT od przychodu bez KUP, do pełnych złotych (art. 63 § 1 OP).
    Jedna funkcja dla listy płac i zestawienia IFT: zestawienie czyta zapisaną zaliczkę, a nie liczy drugi raz."""
    return _zlote(przychod * stawki.ryczalt_nierezydent_stawka)


def _zlote(kwota: Decimal) -> Decimal:
    """Do pełnych złotych, art. 63 § 1 OP: poniżej 50 gr w dół, od 50 gr w górę."""
    return kwota.quantize(ZLOTO, rounding=ROUND_HALF_UP)


def plec_z_pesel(pesel: str) -> str:
    """Płeć z dziesiątej cyfry PESEL-u (parzysta — kobieta), ta sama reguła,
    którą czyta próg wiekowy FP w `podatki.skladki_spoleczne`."""
    if len(pesel) != 11 or not pesel.isdigit():
        raise ValueError("PESEL nie ma kształtu jedenastu cyfr.")
    return "kobieta" if int(pesel[9]) % 2 == 0 else "mezczyzna"


def skladki_od_czesci_opodatkowanej(spoleczne: Decimal, *, brutto: Decimal, zwolniony: Decimal) -> Decimal:
    """Składki E/R/C przypadające na część opodatkowaną przychodu. Część zwolniona z art. 21 ust. 1
    pkt 148 i 152–154 nie zmniejsza podstawy (art. 26 ust. 1 pkt 2 lit. b ustawy o PIT), więc składki
    dzielą się w proporcji przychodu opodatkowanego do brutto. Składki liczą się od wynagrodzenia, więc
    zwolnienie wchodzi w tę proporcję tylko do wysokości wynagrodzenia; nadwyżka to wpłata PPK pracodawcy,
    która składek nie niesie. Ta sama formuła liczy pozycję i wzór PIT-11."""
    zwolniony_z_wynagrodzenia = min(zwolniony, brutto)
    if not zwolniony_z_wynagrodzenia:
        return spoleczne
    udzial = (brutto - zwolniony_z_wynagrodzenia) / brutto
    return _grosz(spoleczne * udzial)


#: Dzień, na który czyta się reguły PIT z 2021 r. (art. 83 ust. 2b ustawy o świadczeniach).
DZIEN_PIT_2021 = date(2021, 12, 31)


def zaliczka_art_83(
    podstawa_pit: Decimal, *, art_41: bool, pit2: bool, dochod_narastajaco_przed: Decimal
) -> Decimal:
    """Zaliczka z art. 83 ust. 2b ustawy o świadczeniach: zaliczka PIT z 31.12.2021 od tej samej
    podstawy, z której płatnik liczy zaliczkę dziś (`podstawa_pit`, po KUP i składkach społecznych).

    Liczy ją ta jedna funkcja, z reguł PIT2021_* w rejestrze reguł (Dz.U. 2021 poz. 1128).
    Zaliczka liczy się PRZED pomniejszeniem o składkę zdrowotną (art. 32 ust. 3b, art. 41 ust. 1a
    ustawy o PIT w brzmieniu z 2021 r.). Tekst tego nie rozstrzyga wprost; wykładnia za tym wyborem:
    odwrotna kolejność daje składkę zależną od niej samej i obniża ją także przy dochodach, przy których
    zaliczka PIT jest wyższa niż składka. Wybór do potwierdzenia przez właściciela.

    Pracownik (`art_41=False`, art. 32): 17 % do progu, nadwyżka 32 %. W miesiącach, w których zaliczka
    idzie z pkt 1 i 2 ust. 1 (dochód narastająco przed miesiącem poniżej progu), odejmuje się 1/12 kwoty
    zmniejszającej z art. 27 ust. 1b pkt 1, gdy pracownik złożył PIT-2 (art. 32 ust. 3). W pkt 3 nie.
    Zlecenie (`art_41=True`, art. 41 ust. 1): najniższa stawka 17 % od całej podstawy, bez progu i bez 1/12,
    bo art. 41 ust. 1b przywołuje z art. 32 tylko ust. 1f.
    Wynik do grosza, nie do złotych: kwota z art. 83 ust. 2b to limit składki, a nie podatek do zapłaty,
    więc składka obniżona tą kwotą zostaje w groszach. Podstawa (`podstawa_pit`) jest już w pełnych złotych.
    """
    if podstawa_pit <= ZERO:
        return ZERO
    stawka_pierwsza = rejestr_regul.wartosc(rejestr_regul.PIT2021_STAWKA_I, DZIEN_PIT_2021)
    if art_41:
        return _grosz(podstawa_pit * stawka_pierwsza)
    stawka_druga = rejestr_regul.wartosc(rejestr_regul.PIT2021_STAWKA_II, DZIEN_PIT_2021)
    prog = rejestr_regul.wartosc(rejestr_regul.PIT2021_PROG, DZIEN_PIT_2021)
    kwota_roczna = rejestr_regul.wartosc(rejestr_regul.PIT2021_KWOTA_ZMNIEJSZAJACA_ROCZNA, DZIEN_PIT_2021)
    w_pierwszym_przedziale = max(ZERO, min(podstawa_pit, prog - dochod_narastajaco_przed))
    zaliczka = w_pierwszym_przedziale * stawka_pierwsza + (podstawa_pit - w_pierwszym_przedziale) * stawka_druga
    if pit2 and dochod_narastajaco_przed < prog:
        zaliczka -= _grosz(kwota_roczna / 12)
    return max(ZERO, _grosz(zaliczka))


def ppk_pracodawcy_kwota(
    stawki: Stawki,
    *,
    brutto: Decimal,
    wynagrodzenie_chorobowe: Decimal,
    zakres: tuple[str, ...],
    ppk_uczestniczy: bool,
) -> Decimal:
    """Wpłata podstawowa pracodawcy (art. 26 ust. 1 ustawy o PPK) od podstawy wymiaru E/R bez wynagrodzenia
    za czas choroby. Usługa płacowa liczy od niej zwolnienie z art. 21 ust. 1 pkt 148 i 152–154, więc
    ten sam wzór stoi w jednym miejscu."""
    skladki_spoleczne = (
        "emerytalne" in zakres
        or "rentowe" in zakres
        or "wypadkowe" in zakres
        or "chorobowe" in zakres
    )
    podstawa = brutto - wynagrodzenie_chorobowe if skladki_spoleczne else ZERO
    return _grosz(podstawa * stawki.stawka_ppk_pracodawcy) if ppk_uczestniczy else ZERO


def minimalne_za_okres(minimalne: Decimal, *, godziny_okresu: int | None, godziny_miesiaca: int) -> Decimal:
    """Minimalne wynagrodzenie za okres: pełny miesiąc daje `minimalne`. Część miesiąca to proporcja godzin
    wymiaru przypadających na okres zatrudnienia do godzin wymiaru miesiąca (zaokrąglenie do grosza). Stawka
    miesięczna dzieli się przez godziny miesiąca i mnoży przez godziny okresu (§ 12 ust. 2 rozporządzenia MPiPS
    z 29.05.1996, Dz.U. 2017 poz. 927); dni kalendarzowe tu nie liczą się wcale."""
    if godziny_okresu is None:
        return minimalne
    return _grosz(minimalne * godziny_okresu / godziny_miesiaca)


def wiek_na_dzien(urodzenie: date, dzien: date) -> int:
    """Wiek ukończony w dniu `dzien`."""
    return dzien.year - urodzenie.year - (
        (dzien.month, dzien.day) < (urodzenie.month, urodzenie.day)
    )


def _z_ustawy_budzetowej(klucze: tuple[str, ...], na_dzien: date) -> Decimal | None:
    """Suma stawek z ustawy budżetowej albo `None`, gdy któraś nie jest ogłoszona na ten rok."""
    try:
        return sum((rejestr_regul.wartosc(klucz, na_dzien) for klucz in klucze), Decimal(0))
    except PodatkiError as blad:
        if blad.kod == "podatki.brak_reguly":
            return None
        raise


@dataclass(frozen=True)
class Stawki:
    """Stawki i kwoty na jeden miesiąc, wszystkie przeczytane z rejestru reguł
    na TEN SAM dzień (pierwszy dzień miesiąca należności)."""

    udzial_emerytalny_ubezpieczonego: Decimal
    udzial_emerytalny_platnika: Decimal
    udzial_rentowy_ubezpieczonego: Decimal
    udzial_rentowy_platnika: Decimal
    udzial_chorobowy_ubezpieczonego: Decimal
    stawka_zdrowotnej: Decimal
    #: `None`, gdy ustawa budżetowa na ten rok nie jest ogłoszona. Pozycja bez podstawy E/R
    #: (zlecenie tylko zdrowotne) tych stawek nie potrzebuje, więc nie odmawia z ich powodu.
    stawka_fp_fs: Decimal | None
    stawka_fgsp: Decimal | None
    #: Składka na FEP (art. 36 ust. 1 ustawy o emeryturach pomostowych): 1,5 % podstawy E/R po limicie.
    stawka_fep: Decimal
    kup_podstawowe: Decimal
    kup_podwyzszone: Decimal
    kup_procent_zlecenia: Decimal
    stawka_pit: Decimal
    stawka_pit_ii: Decimal
    kwota_zmniejszajaca_roczna: Decimal
    pit2_dzielnik_1: Decimal
    pit2_dzielnik_2: Decimal
    pit2_dzielnik_3: Decimal
    minimalne_wynagrodzenie: Decimal
    prog_skali: Decimal
    ograniczenie_roczne: Decimal
    ryczalt_zlecenia_stawka: Decimal
    ryczalt_zlecenia_prog: Decimal
    ryczalt_nierezydent_stawka: Decimal
    zwolnienie_limit: Decimal
    zwolnienie_wiek_do: Decimal
    zwolnienie_powrot_lat: Decimal
    zwolnienie_rodzina_dzieci: Decimal
    zwolnienie_emeryt_wiek_kobieta: Decimal
    zwolnienie_emeryt_wiek_mezczyzna: Decimal
    samochod_do_60kw: Decimal
    samochod_pozostale: Decimal
    kup_procent_tworca: Decimal
    wniosek_31c_prog_dochodu: Decimal
    stawka_ppk_pracodawcy: Decimal
    stawka_ppk_uczestnika: Decimal

    def pomniejszenie_miesieczne(self, platnikow: int) -> Decimal:
        """Miesięczne pomniejszenie zaliczki z art. 31b ust. 1 (na oświadczenie PIT-2): roczna kwota
        zmniejszająca podzielona przez dzielnik z rejestru (12 u jednego płatnika, 24 u dwóch, 36 u trzech).
        Przy jednym płatniku rok 3600 zł daje 300 zł miesięcznie."""
        dzielnik = {
            1: self.pit2_dzielnik_1,
            2: self.pit2_dzielnik_2,
            3: self.pit2_dzielnik_3,
        }.get(platnikow)
        if dzielnik is None:
            raise ValueError(f"Oświadczenie PIT-2 obejmuje 1-3 płatników, nie {platnikow}.")
        return _grosz(self.kwota_zmniejszajaca_roczna / dzielnik)

    @classmethod
    def z_rejestru(cls, na_dzien: date) -> "Stawki":
        """Czyta rejestr na `na_dzien`. Brak reguły na rok (np. FP, FS i FGŚP
        bez ogłoszonej ustawy budżetowej) podnosi `podatki.brak_reguly` —
        liczenie nie idzie stawką, o której nie wiadomo, czy obowiązuje."""
        r = rejestr_regul
        # FP i FS liczy się jedną kwotą sumy stóp (art. 5 ust. 2 ustawy o
        # Funduszu Solidarnościowym), jak w bloku VII DRA.
        fp_fs = _z_ustawy_budzetowej((r.FP_STAWKA, r.FS_STAWKA), na_dzien)
        return cls(
            udzial_emerytalny_ubezpieczonego=r.wartosc(
                r.ZUS_UDZIAL_EMERYTALNY_UBEZPIECZONEGO, na_dzien
            ),
            udzial_emerytalny_platnika=r.wartosc(
                r.ZUS_UDZIAL_EMERYTALNY_PLATNIKA, na_dzien
            ),
            udzial_rentowy_ubezpieczonego=r.wartosc(
                r.ZUS_UDZIAL_RENTOWY_UBEZPIECZONEGO, na_dzien
            ),
            udzial_rentowy_platnika=r.wartosc(r.ZUS_UDZIAL_RENTOWY_PLATNIKA, na_dzien),
            udzial_chorobowy_ubezpieczonego=r.wartosc(r.ZUS_STAWKA_CHOROBOWA, na_dzien),
            stawka_zdrowotnej=r.wartosc(r.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, na_dzien),
            stawka_fp_fs=fp_fs,
            stawka_fgsp=_z_ustawy_budzetowej((r.FGSP_STAWKA,), na_dzien),
            stawka_fep=r.wartosc(r.FEP_STAWKA, na_dzien),
            kup_podstawowe=r.wartosc(r.KUP_PODSTAWOWE, na_dzien),
            kup_podwyzszone=r.wartosc(r.KUP_PODWYZSZONE, na_dzien),
            kup_procent_zlecenia=r.wartosc(r.KUP_PROCENT_ZLECENIA, na_dzien),
            stawka_pit=r.wartosc(r.PIT_SKALA_STAWKA_I, na_dzien),
            stawka_pit_ii=r.wartosc(r.PIT_SKALA_STAWKA_II, na_dzien),
            # Kwota zmniejszająca z art. 27 ust. 1 (roczna); miesięczne pomniejszenie
            # z art. 31b zależy od liczby płatników, patrz `pomniejszenie_miesieczne`.
            kwota_zmniejszajaca_roczna=r.wartosc(
                r.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, na_dzien
            ),
            pit2_dzielnik_1=r.wartosc(r.PIT2_DZIELNIK_1, na_dzien),
            pit2_dzielnik_2=r.wartosc(r.PIT2_DZIELNIK_2, na_dzien),
            pit2_dzielnik_3=r.wartosc(r.PIT2_DZIELNIK_3, na_dzien),
            minimalne_wynagrodzenie=r.wartosc(r.MINIMALNE_WYNAGRODZENIE, na_dzien),
            prog_skali=r.wartosc(r.PIT_SKALA_PROG, na_dzien),
            ograniczenie_roczne=r.wartosc(r.ZUS_KWOTA_OGRANICZENIA_ROCZNEJ, na_dzien),
            ryczalt_zlecenia_stawka=r.wartosc(r.RYCZALT_ZLECENIA_STAWKA, na_dzien),
            ryczalt_zlecenia_prog=r.wartosc(r.RYCZALT_ZLECENIA_PROG, na_dzien),
            ryczalt_nierezydent_stawka=r.wartosc(r.ART29_RYCZALT_NIEREZYDENT_STAWKA, na_dzien),
            zwolnienie_limit=r.wartosc(r.ZWOLNIENIE_MLODYCH_LIMIT, na_dzien),
            zwolnienie_wiek_do=r.wartosc(r.ZWOLNIENIE_MLODYCH_WIEK, na_dzien),
            zwolnienie_powrot_lat=r.wartosc(r.ZWOLNIENIE_POWROT_LAT, na_dzien),
            zwolnienie_rodzina_dzieci=r.wartosc(r.ZWOLNIENIE_RODZINA_DZIECI, na_dzien),
            zwolnienie_emeryt_wiek_kobieta=r.wartosc(r.ZWOLNIENIE_EMERYT_WIEK_KOBIETA, na_dzien),
            zwolnienie_emeryt_wiek_mezczyzna=r.wartosc(r.ZWOLNIENIE_EMERYT_WIEK_MEZCZYZNA, na_dzien),
            samochod_do_60kw=r.wartosc(r.SAMOCHOD_PRYWATNY_DO_60KW, na_dzien),
            samochod_pozostale=r.wartosc(r.SAMOCHOD_PRYWATNY_POZOSTALE, na_dzien),
            kup_procent_tworca=r.wartosc(r.KUP_PROCENT_TWORCA, na_dzien),
            wniosek_31c_prog_dochodu=r.wartosc(r.WNIOSEK_31C_PROG_DOCHODU, na_dzien),
            stawka_ppk_pracodawcy=r.wartosc(r.PPK_WPLATA_PRACODAWCY_STAWKA, na_dzien),
            stawka_ppk_uczestnika=r.wartosc(r.PPK_WPLATA_UCZESTNIKA_STAWKA, na_dzien),
        )


@dataclass(frozen=True)
class WynikPozycji:
    """Wszystkie kwoty pozycji listy płac, po zaokrągleniach — dokładnie ten
    zestaw, który zapisuje `pozycja_listy_plac` i pokazuje wydruk."""

    brutto: Decimal
    podstawa_spoeczna: Decimal
    #: Podstawa emerytalna i rentowa po limicie rocznym; narasta do limitu w roku. Równa
    #: `podstawa_spoeczna`, dopóki limit nie został przekroczony.
    podstawa_er: Decimal
    emerytalne_ubezpieczonego: Decimal
    rentowe_ubezpieczonego: Decimal
    chorobowe_ubezpieczonego: Decimal
    #: Podstawa, od której policzono składkę chorobową: po przycięciu do limitu dobrowolnego chorobowego, a zero,
    #: gdy chorobowego nie ma w zakresie. Zapisywana w pozycji, bo RCA nie umie jej odtworzyć z pozostałych kwot.
    podstawa_chorobowa: Decimal
    podstawa_zdrowotnej: Decimal
    zdrowotna: Decimal
    kup: Decimal
    podstawa_pit: Decimal
    zaliczka: Decimal
    netto: Decimal
    emerytalne_platnika: Decimal
    rentowe_platnika: Decimal
    wypadkowe_platnika: Decimal
    fp_fs: Decimal
    fgsp: Decimal
    #: Składka na Fundusz Emerytur Pomostowych (art. 36 ust. 1): koszt płatnika, zero bez znacznika FEP.
    fep: Decimal
    koszt_pracodawcy: Decimal
    #: Zasiłek wypłacony przez płatnika (art. 20 ust. 2 ustawy o PIT): przychód z innych źródeł,
    #: bez składek społecznych i zdrowotnej, bez KUP. Wchodzi do podstawy zaliczki i do netto.
    zasilek_platnika: Decimal
    #: Przychód zwolniony od podatku z art. 21 ust. 1 pkt 148 (ulga dla młodych); nie zmniejsza
    #: składek ani zdrowotnej, tylko podstawę zaliczki.
    zwolniony_art21: Decimal
    #: Przychód zwolniony z art. 21 ust. 1 pkt 152–154 (powrót, rodzina 4+, praca po wieku emerytalnym);
    #: ten sam limit z ust. 44 co pkt 148, ale w PIT-11 osobna pozycja (P_114).
    zwolniony_152_154: Decimal
    #: Część `zwolniony_art21` z zasiłku macierzyńskiego (PIT-11 P_113); zasiłek nie jest w brutto.
    zwolniony_zasilek_148: Decimal
    #: Część `zwolniony_152_154` z zasiłku macierzyńskiego (PIT-11 P_117).
    zwolniony_zasilek_152_154: Decimal
    #: Świadczenie w naturze (także samochód służbowy): część brutto, której nie wypłaca się w gotówce.
    natura: Decimal
    #: Część brutto z praw autorskich (PIT-11 P_34, przychód z KUP 50%); 0 bez udziału.
    autorskie: Decimal
    #: KUP 50% z praw autorskich (art. 22 ust. 9 pkt 3) w części KUP pozycji; 0 bez udziału.
    kup_autorski: Decimal
    #: Wpłata podstawowa pracodawcy (1,5%, art. 26 ust. 1 ustawy o PPK): koszt pracodawcy tej listy. Przychodem
    #: pracownika (art. 12 ust. 1 ustawy o PIT) staje się w miesiącu przekazania, w `ppk_przychod`; nie wchodzi
    #: do podstawy E/R (art. 26 ust. 5), a przez to do zdrowotnej (art. 81 ust. 1 ustawy o świadczeniach).
    ppk_pracodawcy: Decimal
    #: Wpłata podstawowa uczestnika (2%, art. 27 ust. 1). Potrącana z wynagrodzenia po
    #: opodatkowaniu (art. 27 ust. 9), więc nie zmienia podstawy zaliczki, tylko netto.
    ppk_uczestnika: Decimal
    #: Przychód PPK tej listy: wpłaty pracodawcy z przekazań, które przypadają na miesiąc wypłaty tej
    #: listy (art. 11 ust. 1 i art. 12 ust. 1 ustawy o PIT). Wchodzi do podstawy zaliczki i limitu zwolnienia.
    ppk_przychod: Decimal
    #: Stały KUP tej pozycji (podstawowy albo podwyższony, art. 22 ust. 2 pkt 1 i 3 ustawy o PIT): część miesięcznego
    #: KUP, której nie wykorzystały wcześniejsze pozycje tej osoby w miesiącu wypłaty. Zapisywany przy pozycji.
    kup_staly: Decimal
    #: Pomniejszenie zaliczki z art. 31b ust. 1 wykorzystane w tej pozycji (najwyżej jej zaliczka i reszta
    #: miesięcznego pomniejszenia po poprzednich pozycjach tej osoby). Zapisywany przy pozycji.
    pomniejszenie_pit2: Decimal
    #: Zlecenie, dzieło albo powołanie idzie ryczałtem 12 % (art. 30 ust. 1 pkt 5a). Zapisywane przy pozycji, bo
    #: późniejsza kartoteka nie może przenieść pobranego podatku z PIT-8AR do PIT-4R.
    ryczalt_zlecenia: bool
    #: Zwolnienie z FP i FGŚP (wiekowe albo czasowe) działało w miesiącu pozycji. Zapisywane przy pozycji (migracja 0482).
    zwolniony_fp_fgsp: bool
    #: Składki FP, FS albo FGŚP tej pozycji nie mają stawki z ustawy budżetowej: wpisano zero, do przeliczenia
    #: (`uslugi.place.przelicz_fp_fgsp_listy`, migracja 0521).
    skladki_fp_fgsp_nieznane: bool


#: Silniki samochodu służbowego z art. 12 ust. 2a: do 60 kW i elektryczny (albo wodorowy) wchodzą w
#: stawkę 250 zł, pozostałe w 400 zł.
SILNIKI_SAMOCHODU: tuple[str, ...] = ("do_60kw", "powyzej_60kw", "elektryczny")

#: Rodzaje umowy, których należność i przychód idą ryczałtem 12 % do progu: zlecenie, dzieło i powołanie członka
#: organu (art. 30 ust. 1 pkt 5a w związku z art. 13 pkt 2 i 5–9 ustawy o PIT). Te same rodzaje mają w umowie
#: kwotę należności albo odpowiedź „nieokreślona”.
RODZAJE_RYCZALTU_ZLECEN: tuple[str, ...] = ("umowa_zlecenia", "umowa_o_dzielo", "powolanie")


def czy_ryczalt_zlecenia(
    rodzaj: str,
    przychod: Decimal,
    naleznosc_umowy: Decimal | None,
    prog: Decimal,
    *,
    pracownik_platnika: bool,
) -> bool:
    """Pozycja idzie ryczałtem 12 % (art. 30 ust. 1 pkt 5a ustawy o PIT): zlecenie, dzieło albo powołanie, którego
    kwota należności określona w UMOWIE nie przekracza progu z rejestru, wypłacone osobie NIEBĘDĄCEJ
    pracownikiem płatnika. Próg bierze się z umowy, nie z pozycji: pozycja to jedna z rat.
    `naleznosc_umowy` to `None`, gdy umowa nie określa kwoty (odpowiedź „nieokreślona”): warunku ustawowego
    nie da się wtedy stwierdzić, więc pozycja idzie skalą. Brak odpowiedzi i kwotę mniejszą od wynagrodzenia
    pozycji rozstrzyga wołający, nie ta funkcja. `przychod` to cały przychód pozycji z naturą: od niego liczy się
    12 % (`wylicz`). Samej natury bez gotówki program w pozycji z ryczałtem nie przyjmuje: wejście wymaga brutto
    większego od zera, a brutto 0 zostaje dopuszczone tylko przy zasiłku płatnika albo przychodzie PPK, które z ryczałtem
    się nie łączą (`uslugi/place.py`: `_kwota` i `_licz_pozycje`). Zero w tym predykacie to pozycja bez
    wynagrodzenia, a nie zlecenie idące ryczałtem. Osoba będąca pracownikiem płatnika
    (umowa o pracę u tego płatnika) ryczałtu nie dostaje: przepis to wyłącza wprost, więc jej zlecenie idzie skalą."""
    if rodzaj not in RODZAJE_RYCZALTU_ZLECEN or pracownik_platnika:
        return False
    return ZERO < przychod and naleznosc_umowy is not None and naleznosc_umowy <= prog


#: Zwolnienia z FP i FGŚP według przyczyny (art. 263 ustawy o rynku pracy i art. 9a ustawy o ochronie roszczeń
#: pracowniczych; art. 262 ust. 1 i art. 9b ust. 1; art. 262 ust. 2 i art. 9c). Dotyczą umowy o pracę.
ZWOLNIENIA_FP: tuple[str, ...] = ("powrot_z_urlopu", "bezrobotny_50", "bezrobotny_do_30")


def wiek_zgodny_z_zwolnieniem_fp(rodzaj: str, urodzenie: date, zdarzenie: date) -> bool:
    """Czy wiek osoby pasuje do zwolnienia `rodzaj` w dniu `zdarzenie`. Dzień zdarzenia to powrót z urlopu
    albo zawarcie umowy o pracę z PUP, więc wiek liczy się na ten dzień. `bezrobotny_50` wymaga 50 lat
    i więcej, `bezrobotny_do_30` poniżej 30 lat. Powrót z urlopu wieku nie ma."""
    wiek = wiek_na_dzien(urodzenie, zdarzenie)
    if rodzaj == "bezrobotny_50":
        return wiek >= 50
    if rodzaj == "bezrobotny_do_30":
        return wiek < 30
    return True


def zwolnienie_fp_w_miesiacu(rodzaj: str, zdarzenie: date, urodzenie: date, pierwszy_dzien: date) -> bool:
    """Czy umowa o pracę jest zwolniona z FP i FGŚP w miesiącu `pierwszy_dzien`.

    `zdarzenie` to powrót z urlopu (36 miesięcy) albo zawarcie umowy o pracę osoby z PUP (12 miesięcy).
    Okres zaczyna się od pierwszego miesiąca po zdarzeniu. Wiek sprawdza się na dzień zdarzenia: 50 lat
    dla `bezrobotny_50`, poniżej 30 lat dla `bezrobotny_do_30`. Niezgodny wiek to ValueError, a nie brak zwolnienia."""
    if rodzaj not in ZWOLNIENIA_FP:
        raise ValueError(f"Nieznane zwolnienie z FP i FGŚP: {rodzaj!r}.")
    if not wiek_zgodny_z_zwolnieniem_fp(rodzaj, urodzenie, zdarzenie):
        if rodzaj == "bezrobotny_50":
            raise ValueError("Zwolnienie „bezrobotny 50+” wymaga ukończonych 50 lat w dniu zdarzenia.")
        raise ValueError("Zwolnienie „bezrobotny do 30 lat” wymaga, by w dniu zdarzenia nie było 30 lat.")
    miesiace = 36 if rodzaj == "powrot_z_urlopu" else 12
    start = date(zdarzenie.year + zdarzenie.month // 12, zdarzenie.month % 12 + 1, 1)
    liczba = start.month - 1 + miesiace
    koniec = date(start.year + liczba // 12, liczba % 12 + 1, 1)
    return start <= pierwszy_dzien < koniec


def natura_samochodu(
    stawki: Stawki, silnik: str, dni: int | None, odplatnosc: Decimal = ZERO
) -> Decimal:
    """Przychód z prywatnego użytku samochodu służbowego (art. 12 ust. 2a–2c).

    `dni` to None przy użyciu przez cały miesiąc (stawka miesięczna). Przy części miesiąca
    wartość to 1/30 stawki za każdy dzień prywatnego użycia, zaokrąglona do grosza.
    `odplatnosc` to część płatna przez pracownika za ten sam okres (ust. 2c): przychodem jest
    różnica, nigdy poniżej zera. Silnik spoza `SILNIKI_SAMOCHODU` to ValueError: program nie zgaduje stawki."""
    if silnik not in SILNIKI_SAMOCHODU:
        raise ValueError(f"Nieznany silnik samochodu: {silnik!r}.")
    if odplatnosc < ZERO:
        raise ValueError("Odpłatność za samochód nie może być ujemna.")
    stawka = stawki.samochod_pozostale if silnik == "powyzej_60kw" else stawki.samochod_do_60kw
    wartosc = stawka
    if dni is not None:
        if not 1 <= dni <= 30:
            raise ValueError("Dni prywatnego użycia w części miesiąca to liczba od 1 do 30.")
        wartosc = _grosz(stawka * dni / 30)
    return max(ZERO, wartosc - odplatnosc)


@dataclass(frozen=True)
class PrzedMiesiacem:
    """Sumy wcześniejszych pozycji tej samej umowy z ZATWIERDZONYCH list za ten sam miesiąc należności
    i rok wypłaty. Druga wypłata w miesiącu liczy limit art. 83 z tych sum i z własnej pozycji.
    `zwolniony` to suma złączonego zwolnienia z wynagrodzenia (art. 21 ust. 1 pkt 148 i 152–154) z każdej pozycji,
    `zdrowotna` to składka zdrowotna już zapisana w tych pozycjach, `podstawa_pit` to ich podstawa zaliczki."""

    brutto: Decimal
    spoleczne: Decimal
    zwolniony: Decimal
    zdrowotna: Decimal
    podstawa_pit: Decimal
    autorskie: Decimal


def _kup_reszty(
    kup: str,
    reszta: Decimal,
    spoleczne_reszty: Decimal,
    stawki: Stawki,
    *,
    staly_przed: Decimal = ZERO,
    ppk_przychod: Decimal = ZERO,
) -> Decimal:
    """KUP z przychodu bez części z praw autorskich (`reszta`), przy składkach tej części `spoleczne_reszty`.
    `staly_przed` to stały KUP wykorzystany już w miesiącu przez wcześniejsze pozycje tego tytułu.
    `ppk_przychod` to wpłata PPK pracodawcy: przychód ze stosunku pracy (art. 12 ust. 1 ustawy o PIT), więc
    stały KUP idzie też od niej, także gdy wynagrodzenia w pozycji nie ma."""
    if kup == "podstawowe" or kup == "podwyzszone":
        stala = stawki.kup_podstawowe if kup == "podstawowe" else stawki.kup_podwyzszone
        # Stały KUP nie idzie od samego udziału autorskiego: przy całym przychodzie z praw
        # autorskich reszta jest zero i KUP reszty też (chyba że pozycja ma wpłatę PPK).
        # Stały KUP to koszt przychodu ze stosunku pracy: bez takiego przychodu (zasiłek bez wynagrodzenia
        # i bez wpłaty PPK) nie ma czego odliczać.
        return max(ZERO, stala - staly_przed) if reszta + ppk_przychod > ZERO else ZERO
    if kup == "procent20":
        # Art. 22 ust. 9 pkt 4 ustawy o PIT: 20% przychodu POMNIESZONEGO
        # o potrącone składki emerytalne, rentowe i chorobowe.
        return _grosz((reszta - spoleczne_reszty) * stawki.kup_procent_zlecenia)
    if kup == "brak":
        return ZERO
    raise ValueError(f"Nieznany rodzaj KUP: {kup!r}.")


def limit_zdrowotnej_art_83(
    *,
    brutto: Decimal,
    spoleczne: Decimal,
    zwolniony: Decimal,
    kup: Decimal,
    kup_staly: Decimal,
    art_41: bool,
    pit2: bool,
    dochod_narastajaco_przed: Decimal,
    stawka_zdrowotnej: Decimal,
) -> Decimal:
    """Limit składki zdrowotnej za miesiąc z art. 83 ust. 1 i 2a ustawy o świadczeniach, z sum miesiąca:
    `brutto` (cały przychód), `spoleczne` (składki E/R/C), `zwolniony` (zwolnienie z wynagrodzenia, najwyżej do
    brutto), `kup` (KUP całego miesiąca, stały raz) i `kup_staly` (jego część w stałej kwocie, której zwolnienie
    nie dzieli, tylko ogranicza do przychodu opodatkowanego: art. 22 ust. 3b ustawy o PIT).

    Składka od części wolnej (Sw) i od części opodatkowanej (So) sumują się do pełnej składki. Zaliczka bez
    zwolnienia to H, zaliczka od części opodatkowanej to Zo. Limit: `min(H, min(Sw, H) + min(So, Zo))`.
    Bez zwolnienia Sw wynosi zero, So to cała składka, a Zo równa się H, więc wynik to `min(H, składka)`, jak sam ust. 1.
    """
    if brutto <= ZERO:
        return ZERO
    zwolniony = min(zwolniony, brutto)
    pelna = _grosz((brutto - spoleczne) * stawka_zdrowotnej)
    spoleczne_pit = skladki_od_czesci_opodatkowanej(spoleczne, brutto=brutto, zwolniony=zwolniony)
    sw = _grosz((zwolniony - (spoleczne - spoleczne_pit)) * stawka_zdrowotnej)
    so = pelna - sw
    udzial = (brutto - zwolniony) / brutto
    kup_opodatkowany = min(kup_staly, brutto - zwolniony) + _grosz((kup - kup_staly) * udzial)
    h = zaliczka_art_83(
        _zlote(brutto - spoleczne - kup),
        art_41=art_41,
        pit2=pit2,
        dochod_narastajaco_przed=dochod_narastajaco_przed,
    )
    zo = zaliczka_art_83(
        _zlote(brutto - zwolniony - spoleczne_pit - kup_opodatkowany),
        art_41=art_41,
        pit2=pit2,
        dochod_narastajaco_przed=dochod_narastajaco_przed,
    )
    return min(h, min(sw, h) + min(so, zo))


class SkladkiFpFgsp(NamedTuple):
    fp_fs: Decimal
    fgsp: Decimal
    #: Składka potrzebna tej pozycji nie ma stawki z ustawy budżetowej: wynik zawiera zero.
    nieznane: bool


def skladki_fp_fgsp(
    *,
    podstawa: Decimal,
    podstawa_calosc: Decimal,
    fp_podstawa_przed: Decimal,
    fp_przed: Decimal,
    prog_fp: Decimal,
    stawka_fp_fs: Decimal | None,
    stawka_fgsp: Decimal | None,
    zwolniony: bool,
) -> SkladkiFpFgsp:
    """FP i FS oraz FGŚP jednej pozycji. Wzór jest jeden: liczy go `wylicz` i przeliczenie składek listy.

    FP i FS: od podstawy E/R nie niższej niż minimalne wynagrodzenie (art. 259 ust. 2 ustawy o rynku pracy
    i służbach zatrudnienia, t.j. Dz.U. 2026 poz. 1575), jedną kwotą sumy stóp; po progu wiekowym nie nalicza się
    (art. 261). Składka narasta: pozycja płaci różnicę między składką od sumy podstaw FP miesiąca a `fp_przed`.

    FGŚP od wypłat będących podstawą E/R, bez progu minimalnego wynagrodzenia i bez limitu 30-krotności (art. 29 ust. 1
    ustawy o ochronie roszczeń pracowniczych, t.j. Dz.U. 2026 poz. 186); stawka z ustawy budżetowej (art. 29 ust. 2).
    Zero przy braku E/R (powołanie, student — art. 10) i po progu wiekowym (art. 9b ust. 2).

    Brak stawki z ustawy budżetowej, gdy składka by się należała, nie odmawia: wynik ma zero i `nieznane`.
    """
    nieznane = False
    fp_fs = ZERO
    if podstawa_calosc >= prog_fp and not zwolniony:
        if stawka_fp_fs is None:
            nieznane = True
        else:
            fp_fs = _grosz((fp_podstawa_przed + podstawa) * stawka_fp_fs) - fp_przed
    fgsp = ZERO
    if podstawa > ZERO and not zwolniony:
        if stawka_fgsp is None:
            nieznane = True
        else:
            fgsp = _grosz(podstawa * stawka_fgsp)
    return SkladkiFpFgsp(fp_fs=fp_fs, fgsp=fgsp, nieznane=nieznane)


def wylicz(
    *,
    brutto: Decimal,
    wynagrodzenie_chorobowe: Decimal,
    zasilek_platnika: Decimal,
    zakres: tuple[str, ...],
    kup: str,
    pit2: bool,
    stopa_wypadkowa: Decimal | None,
    plec: str,
    urodzenie: date,
    pierwszy_dzien: date,
    stawki: Stawki,
    limit_er: Decimal | None = None,
    limit_chorobowej: Decimal | None = None,
    dochod_narastajaco_przed: Decimal = ZERO,
    zwolniony: Decimal = ZERO,
    zwolniony_152_154: Decimal = ZERO,
    zwolniony_zasilek_148: Decimal = ZERO,
    zwolniony_zasilek_152_154: Decimal = ZERO,
    ryczalt: bool = False,
    ryczalt_nierezydent: bool = False,
    natura: Decimal = ZERO,
    autorskie: Decimal = ZERO,
    limit_kup_autorski: Decimal | None = None,
    pit2_platnikow: int = 1,
    bez_zaliczki: bool = False,
    minimum_za_okres: Decimal | None = None,
    ppk_uczestniczy: bool,
    ppk_przychod: Decimal,
    fep_aktywny: bool = False,
    art_41: bool = False,
    kup_staly_przed: Decimal = ZERO,
    pomniejszenie_przed: Decimal = ZERO,
    podstawa_przed_calosc: Decimal = ZERO,
    fp_podstawa_przed: Decimal = ZERO,
    fp_przed: Decimal = ZERO,
    obnizenie_art_83: bool = False,
    pit2_art_83: bool | None = None,
    miesiac_przed: PrzedMiesiacem | None = None,
    zwolnienie_fp: str | None = None,
    zwolnienie_fp_data: date | None = None,
) -> WynikPozycji:
    """Kwoty jednej pozycji listy za PEŁNY miesiąc. Nieobecność wchodzi tylko przez
    `wynagrodzenie_chorobowe` (wynagrodzenie za czas choroby z listy), bez zmiany okresu.

    `zakres` to składki z kartoteki umowy (0073). Podstawa społeczna
    (emerytalno-rentowo-wypadkowa, art. 20 ust. 1-2 u.s.u.s.) istnieje tylko
    wtedy, gdy umowa niesie emerytalne albo rentowe: przy samym zdrowotnym
    (powołanie, student) wynosi zero i FP, FS i FGŚP wychodzą zero. `stopa_wypadkowa`
    jest wymagana, gdy zakres zawiera wypadkowe, i przychodzi z kartoteki
    płatnika na ostatni dzień miesiąca należności.

    `limit_er` to kwota, którą jeszcze można dopisać do podstawy emerytalnej i rentowej
    w roku (30-krotność minus narastanie z zatwierdzonych list i tej roboczej). `None`
    znaczy brak limitu. Powyżej niego składki emerytalne i rentowe nie liczą się od
    nadwyżki, a chorobowe, wypadkowe i FGŚP liczą się od całej podstawy.

    `limit_chorobowej` to pozostała część 250 % prognozowanego przeciętnego wynagrodzenia (art. 20 ust. 3 u.s.u.s.)
    dla dobrowolnego chorobowego osoby w miesiącu, czyli limit pomniejszony o podstawę wcześniejszych pozycji tego
    miesiąca; przycina tylko podstawę składki chorobowej. `None` znaczy brak limitu.

    `dochod_narastajaco_przed` to dochód narastająco z zatwierdzonych list tego roku przed tym
    miesiącem; od niego zależy, gdzie przebiega próg skali (art. 32 ust. 2 ustawy o PIT).

    `zwolniony` to przychód z art. 21 ust. 1 pkt 148, a `zwolniony_152_154` z pkt 152–154; oba liczy usługa
    z jednego rocznego limitu i oba zmniejszają podstawę zaliczki. Przy `ryczalt` oba muszą być zerem
    (art. 30 ust. 10 ustawy o PIT), inaczej to ValueError. Limit obejmuje też wpłatę PPK pracodawcy
    (przychód pracownika, art. 12 ust. 1 ustawy o PIT): najpierw zwolnienie idzie z wynagrodzenia, reszta z tej wpłaty.
    `ppk_uczestniczy` to umowa z wpłatami PPK (tylko pracownik): wpłata uczestnika idzie tylko do netto.
    `ppk_przychod` to przychód PPK tego miesiąca wypłaty: wpłaty pracodawcy z przekazań. Wchodzi do
    podstawy zaliczki i do limitu zwolnienia, a wpłata pracodawcy tej pozycji idzie tylko do kosztu. Stały KUP idzie też od tego przychodu, także przy zerowym
    `brutto`, i nie przekracza przychodu opodatkowanego ze stosunku pracy (wynagrodzenia i wpłaty PPK).
    `ryczalt` wybiera zaliczkę 12% z art. 30 ust. 1 pkt 5a zamiast skali. `ryczalt_nierezydent` wybiera
    zaliczkę 20% z art. 29 ust. 1 pkt 1 dla zlecenia, dzieła albo powołania nierezydenta (bez KUP i bez pomniejszenia).
    `art_41` to zlecenie, dzieło albo powołanie (art. 41 ust. 1 ustawy o PIT): cała podstawa idzie najniższą
    stawką skali (12%), bez progu z art. 32 ust. 2 i bez `dochod_narastajaco_przed`. Art. 32 dotyczy tylko
    umów o pracę.

    `obnizenie_art_83` to umowa o pracę albo zlecenie bez ryczałtu. Składka zdrowotna za miesiąc nie jest wyższa niż
    zaliczka z `limit_zdrowotnej_art_83` (art. 83 ust. 1 ustawy o świadczeniach); część zwolniona z art. 21 ust. 1
    pkt 148 albo 152–154 nie wyłącza tego limitu (ust. 2a). Powołanie i dzieło go nie mają: art. 83 ust. 1 i 2
    obejmuje płatnika z art. 85 ust. 1–13, a powołanie bez umowy o pracę do niego nie należy.
    `pit2_art_83` to PIT-2 dla zaliczki z art. 83 ust. 2b; bez niego (None) idzie `pit2`. Zaliczka z art. 83 ma swój
    1/12 niezależnie od wniosku z art. 31c, więc wołający podaje go osobno.
    `miesiac_przed` to wcześniejsze pozycje tego miesiąca z zatwierdzonych list; limit liczy się z ich sum i
    odejmuje ich składkę zdrowotną (KUP i 1/12 raz w miesiącu). `None` znaczy, że to pierwsza pozycja.

    `brutto` to cały przychód pozycji, w tym `natura` (świadczenie w naturze: wchodzi do składek
    i zaliczki, nie do gotówki). `autorskie` to część brutto z praw autorskich (KUP 50%);
    `limit_kup_autorski` to pozostały roczny limit tego KUP z art. 22 ust. 9a. `pit2_platnikow`
    (1-3) wybiera dzielnik pomniejszenia z art. 31b. `bez_zaliczki` to wniosek z art. 31c.
    `minimum_za_okres` to minimalne wynagrodzenie za okres pozycji (proporcjonalne, gdy pracownik
    pracował część miesiąca); `None` to pełny miesiąc. Od niego zależy próg podstawy FP.

    Kolejne listy tej samej osoby w tym samym miesiącu wypłaty dostają sumy wcześniejszych pozycji: `kup_staly_przed`
    to stały KUP już wykorzystany w miesiącu przez pozycje tego samego tytułu (umowa o pracę osobno, powołanie osobno), `pomniejszenie_przed` to pomniejszenie z art. 31b już zapisane przy
    tych pozycjach, a `podstawa_przed_calosc` to cała podstawa tych pozycji, `fp_podstawa_przed` ich podstawa FP bez pozycji zwolnionych z FP, a `fp_przed` ich składka FP. Pozycja liczy
    przyrost: KUP i pomniejszenie z reszty miesięcznej kwoty, FP od sumy miesiąca minus składka już naliczona.

    `zwolnienie_fp` i `zwolnienie_fp_data` to zwolnienie umowy z FP i FGŚP (kartoteka: kolumny umowy). Bez rodzaju
    zwolnienia nie ma; rodzaj bez daty to ValueError, a nie domyślna data.
    """
    skladki_spoeczne = (
        "emerytalne" in zakres
        or "rentowe" in zakres
        or "wypadkowe" in zakres
        or "chorobowe" in zakres
    )
    if wynagrodzenie_chorobowe < ZERO or wynagrodzenie_chorobowe > brutto:
        raise ValueError("Wynagrodzenie chorobowe musi mieścić się w brutto.")
    if zasilek_platnika < ZERO:
        raise ValueError("Zasiłek płatnika nie może być ujemny.")
    if wynagrodzenie_chorobowe and not skladki_spoeczne:
        raise ValueError("Wynagrodzenie chorobowe wymaga zakresu składek społecznych.")
    # Wynagrodzenie za czas niezdolności do pracy z powodu choroby (kod 331 w RSA)
    # nie wchodzi do podstawy emerytalnej, rentowej, chorobowej, wypadkowej, FP,
    # FS ani FGŚP: art. 18 ust. 2 u.s.u.s. (t.j. Dz.U. 2026 poz. 1474: „nie
    # uwzględnia się wynagrodzenia za czas niezdolności do pracy wskutek choroby”),
    # art. 20 ust. 1 u.s.u.s. (podstawa chorobowego i wypadkowego to podstawa E+R),
    # art. 259 ust. 1 u.r.p.s.s. (t.j. Dz.U. 2026 poz. 1575) i art. 29 ust. 1 u.o.r.p.
    # (t.j. Dz.U. 2026 poz. 186). Zdrowotna liczy się od brutto: art. 81 ust. 5
    # u.św.o.z. (t.j. Dz.U. 2025 poz. 1461) nie stosuje wyłączenia wynagrodzenia za
    # czas niezdolności. Kwotę wylicza wypłacający (art. 92 KP), program jej nie zgaduje.
    podstawa = brutto - wynagrodzenie_chorobowe if skladki_spoeczne else ZERO

    # Art. 19 ust. 1 u.s.u.s.: składki emerytalne i rentowe nie liczą się od kwoty ponad
    # roczne ograniczenie podstawy. Chorobowe i wypadkowe mają podstawę E+R bez tego
    # ograniczenia (art. 20 ust. 2 u.s.u.s.), a FGŚP liczy się od wypłat bez limitu.
    # FP też liczy się bez limitu (art. 259 ust. 1 u.r.p.s.s.), więc jego podstawą jest `podstawa`.
    if "emerytalne" not in zakres and "rentowe" not in zakres:
        podstawa_er = ZERO
    elif limit_er is None:
        podstawa_er = podstawa
    else:
        if limit_er < ZERO:
            raise ValueError("Pozostały limit podstawy E i R nie może być ujemny.")
        podstawa_er = min(podstawa, limit_er)

    e_u = _grosz(podstawa_er * stawki.udzial_emerytalny_ubezpieczonego) \
        if "emerytalne" in zakres else ZERO
    r_u = _grosz(podstawa_er * stawki.udzial_rentowy_ubezpieczonego) \
        if "rentowe" in zakres else ZERO
    podstawa_chorobowa = ZERO
    if "chorobowe" in zakres:
        podstawa_chorobowa = podstawa if limit_chorobowej is None else min(podstawa, limit_chorobowej)
    c_u = _grosz(podstawa_chorobowa * stawki.udzial_chorobowy_ubezpieczonego) \
        if "chorobowe" in zakres else ZERO
    spoleczne_u = e_u + r_u + c_u

    # Podstawa składki zdrowotnej: przychód pomniejszony o potrącone składki
    # społeczne (art. 81 ust. 6 u.ś.o.z.); przy powołaniu składki społeczne
    # nie istnieją, a podstawą zdrowotnej jest wynagrodzenie z tytułu powołania
    # (art. 81 ust. 8 pkt 11a u.ś.o.z.).
    podstawa_zdrowotnej = brutto - spoleczne_u
    # Bez zakresu składek nie ma ubezpieczenia (umowa o dzieło): zdrowotna też nie idzie.
    zdrowotna = _grosz(podstawa_zdrowotnej * stawki.stawka_zdrowotnej) if zakres else ZERO

    # Wpłaty PPK liczy się od podstawy wymiaru E/R uczestnika (art. 2 pkt 40 ustawy o PPK), czyli bez
    # wynagrodzenia za czas choroby; przy samym zdrowotnym podstawa wynosi zero i wpłat nie ma.
    ppk_pracodawcy = ppk_pracodawcy_kwota(
        stawki,
        brutto=brutto,
        wynagrodzenie_chorobowe=wynagrodzenie_chorobowe,
        zakres=zakres,
        ppk_uczestniczy=ppk_uczestniczy,
    )
    ppk_uczestnika = _grosz(podstawa * stawki.stawka_ppk_uczestnika) if ppk_uczestniczy else ZERO

    if natura < ZERO or natura > brutto:
        raise ValueError("Świadczenie w naturze musi mieścić się w brutto pozycji.")
    if autorskie < ZERO or autorskie > brutto:
        raise ValueError("Przychód z praw autorskich musi mieścić się w brutto.")
    if autorskie and ryczalt:
        raise ValueError("KUP twórcy nie łączy się z ryczałtem 12%.")
    if obnizenie_art_83 and ryczalt:
        raise ValueError("Ryczałt 12% nie podlega obniżeniu składki z art. 83 ustawy o świadczeniach.")

    # Składki i KUP dzielą się między część z praw autorskich a resztę według przychodu:
    # składki przypadające na część autorską to proporcja składek E/R/C pozycji.
    spoleczne_autorskie = _grosz(spoleczne_u * autorskie / brutto) if autorskie else ZERO
    spoleczne_reszty = spoleczne_u - spoleczne_autorskie
    reszta = brutto - autorskie
    kup_reszty = _kup_reszty(
        kup, reszta, spoleczne_reszty, stawki, staly_przed=kup_staly_przed, ppk_przychod=ppk_przychod
    )

    # Art. 22 ust. 9 pkt 3 ustawy o PIT: 50% przychodu z praw autorskich, od przychodu pomniejszonego
    # o składki przypadające na tę część. Roczny limit (ust. 9a) przycina wołający.
    kup_autorski = ZERO
    if autorskie:
        kup_autorski = _grosz((autorskie - spoleczne_autorskie) * stawki.kup_procent_tworca)
        if limit_kup_autorski is not None:
            kup_autorski = min(kup_autorski, max(ZERO, limit_kup_autorski))
    kup_staly = kup_reszty if kup in ("podstawowe", "podwyzszone") else ZERO
    kwota_kup = kup_reszty + kup_autorski

    zwolniony_razem = zwolniony + zwolniony_152_154
    if zwolniony < ZERO or zwolniony_152_154 < ZERO or zwolniony_razem > brutto + ppk_przychod + zasilek_platnika:
        raise ValueError(
            "Przychód zwolniony musi mieścić się w brutto, przychodzie PPK i zasiłku płatnika."
        )
    # Zwolnienie idzie najpierw z wynagrodzenia (od niego liczą się składki), potem z przychodu PPK,
    # a resztę zasiłek płatnika (zwolnienie zasiłku macierzyńskiego w limicie z pkt 148 i 152–154).
    zwolniony_z_wynagrodzenia = min(zwolniony_razem, brutto)
    zwolniony_z_ppk = min(zwolniony_razem - zwolniony_z_wynagrodzenia, ppk_przychod)
    zwolniony_z_zasilku = zwolniony_razem - zwolniony_z_wynagrodzenia - zwolniony_z_ppk
    przychod_opodatkowany = brutto - zwolniony_z_wynagrodzenia
    ppk_opodatkowany = ppk_przychod - zwolniony_z_ppk
    zasilek_opodatkowany = zasilek_platnika - zwolniony_z_zasilku
    if ryczalt and ryczalt_nierezydent:
        raise ValueError("Ryczałt 12% i ryczałt 20% nierezydenta nie łączą się w jednej pozycji.")
    if ryczalt or ryczalt_nierezydent:
        if zwolniony or zwolniony_152_154:
            raise ValueError(
                "Ryczałt nie łączy się ze zwolnieniem z art. 21 ust. 1 pkt 148 i 152–154 "
                "(art. 21 ust. 39 i art. 30 ust. 10 ustawy o PIT)."
            )
        if zasilek_platnika:
            raise ValueError("Ryczałt nie łączy się z zasiłkiem płatnika w tej samej pozycji.")
        if ppk_przychod:
            raise ValueError("Ryczałt nie łączy się z przychodem PPK w tej samej pozycji.")
        # Art. 30 ust. 1 pkt 5a: 12% przychodu bez KUP i bez składek. Pomniejszenie z PIT-2
        # nie dotyczy ryczałtu, bo art. 31b ust. 1 wymienia tylko art. 32, 34 ust. 3,
        # 35 ust. 1 pkt 1–4 i 7–9 oraz art. 41 ust. 1.
        kwota_kup = ZERO
        kup_autorski = ZERO
        kup_staly = ZERO
        pomniejszenie_pit2 = ZERO
        podstawa_pit = _zlote(przychod_opodatkowany)
        if ryczalt_nierezydent:
            zaliczka = zaliczka_ryczaltu_nierezydenta(przychod_opodatkowany, stawki)
        else:
            # Art. 63 § 1 OP: zaliczka z podstawy już zaokrąglonej do złotych, nie z przychodu z groszami.
            zaliczka = _zlote(podstawa_pit * stawki.ryczalt_zlecenia_stawka)
    else:
        # Składki społeczne i KUP przypadające na część zwolnioną nie zmniejszają
        # podstawy (art. 26 ust. 1 pkt 2 ustawy o PIT, zdanie końcowe: odliczenia nie dotyczą
        # składek, których podstawę wymiaru stanowi przychód zwolniony). Część opodatkowaną
        # obciążają w proporcji przychodu opodatkowanego do brutto.
        # Pełna kwota KUP, zanim część zwolniona ją zmniejszy: ust. 2a art. 83 liczy zaliczkę tak, jakby
        # zwolnienia nie było.
        kwota_kup_pelna = kwota_kup
        kup_staly_pelny = kup_staly
        # Art. 22 ust. 3b ustawy o PIT: przy zastosowanym zwolnieniu z art. 21 ust. 1 pkt 148 i 152–154 stałe koszty
        # stosuje się w wysokości nieprzekraczającej opodatkowanej części przychodu ze stosunku pracy: wynagrodzenia
        # i wpłaty PPK pracodawcy. Bez zwolnienia ten limit obejmuje też zasiłek płatnika, bo art. 32 ust. 4 odlicza
        # koszty od wszystkich przychodów z ust. 1, czyli także od zasiłku wypłacanego przez zakład. `kup_staly_pelny`
        # zostaje nieprzyciętą kwotą dla art. 83.
        przychod_staly = przychod_opodatkowany + ppk_opodatkowany
        if not zwolniony_razem:
            przychod_staly += zasilek_opodatkowany
        if zwolniony_z_wynagrodzenia:
            udzial = przychod_opodatkowany / brutto
            spoleczne_pit = skladki_od_czesci_opodatkowanej(spoleczne_u, brutto=brutto, zwolniony=zwolniony_razem)
            kup_autorski = _grosz(kup_autorski * udzial)
            if kup_staly:
                kup_staly = min(kup_staly, przychod_staly)
                kwota_kup = kup_staly + kup_autorski
            else:
                kwota_kup = _grosz(kwota_kup * udzial)
        else:
            spoleczne_pit = spoleczne_u
            if kup_staly:
                kup_staly = min(kup_staly, przychod_staly)
                kwota_kup = kup_staly + kup_autorski
        # Podstawa PIT: świadczenie pomniejszone o KUP i o składki społeczne
        # (art. 41 ust. 1 ustawy o PIT), zaokrąglona do pełnych złotych.
        # Zasiłek płatnika (art. 20 ust. 2 ustawy o PIT, przychód z innych źródeł) wchodzi do
        # przychodu bez składek społecznych (art. 18 ust. 2 u.s.u.s.); nie ma własnego KUP, a bez zwolnienia
        # wlicza się do limitu stałego KUP (art. 32 ust. 4; ust. 3b art. 22 dotyczy tylko zwolnień). Przychód PPK (art. 12 ust. 1 ustawy o PIT) też wchodzi
        # do podstawy, bez składek.
        # Koszty i składki nie dają dochodu ujemnego.
        podstawa_pit = _zlote(
            max(
                ZERO,
                przychod_opodatkowany + zasilek_opodatkowany + ppk_opodatkowany - spoleczne_pit - kwota_kup,
            )
        )
        if obnizenie_art_83:
            # Art. 83 ust. 1 i 2a ustawy o świadczeniach liczy limit z całego miesiąca tej umowy, nie z jednej
            # pozycji: KUP i 1/12 idą raz w miesiącu. Pozycja dostaje to, co zostaje z limitu miesiąca po
            # składce zdrowotnej zapisanej już w wcześniejszych pozycjach tego miesiąca.
            # Bez wcześniejszych pozycji miesiąc to ta pozycja, więc wynik jest jak dla samej pozycji.
            if miesiac_przed is None:
                brutto_m = brutto
                spoleczne_m = spoleczne_u
                zwolniony_m = min(zwolniony_razem, brutto)
                kup_m = kwota_kup_pelna
                kup_staly_m = kup_staly_pelny
                zdrowotna_przed = ZERO
                podstawa_przed = ZERO
            else:
                if autorskie or miesiac_przed.autorskie:
                    raise ValueError("Narastanie miesiąca nie obejmuje KUP twórcy.")
                brutto_m = brutto + miesiac_przed.brutto
                spoleczne_m = spoleczne_u + miesiac_przed.spoleczne
                zwolniony_m = min(zwolniony_razem, brutto) + miesiac_przed.zwolniony
                kup_m = _kup_reszty(kup, brutto_m, spoleczne_m, stawki)
                kup_staly_m = kup_m if kup in ("podstawowe", "podwyzszone") else ZERO
                zdrowotna_przed = miesiac_przed.zdrowotna
                podstawa_przed = miesiac_przed.podstawa_pit
            limit_m = limit_zdrowotnej_art_83(
                brutto=brutto_m,
                spoleczne=spoleczne_m,
                zwolniony=zwolniony_m,
                kup=kup_m,
                kup_staly=kup_staly_m,
                art_41=art_41,
                pit2=pit2 if pit2_art_83 is None else pit2_art_83,
                dochod_narastajaco_przed=dochod_narastajaco_przed - podstawa_przed,
                stawka_zdrowotnej=stawki.stawka_zdrowotnej,
            )
            # Składka zdrowotna jest miesięczna: art. 83 obniża ją do limitu za cały miesiąc, więc pozycja dostaje to,
            # co zostaje z min(pełna składka miesiąca, limit) po wcześniejszych pozycjach. Własne 9 % pozycji nie jest
            # tu granicą: wcześniejsza pozycja mogła wziąć mniej, a reszta miesiąca należy się tej.
            if zakres:
                pelna_m = _grosz(max(ZERO, brutto_m - spoleczne_m) * stawki.stawka_zdrowotnej)
                zdrowotna = max(ZERO, min(pelna_m, limit_m) - zdrowotna_przed)
        # Art. 32 ust. 2 pkt 1-3 ustawy o PIT: dochód narastająco do progu skali liczy się 12 %,
        # nadwyżka nad progiem w miesiącu przekroczenia i w kolejnych miesiącach 32 %. Pomniejszenie
        # z art. 31b ust. 1 dotyczy zaliczek z art. 32 bez wyjątku, więc odejmuje się je także
        # w miesiącu przekroczenia progu i po nim.
        if art_41:
            w_pierwszym_przedziale = max(ZERO, podstawa_pit)
        else:
            w_pierwszym_przedziale = max(
                ZERO, min(podstawa_pit, stawki.prog_skali - dochod_narastajaco_przed)
            )
        nadwyzka_ponad_prog = podstawa_pit - w_pierwszym_przedziale
        # Pomniejszenie z art. 31b ust. 1 jest miesięczne dla osoby, nie dla pozycji: przy kilku listach w miesiącu
        # pierwsza pozycja zużywa je z zaliczki, a kolejna dostaje resztę (`pomniejszenie_przed`). Zużycie idzie
        # najwyżej do zaliczki tej pozycji i zapisuje się przy niej.
        pomniejszenie_miesieczne = stawki.pomniejszenie_miesieczne(pit2_platnikow) if pit2 else ZERO
        pomniejszenie_dostepne = max(ZERO, pomniejszenie_miesieczne - pomniejszenie_przed)
        zaliczka_przed = _zlote(
            w_pierwszym_przedziale * stawki.stawka_pit + nadwyzka_ponad_prog * stawki.stawka_pit_ii
        )
        if bez_zaliczki:
            pomniejszenie_pit2 = ZERO
            zaliczka = _zlote(ZERO)
        else:
            pomniejszenie_pit2 = min(pomniejszenie_dostepne, max(ZERO, zaliczka_przed))
            # Zaliczka idzie w pełnych złotych (art. 63 § 1 OP). Odjęcie pomniejszenia z kwotą w groszach
            # zostawiłoby wykładnik groszy w zapisie (`291.00`), więc zaokrąglenie idzie po odjęciu.
            zaliczka = _zlote(zaliczka_przed - pomniejszenie_pit2)
    # Netto to gotówka: natura nie jest wypłacana, więc odejmuje się ją od brutto. Wpłata PPK
    # uczestnika potrącana jest z wynagrodzenia po opodatkowaniu (art. 27 ust. 9 ustawy o PPK).
    netto = brutto - natura + zasilek_platnika - spoleczne_u - zdrowotna - zaliczka - ppk_uczestnika

    e_p = _grosz(podstawa_er * stawki.udzial_emerytalny_platnika) \
        if "emerytalne" in zakres else ZERO
    r_p = _grosz(podstawa_er * stawki.udzial_rentowy_platnika) \
        if "rentowe" in zakres else ZERO
    if "wypadkowe" in zakres:
        if stopa_wypadkowa is None:
            raise ValueError("Zakres zawiera wypadkowe, a stopy wypadkowej nie podano.")
        w_p = _grosz(podstawa * stopa_wypadkowa)
    else:
        w_p = ZERO

    if plec not in PROG_WIEKOWY:
        raise ValueError(f"Nieznana płeć: {plec!r}.")
    zwolnienie_wiekowe = (
        wiek_na_dzien(urodzenie, pierwszy_dzien) >= PROG_WIEKOWY[plec]
    )
    if zwolnienie_fp is None:
        if zwolnienie_fp_data is not None:
            raise ValueError("Data zwolnienia z FP i FGŚP bez jego rodzaju.")
        zwolniony_czasowo = False
    else:
        if zwolnienie_fp_data is None:
            raise ValueError("Zwolnienie z FP i FGŚP bez daty zdarzenia.")
        zwolniony_czasowo = zwolnienie_fp_w_miesiacu(zwolnienie_fp, zwolnienie_fp_data, urodzenie, pierwszy_dzien)
    # Zwolnienie wiekowe i czasowe wyłączają FP, FS i FGŚP w tym samym miesiącu.
    zwolniony_fp_fgsp = zwolnienie_wiekowe or zwolniony_czasowo

    prog_fp = stawki.minimalne_wynagrodzenie if minimum_za_okres is None else minimum_za_okres
    # Próg liczy całą podstawę miesiąca osoby, także zwolnioną z FP. Składkę liczy się od podstawy bez pozycji zwolnionych z FP:
    # zwolniona podstawa nie podnosi składki następnej pozycji, więc wynik nie zależy od kolejności dodania pozycji.
    podstawa_calosc_miesiaca = podstawa_przed_calosc + podstawa
    skladki = skladki_fp_fgsp(
        podstawa=podstawa,
        podstawa_calosc=podstawa_calosc_miesiaca,
        fp_podstawa_przed=fp_podstawa_przed,
        fp_przed=fp_przed,
        prog_fp=prog_fp,
        stawka_fp_fs=stawki.stawka_fp_fs,
        stawka_fgsp=stawki.stawka_fgsp,
        zwolniony=zwolniony_fp_fgsp,
    )
    fp_fs = skladki.fp_fs
    fgsp = skladki.fgsp

    # Składka na FEP: 1,5 % podstawy emerytalnej i rentowej po limicie (art. 36 ust. 2-3), w całości koszt
    # płatnika (art. 36 ust. 4). Liczy się co miesiąc tylko przy znaczniku pracownika (art. 37 ust. 1); bez
    # znacznika zero, a nie domyślna stawka.
    fep = _grosz(podstawa_er * stawki.stawka_fep) if fep_aktywny else ZERO
    koszt_pracodawcy = brutto + e_p + r_p + w_p + fp_fs + fgsp + fep + ppk_pracodawcy
    return WynikPozycji(
        brutto=brutto,
        podstawa_spoeczna=podstawa,
        podstawa_er=podstawa_er,
        emerytalne_ubezpieczonego=e_u,
        rentowe_ubezpieczonego=r_u,
        chorobowe_ubezpieczonego=c_u,
        podstawa_chorobowa=podstawa_chorobowa,
        podstawa_zdrowotnej=podstawa_zdrowotnej,
        zdrowotna=zdrowotna,
        kup=kwota_kup,
        podstawa_pit=podstawa_pit,
        zaliczka=zaliczka,
        netto=netto,
        emerytalne_platnika=e_p,
        rentowe_platnika=r_p,
        wypadkowe_platnika=w_p,
        fp_fs=fp_fs,
        fgsp=fgsp,
        fep=fep,
        koszt_pracodawcy=koszt_pracodawcy,
        zasilek_platnika=zasilek_platnika,
        zwolniony_art21=zwolniony,
        zwolniony_152_154=zwolniony_152_154,
        zwolniony_zasilek_148=zwolniony_zasilek_148,
        zwolniony_zasilek_152_154=zwolniony_zasilek_152_154,
        natura=natura,
        autorskie=autorskie,
        kup_autorski=kup_autorski,
        ppk_pracodawcy=ppk_pracodawcy,
        ppk_uczestnika=ppk_uczestnika,
        ppk_przychod=ppk_przychod,
        kup_staly=kup_staly,
        pomniejszenie_pit2=pomniejszenie_pit2,
        zwolniony_fp_fgsp=zwolniony_fp_fgsp,
        skladki_fp_fgsp_nieznane=skladki.nieznane,
        ryczalt_zlecenia=ryczalt,
    )
