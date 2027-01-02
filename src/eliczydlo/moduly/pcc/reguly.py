"""Reguły PCC: wybór reguły po rodzaju czynności i obliczenie podatku od zakupu, pożyczek, umowy spółki i zakupu od firmy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pcc.dane import (
    CzasUzywania,
    DaneMajatku,
    DanePcc,
    DaneZbiorczej,
    DeklaracjaRodziny,
    FormaUmowy,
    PLATNIK_NOTARIUSZ,
    PLATNIK_WSPOLNICY,
    Pozyczkodawca,
    Rodzaj,
    RodzajZmiany,
)
from eliczydlo.moduly.pcc.podstawy import (
    PCC_1_1_1_A,
    PCC_1_1_1_K,
    PCC_1_1_2,
    PCC_1A_1,
    PCC_1_3_1,
    PCC_1_3_2,
    PCC_2_4_A,
    PCC_2_4_B,
    PCC_3_1_1,
    PCC_3_1_4,
    PCC_4_1,
    PCC_4_7,
    PCC_4_9,
    PCC_5_2,
    PCC_6_1_1,
    PCC_6_1_7,
    PCC_6_1_8A,
    PCC_6_1_8B,
    PCC_6_1_8C,
    PCC_6_1_8D,
    PCC_6_1_8E,
    PCC_6_6_1,
    PCC_6_6_2,
    PCC_6_7,
    PCC_6_9,
    PCC_6_9_1,
    PCC_6_9_2,
    PCC_7_1_4,
    PCC_7_5_1,
    PCC_7_5_2,
    KSH_257_1,
    KSH_257_3,
    PCC_9_6,
    PCC_9_10B,
    PCC_9_10C,
    PCC_9_10D,
    PCC_9_10I,
    PCC_9_11_B,
    PCC_9_11_C,
    PCC_10_1,
    PCC_10_1A,
    PCC_10_2,
    PCC_10_3,
    SD_4_4,
    SD_4A_1,
    SD_9_1_1,
    SD_9_2,
    SD_14_3_1,
    VAT_43_1_38,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu DU/2000/959 (t.j. 2026 poz. 191).
OD = date(2026, 2, 16)

KODY_ODMOW: tuple[str, ...] = (
    "pcc.zbiorcza_za_malo",
    "pcc.zbiorcza_za_dlugo",
    "pcc.brak_pozyczkodawcy",
    "pcc.jdg_bez_wspolnikow",
    "pcc.pozyczka_i_grupa",
    "pcc.brak_oprocentowania",
    "pcc.brak_formy_umowy",
    "pcc.brak_oplat",
    "pcc.oplaty_wieksze_niz_kapital",
    "pcc.zmiana_nie_dotyczy_formy",
    "pcc.brak_rodzaju_zmiany",
    "pcc.brak_czasu_uzywania",
    "pcc.uzywanie_w_miare",
    "pcc.brak_czesci_zwolnionej",
    "pcc.brak_przewidzenia_w_umowie",
    "pcc.odliczenia_wieksze_niz_wartosc",
    "pcc.s24_nie_dotyczy_spolki_cywilnej",
    "pcc.forma_pisemna_za_malo",
    "pcc.brak_dnia_umowy",
    "pcc.umowa_po_powolaniu",
    "pcc.ujawniona_od_wspolnika",
    "pcc.brak_wczesniejszych",
    "pcc.brak_aktu",
    "pcc.brak_zaplaty_podatku",
    "pcc.oplaty_bez_odliczenia",
    "pcc.brak_kregu_rodziny",
    "pcc.brak_dowodu_przelewu",
    "pcc.brak_deklaracji_rodziny",
    "pcc.deklaracja_w_kontroli",
)


def zakup_ruchomosci(r: Rachunek, d: DanePcc) -> Obliczenie:
    wartosc = r.dana("wartosc", "Wartość rynkowa rzeczy", d.wartosc, Jednostka.ZL)
    # Próg zwolnienia sprawdza się na podstawie zaokrąglonej do pełnych złotych, a nie na kwocie z groszami.
    podstawa = r.zaokraglij(
        "podstawa", "Podstawa opodatkowania", wartosc, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, PCC_1_1_1_A, PCC_6_1_1)
    )
    prog = r.przepis("pcc.ruchomosci_zwolnienie")
    if r.porownaj("zwolnienie", "Podstawa mieści się w zwolnieniu", podstawa, Relacja.NIE_WIEKSZE, prog, (PCC_9_6,)):
        return r.wynik(r.zero("podatek", "Podatek", "sprzedaż zwolniona", (PCC_9_6,), (podstawa, prog)))
    surowy = r.iloczyn("podatek_surowy", "Podatek przed zaokrągleniem", podstawa, r.przepis("pcc.ruchomosci_stawka"))
    # Termin powstaje także, gdy po zaokrągleniu podatek wynosi 0 zł, bo deklarację składa się zawsze.
    r.termin("pcc.termin_zaplaty", r.dzien)
    return r.wynik(r.zaokraglij("podatek", "Podatek", surowy, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,)))


def zbiorcza(r: Rachunek, d: DaneZbiorczej) -> Obliczenie:
    liczba = r.dana("liczba", "Liczba czynności w miesiącu", Decimal(len(d.czynnosci)), Jednostka.SZTUKI)
    minimum = r.przepis("pcc.zbiorcza_min")
    # Warunek liczy się przy każdym odczycie, więc odmowa idzie z reguły, a zapisany wybór jej nie omija.
    if not r.porownaj(
        "wystarczajaco", "Czynności są co najmniej w minimum", liczba, Relacja.NIE_MNIEJSZE, minimum, (PCC_10_1A,)
    ):
        raise Odmowa(
            "pcc.zbiorcza_za_malo",
            "W tym miesiącu są mniej niż trzy czynności.",
            "Złóż deklarację od każdej osobno.",
            pole=None,
            przepisy=(PCC_10_1A,),
        )
    # Okno liczy się od najwcześniejszej czynności, a sprawdza najpóźniejszą. Przy tym samym dniu decyduje numer, żeby wynik nie zależał od kolejności.
    posortowane = sorted(d.czynnosci, key=lambda czynnosc: (czynnosc.dzien, czynnosc.czynnosc_id))
    pierwsza = posortowane[0]
    ostatnia = posortowane[-1]
    # Okno to termin po dniach od pierwszej czynności, więc czyta się jako termin, a nie jako fakt.
    koniec = r.termin("pcc.zbiorcza_okno", pierwsza.dzien).dzien
    if not r.porownaj_dni(
        "w_oknie", "Ostatnia czynność mieści się w oknie", ostatnia.dzien, Relacja.NIE_WIEKSZE, koniec, (PCC_10_1A,)
    ):
        raise Odmowa(
            "pcc.zbiorcza_za_dlugo",
            "Między pierwszą a ostatnią czynnością minęło więcej niż 14 dni.",
            "Złóż deklarację od każdej osobno.",
            pole=None,
            przepisy=(PCC_10_1A,),
        )
    podatki = tuple(
        r.dana(
            f"podatek_{czynnosc.czynnosc_id}",
            f"Podatek z czynności {czynnosc.czynnosc_id}",
            czynnosc.podatek,
            Jednostka.ZL,
        )
        for czynnosc in d.czynnosci
    )
    razem = r.suma("podatek_razem", "Podatek z deklaracji zbiorczej", *podatki, przepisy=(PCC_10_1A,))
    # Deklaracja składa się za cały miesiąc, więc termin liczy się od jego ostatniego dnia.
    r.termin("pcc.termin_zbiorczy", r.dzien)
    return r.wynik(razem)


def _podatek_od_kwoty(
    r: Rachunek,
    wartosc: Kwota,
    stawka: str,
    klucz: str,
    przepisy: tuple[Podstawa, ...] = (),
    *,
    podstawa_przepisy: tuple[Podstawa, ...] = (),
) -> Kwota:
    # Podatek liczy się od podstawy zaokrąglonej do pełnych złotych, zgodnie z Ordynacją podatkową. Przepis czynności wskazuje, czym jest podstawa.
    podstawa = r.zaokraglij(
        "podstawa", "Podstawa opodatkowania", wartosc, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, *podstawa_przepisy)
    )
    surowy = r.iloczyn(f"{klucz}_surowy", "Podatek przed zaokrągleniem", podstawa, r.przepis(stawka), przepisy=przepisy)
    return r.zaokraglij(klucz, "Podatek", surowy, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))


def _brak_pozyczkodawcy() -> Odmowa:
    # Od tego, kto pożycza, zależy, która z kategorii lit. b, c i d zwalnia pożyczkę.
    return Odmowa(
        "pcc.brak_pozyczkodawcy",
        "Nie wiadomo, kto pożycza.",
        "Wskaż pożyczkodawcę, od tego zależy podatek.",
        pole="pozyczkodawca",
        przepisy=(PCC_9_10B, PCC_9_10C, PCC_9_10D),
    )


def _brak_wspolnikow() -> Odmowa:
    # Pozyczka wspólnika wymaga spółki osobowej (art. 1a pkt 1), a wspólnicy są tylko w spółce cywilnej (art. 4 pkt 9).
    return Odmowa(
        "pcc.jdg_bez_wspolnikow",
        "Jednoosobowa działalność nie ma wspólników.",
        "Wybierz inną osobę.",
        pole="pozyczkodawca",
        przepisy=(PCC_1A_1, PCC_4_9),
    )


def _odmowa_i_grupy() -> Odmowa:
    return Odmowa(
        "pcc.pozyczka_i_grupa",
        "Program nie liczy pożyczki od rodziny dla spółki cywilnej, bo biorącymi jest kilku wspólników.",
        "Ustal podatek z doradcą albo urzędem i wpisz go w deklaracji.",
        pole="pozyczkodawca",
        przepisy=(PCC_9_10C,),
    )


def _brak_oprocentowania() -> Odmowa:
    # Odsetki rozstrzygają, czy pożyczka leży w VAT, a wtedy poza PCC.
    return Odmowa(
        "pcc.brak_oprocentowania",
        "Nie wiadomo, czy pożyczka jest oprocentowana.",
        "Zaznacz tak albo nie.",
        pole="oprocentowana",
        przepisy=(PCC_2_4_A, PCC_2_4_B, VAT_43_1_38),
    )


def _brak_zaplaty_podatku() -> Odmowa:
    return Odmowa(
        "pcc.brak_zaplaty_podatku",
        "Nie wiadomo, czy podatek od tej pożyczki już zapłacono.",
        "Zaznacz tak, gdy cały podatek zapłacono przed powołaniem się na pożyczkę. W innym razie zaznacz nie.",
        pole="podatek_zaplacony",
        przepisy=(PCC_7_5_1,),
    )


def _zaplacony_przed_powolaniem(r: Rachunek, d: DanePcc, podstawa: Kwota) -> Kwota | None:
    # Art. 7 ust. 5 pkt 1: 20 % liczy się tylko, gdy podatek nie został zapłacony. Zapłacony nie daje nic do zapłaty.
    if d.podatek_zaplacony is None:
        raise _brak_zaplaty_podatku()
    if d.podatek_zaplacony:
        return r.zero("podatek", "Podatek", "podatek zapłacono przed powołaniem się na pożyczkę", (PCC_7_1_4, PCC_7_5_1), (podstawa,))
    return None


def _drugie_odczytanie(r: Rachunek) -> None:
    r.ustal(
        "drugie_odczytanie",
        "Drugie odczytanie",
        True,
        "Pożyczka bez odsetek od podatnika VAT liczy się z podatkiem, bo nie wiadomo, czy leży w VAT.",
        (PCC_2_4_A, PCC_2_4_B),
    )


def _pozyczka_od_innej_osoby(r: Rachunek, d: DanePcc, pozyczkodawca: Pozyczkodawca) -> Obliczenie:
    # Podatnik VAT ma własne zasady, bo od odsetek zależy, czy pożyczka leży w VAT.
    if pozyczkodawca is Pozyczkodawca.PODATNIK_VAT:
        return _pozyczka_od_podatnika_vat(r, d)
    return r.wynik(_podatek_pozyczki_od_innej(r, d))


def _pozyczka_od_podatnika_vat(r: Rachunek, d: DanePcc) -> Obliczenie:
    oprocentowana = d.oprocentowana
    if oprocentowana is None:
        raise _brak_oprocentowania()
    if oprocentowana:
        return r.wynik(
            r.zero("podatek", "Podatek", "pożyczka oprocentowana od podatnika VAT leży poza PCC", (PCC_2_4_A, PCC_2_4_B))
        )
    # Bez odsetek nie wiadomo, czy pożyczka leży w VAT, więc liczy się ostrożnie z podatkiem i wynik to zaznacza.
    _drugie_odczytanie(r)
    return r.wynik(_podatek_pozyczki_od_innej(r, d))


def _podatek_pozyczki_od_innej(r: Rachunek, d: DanePcc) -> Kwota:
    wartosc = r.dana("wartosc", "Wartość pożyczki", d.wartosc, Jednostka.ZL)
    prog = r.przepis("pcc.pozyczka_zwolnienie")
    # Próg sprawdza się na kwocie z groszami, dopiero potem zaokrągla się podstawę.
    if r.porownaj(
        "zwolnienie", "Kwota pożyczki mieści się w kwocie wolnej", wartosc, Relacja.NIE_WIEKSZE, prog, (PCC_9_10D, PCC_6_1_7)
    ):
        return r.zero("podatek", "Podatek", "pożyczka od innej osoby w kwocie wolnej", (PCC_9_10D,), (wartosc, prog))
    # Pożyczka od innej osoby liczy się tak samo także dla osoby z I grupy w spółce z o.o. (lit. d), więc pytanie o akt jest tu wspólne.
    if d.akt_notarialny is None:
        raise _brak_aktu((PCC_10_2,))
    # Opis mówi to samo co wartość: bez aktu notariusz nie pobiera podatku, więc płatnikiem jest biorący.
    opis_aktu = (
        "Umowa zawarta u notariusza, art. 10 ust. 2."
        if d.akt_notarialny
        else "Umowa nie ma formy aktu notarialnego, więc notariusz nie pobiera podatku, art. 10 ust. 2."
    )
    r.ustal("akt", "Umowa w formie aktu notarialnego", d.akt_notarialny, opis_aktu, (PCC_10_2,))
    podatek = _podatek_od_kwoty(r, wartosc, "pcc.pozyczka_stawka", "podatek", podstawa_przepisy=(PCC_6_1_7,))
    if d.akt_notarialny:
        # Notariusz pobiera podatek od aktu, więc nie ma terminu płatnika (art. 10 ust. 2).
        r.ustal("platnik", "Płatnik", PLATNIK_NOTARIUSZ, "Podatek pobiera notariusz", (PCC_10_2,))
    else:
        r.termin("pcc.termin_zaplaty", r.dzien)
    return podatek


# Kwota wolna i kręg osób z art. 9 pkt 10 lit. b i c ustawy o PCC oraz art. 4a i 9 ustawy o SD.
_DEKLARACJE_ZWOLNIENIA = (DeklaracjaRodziny.ZLOZONA_W_TERMINIE, DeklaracjaRodziny.DO_ZLOZENIA)


def _platnik_nie_notariusz(r: Rachunek) -> None:
    # Notariusz jest płatnikiem tylko przy akcie notarialnym (art. 10 ust. 2), więc bez aktu płaci biorący pożyczkę (art. 4 pkt 7).
    r.ustal(
        "platnik",
        "Płatnik",
        "biorący pożyczkę",
        "Notariusz nie pobiera podatku, bo umowa nie ma formy aktu notarialnego.",
        (PCC_10_2, PCC_4_7),
    )


def _brak_wczesniejszych() -> Odmowa:
    return Odmowa(
        "pcc.brak_wczesniejszych",
        "Nie wiadomo, ile ta osoba pożyczyła albo podarowała ci wcześniej.",
        "Wpisz sumę z tego roku i 5 lat przed nim albo 0.",
        pole="wczesniej_od_tej_osoby",
        przepisy=(SD_9_2,),
    )


def _brak_aktu(przepisy: tuple[Podstawa, ...] = (PCC_9_10B, SD_9_1_1)) -> Odmowa:
    return Odmowa(
        "pcc.brak_aktu",
        "Nie wiadomo, czy umowę zawarto u notariusza.",
        "Zaznacz tak albo nie.",
        pole="akt_notarialny",
        przepisy=przepisy,
    )


def _brak_kregu_rodziny() -> Odmowa:
    return Odmowa(
        "pcc.brak_kregu_rodziny",
        "Nie wiadomo, czy ta osoba daje prawo do pełnego zwolnienia.",
        "Zaznacz tak albo nie.",
        pole="osoba_z_art_4a",
        przepisy=(SD_4A_1, SD_4_4, SD_14_3_1),
    )


def _brak_dowodu_przelewu() -> Odmowa:
    return Odmowa(
        "pcc.brak_dowodu_przelewu",
        "Nie wiadomo, czy masz dowód wpływu pieniędzy.",
        "Zaznacz tak albo nie.",
        pole="pieniadze_na_rachunek",
        przepisy=(PCC_9_10B,),
    )


def _brak_deklaracji_rodziny() -> Odmowa:
    return Odmowa(
        "pcc.brak_deklaracji_rodziny",
        "Nie wiadomo, co z deklaracją PCC-3.",
        "Wybierz jedną z trzech odpowiedzi.",
        pole="deklaracja",
        przepisy=(PCC_9_10B,),
    )


def _deklaracja_w_kontroli() -> Odmowa:
    return Odmowa(
        "pcc.deklaracja_w_kontroli",
        "W kontroli liczy się, czy PCC-3 złożono w terminie.",
        "Gdy termin minął, wybierz po terminie. Gdy jeszcze trwa, złóż deklarację i zapisz pożyczkę jako zwykłą.",
        pole="deklaracja",
        przepisy=(PCC_9_10B,),
    )


def _nadwyzka(r: Rachunek, wartosc: Kwota, razem: Kwota, kwota_wolna: Kwota) -> Kwota:
    # Zwolnieniem objęta jest nadwyżka ponad kwotę wolną, ale nie więcej niż sama nowa pożyczka.
    ponad_kwote = r.roznica("ponad_kwote", "Suma ponad kwotę wolną", razem, kwota_wolna, przepisy=(SD_9_2,))
    return r.mniejsza("nadwyzka", "Nadwyżka ponad kwotę wolną", wartosc, ponad_kwote, przepisy=(PCC_9_10B,))


def _termin_ujawnionej(r: Rachunek, dzien_umowy: date, *, po_powolaniu: bool) -> None:
    termin_umowy = r.termin("pcc.termin_zaplaty", dzien_umowy)
    koniec = r.termin("pcc.koniec_pieciu_lat", termin_umowy.dzien)
    # Gdy powołanie jest po końcu pięciu lat, termin liczy się od powołania, bo obowiązek powstał wtedy.
    if po_powolaniu and r.porownaj_dni("po_koncu", "Powołanie jest po końcu pięciu lat", r.dzien, Relacja.WIEKSZE, koniec.dzien, (PCC_3_1_4,)):
        r.termin("pcc.termin_zaplaty", r.dzien, jako="pcc.termin_po_powolaniu")


def _ustal_krag(r: Rachunek, krag: bool) -> None:
    # Przy odpowiedzi „nie” opis mówi wprost, że osoba nie jest z kręgu, bo inaczej ślad przeczyłby wartości.
    opis = (
        "Osoba z kręgu, o którym mowa w art. 4a ust. 1 SD."
        if krag
        else "Osoba nie jest z kręgu, o którym mowa w art. 4a ust. 1 SD."
    )
    r.ustal("krag", "Osoba z kręgu art. 4a SD", krag, opis, (SD_4A_1,))


def pozyczka_i_grupa(r: Rachunek, d: DanePcc) -> Obliczenie:
    # Pożyczka od osoby z I grupy w JDG: zwolnienie zależy od kwoty wolnej po doliczeniu wcześniejszych nabyć i od przelewu.
    if d.wczesniej_od_tej_osoby is None:
        raise _brak_wczesniejszych()
    r.ustal("grupa", "Pożyczkodawca w I grupie podatkowej", True, "Osoba zaliczona do I grupy podatkowej według art. 14 ust. 3 pkt 1 SD.", (SD_14_3_1,))
    wartosc = r.dana("wartosc", "Wartość pożyczki", d.wartosc, Jednostka.ZL)
    wczesniej = r.dana("wczesniej", "Wcześniejsze pożyczki i darowizny od tej osoby", d.wczesniej_od_tej_osoby, Jednostka.ZL)
    kwota_wolna = r.przepis("pcc.pozyczka_kwota_wolna_i_grupy")
    lata = r.przepis("pcc.pozyczka_sumowanie_lata")
    r.ustal("sumowanie", "Lata, z których dolicza się nabycia", f"rok pożyczki i {int(lata.wartosc)} lat przed nim", "Wcześniejsze pożyczki i darowizny z tych lat dolicza się do nowej pożyczki.", (SD_9_2,), (lata, wczesniej))
    razem = r.suma("razem", "Pożyczka razem z wcześniejszymi od tej osoby", wartosc, wczesniej, przepisy=(SD_9_1_1, SD_9_2, PCC_6_1_7))
    if r.porownaj("zwolnienie", "Suma mieści się w kwocie wolnej", razem, Relacja.NIE_WIEKSZE, kwota_wolna, (PCC_9_10C, SD_9_1_1, SD_9_2)):
        return r.wynik(r.zero("podatek", "Podatek", "pożyczka od osoby z I grupy w kwocie wolnej", (PCC_9_10C,), (razem, kwota_wolna)))
    if d.akt_notarialny is None:
        raise _brak_aktu()
    if not d.akt_notarialny:
        _platnik_nie_notariusz(r)
    if d.osoba_z_art_4a is None:
        raise _brak_kregu_rodziny()
    _ustal_krag(r, d.osoba_z_art_4a)
    nadwyzka = _nadwyzka(r, wartosc, razem, kwota_wolna)
    if d.osoba_z_art_4a:
        if d.pieniadze_na_rachunek is None:
            raise _brak_dowodu_przelewu()
        if d.pieniadze_na_rachunek and not d.akt_notarialny and d.deklaracja is None:
            raise _brak_deklaracji_rodziny()
    if d.osoba_z_art_4a and d.pieniadze_na_rachunek and (d.akt_notarialny or d.deklaracja in _DEKLARACJE_ZWOLNIENIA):
        zwolnienie = r.zero("podatek", "Podatek", "nadwyżka zwolniona dla najbliższej rodziny", (PCC_9_10B,), (nadwyzka,))
        if not d.akt_notarialny and d.deklaracja is DeklaracjaRodziny.DO_ZLOZENIA:
            # Deklaracja jeszcze nie złożona: zwolnienie trwa tylko do terminu, więc termin jest w obliczeniu.
            r.termin("pcc.termin_zaplaty", r.dzien)
            r.ustal("deklaracja_dla_zwolnienia", "Zwolnienie wymaga złożenia PCC-3", True, "PCC-3 trzeba złożyć w terminie 14 dni, który trwa.", (PCC_9_10B,))
        return r.wynik(zwolnienie)
    podatek = _podatek_od_kwoty(r, nadwyzka, "pcc.pozyczka_stawka", "podatek", (PCC_7_1_4,), podstawa_przepisy=(PCC_6_1_7,))
    if d.akt_notarialny:
        r.ustal("platnik", "Płatnik", PLATNIK_NOTARIUSZ, "Podatek pobiera notariusz", (PCC_10_2,))
    else:
        r.termin("pcc.termin_zaplaty", r.dzien)
    return r.wynik(podatek)


def pozyczka_jdg(r: Rachunek, d: DanePcc) -> Obliczenie:
    pozyczkodawca = d.pozyczkodawca
    match pozyczkodawca:
        case None:
            raise _brak_pozyczkodawcy()
        case Pozyczkodawca.WSPOLNIK:
            raise _brak_wspolnikow()
        case Pozyczkodawca.I_GRUPA:
            return pozyczka_i_grupa(r, d)
        case Pozyczkodawca.INNY | Pozyczkodawca.PODATNIK_VAT:
            return _pozyczka_od_innej_osoby(r, d, pozyczkodawca)
        case _:
            assert_never(pozyczkodawca)


def _pozyczka_wspolnika_spolki_cywilnej(r: Rachunek, d: DanePcc) -> Obliczenie:
    # Pożyczka wspólnika to zmiana umowy spółki, więc nie ma progu. Od aktu płaci notariusz (art. 10 ust. 2), bez aktu wspólnicy.
    if d.akt_notarialny is None:
        raise _brak_aktu((PCC_10_2,))
    wartosc = r.dana("wartosc", "Wartość pożyczki", d.wartosc, Jednostka.ZL)
    r.ustal("zmiana_umowy", "Pożyczka wspólnika jest zmianą umowy spółki", True, "Zmiana umowy spółki", (PCC_1_3_1,))
    podatek = _podatek_od_kwoty(r, wartosc, "pcc.umowa_spolki_stawka", "podatek", podstawa_przepisy=(PCC_6_1_8D,))
    if d.akt_notarialny:
        r.ustal("platnik", "Płatnik", PLATNIK_NOTARIUSZ, "Podatek pobiera notariusz", (PCC_10_2,))
    else:
        r.ustal("platnik", "Płatnik", PLATNIK_WSPOLNICY, "Podatek płacą wspólnicy solidarnie", (PCC_10_2, PCC_4_9, PCC_5_2))
        r.termin("pcc.termin_zaplaty", r.dzien)
    return r.wynik(podatek)


def pozyczka_spolki_cywilnej(r: Rachunek, d: DanePcc) -> Obliczenie:
    pozyczkodawca = d.pozyczkodawca
    match pozyczkodawca:
        case None:
            raise _brak_pozyczkodawcy()
        case Pozyczkodawca.WSPOLNIK:
            return _pozyczka_wspolnika_spolki_cywilnej(r, d)
        case Pozyczkodawca.I_GRUPA:
            raise _odmowa_i_grupy()
        case Pozyczkodawca.INNY | Pozyczkodawca.PODATNIK_VAT:
            return _pozyczka_od_innej_osoby(r, d, pozyczkodawca)
        case _:
            assert_never(pozyczkodawca)


def pozyczka_spolki_zoo(r: Rachunek, d: DanePcc) -> Obliczenie:
    pozyczkodawca = d.pozyczkodawca
    match pozyczkodawca:
        case None:
            raise _brak_pozyczkodawcy()
        case Pozyczkodawca.WSPOLNIK:
            # Spółka z o.o. nie płaci PCC od pożyczki wspólnika, art. 9 pkt 10 lit. i.
            return r.wynik(r.zero("podatek", "Podatek", "pożyczka wspólnika spółki z o.o.", (PCC_9_10I,)))
        case Pozyczkodawca.I_GRUPA:
            # Spółka z o.o. nie ma rodziny, więc I grupa nie dostaje zwolnienia rodzinnego i liczy się jak inna osoba. Lit. c wskazuje zaliczenie do I grupy.
            r.ustal("pozyczkodawca", "Pożyczkodawca w I grupie podatkowej", "I_GRUPA", "Pożyczka od osoby z I grupy podatkowej, art. 9 pkt 10 lit. c.", (PCC_9_10C,))
            return _pozyczka_od_innej_osoby(r, d, pozyczkodawca)
        case Pozyczkodawca.INNY | Pozyczkodawca.PODATNIK_VAT:
            return _pozyczka_od_innej_osoby(r, d, pozyczkodawca)
        case _:
            assert_never(pozyczkodawca)


def pozyczka_udzielona_osoby(r: Rachunek, d: DanePcc) -> Obliczenie:
    wartosc = r.dana("wartosc", "Wartość pożyczki", d.wartosc, Jednostka.ZL)
    r.ustal(
        "platnik",
        "Płatnik",
        "biorący pożyczkę, jeżeli podlega ona PCC",
        "Podatek płaci biorący pożyczkę, jeżeli podlega ona PCC",
        (PCC_4_7, PCC_6_1_7),
        (wartosc,),
    )
    return r.wynik(r.zero("podatek", "Podatek", "podatek płaci biorący pożyczkę", (PCC_4_7,)))


def pozyczka_udzielona_spolki_zoo(r: Rachunek, d: DanePcc) -> Obliczenie:
    oprocentowana = d.oprocentowana
    if oprocentowana is None:
        raise _brak_oprocentowania()
    if oprocentowana:
        # Oprocentowana pożyczka spółki leży poza PCC, art. 2 pkt 4 lit. b ustawy i art. 43 ust. 1 pkt 38 VAT.
        return r.wynik(r.zero("podatek", "Podatek", "pożyczka oprocentowana leży poza PCC", (PCC_2_4_B, VAT_43_1_38)))
    # Bez odsetek pożyczka nie wypada z PCC z art. 2 pkt 4 lit. b ani ze zwolnienia VAT z art. 43 ust. 1 pkt 38.
    r.ustal("oprocentowana", "Pożyczka oprocentowana", False, "Pożyczka bez odsetek zostaje w PCC.", (PCC_2_4_B, VAT_43_1_38))
    wartosc = r.dana("wartosc", "Wartość pożyczki", d.wartosc, Jednostka.ZL)
    prog = r.przepis("pcc.pozyczka_zwolnienie")
    zwolniona = r.porownaj(
        "zwolnienie", "Kwota pożyczki mieści się w kwocie wolnej", wartosc, Relacja.NIE_WIEKSZE, prog, (PCC_9_10D, PCC_6_1_7)
    )
    podatek = r.zero("podatek", "Podatek", "spółka nie płaci PCC, płaci biorący pożyczkę", (PCC_4_7,))
    if zwolniona:
        bioracego = r.zero(
            "podatek_bioracego", "Podatek biorącego pożyczkę", "pożyczka w kwocie wolnej", (PCC_9_10D,), (wartosc, prog)
        )
        return r.wynik(podatek, bioracego)
    bioracego = _podatek_od_kwoty(r, wartosc, "pcc.pozyczka_stawka", "podatek_bioracego", podstawa_przepisy=(PCC_6_1_7,))
    r.ustal("platnik", "Płatnik", "biorący pożyczkę", "Podatek płaci biorący pożyczkę", (PCC_4_7,), (bioracego,))
    return r.wynik(podatek, bioracego)


def umowa_spolki_zoo(r: Rachunek, d: DanePcc) -> Obliczenie:
    forma = _forma(d)
    # Spółka z o.o. zawiera umowę tylko w S24 albo u notariusza, więc zwykła forma pisemna odpada.
    if forma is FormaUmowy.PISEMNA:
        raise _forma_pisemna_za_malo((PCC_1_1_1_K,))
    oplaty_podane = _oplaty(d)
    kapital = r.dana("wartosc", "Kapitał zakładowy", d.wartosc, Jednostka.ZL)
    oplaty = r.dana("oplaty", "Opłaty od umowy", oplaty_podane, Jednostka.ZL)
    if r.porownaj("oplaty_wieksze", "Opłaty są większe niż kapitał", oplaty, Relacja.WIEKSZE, kapital, (PCC_6_9,)):
        raise Odmowa(
            "pcc.oplaty_wieksze_niz_kapital",
            "Opłaty są większe niż kapitał.",
            "Sprawdź obie kwoty.",
            pole="oplaty",
            przepisy=(PCC_6_1_8A, PCC_6_9),
        )
    # Odlicza się notarialne wynagrodzenie (pkt 1) i opłata sądowa za wpis (pkt 2).
    podstawa_surowa = r.roznica(
        "podstawa_surowa", "Kapitał pomniejszony o opłaty", kapital, oplaty, przepisy=(PCC_6_1_8A, PCC_6_9_1, PCC_6_9_2)
    )
    podatek = _podatek_od_kwoty(r, podstawa_surowa, "pcc.umowa_spolki_stawka", "podatek")
    match forma:
        case FormaUmowy.S24:
            # Bez aktu notarialnego notariusz nie jest płatnikiem (art. 10 ust. 2), więc forma wyznacza termin zwykły.
            r.ustal("forma", "Forma umowy", "S24", "Umowa w S24, więc podatku nie pobiera notariusz.", (PCC_10_2,))
            r.termin("pcc.termin_zaplaty", r.dzien)
        case FormaUmowy.AKT_NOTARIALNY:
            r.ustal("platnik", "Płatnik", PLATNIK_NOTARIUSZ, "Podatek pobiera notariusz", (PCC_10_2,))
        case _:
            assert_never(forma)
    return r.wynik(podatek)


def zakup_od_firmy(r: Rachunek, d: DaneMajatku) -> Obliczenie:
    # Liczy tylko sprzedaż niepodlegającą VAT, np. całego przedsiębiorstwa. Sprzedaż z VAT jest poza PCC (art. 2 pkt 4).
    rzeczy = r.dana("rzeczy", "Wartość rzeczy", d.rzeczy, Jednostka.ZL)
    prawa = r.dana("prawa", "Wartość praw", d.prawa, Jednostka.ZL)
    podstawa_rzeczy = r.zaokraglij(
        "podstawa_rzeczy", "Podstawa od rzeczy", rzeczy, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, PCC_1_1_1_A, PCC_6_1_1)
    )
    podstawa_praw = r.zaokraglij(
        "podstawa_praw", "Podstawa od praw", prawa, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, PCC_1_1_1_A, PCC_6_1_1)
    )
    prog = r.przepis("pcc.ruchomosci_zwolnienie")
    # Próg dotyczy tylko rzeczy, prawa płacą stawkę bez progu.
    if r.porownaj("rzeczy_zwolnione", "Rzeczy mieszczą się w zwolnieniu", podstawa_rzeczy, Relacja.NIE_WIEKSZE, prog, (PCC_9_6,)):
        podatek_rzeczy = r.zero(
            "podatek_rzeczy", "Podatek od rzeczy", "sprzedaż rzeczy zwolniona", (PCC_9_6,), (podstawa_rzeczy, prog)
        )
    else:
        podatek_rzeczy = r.iloczyn(
            "podatek_rzeczy", "Podatek od rzeczy", podstawa_rzeczy, r.przepis("pcc.ruchomosci_stawka")
        )
    podatek_praw = r.iloczyn("podatek_praw", "Podatek od praw", podstawa_praw, r.przepis("pcc.prawa_stawka"))
    suma = r.suma("podatek_suma", "Podatek przed zaokrągleniem", podatek_rzeczy, podatek_praw)
    r.ustal("platnik", "Płatnik", "kupujący", "Podatek płaci kupujący", (PCC_4_1,))
    r.termin("pcc.termin_zaplaty", r.dzien)
    podatek = r.zaokraglij("podatek", "Podatek", suma, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))
    return r.wynik(podstawa_rzeczy, podstawa_praw, podatek)


def _forma(d: DanePcc) -> FormaUmowy:
    if d.forma_umowy is None:
        raise _brak_formy()
    return d.forma_umowy


def _oplaty(d: DanePcc) -> Decimal:
    if d.oplaty is None:
        raise Odmowa(
            "pcc.brak_oplat",
            "Nie podano opłat odliczanych od podstawy.",
            "Wpisz opłatę sądową i koszt notariusza z VAT albo 0.",
            pole="oplaty",
            przepisy=(PCC_6_9, PCC_6_9_1, PCC_6_9_2),
        )
    return d.oplaty


def _brak_formy() -> Odmowa:
    # Forma decyduje, czy umowę pobiera notariusz jako płatnik (art. 10 ust. 2).
    return Odmowa(
        "pcc.brak_formy_umowy",
        "Nie wiadomo, w jakiej formie zawarto umowę.",
        "Wybierz formę umowy.",
        pole="forma_umowy",
        przepisy=(PCC_10_2,),
    )


def _forma_pisemna_za_malo(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "pcc.forma_pisemna_za_malo",
        "Program przyjmuje tu tylko S24 albo akt notarialny.",
        "Wybierz jedną z tych form.",
        pole="forma_umowy",
        przepisy=przepisy,
    )


def _s24_nie_dotyczy_spolki_cywilnej() -> Odmowa:
    return Odmowa(
        "pcc.s24_nie_dotyczy_spolki_cywilnej",
        "Umowy spółki cywilnej nie zawiera się w S24.",
        "Wybierz formę pisemną albo akt notarialny.",
        pole="forma_umowy",
        przepisy=(PCC_1_1_1_K,),
    )


def _odliczenia_wieksze_niz_wartosc() -> Odmowa:
    return Odmowa(
        "pcc.odliczenia_wieksze_niz_wartosc",
        "Odliczenia są większe niż wartość zmiany.",
        "Sprawdź kwoty.",
        pole="oplaty",
        przepisy=(PCC_6_9,),
    )


def _rodzaj_zmiany(d: DanePcc) -> RodzajZmiany:
    if d.rodzaj_zmiany is None:
        raise Odmowa(
            "pcc.brak_rodzaju_zmiany",
            "Nie wiadomo, co zmieniono w umowie.",
            "Wybierz rodzaj zmiany.",
            pole="rodzaj_zmiany",
            przepisy=(PCC_1_3_1, PCC_1_3_2),
        )
    return d.rodzaj_zmiany


def _czas_uzywania(d: DanePcc) -> CzasUzywania:
    if d.czas_uzywania is None:
        raise Odmowa(
            "pcc.brak_czasu_uzywania",
            "Nie wiadomo, na jak długo oddano rzecz.",
            "Wybierz czas używania.",
            pole="czas_uzywania",
            przepisy=(PCC_6_6_1, PCC_6_6_2),
        )
    return d.czas_uzywania


def _uzywanie_w_miare() -> Odmowa:
    return Odmowa(
        "pcc.uzywanie_w_miare",
        "Program nie prowadzi rozliczenia w miarę wykonywania umowy.",
        "Rozlicz podatek za 10 lat albo ustal go z doradcą.",
        pole="czas_uzywania",
        przepisy=(PCC_6_6_2,),
    )


def _zmiana_nie_dotyczy_formy(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "pcc.zmiana_nie_dotyczy_formy",
        "Ta zmiana nie dotyczy tej formy spółki.",
        "Wybierz inny rodzaj zmiany.",
        pole="rodzaj_zmiany",
        przepisy=przepisy,
    )


def _lit_zmiany(rodzaj: RodzajZmiany) -> tuple[Podstawa, ...]:
    # Każdy rodzaj zmiany ma swój punkt art. 6 ust. 1 pkt 8: wkład i podwyższenie lit. b, dopłata lit. c, używanie lit. e.
    match rodzaj:
        case RodzajZmiany.WKLAD | RodzajZmiany.PODWYZSZENIE_KAPITALU:
            return (PCC_6_1_8B,)
        case RodzajZmiany.DOPLATA:
            return (PCC_6_1_8C,)
        case RodzajZmiany.UZYWANIE_NIEODPLATNE:
            return (PCC_6_1_8E,)
        case _:
            assert_never(rodzaj)


def _platnik_zmiany(r: Rachunek, forma: FormaUmowy, zwykly: str, przepisy: tuple[Podstawa, ...]) -> None:
    # Notariusz pobiera podatek od aktu notarialnego, więc przy nim nie ma terminu płatnika.
    if forma is FormaUmowy.AKT_NOTARIALNY:
        r.ustal("platnik", "Płatnik", PLATNIK_NOTARIUSZ, "Podatek pobiera notariusz", (PCC_10_2,))
        return
    # Płatnika bez aktu wyznacza też art. 10 ust. 2, bo tylko akt daje pobór przez notariusza.
    r.termin("pcc.termin_zaplaty", r.dzien)
    r.ustal("platnik", "Płatnik", zwykly, f"Podatek płaci {zwykly}", (PCC_10_2, *przepisy))


def _podatek_zmiany(
    r: Rachunek,
    d: DanePcc,
    czesc: Decimal,
    oplaty: Decimal,
    czas: CzasUzywania | None,
    podstawa_przepisy: tuple[Podstawa, ...],
    czesc_przepisy: tuple[Podstawa, ...] = (),
) -> Kwota:
    wartosc = r.dana("wartosc", "Wartość zmiany", d.wartosc, Jednostka.ZL)
    if czas is None:
        podstawa_brutto = wartosc
    else:
        # Odliczenia nie pomniejszają wartości rzeczy przed przeliczeniem: używanie liczy się najpierw jako roczna wartość (art. 6 ust. 1 pkt 8 lit. e), a przy czasie nieokreślonym jako 10 lat (ust. 7 i ust. 6 pkt 1).
        udzial = r.przepis("pcc.uzywanie_udzial")
        roczna = r.iloczyn(
            "roczna", "Roczna wartość nieodpłatnego używania", wartosc, udzial, przepisy=(PCC_6_1_8E,)
        )
        match czas:
            case CzasUzywania.OKRESLONY:
                podstawa_brutto = roczna
            case CzasUzywania.NIEOKRESLONY_10_LAT:
                lata = r.przepis("pcc.uzywanie_nieokreslone_lata")
                podstawa_brutto = r.iloczyn(
                    "wartosc_lat", "Wartość świadczeń za 10 lat", roczna, lata, przepisy=(PCC_6_6_1, PCC_6_7)
                )
            case CzasUzywania.NIEOKRESLONY_W_MIARE:
                raise _uzywanie_w_miare()
            case _:
                assert_never(czas)
    oplaty_kwota = r.dana("oplaty", "Opłaty odliczane od podstawy", oplaty, Jednostka.ZL)
    czesc_kwota = r.dana("czesc_zwolniona", "Część zwolniona od PCC", czesc, Jednostka.ZL)
    # Odlicza się notarialne wynagrodzenie (pkt 1) i opłata sądowa za wpis (pkt 2); część zwolniona ma swoją podstawę w art. 9 pkt 11.
    odliczenia = r.suma(
        "odliczenia", "Część zwolniona i opłaty", czesc_kwota, oplaty_kwota, przepisy=(PCC_6_9_1, PCC_6_9_2, *czesc_przepisy)
    )
    if r.porownaj("odliczenia_wieksze", "Odliczenia są większe niż podstawa", odliczenia, Relacja.WIEKSZE, podstawa_brutto, (PCC_6_9,)):
        raise _odliczenia_wieksze_niz_wartosc()
    # Art. 6 ust. 9 odlicza się od podstawy z ust. 1 pkt 8, czyli też od rocznej albo 10-letniej wartości używania.
    podstawa_po_odliczeniach = r.roznica(
        "podstawa_po_odliczeniach", "Podstawa pomniejszona o odliczenia", podstawa_brutto, odliczenia, przepisy=podstawa_przepisy
    )
    return _podatek_od_kwoty(r, podstawa_po_odliczeniach, "pcc.umowa_spolki_stawka", "podatek")


def _oplaty_bez_pytania(d: DanePcc) -> Decimal:
    # Umowa pisemna w spółce cywilnej i nieodpłatne używanie nie mają opłat do odliczenia, więc formularz o nie nie pyta. Brak pola to zero.
    # Opłaty ponad zero dalej odmawiają w `_oplaty_bez_odliczenia`.
    return Decimal("0") if d.oplaty is None else d.oplaty


def _oplaty_bez_odliczenia(oplaty: Decimal, forma: FormaUmowy, uzywanie: bool) -> None:
    # W spółce cywilnej opłaty odlicza się tylko przy akcie notarialnym, a przy używaniu nigdy. Program nie liczy tego po cichu, tylko odmawia.
    # Usługa odrzuca ujemne i nieogroszone opłaty przed regułą, więc niezerowa wartość to dodatnia kwota.
    if oplaty and (forma is not FormaUmowy.AKT_NOTARIALNY or uzywanie):
        raise Odmowa(
            "pcc.oplaty_bez_odliczenia",
            "Tych opłat nie można odliczyć od podstawy PCC.",
            "Wpisz 0. Przy wkładzie albo dopłacie w akcie notarialnym wpisz wynagrodzenie notariusza z VAT.",
            pole="oplaty",
            przepisy=(PCC_6_9_1, PCC_6_9_2),
        )


def umowa_spolki_cywilnej(r: Rachunek, d: DanePcc) -> Obliczenie:
    forma = _forma(d)
    if forma is FormaUmowy.S24:
        raise _s24_nie_dotyczy_spolki_cywilnej()
    oplaty = _oplaty_bez_pytania(d) if forma is FormaUmowy.PISEMNA else _oplaty(d)
    _oplaty_bez_odliczenia(oplaty, forma, uzywanie=False)
    r.ustal("przedmiot", "Umowa spółki cywilnej", True, "Umowa spółki podlega PCC.", (PCC_1_1_1_K,))
    wartosc = r.dana("wartosc", "Wartość wkładów", d.wartosc, Jednostka.ZL)
    oplaty_kwota = r.dana("oplaty", "Opłaty od umowy", oplaty, Jednostka.ZL)
    if r.porownaj("oplaty_wieksze", "Opłaty są większe niż wartość wkładów", oplaty_kwota, Relacja.WIEKSZE, wartosc, (PCC_6_9,)):
        raise _odliczenia_wieksze_niz_wartosc()
    podstawa_surowa = r.roznica(
        "podstawa_surowa", "Wartość wkładów pomniejszona o opłaty", wartosc, oplaty_kwota, przepisy=(PCC_6_1_8A, PCC_6_9)
    )
    podatek = _podatek_od_kwoty(r, podstawa_surowa, "pcc.umowa_spolki_stawka", "podatek")
    _platnik_zmiany(r, forma, PLATNIK_WSPOLNICY, (PCC_4_9, PCC_5_2))
    return r.wynik(podatek)


def zmiana_umowy_spolki_cywilnej(r: Rachunek, d: DanePcc) -> Obliczenie:
    rodzaj = _rodzaj_zmiany(d)
    if rodzaj is RodzajZmiany.PODWYZSZENIE_KAPITALU:
        raise _zmiana_nie_dotyczy_formy((PCC_1_3_1, PCC_6_1_8B))
    czas: CzasUzywania | None = None
    if rodzaj is RodzajZmiany.UZYWANIE_NIEODPLATNE:
        czas = _czas_uzywania(d)
        if czas is CzasUzywania.NIEOKRESLONY_W_MIARE:
            raise _uzywanie_w_miare()
    # Forma nie zmienia podatku od używania, ale zmienia płatnika: od aktu podatek pobiera notariusz (art. 10 ust. 2).
    # Bez formy program nie zgaduje, tylko odmawia.
    forma = _forma(d)
    if forma is FormaUmowy.S24:
        raise _s24_nie_dotyczy_spolki_cywilnej()
    uzywanie = rodzaj is RodzajZmiany.UZYWANIE_NIEODPLATNE
    oplaty = _oplaty_bez_pytania(d) if forma is FormaUmowy.PISEMNA or uzywanie else _oplaty(d)
    _oplaty_bez_odliczenia(oplaty, forma, uzywanie=uzywanie)
    r.ustal("zmiana_umowy", "Zmiana umowy spółki osobowej", True, "Za zmianę umowy spółki osobowej uważa się wkład, pożyczkę wspólnika, dopłaty i nieodpłatne używanie.", (PCC_1_3_1,))
    podatek = _podatek_zmiany(r, d, Decimal("0"), oplaty, czas, _lit_zmiany(rodzaj))
    _platnik_zmiany(r, forma, PLATNIK_WSPOLNICY, (PCC_4_9, PCC_5_2))
    return r.wynik(podatek)


def zmiana_umowy_spolki_zoo(r: Rachunek, d: DanePcc) -> Obliczenie:
    rodzaj = _rodzaj_zmiany(d)
    # Wkład i używanie to zmiany tylko spółek osobowych, art. 1 ust. 3 pkt 1 ustawy.
    if rodzaj is RodzajZmiany.WKLAD or rodzaj is RodzajZmiany.UZYWANIE_NIEODPLATNE:
        raise _zmiana_nie_dotyczy_formy((PCC_1_3_1,))
    r.ustal("zmiana_umowy", "Zmiana umowy spółki kapitałowej", True, "Za zmianę umowy spółki kapitałowej uważa się podwyższenie kapitału zakładowego i dopłaty.", (PCC_1_3_2,))
    forma = _forma(d)
    if forma is FormaUmowy.PISEMNA and rodzaj is RodzajZmiany.PODWYZSZENIE_KAPITALU:
        # Pisemna forma podwyższenia liczy się jak S24 tylko wtedy, gdy dotychczasowa umowa przewiduje podwyższenie (art. 257 KSH).
        if d.przewidziane_w_umowie is None:
            raise Odmowa(
                "pcc.brak_przewidzenia_w_umowie",
                "Nie wiadomo, czy dotychczasowa umowa przewiduje podwyższenie.",
                "Wpisz tak, gdy umowa przewiduje maksymalną wysokość i termin podwyższenia, albo nie.",
                pole="przewidziane_w_umowie",
                przepisy=(KSH_257_1, KSH_257_3),
            )
        if not d.przewidziane_w_umowie:
            raise _forma_pisemna_za_malo((PCC_1_3_2, KSH_257_1))
        r.ustal("przewidziane", "Podwyższenie przewidziane w dotychczasowej umowie", True, "Dotychczasowa umowa przewiduje maksymalną wysokość i termin podwyższenia, więc liczy się jak przy S24.", (KSH_257_3,))
    oplaty = _oplaty(d)
    czesc_przepisy: tuple[Podstawa, ...] = ()
    if rodzaj is RodzajZmiany.PODWYZSZENIE_KAPITALU:
        czesc = d.czesc_zwolniona
        if czesc is None:
            raise Odmowa(
                "pcc.brak_czesci_zwolnionej",
                "Nie wiadomo, czy część podwyższenia jest zwolniona.",
                "Wpisz część z dopłat wcześniej opodatkowanych PCC albo odtwarzającą kapitał obniżony przez straty w ciągu 4 lat. Gdy jej nie ma, wpisz 0.",
                pole="czesc_zwolniona",
                przepisy=(PCC_9_11_B, PCC_9_11_C),
            )
        # Część zwolniona z podwyższenia to lit. b (dopłaty wcześniej opodatkowane) albo lit. c (odtworzenie kapitału po stratach).
        czesc_przepisy = (PCC_9_11_B, PCC_9_11_C)
    else:
        # Dopłata nie ma części zwolnionej, więc odliczenia to same opłaty.
        czesc = Decimal("0")
    podatek = _podatek_zmiany(r, d, czesc, oplaty, None, _lit_zmiany(rodzaj), czesc_przepisy)
    _platnik_zmiany(r, forma, "spółka", (PCC_4_9, PCC_10_1))
    return r.wynik(podatek)


def pozyczka_i_grupa_ujawniona(r: Rachunek, d: DanePcc) -> Obliczenie:
    dzien_umowy = d.dzien_umowy
    if dzien_umowy is None:
        raise ValueError("Pożyczka ujawniona bez dnia umowy to błąd programu.")
    # Stawka z dnia umowy musi istnieć: bez tekstu, który ją obejmuje, odmowa idzie przed resztą danych.
    try:
        r.przepis("pcc.pozyczka_stawka", dzien_umowy, jako="pcc.stawka_w_dniu_umowy")
    except Odmowa as odmowa:
        raise odmowa.z_polem("dzien_umowy") from odmowa
    if d.wczesniej_od_tej_osoby is None:
        raise _brak_wczesniejszych()
    r.ustal("grupa", "Pożyczkodawca w I grupie podatkowej", True, "Osoba zaliczona do I grupy podatkowej według art. 14 ust. 3 pkt 1 SD.", (SD_14_3_1,))
    wartosc = r.dana("wartosc", "Wartość pożyczki", d.wartosc, Jednostka.ZL)
    wczesniej = r.dana("wczesniej", "Wcześniejsze pożyczki i darowizny od tej osoby", d.wczesniej_od_tej_osoby, Jednostka.ZL)
    kwota_wolna = r.przepis("pcc.pozyczka_kwota_wolna_i_grupy", dzien_umowy)
    lata = r.przepis("pcc.pozyczka_sumowanie_lata", dzien_umowy)
    r.ustal("sumowanie", "Lata, z których dolicza się nabycia", f"rok pożyczki i {int(lata.wartosc)} lat przed nim", "Wcześniejsze pożyczki i darowizny z tych lat dolicza się do nowej pożyczki.", (SD_9_2,), (lata, wczesniej))
    razem = r.suma("razem", "Pożyczka razem z wcześniejszymi od tej osoby", wartosc, wczesniej, przepisy=(SD_9_1_1, SD_9_2, PCC_6_1_7))
    if r.porownaj("zwolnienie", "Suma mieści się w kwocie wolnej", razem, Relacja.NIE_WIEKSZE, kwota_wolna, (PCC_9_10C, SD_9_1_1, SD_9_2)):
        return r.wynik(r.zero("podatek", "Podatek", "pożyczka od osoby z I grupy w kwocie wolnej", (PCC_9_10C,), (razem, kwota_wolna)))
    if d.akt_notarialny is None:
        raise _brak_aktu()
    if not d.akt_notarialny:
        _platnik_nie_notariusz(r)
    if d.osoba_z_art_4a is None:
        raise _brak_kregu_rodziny()
    _ustal_krag(r, d.osoba_z_art_4a)
    if d.osoba_z_art_4a:
        if d.pieniadze_na_rachunek is None:
            raise _brak_dowodu_przelewu()
        if d.pieniadze_na_rachunek and not d.akt_notarialny:
            if d.deklaracja is None:
                raise _brak_deklaracji_rodziny()
            if d.deklaracja is DeklaracjaRodziny.DO_ZLOZENIA:
                raise _deklaracja_w_kontroli()
    nadwyzka = _nadwyzka(r, wartosc, razem, kwota_wolna)
    if d.osoba_z_art_4a and d.pieniadze_na_rachunek and (d.akt_notarialny or d.deklaracja is DeklaracjaRodziny.ZLOZONA_W_TERMINIE):
        if d.akt_notarialny:
            # Notariusz pobiera podatek od aktu, także gdy zwolnienie daje zero.
            r.ustal("platnik", "Płatnik", PLATNIK_NOTARIUSZ, "Podatek pobiera notariusz", (PCC_10_2,))
        return r.wynik(r.zero("podatek", "Podatek", "nadwyżka zwolniona dla najbliższej rodziny", (PCC_9_10B,), (nadwyzka,)))
    if d.akt_notarialny and not (d.osoba_z_art_4a and not d.pieniadze_na_rachunek):
        # Podatek pobrał notariusz przy akcie, więc nic nie zostało do zapłaty.
        podstawa = r.zaokraglij("podstawa", "Podstawa opodatkowania", nadwyzka, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1, PCC_6_1_7))
        r.ustal("platnik", "Płatnik", PLATNIK_NOTARIUSZ, "Podatek pobrał notariusz", (PCC_10_2, PCC_10_3))
        return r.wynik(r.zero("podatek", "Podatek", "podatek pobrał notariusz", (PCC_10_2, PCC_10_3, PCC_7_1_4), (podstawa,)))
    # Bez dowodu wpływu pieniędzy z rodziny stawka 20 % należy się z art. 7 ust. 5 pkt 2 bez pytania o zapłatę. W innych razach z art. 7 ust. 5 pkt 1 i pytanie o zapłatę rozstrzyga.
    if not (d.osoba_z_art_4a and not d.pieniadze_na_rachunek):
        zaplacony = _zaplacony_przed_powolaniem(r, d, nadwyzka)
        if zaplacony is not None:
            return r.wynik(zaplacony)
    przepisy = (PCC_7_5_2,) if d.osoba_z_art_4a and not d.pieniadze_na_rachunek else (PCC_7_5_1,)
    podatek = _podatek_od_kwoty(r, nadwyzka, "pcc.pozyczka_ujawniona_stawka", "podatek", przepisy, podstawa_przepisy=(PCC_6_1_7,))
    _termin_ujawnionej(r, dzien_umowy, po_powolaniu=d.deklaracja is not DeklaracjaRodziny.ZLOZONA_W_TERMINIE)
    return r.wynik(podatek)


def _dzien_ujawnionej(r: Rachunek, d: DanePcc) -> date:
    if d.dzien_umowy is None:
        raise Odmowa(
            "pcc.brak_dnia_umowy",
            "Nie podano dnia umowy.",
            "Wpisz dzień zawarcia pożyczki.",
            pole="dzien_umowy",
            przepisy=(PCC_3_1_1,),
        )
    dzien_umowy = d.dzien_umowy
    # Obowiązek powstaje najpóźniej z chwilą powołania, więc umowa nie może być późniejsza niż powołanie.
    if not r.porownaj_dni(
        "umowa_przed_powolaniem", "Umowa nie jest późniejsza niż powołanie", dzien_umowy, Relacja.NIE_WIEKSZE, r.dzien, (PCC_3_1_4,)
    ):
        raise Odmowa(
            "pcc.umowa_po_powolaniu",
            "Umowa nie może być późniejsza niż powołanie się na nią.",
            "Popraw jedną z dat.",
            pole="dzien_umowy",
            przepisy=(PCC_3_1_4,),
        )
    return dzien_umowy


def _ujawniona_od_podatnika_vat(r: Rachunek, d: DanePcc, dzien_umowy: date) -> Obliczenie:
    # Od odsetek zależy, czy pożyczka leży w VAT. Bez odsetek liczy się jak od innej osoby, z drugim odczytaniem.
    oprocentowana = d.oprocentowana
    if oprocentowana is None:
        raise _brak_oprocentowania()
    if oprocentowana:
        return r.wynik(r.zero("podatek", "Podatek", "pożyczka w ramach VAT", (PCC_2_4_A, PCC_2_4_B)))
    _drugie_odczytanie(r)
    return _ujawniona_liczona(r, d, dzien_umowy)


def _ujawniona_liczona(r: Rachunek, d: DanePcc, dzien_umowy: date) -> Obliczenie:
    wartosc = r.dana("wartosc", "Kwota pożyczki", d.wartosc, Jednostka.ZL)
    # Próg sprawdza się na kwocie z groszami na dzień umowy, a nie na dzień powołania.
    prog = r.przepis("pcc.pozyczka_zwolnienie", dzien_umowy)
    if r.porownaj("zwolnienie", "Kwota pożyczki mieści się w kwocie wolnej", wartosc, Relacja.NIE_WIEKSZE, prog, (PCC_9_10D, PCC_6_1_7)):
        return r.wynik(r.zero("podatek", "Podatek", "pożyczka w kwocie wolnej", (PCC_9_10D,), (wartosc, prog)))
    zaplacony = _zaplacony_przed_powolaniem(r, d, wartosc)
    if zaplacony is not None:
        return r.wynik(zaplacony)
    podatek = _podatek_od_kwoty(
        r, wartosc, "pcc.pozyczka_ujawniona_stawka", "podatek", (PCC_7_5_1,), podstawa_przepisy=(PCC_6_1_7,)
    )
    _termin_ujawnionej(r, dzien_umowy, po_powolaniu=True)
    return r.wynik(podatek)


def pozyczka_ujawniona_jdg(r: Rachunek, d: DanePcc) -> Obliczenie:
    dzien_umowy = _dzien_ujawnionej(r, d)
    pozyczkodawca = d.pozyczkodawca
    match pozyczkodawca:
        case None:
            raise _brak_pozyczkodawcy()
        case Pozyczkodawca.WSPOLNIK:
            raise _brak_wspolnikow()
        case Pozyczkodawca.I_GRUPA:
            # W JDG I grupa liczy się osobno, z kwotą wolną po doliczeniu wcześniejszych nabyć.
            return pozyczka_i_grupa_ujawniona(r, d)
        case Pozyczkodawca.PODATNIK_VAT:
            return _ujawniona_od_podatnika_vat(r, d, dzien_umowy)
        case Pozyczkodawca.INNY:
            return _ujawniona_liczona(r, d, dzien_umowy)
        case _:
            assert_never(pozyczkodawca)


def pozyczka_ujawniona_spolki_cywilnej(r: Rachunek, d: DanePcc) -> Obliczenie:
    dzien_umowy = _dzien_ujawnionej(r, d)
    pozyczkodawca = d.pozyczkodawca
    match pozyczkodawca:
        case None:
            raise _brak_pozyczkodawcy()
        case Pozyczkodawca.WSPOLNIK:
            raise Odmowa(
                "pcc.ujawniona_od_wspolnika",
                "Pożyczka wspólnika dla spółki cywilnej to zmiana umowy spółki i program nie liczy dla niej stawki 20 %.",
                "Ustal podatek z doradcą.",
                pole="pozyczkodawca",
                przepisy=(PCC_1_3_1, PCC_6_1_8D),
            )
        case Pozyczkodawca.I_GRUPA:
            # W spółce cywilnej I grupa się nie liczy, bo biorącymi jest kilku wspólników.
            raise _odmowa_i_grupy()
        case Pozyczkodawca.PODATNIK_VAT:
            return _ujawniona_od_podatnika_vat(r, d, dzien_umowy)
        case Pozyczkodawca.INNY:
            return _ujawniona_liczona(r, d, dzien_umowy)
        case _:
            assert_never(pozyczkodawca)


def pozyczka_ujawniona_spolki_zoo(r: Rachunek, d: DanePcc) -> Obliczenie:
    dzien_umowy = _dzien_ujawnionej(r, d)
    pozyczkodawca = d.pozyczkodawca
    match pozyczkodawca:
        case None:
            raise _brak_pozyczkodawcy()
        case Pozyczkodawca.WSPOLNIK:
            # Spółka z o.o. nie płaci PCC od pożyczki wspólnika, art. 9 pkt 10 lit. i.
            return r.wynik(r.zero("podatek", "Podatek", "pożyczka wspólnika spółki z o.o.", (PCC_9_10I,)))
        case Pozyczkodawca.I_GRUPA:
            # Spółka z o.o. nie ma rodziny, więc I grupa liczy się tu jak inna osoba. Lit. c wskazuje zaliczenie do I grupy.
            return _ujawniona_liczona(r, d, dzien_umowy)
        case Pozyczkodawca.PODATNIK_VAT:
            return _ujawniona_od_podatnika_vat(r, d, dzien_umowy)
        case Pozyczkodawca.INNY:
            return _ujawniona_liczona(r, d, dzien_umowy)
        case _:
            assert_never(pozyczkodawca)


ZAKUP = Wybor(
    klucz="pcc.zakup",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=zakup_ruchomosci, okno=Okno(OD, None)),),
)

ZBIORCZA = Wybor(
    klucz="pcc.zbiorcza",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=zbiorcza, okno=Okno(OD, None)),),
)

POZYCZKA_ZACIAGNIETA = Wybor(
    klucz="pcc.pozyczka_zaciagnieta",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG,)), regula=pozyczka_jdg, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)), regula=pozyczka_spolki_cywilnej, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=pozyczka_spolki_zoo, okno=Okno(OD, None)),
    ),
)

POZYCZKA_UDZIELONA = Wybor(
    klucz="pcc.pozyczka_udzielona",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=pozyczka_udzielona_osoby, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=pozyczka_udzielona_spolki_zoo, okno=Okno(OD, None)),
    ),
)

UMOWA_SPOLKI = Wybor(
    klucz="pcc.umowa_spolki",
    od=OD,
    wiersze=(
        Brak(
            gdy=Gdy(forma=(Forma.JDG,)),
            stan=Stan.NIE_DOTYCZY,
            kod="pcc.umowa_spolki_jdg",
            komunikat="Jednoosobowa działalność nie zawiera umowy spółki.",
            co_dalej="Wybierz inną czynność.",
            okno=Okno(OD, None),
            przepisy=(PCC_1_1_1_K, PCC_1A_1),
        ),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)), regula=umowa_spolki_cywilnej, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=umowa_spolki_zoo, okno=Okno(OD, None)),
    ),
)

ZAKUP_OD_FIRMY = Wybor(
    klucz="pcc.zakup_od_firmy",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=zakup_od_firmy, okno=Okno(OD, None)),),
)

ZMIANA_UMOWY_SPOLKI = Wybor(
    klucz="pcc.zmiana_umowy_spolki",
    od=OD,
    wiersze=(
        Brak(
            gdy=Gdy(forma=(Forma.JDG,)),
            stan=Stan.NIE_DOTYCZY,
            kod="pcc.umowa_spolki_jdg",
            komunikat="Jednoosobowa działalność nie zawiera umowy spółki.",
            co_dalej="Wybierz inną czynność.",
            okno=Okno(OD, None),
            przepisy=(PCC_1_1_2, PCC_1_1_1_K, PCC_1A_1),
        ),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)), regula=zmiana_umowy_spolki_cywilnej, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=zmiana_umowy_spolki_zoo, okno=Okno(OD, None)),
    ),
)

POZYCZKA_UJAWNIONA = Wybor(
    klucz="pcc.pozyczka_ujawniona",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG,)), regula=pozyczka_ujawniona_jdg, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)), regula=pozyczka_ujawniona_spolki_cywilnej, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=pozyczka_ujawniona_spolki_zoo, okno=Okno(OD, None)),
    ),
)

# Tabele o różnych wejściach trafiają do jednej listy, a spis przyjmuje każdą z nich.
WYBORY: tuple[Wybor[DanePcc] | Wybor[DaneZbiorczej] | Wybor[DaneMajatku], ...] = (
    ZAKUP,
    ZBIORCZA,
    POZYCZKA_ZACIAGNIETA,
    POZYCZKA_UDZIELONA,
    UMOWA_SPOLKI,
    ZAKUP_OD_FIRMY,
    ZMIANA_UMOWY_SPOLKI,
    POZYCZKA_UJAWNIONA,
)


def wybor_dla(rodzaj: Rodzaj) -> Wybor[DanePcc]:
    match rodzaj:
        case Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ:
            return ZAKUP
        case Rodzaj.POZYCZKA_ZACIAGNIETA:
            return POZYCZKA_ZACIAGNIETA
        case Rodzaj.POZYCZKA_UDZIELONA:
            return POZYCZKA_UDZIELONA
        case Rodzaj.UMOWA_SPOLKI:
            return UMOWA_SPOLKI
        case Rodzaj.ZMIANA_UMOWY_SPOLKI:
            return ZMIANA_UMOWY_SPOLKI
        case Rodzaj.POZYCZKA_UJAWNIONA:
            return POZYCZKA_UJAWNIONA
        case _:
            assert_never(rodzaj)
