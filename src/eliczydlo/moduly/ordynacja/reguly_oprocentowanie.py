"""Oprocentowanie nadpłaty: termin zwrotu, od kiedy się liczy i czy przysługuje, według źródła nadpłaty."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_odsetki import RodzajStawki
from eliczydlo.moduly.ordynacja.dane_oprocentowanie import DaneOprocentowania, ZrodloNadplaty
from eliczydlo.moduly.ordynacja.podstawy import (
    ART_87_VAT,
    OP_63_1,
    OP_76B_1A_PKT_2,
    OP_76B_1C_PKT_2,
    OP_77_1_PKT_1,
    OP_77_1_PKT_2,
    OP_77_1_PKT_3,
    OP_77_1_PKT_4,
    OP_77_1_PKT_4A,
    OP_77_1_PKT_5,
    OP_77_1_PKT_5A,
    OP_77_1_PKT_6,
    OP_77_2_1,
    OP_77_2_3,
    OP_78_1,
    OP_78_2,
    OP_78_3_PKT_1,
    OP_78_3_PKT_3_LIT_A,
    OP_78_3_PKT_3_LIT_B,
    OP_78_3_PKT_3_LIT_C,
    OP_78_3_PKT_3A,
    OP_78_3_PKT_3B_LIT_A,
    OP_78_3_PKT_3B_LIT_B,
    OP_78_3_PKT_4,
    OP_78_3_PKT_4A,
    PIT_45_1,
)
from eliczydlo.moduly.ordynacja.reguly_odsetki import kwota_za_dni
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Podstawy, których nie ma w `podstawy.py`. Stąd przenieść je do tamtego pliku.
OP_35_DU_2026_846 = Podstawa("DU/2026/846", "art. 35")
OP_73_2_PKT_1 = Podstawa("DU/1997/926", "art. 73 § 2 pkt 1")
OP_76B_1D = Podstawa("DU/1997/926", "art. 76b § 1d")
OP_78_4 = Podstawa("DU/1997/926", "art. 78 § 4")
ART_87_UST_2_VAT = Podstawa("DU/2004/535", "art. 87 ust. 2")

# Dane Ordynacji są od 17.12.2024, jak przy odsetkach za zwłokę.
OD = date(2024, 12, 17)
# Od 1.10.2026 obowiązują nowe przepisy o zwrocie podatku i korekcie (DU/2026/846 art. 35).
# Art. 22 tej ustawy obejmuje tylko nadpłatę ze skorygowanej deklaracji.
DATA_ZMIANY = date(2026, 10, 1)

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.zwrot_vat",
    "ordynacja.oprocentowanie_dawne",
    "ordynacja.brak_daty_nadplaty",
    "ordynacja.brak_roku_zeznania",
)


def _wymagana[T](wartosc: T | None, pole: str, przepisy: tuple[Podstawa, ...]) -> T:
    # Brak daty to odmowa, bo bez niej nie da się ustalić terminu, a zero byłoby zgadywaniem.
    if wartosc is None:
        raise Odmowa(
            "ordynacja.brak_daty_nadplaty",
            "Bez tej daty nie da się ustalić terminu zwrotu.",
            "Uzupełnij datę.",
            pole=pole,
            przepisy=przepisy,
        )
    return wartosc


def _odmowa_vat() -> Odmowa:
    return Odmowa(
        "ordynacja.zwrot_vat",
        "Zwrot VAT ma własne terminy i oprocentowanie.",
        "Sprawdź termin zwrotu w module VAT.",
        pole="zrodlo",
        przepisy=(ART_87_UST_2_VAT,),
    )


def _podstawy(r: Rachunek, d: DaneOprocentowania) -> tuple[Podstawa, ...]:
    # Art. 78 § 3 pkt 3 i 3b: przed 1.10.2026 inne litery. Bez wniosku brzmienie bierze się z dnia przykładu.
    przed_zmiana = (d.wniosek if d.wniosek is not None else r.dzien) < DATA_ZMIANY
    match d.zrodlo:
        case ZrodloNadplaty.ZEZNANIE:
            return (OP_77_1_PKT_5, OP_78_3_PKT_4, OP_73_2_PKT_1)
        case ZrodloNadplaty.ZEZNANIE_ELEKTRONICZNE_PIT:
            return (OP_77_1_PKT_5A, OP_78_3_PKT_4A, OP_73_2_PKT_1)
        case ZrodloNadplaty.KOREKTA_W_TERMINIE:
            return (OP_77_2_1, OP_77_2_3, OP_78_3_PKT_4, OP_78_3_PKT_4A)
        case ZrodloNadplaty.KOREKTA_BEZ_DECYZJI:
            if przed_zmiana:
                return (OP_77_1_PKT_6, OP_78_3_PKT_3_LIT_C)
            return (OP_77_1_PKT_6, OP_78_3_PKT_3B_LIT_A)
        case ZrodloNadplaty.STWIERDZENIE:
            if przed_zmiana:
                return (OP_77_1_PKT_2, OP_78_3_PKT_3_LIT_A, OP_78_3_PKT_3_LIT_B)
            return (OP_77_1_PKT_2, OP_78_3_PKT_3_LIT_A)
        case ZrodloNadplaty.UCHYLENIE_DECYZJI:
            return (OP_77_1_PKT_1, OP_77_1_PKT_3, OP_78_3_PKT_1)
        case ZrodloNadplaty.ORZECZENIE_TK_TSUE:
            return (OP_77_1_PKT_4, OP_77_1_PKT_4A, OP_78_3_PKT_3A)
        case ZrodloNadplaty.INTERPRETACJA:
            return (OP_77_1_PKT_2, OP_78_3_PKT_3_LIT_B, OP_78_3_PKT_3B_LIT_B)
        case ZrodloNadplaty.ZWROT_PODATKU:
            return (OP_76B_1A_PKT_2, OP_76B_1C_PKT_2, OP_76B_1D)
        case ZrodloNadplaty.ZWROT_VAT:
            return (ART_87_VAT,)
        case _:
            assert_never(d.zrodlo)


def _podstawy_oprocentowania(r: Rachunek, d: DaneOprocentowania) -> tuple[Podstawa, ...]:
    # Oprocentowanie nadpłaty przysługuje do dnia zwrotu, więc ta podstawa dotyczy każdego ustalenia.
    # Zwrot podatku ma odesłanie w art. 76b, które nie wymienia tej podstawy.
    if d.zrodlo is ZrodloNadplaty.ZWROT_PODATKU:
        return _podstawy(r, d)
    return (*_podstawy(r, d), OP_78_4)


def _sprawdz_przed_liczeniem(d: DaneOprocentowania) -> None:
    if d.zrodlo is ZrodloNadplaty.ZWROT_VAT:
        raise _odmowa_vat()
    # Zwrot podatku (art. 76b) i interpretacje (art. 78) zmieniły się od 1.10.2026 (art. 35). Art. 22
    # obejmuje tylko korektę, więc orzeczenia TK i TSUE (art. 77) nie mają dawnego brzmienia i nie są odmawiane.
    dawne = d.zrodlo in (ZrodloNadplaty.INTERPRETACJA, ZrodloNadplaty.ZWROT_PODATKU)
    if dawne and d.wniosek is not None and d.wniosek < DATA_ZMIANY:
        raise Odmowa(
            "ordynacja.oprocentowanie_dawne",
            "Program nie liczy tego oprocentowania dla wniosków sprzed 1 października 2026 r.",
            "Zapytaj urząd o wyliczenie.",
            pole="wniosek",
            przepisy=(OP_35_DU_2026_846,),
        )


def _przesuniete_zeznanie(r: Rachunek, d: DaneOprocentowania, zeznanie: date) -> date | None:
    """15 lutego, na który przesuwa się zeznanie PIT albo ryczałtu złożone przed tym dniem; None, gdy zasada nie działa.

    Zasada dotyczy zeznania za rok poprzedzający rok złożenia (art. 45 ust. 1 PIT). CIT tej zasady nie ma, a spóźńiony
    zeznanie za starszy rok też nie, więc bez roku zeznania program nie może jej zastosować.
    """
    if r.cechy.forma not in (Forma.JDG, Forma.SPOLKA_CYWILNA):
        return None
    dzien_15_lutego = date(zeznanie.year, 2, 15)
    if zeznanie >= dzien_15_lutego:
        return None
    if d.rok_zeznania is None:
        raise Odmowa(
            "ordynacja.brak_roku_zeznania",
            "Zeznanie złożone przed 15 lutego liczy się od 15 lutego, a to zależy od roku, za który złożono zeznanie.",
            "Wpisz rok podatkowy zeznania.",
            pole="rok_zeznania",
            przepisy=(PIT_45_1,),
        )
    if d.rok_zeznania != zeznanie.year - 1:
        return None
    return dzien_15_lutego


def _ustal_zdarzenie_zeznania(r: Rachunek, zeznanie: date, przesuniete: date | None, opis: str) -> None:
    if przesuniete is None:
        r.ustal(
            "zdarzenie_terminu", "Dzień złożenia zeznania, od którego liczy się termin", zeznanie, opis,
            (OP_73_2_PKT_1,),
        )
        return
    r.ustal(
        "zdarzenie_terminu", "Dzień złożenia zeznania, od którego liczy się termin", przesuniete,
        f"{opis} Zeznanie przed 15 lutego uznaje się za złożone 15 lutego.", (OP_73_2_PKT_1, PIT_45_1),
    )


def _termin_bez_decyzji(r: Rachunek, d: DaneOprocentowania, wniosek: date) -> date:
    # Bez decyzji termin to 2 miesiące od korekty. Przy podatku dochodowym nie może wypaść wcześniej niż termin od zeznania.
    od_korekty = r.termin("ordynacja.decyzja_nadplaty", wniosek, jako="termin_od_korekty")
    if not d.podatek_dochodowy:
        return od_korekty.dzien
    zeznanie = _wymagana(d.zeznanie, "zeznanie", _podstawy(r, d))
    klucz = "ordynacja.zwrot_pit_elektroniczny" if d.zeznanie_elektroniczne_pit else "ordynacja.zwrot_zeznania"
    od_zeznania = r.termin(klucz, _przesuniete_zeznanie(r, d, zeznanie) or zeznanie, jako="termin_od_zeznania")
    return max(od_korekty.dzien, od_zeznania.dzien)


def _termin_i_od(r: Rachunek, d: DaneOprocentowania) -> tuple[date, date]:
    """Termin zwrotu i dzień, od którego liczy się oprocentowanie. Termin zapisuje się w śladzie jako `termin_zwrotu`."""
    match d.zrodlo:
        case ZrodloNadplaty.ZEZNANIE:
            zeznanie = _wymagana(d.zeznanie, "zeznanie", _podstawy(r, d))
            przesuniete = _przesuniete_zeznanie(r, d, zeznanie)
            _ustal_zdarzenie_zeznania(r, zeznanie, przesuniete, "Zeznanie roczne, art. 73 § 2 pkt 1.")
            termin = r.termin("ordynacja.zwrot_zeznania", przesuniete or zeznanie, jako="termin_zwrotu")
            # Nadpłata powstaje z dniem złożenia zeznania (art. 73 § 2 pkt 1), więc po przesunięciu liczy się od 15 lutego.
            return termin.dzien, przesuniete or d.powstanie
        case ZrodloNadplaty.ZEZNANIE_ELEKTRONICZNE_PIT:
            zeznanie = _wymagana(d.zeznanie, "zeznanie", _podstawy(r, d))
            przesuniete = _przesuniete_zeznanie(r, d, zeznanie)
            _ustal_zdarzenie_zeznania(
                r, zeznanie, przesuniete, "Zeznanie roczne elektroniczne, art. 73 § 2 pkt 1.",
            )
            termin = r.termin("ordynacja.zwrot_pit_elektroniczny", przesuniete or zeznanie, jako="termin_zwrotu")
            return termin.dzien, przesuniete or d.powstanie
        case ZrodloNadplaty.KOREKTA_W_TERMINIE:
            wniosek = _wymagana(d.wniosek, "wniosek", _podstawy(r, d))
            klucz = (
                "ordynacja.zwrot_korekty_elektronicznej"
                if d.zeznanie_elektroniczne_pit
                else "ordynacja.zwrot_korekty"
            )
            termin = r.termin(klucz, wniosek, jako="termin_zwrotu")
            return termin.dzien, d.powstanie
        case ZrodloNadplaty.KOREKTA_BEZ_DECYZJI:
            wniosek = _wymagana(d.wniosek, "wniosek", _podstawy(r, d))
            dzien = _termin_bez_decyzji(r, d, wniosek)
            r.ustal("termin_zwrotu", "Termin zwrotu nadpłaty", dzien, "Późniejszy z terminów.", _podstawy(r, d))
            return dzien, wniosek
        case ZrodloNadplaty.STWIERDZENIE:
            wniosek = _wymagana(d.wniosek, "wniosek", _podstawy(r, d))
            decyzja = _wymagana(d.decyzja, "decyzja", _podstawy(r, d))
            termin = r.termin("ordynacja.zwrot_po_decyzji", decyzja, jako="termin_zwrotu")
            return termin.dzien, wniosek
        case ZrodloNadplaty.UCHYLENIE_DECYZJI:
            poczatek = _wymagana(d.poczatek_terminu, "poczatek_terminu", _podstawy(r, d))
            termin = r.termin("ordynacja.zwrot_po_decyzji", poczatek, jako="termin_zwrotu")
            # Art. 78 § 3 pkt 1: start to dzień powstania; dopiero zwrot po terminie bez przyczyny organu przesuwa go na decyzję.
            if d.przyczynil_sie_organ or d.zwrot is None or d.zwrot <= termin.dzien:
                return termin.dzien, d.powstanie
            return termin.dzien, _wymagana(d.uchylenie, "uchylenie", _podstawy(r, d))
        case ZrodloNadplaty.ORZECZENIE_TK_TSUE:
            wniosek = _wymagana(d.wniosek, "wniosek", _podstawy(r, d))
            publikacja = _wymagana(d.publikacja_orzeczenia, "publikacja_orzeczenia", _podstawy(r, d))
            # Termin biegnie od późniejszej z dat: wejścia w życie orzeczenia albo złożenia wniosku.
            termin = r.termin("ordynacja.zwrot_po_decyzji", max(wniosek, publikacja), jako="termin_zwrotu")
            return termin.dzien, d.powstanie
        case ZrodloNadplaty.INTERPRETACJA:
            if d.decyzja is not None:
                termin = r.termin("ordynacja.zwrot_po_decyzji", d.decyzja, jako="termin_zwrotu")
                return termin.dzien, d.powstanie
            wniosek = _wymagana(d.wniosek, "wniosek", _podstawy(r, d))
            dzien = _termin_bez_decyzji(r, d, wniosek)
            r.ustal("termin_zwrotu", "Termin zwrotu nadpłaty", dzien, "Późniejszy z terminów.", _podstawy(r, d))
            return dzien, d.powstanie
        case ZrodloNadplaty.ZWROT_PODATKU:
            wniosek = _wymagana(d.wniosek, "wniosek", _podstawy(r, d))
            termin = r.termin("ordynacja.zwrot_podatku", wniosek, jako="termin_zwrotu")
            return termin.dzien, wniosek
        case ZrodloNadplaty.ZWROT_VAT:
            raise _odmowa_vat()
        case _:
            assert_never(d.zrodlo)


def _przysluguje(r: Rachunek, d: DaneOprocentowania, zwrot: date, termin: date) -> bool:
    podstawy = _podstawy(r, d)
    match d.zrodlo:
        case (
            ZrodloNadplaty.ZEZNANIE
            | ZrodloNadplaty.ZEZNANIE_ELEKTRONICZNE_PIT
            | ZrodloNadplaty.KOREKTA_W_TERMINIE
            | ZrodloNadplaty.ZWROT_PODATKU
        ):
            return r.porownaj_dni("zwrot_po_terminie", "Zwrot po terminie", zwrot, Relacja.WIEKSZE, termin, podstawy)
        case ZrodloNadplaty.KOREKTA_BEZ_DECYZJI:
            po_terminie = r.porownaj_dni(
                "zwrot_po_terminie", "Zwrot po terminie", zwrot, Relacja.WIEKSZE, termin, podstawy
            )
            # Zwrot po terminie nie daje odsetek, gdy opóźnił się podatnik.
            return po_terminie and not d.opoznil_podatnik
        case ZrodloNadplaty.STWIERDZENIE:
            # Są dwie drogi: zwrot po 30 dniach od decyzji albo decyzja po 2 miesiącach od wniosku bez winy podatnika.
            wniosek = _wymagana(d.wniosek, "wniosek", _podstawy(r, d))
            decyzja = _wymagana(d.decyzja, "decyzja", _podstawy(r, d))
            termin_decyzji = r.termin("ordynacja.decyzja_nadplaty", wniosek, jako="termin_decyzji")
            decyzja_po_terminie = r.porownaj_dni(
                "decyzja_po_terminie", "Decyzja wydana po terminie", decyzja, Relacja.WIEKSZE,
                termin_decyzji.dzien, podstawy,
            )
            po_terminie = r.porownaj_dni(
                "zwrot_po_terminie", "Zwrot po terminie", zwrot, Relacja.WIEKSZE, termin, podstawy
            )
            return po_terminie or (decyzja_po_terminie and not d.opoznil_podatnik)
        case ZrodloNadplaty.UCHYLENIE_DECYZJI:
            # Art. 78 § 3 pkt 1: oprocentowanie przysługuje zawsze, a termin wpływa tylko na dzień startu (_termin_i_od).
            return True
        case ZrodloNadplaty.ORZECZENIE_TK_TSUE | ZrodloNadplaty.INTERPRETACJA:
            return True
        case ZrodloNadplaty.ZWROT_VAT:
            raise _odmowa_vat()
        case _:
            assert_never(d.zrodlo)


def oprocentowanie_nadplaty(r: Rachunek, d: DaneOprocentowania) -> Obliczenie:
    _sprawdz_przed_liczeniem(d)
    termin, od = _termin_i_od(r, d)
    if d.zwrot is None:
        return r.wynik()
    zwrot = d.zwrot
    przepisy = _podstawy_oprocentowania(r, d)
    przysluguje = _przysluguje(r, d, zwrot, termin)
    r.ustal(
        "przysluguje",
        "Oprocentowanie przysługuje",
        przysluguje,
        "Oprocentowanie przysługuje." if przysluguje else "Oprocentowanie nie przysługuje.",
        przepisy,
    )
    if not przysluguje:
        surowe = r.zero("oprocentowanie_surowe", "Oprocentowanie przed zaokrągleniem", "nie przysługuje", przepisy)
        oprocentowanie = r.zero("oprocentowanie", "Oprocentowanie do zwrotu", "nie przysługuje", przepisy)
        return r.wynik(surowe, oprocentowanie)
    r.ustal("od_dnia", "Oprocentowanie liczone od dnia", od, "Pierwszy dzień liczenia, włącznie.", przepisy)
    kwota = r.dana("kwota", "Kwota nadpłaty", d.kwota, Jednostka.ZL)
    # Nadpłata, której nie przekracza dwukrotność kosztów upomnienia, nie podlega oprocentowaniu (art. 78 § 2).
    koszty = r.przepis("rdzen.koszty_upomnienia")
    krotnosc = r.przepis("ordynacja.nadplata_krotnosc")
    prog = r.iloczyn("prog", "Próg: dwukrotność kosztów upomnienia", koszty, krotnosc, przepisy=(OP_78_2,))
    if r.porownaj("ponizej_progu", "Nadpłata nie przekracza progu", kwota, Relacja.NIE_WIEKSZE, prog, (OP_78_2,)):
        surowe = r.zero("oprocentowanie_surowe", "Oprocentowanie przed zaokrągleniem", "nadpłata w progu", (OP_78_2,))
        oprocentowanie = r.zero("oprocentowanie", "Oprocentowanie do zwrotu", "nadpłata w progu", (OP_78_2,))
        return r.wynik(surowe, oprocentowanie)
    odsetki = kwota_za_dni(r, kwota, (Okres(od, zwrot),), RodzajStawki.PODSTAWOWA)
    surowe = r.suma("oprocentowanie_surowe", "Oprocentowanie przed zaokrągleniem", odsetki, przepisy=(OP_78_1,))
    oprocentowanie = r.zaokraglij(
        "oprocentowanie", "Oprocentowanie zaokrąglone do złotych", surowe, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,),
    )
    return r.wynik(surowe, oprocentowanie)


OPROCENTOWANIE = Wybor[DaneOprocentowania](
    klucz="ordynacja.oprocentowanie_nadplaty",
    od=OD,
    wiersze=(Wiersz(Gdy(), oprocentowanie_nadplaty, Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY = (OPROCENTOWANIE,)
