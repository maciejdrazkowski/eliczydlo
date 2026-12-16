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


def _zlote(kwota: Decimal) -> Decimal:
    """Do pełnych złotych, art. 63 § 1 OP: poniżej 50 gr w dół, od 50 gr w górę."""
    return kwota.quantize(ZLOTO, rounding=ROUND_HALF_UP)


def plec_z_pesel(pesel: str) -> str:
    """Płeć z dziesiątej cyfry PESEL-u (parzysta — kobieta), ta sama reguła,
    którą czyta próg wiekowy FP w `podatki.skladki_spoleczne`."""
    if len(pesel) != 11 or not pesel.isdigit():
        raise ValueError("PESEL nie ma kształtu jedenastu cyfr.")
    return "kobieta" if int(pesel[9]) % 2 == 0 else "mezczyzna"


def wiek_na_dzien(urodzenie: date, dzien: date) -> int:
    """Wiek ukończony w dniu `dzien`."""
    return dzien.year - urodzenie.year - (
        (dzien.month, dzien.day) < (urodzenie.month, urodzenie.day)
    )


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
    stawka_fp_fs: Decimal
    stawka_fgsp: Decimal
    kup_podstawowe: Decimal
    kup_podwyzszone: Decimal
    kup_procent_zlecenia: Decimal
    stawka_pit: Decimal
    kwota_zmniejszajaca_miesieczna: Decimal
    minimalne_wynagrodzenie: Decimal
    prog_skali: Decimal
    ograniczenie_roczne: Decimal
    ryczalt_zlecenia_stawka: Decimal
    ryczalt_zlecenia_prog: Decimal
    zwolnienie_limit: Decimal
    zwolnienie_wiek_do: Decimal

    @classmethod
    def z_rejestru(cls, na_dzien: date) -> "Stawki":
        """Czyta rejestr na `na_dzien`. Brak reguły na rok (np. FP, FS i FGŚP
        bez ogłoszonej ustawy budżetowej) podnosi `podatki.brak_reguly` —
        liczenie nie idzie stawką, o której nie wiadomo, czy obowiązuje."""
        r = rejestr_regul
        # FP i FS liczy się jedną kwotą sumy stóp (art. 5 ust. 2 ustawy o
        # Funduszu Solidarnościowym), jak w bloku VII DRA.
        fp_fs = r.wartosc(r.FP_STAWKA, na_dzien) + r.wartosc(r.FS_STAWKA, na_dzien)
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
            stawka_fgsp=r.wartosc(r.FGSP_STAWKA, na_dzien),
            kup_podstawowe=r.wartosc(r.KUP_PODSTAWOWE, na_dzien),
            kup_podwyzszone=r.wartosc(r.KUP_PODWYZSZONE, na_dzien),
            kup_procent_zlecenia=r.wartosc(r.KUP_PROCENT_ZLECENIA, na_dzien),
            stawka_pit=r.wartosc(r.PIT_SKALA_STAWKA_I, na_dzien),
            # 1/12 kwoty zmniejszającej z art. 27 ust. 1 (oświadczenie PIT-2,
            # art. 31b ust. 1); rok 3600 zł daje 300 zł miesięcznie.
            kwota_zmniejszajaca_miesieczna=_grosz(
                r.wartosc(r.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, na_dzien) / 12
            ),
            minimalne_wynagrodzenie=r.wartosc(r.MINIMALNE_WYNAGRODZENIE, na_dzien),
            prog_skali=r.wartosc(r.PIT_SKALA_PROG, na_dzien),
            ograniczenie_roczne=r.wartosc(r.ZUS_KWOTA_OGRANICZENIA_ROCZNEJ, na_dzien),
            ryczalt_zlecenia_stawka=r.wartosc(r.RYCZALT_ZLECENIA_STAWKA, na_dzien),
            ryczalt_zlecenia_prog=r.wartosc(r.RYCZALT_ZLECENIA_PROG, na_dzien),
            zwolnienie_limit=r.wartosc(r.ZWOLNIENIE_MLODYCH_LIMIT, na_dzien),
            zwolnienie_wiek_do=r.wartosc(r.ZWOLNIENIE_MLODYCH_WIEK, na_dzien),
        )


@dataclass(frozen=True)
class WynikPozycji:
    """Wszystkie kwoty pozycji listy płac, po zaokrągleniach — dokładnie ten
    zestaw, który zapisuje `pozycja_listy_plac` i pokazuje wydruk."""

    brutto: Decimal
    podstawa_spoeczna: Decimal
    emerytalne_ubezpieczonego: Decimal
    rentowe_ubezpieczonego: Decimal
    chorobowe_ubezpieczonego: Decimal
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
    koszt_pracodawcy: Decimal
    #: Zasiłek wypłacony przez płatnika (art. 20 ust. 2 ustawy o PIT): przychód z innych źródeł,
    #: bez składek społecznych i zdrowotnej, bez KUP. Wchodzi do podstawy zaliczki i do netto.
    zasilek_platnika: Decimal
    #: Przychód zwolniony od podatku z art. 21 ust. 1 pkt 148 (ulga dla młodych); nie zmniejsza
    #: składek ani zdrowotnej, tylko podstawę zaliczki.
    zwolniony_art21: Decimal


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
    zwolniony: Decimal = ZERO,
    ryczalt: bool = False,
) -> WynikPozycji:
    """Kwoty jednej pozycji listy za PEŁNY miesiąc. Nieobecność wchodzi tylko przez
    `wynagrodzenie_chorobowe` (wynagrodzenie za czas choroby z listy), bez zmiany okresu.

    `zakres` to składki z kartoteki umowy (0073). Podstawa społeczna
    (emerytalno-rentowo-wypadkowa, art. 20 ust. 1-2 u.s.u.s.) istnieje tylko
    wtedy, gdy umowa niesie emerytalne albo rentowe: przy samym zdrowotnym
    (powołanie, student) wynosi zero i FP, FS i FGŚP wychodzą zero. `stopa_wypadkowa`
    jest wymagana, gdy zakres zawiera wypadkowe, i przychodzi z kartoteki
    płatnika na ostatni dzień miesiąca należności.

    `zwolniony` to przychód z art. 21 ust. 1 pkt 148, który liczy usługa z rocznego limitu.
    `ryczalt` wybiera zaliczkę 12% z art. 30 ust. 1 pkt 5a zamiast skali.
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

    e_u = _grosz(podstawa * stawki.udzial_emerytalny_ubezpieczonego) \
        if "emerytalne" in zakres else ZERO
    r_u = _grosz(podstawa * stawki.udzial_rentowy_ubezpieczonego) \
        if "rentowe" in zakres else ZERO
    c_u = _grosz(podstawa * stawki.udzial_chorobowy_ubezpieczonego) \
        if "chorobowe" in zakres else ZERO
    spoleczne_u = e_u + r_u + c_u

    # Podstawa składki zdrowotnej: przychód pomniejszony o potrącone składki
    # społeczne (art. 81 ust. 1 u.ś.o.z.); przy powołaniu składki społeczne
    # nie istnieją, więc podstawą jest samo wynagrodzenie (art. 81 ust. 5).
    podstawa_zdrowotnej = brutto - spoleczne_u
    zdrowotna = _grosz(podstawa_zdrowotnej * stawki.stawka_zdrowotnej)

    if kup == "podstawowe":
        kwota_kup = stawki.kup_podstawowe
    elif kup == "podwyzszone":
        kwota_kup = stawki.kup_podwyzszone
    elif kup == "procent20":
        # Art. 22 ust. 9 pkt 4 ustawy o PIT: 20% przychodu POMNIESZONEGO
        # o potrącone składki emerytalne, rentowe i chorobowe.
        kwota_kup = _grosz(podstawa_zdrowotnej * stawki.kup_procent_zlecenia)
    elif kup == "brak":
        kwota_kup = ZERO
    else:
        raise ValueError(f"Nieznany rodzaj KUP: {kup!r}.")

    if zwolniony < ZERO or zwolniony > brutto:
        raise ValueError("Przychód zwolniony musi mieścić się w brutto.")
    przychod_opodatkowany = brutto - zwolniony
    if ryczalt:
        if zasilek_platnika:
            raise ValueError("Ryczałt 12% nie łączy się z zasiłkiem płatnika w tej samej pozycji.")
        # Art. 30 ust. 1 pkt 5a: 12% przychodu bez KUP i bez składek. Pomniejszenie z PIT-2
        # nie dotyczy ryczałtu, bo art. 31b ust. 1 wymienia tylko art. 32, 34 ust. 3,
        # 35 ust. 1 pkt 1–4 i 7–9 oraz art. 41 ust. 1.
        kwota_kup = ZERO
        podstawa_pit = _zlote(przychod_opodatkowany)
        zaliczka = _zlote(przychod_opodatkowany * stawki.ryczalt_zlecenia_stawka)
    else:
        # Składki społeczne i KUP przypadające na część zwolnioną nie zmniejszają
        # podstawy (art. 26 ust. 1 pkt 2 lit. b ustawy o PIT: odliczenia nie dotyczą
        # składek, których podstawę stanowi przychód zwolniony). Część opodatkowaną
        # obciążają w proporcji przychodu opodatkowanego do brutto.
        if zwolniony:
            udzial = przychod_opodatkowany / brutto
            spoleczne_pit = _grosz(spoleczne_u * udzial)
            kwota_kup = _grosz(kwota_kup * udzial)
        else:
            spoleczne_pit = spoleczne_u
        # Podstawa PIT: świadczenie pomniejszone o KUP i o składki społeczne
        # (art. 41 ust. 1 ustawy o PIT), zaokrąglona do pełnych złotych.
        # Zasiłek płatnika (art. 20 ust. 2 ustawy o PIT, przychód z innych źródeł) wchodzi do
        # przychodu bez składek społecznych (art. 18 ust. 2 u.s.u.s.) i bez KUP.
        podstawa_pit = _zlote(
            przychod_opodatkowany + zasilek_platnika - spoleczne_pit - kwota_kup
        )
        pomniejszenie = stawki.kwota_zmniejszajaca_miesieczna if pit2 else ZERO
        zaliczka = max(ZERO, _zlote(podstawa_pit * stawki.stawka_pit - pomniejszenie))
    netto = brutto + zasilek_platnika - spoleczne_u - zdrowotna - zaliczka

    e_p = _grosz(podstawa * stawki.udzial_emerytalny_platnika) \
        if "emerytalne" in zakres else ZERO
    r_p = _grosz(podstawa * stawki.udzial_rentowy_platnika) \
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

    # FP i FS: od podstawy E/R nie niższej niż minimalne wynagrodzenie
    # (art. 259 ust. 2 ustawy o rynku pracy i służbach zatrudnienia,
    # t.j. Dz.U. 2026 poz. 1575: „... obowiązek opłacania składek na Fundusz
    # Pracy powstaje wtedy, gdy łączna kwota stanowiąca podstawę wymiaru
    # składek ... wynosi co najmniej minimalne wynagrodzenie za pracę”),
    # jedną kwotą sumy stóp; po progu wiekowym nie nalicza się (art. 261).
    if podstawa >= stawki.minimalne_wynagrodzenie and not zwolnienie_wiekowe:
        fp_fs = _grosz(podstawa * stawki.stawka_fp_fs)
    else:
        fp_fs = ZERO

    # FGŚP od wypłat będących podstawą E/R, bez progu minimalnego wynagrodzenia
    # i bez limitu 30-krotności (art. 29 ust. 1 ustawy o ochronie roszczeń
    # pracowniczych, t.j. Dz.U. 2026 poz. 186: „Składkę na Fundusz ustala się
    # od wypłat stanowiących podstawę wymiaru składek na ubezpieczenia
    # emerytalne i rentowe bez stosowania ograniczenia, o którym mowa
    # w art. 19 ust. 1 ustawy ... o systemie ubezpieczeń społecznych”);
    # stawka z ustawy budżetowej (art. 29 ust. 2). Zero przy braku E/R
    # (powołanie, student — art. 10) i po progu wiekowym (art. 9b ust. 2).
    if podstawa > ZERO and not zwolnienie_wiekowe:
        fgsp = _grosz(podstawa * stawki.stawka_fgsp)
    else:
        fgsp = ZERO

    koszt_pracodawcy = brutto + e_p + r_p + w_p + fp_fs + fgsp
    return WynikPozycji(
        brutto=brutto,
        podstawa_spoeczna=podstawa,
        emerytalne_ubezpieczonego=e_u,
        rentowe_ubezpieczonego=r_u,
        chorobowe_ubezpieczonego=c_u,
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
        koszt_pracodawcy=koszt_pracodawcy,
        zasilek_platnika=zasilek_platnika,
        zwolniony_art21=zwolniony,
    )
