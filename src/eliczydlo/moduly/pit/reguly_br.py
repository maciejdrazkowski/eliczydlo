"""Reguły ulgi B+R: koszty kwalifikowane odliczane od podstawy (art. 26e PIT) i wybór układu wierszy po formie."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_br import KosztBr, KosztyBr, OddanieZwrotu, RodzajKosztuBr, UlgaBr, ZwrotBr
from eliczydlo.moduly.pit.podstawy import (
    PIT_8_2_2,
    PIT_26E_1,
    PIT_26E_2,
    PIT_26E_3A,
    PIT_26E_3C,
    PIT_26E_3D,
    PIT_26E_3H,
    PIT_26E_4,
    PIT_26E_5,
    PIT_26E_6,
    PIT_26E_7,
    PIT_26E_7_1,
    PIT_26E_7_2,
    PIT_26E_8,
    PIT_26EA_1,
    PIT_26EA_1_1,
    PIT_26EA_1_2,
    PIT_26EA_2,
    PIT_26EA_4,
    PIT_26EA_5,
    PIT_26EA_5A,
)
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Ulga B+R działa od 2022 r., więc wcześniejsze lata nie mają reguły w tym module.
OD = date(2022, 1, 1)

KODY_ODMOW: tuple[str, ...] = ("pit.br_koszt_tylko_cbr", "pit.br_brak_msp")


def koszty_kwalifikowane(r: Rachunek, d: KosztyBr) -> Obliczenie:
    osobowe: list[Kwota] = []
    zwykle: list[Kwota] = []
    zwykle_cbr: list[Kwota] = []
    patenty: list[Kwota] = []
    patenty_cbr: list[Kwota] = []
    cbr: list[Kwota] = []
    for indeks, koszt in enumerate(d.koszty):
        udzial = _koszt_po_udziale(r, koszt)
        match koszt.rodzaj:
            case RodzajKosztuBr.PRACA | RodzajKosztuBr.ZLECENIE:
                osobowe.append(udzial)
            case RodzajKosztuBr.BUDYNKI_CBR | RodzajKosztuBr.USLUGI_CBR:
                # Budynki i usługi centrum odlicza tylko firma, która ma ten status, więc koszt bez niego nie przechodzi.
                if not koszt.w_statusie_cbr:
                    raise Odmowa(
                        "pit.br_koszt_tylko_cbr",
                        "Ten koszt odlicza tylko centrum badawczo-rozwojowe.",
                        "Zmień rodzaj kosztu albo zaznacz, że firma miała wtedy status centrum.",
                        pole=f"koszty.{indeks}.rodzaj",
                        przepisy=(PIT_26E_3A,),
                    )
                cbr.append(udzial)
            case RodzajKosztuBr.PATENT:
                (patenty_cbr if koszt.w_statusie_cbr else patenty).append(udzial)
            case (
                RodzajKosztuBr.MATERIALY
                | RodzajKosztuBr.SPRZET
                | RodzajKosztuBr.EKSPERTYZY
                | RodzajKosztuBr.APARATURA
                | RodzajKosztuBr.USLUGA_APARATURY
                | RodzajKosztuBr.PRACE_ROZWOJOWE
                | RodzajKosztuBr.AMORTYZACJA
            ):
                (zwykle_cbr if koszt.w_statusie_cbr else zwykle).append(udzial)
            case _:
                assert_never(koszt.rodzaj)

    grupa_osobowa = r.suma("grupa_osobowa", "Koszty osobowe po udziale", *osobowe)
    grupa_zwykla = r.suma("grupa_zwykla", "Koszty zwykłe po udziale", *zwykle)
    grupa_zwykla_cbr = r.suma("grupa_zwykla_cbr", "Koszty zwykłe centrum po udziale", *zwykle_cbr)
    grupa_patent = r.suma("grupa_patent", "Koszty patentu po udziale", *patenty)
    grupa_patent_cbr = r.suma("grupa_patent_cbr", "Koszty patentu centrum po udziale", *patenty_cbr)
    grupa_cbr = r.suma("grupa_cbr", "Budynki i usługi centrum po udziale", *cbr, przepisy=(PIT_26E_3A,))

    if d.pomoc_wykluczona:
        r.ustal(
            "pomoc_wykluczona",
            "Bez wyższej ulgi centrum",
            True,
            "Pomoc wyklucza odliczenia z ust. 3d, czyli koszty centrum i dodatkowe odliczenie.",
            (PIT_26E_3H,),
        )

    podwyzszony = r.przepis("pit.br_limit_podwyzszony")
    podstawowy = r.przepis("pit.br_limit_podstawowy")
    cbr_przyjete = _cbr_przyjete(r, d, grupa_cbr)
    mnoznik_patentu_cbr = _mnoznik_patentu_cbr(d, grupa_patent_cbr, podwyzszony, podstawowy)

    przyslugujace_osobowe = r.iloczyn(
        "osobowe_mnozone", "Koszty osobowe z mnożnikiem", grupa_osobowa, podwyzszony, przepisy=(PIT_26E_7,)
    )
    # Pomoc wykluczona obniża mnożnik kosztów zwykłych centrum do podstawowego, art. 26e ust. 3h.
    mnoznik_zwyklego_cbr = podstawowy if d.pomoc_wykluczona else podwyzszony
    przyslugujace_zwykle_cbr = r.iloczyn(
        "zwykle_cbr_mnozone",
        "Koszty zwykłe centrum z mnożnikiem",
        grupa_zwykla_cbr,
        mnoznik_zwyklego_cbr,
        przepisy=(PIT_26E_7,),
    )
    przyslugujace_cbr = r.iloczyn(
        "cbr_mnozone", "Koszty centrum z mnożnikiem", cbr_przyjete, podwyzszony, przepisy=(PIT_26E_7,)
    )
    przyslugujace_zwykle = r.iloczyn(
        "zwykle_mnozone", "Koszty zwykłe z mnożnikiem", grupa_zwykla, podstawowy, przepisy=(PIT_26E_7,)
    )
    przyslugujace_patent = r.iloczyn(
        "patent_mnozony", "Koszty patentu z mnożnikiem", grupa_patent, podstawowy, przepisy=(PIT_26E_7,)
    )
    przyslugujace_patent_cbr = r.iloczyn(
        "patent_cbr_mnozony",
        "Koszty patentu centrum z mnożnikiem",
        grupa_patent_cbr,
        mnoznik_patentu_cbr,
        przepisy=(PIT_26E_7,),
    )
    surowe = r.suma(
        "przyslugujace_surowe",
        "Odliczenie przed zaokrągleniem",
        przyslugujace_osobowe,
        przyslugujace_zwykle_cbr,
        przyslugujace_cbr,
        przyslugujace_zwykle,
        przyslugujace_patent,
        przyslugujace_patent_cbr,
        przepisy=(PIT_26E_1,),
    )
    przyslugujace = r.zaokraglij("przyslugujace", "Odliczenie od podstawy", surowe, Zaokraglenie.GROSZ_OD_POLOWY, ())

    dodatkowe = _dodatkowe(
        r,
        d,
        przyslugujace_cbr,
        grupa_zwykla_cbr,
        grupa_patent_cbr,
        mnoznik_patentu_cbr,
        podwyzszony,
        podstawowy,
    )
    return r.wynik(przyslugujace, cbr_przyjete, dodatkowe)


def _koszt_po_udziale(r: Rachunek, koszt: KosztBr) -> Kwota:
    kwota = r.dana(f"koszt.{koszt.id}.kwota", "Koszt", koszt.kwota, Jednostka.ZL)
    if koszt.w_zwolnieniu:
        uznany = r.zero(
            f"koszt.{koszt.id}.uznany",
            "Koszt uznany",
            "Koszt wszedł do dochodu zwolnionego, art. 26e ust. 6.",
            (PIT_26E_6,),
            (kwota,),
        )
    elif koszt.odliczony_inaczej:
        uznany = r.zero(
            f"koszt.{koszt.id}.uznany",
            "Koszt uznany",
            "Koszt odliczono już od podstawy, art. 26e ust. 5.",
            (PIT_26E_5,),
            (kwota,),
        )
    elif koszt.badania_podstawowe and not koszt.umowa_z_uczelnia:
        uznany = r.zero(
            f"koszt.{koszt.id}.uznany",
            "Koszt uznany",
            "Badania podstawowe bez umowy z uczelnią nie są kosztem kwalifikowanym, art. 26e ust. 4.",
            (PIT_26E_4,),
            (kwota,),
        )
    else:
        czesc_br = r.dana(f"koszt.{koszt.id}.czesc_br", "Czas na B+R", Decimal(koszt.czesc_br), Jednostka.SZTUKI)
        calosc = r.dana(f"koszt.{koszt.id}.calosc", "Miara całości kosztu", Decimal(koszt.calosc), Jednostka.SZTUKI)
        czesc = r.proporcja(f"koszt.{koszt.id}.czesc", "Część na B+R", kwota, czesc_br, calosc, (PIT_26E_2,))
        zwrocono = r.dana(f"koszt.{koszt.id}.zwrocono", "Część już zwrócona", koszt.zwrocono, Jednostka.ZL)
        uznany = r.roznica(f"koszt.{koszt.id}.uznany", "Koszt uznany", czesc, zwrocono)
    licznik = r.dana(
        f"koszt.{koszt.id}.udzial_licznik", "Udział w koszcie, licznik", Decimal(koszt.udzial_licznik), Jednostka.SZTUKI
    )
    mianownik = r.dana(
        f"koszt.{koszt.id}.udzial_mianownik",
        "Udział w koszcie, mianownik",
        Decimal(koszt.udzial_mianownik),
        Jednostka.SZTUKI,
    )
    return r.proporcja(f"koszt.{koszt.id}.udzial", "Koszt po udziale", uznany, licznik, mianownik, (PIT_8_2_2,))


def _cbr_przyjete(r: Rachunek, d: KosztyBr, grupa_cbr: Kwota) -> Kwota:
    if d.pomoc_wykluczona:
        return r.zero(
            "cbr_przyjete",
            "Koszty centrum przyjęte",
            "Pomoc wyklucza koszty z art. 26e ust. 3a.",
            (PIT_26E_3H,),
        )
    przychod = r.dana("przychod", "Przychód z działalności", d.przychod_dzialalnosci, Jednostka.ZL)
    zuzyty = r.dana("limit_cbr_zuzyty", "Koszty centrum przyjęte wcześniej w roku", d.limit_cbr_zuzyty, Jednostka.ZL)
    limit = r.iloczyn(
        "limit_cbr", "Limit kosztów centrum", przychod, r.przepis("pit.br_limit_cbr"), przepisy=(PIT_26E_3C,)
    )
    wolny = r.roznica("limit_cbr_po_zuzyciu", "Limit po kosztach przyjętych wcześniej", limit, zuzyty)
    zero = r.zero("limit_cbr_zero", "Zero limitu", "Limit kosztów centrum jest wykorzystany.", (PIT_26E_3C,))
    wolny_limit = r.wieksza("limit_cbr_wolny", "Wolny limit kosztów centrum", wolny, zero)
    przyjete = r.mniejsza("cbr_limit", "Koszty centrum w granicach limitu", grupa_cbr, wolny_limit)
    # Przepis milczy o groszach, więc kwotę zaokrągla się do groszy bez przepisu, jak w całym module.
    return r.zaokraglij("cbr_przyjete", "Koszty centrum przyjęte", przyjete, Zaokraglenie.GROSZ_OD_POLOWY, ())


def _mnoznik_patentu_cbr(d: KosztyBr, grupa_patent_cbr: Kwota, podwyzszony: Kwota, podstawowy: Kwota) -> Kwota:
    if d.pomoc_wykluczona:
        return podstawowy
    if d.msp is None:
        if grupa_patent_cbr.wartosc > 0:
            raise Odmowa(
                "pit.br_brak_msp",
                "Nie wiadomo, czy firma jest mała lub średnia.",
                "Uzupełnij odpowiedzi do ulgi B+R za ten rok.",
                pole="msp",
                przepisy=(PIT_26E_7_1, PIT_26E_7_2),
            )
        # Bez kosztów patentu centrum mnożnik nie wpływa na wynik, więc brak odpowiedzi tu nie blokuje liczenia.
        return podstawowy
    return podwyzszony if d.msp else podstawowy


def _dodatkowe(
    r: Rachunek,
    d: KosztyBr,
    przyslugujace_cbr: Kwota,
    grupa_zwykla_cbr: Kwota,
    grupa_patent_cbr: Kwota,
    mnoznik_patentu_cbr: Kwota,
    podwyzszony: Kwota,
    podstawowy: Kwota,
) -> Kwota:
    if d.pomoc_wykluczona:
        return r.zero(
            "dodatkowe",
            "Odliczenie dodatkowe centrum",
            "Pomoc wyklucza odliczenie dodatkowe, art. 26e ust. 3h.",
            (PIT_26E_3H,),
        )
    if not any(koszt.w_statusie_cbr for koszt in d.koszty):
        return r.zero(
            "dodatkowe",
            "Odliczenie dodatkowe centrum",
            "Firma nie ma kosztów ze statusem centrum.",
            (PIT_26E_3D,),
        )
    doplata_zwykle = r.roznica(
        "doplata_zwykle_cbr", "Dopłata centrum do kosztów zwykłych", podwyzszony, podstawowy, przepisy=(PIT_26E_3D,)
    )
    doplata_patent = r.roznica(
        "doplata_patent_cbr",
        "Dopłata centrum do kosztów patentu",
        mnoznik_patentu_cbr,
        podstawowy,
        przepisy=(PIT_26E_3D,),
    )
    dodatkowe_zwykle = r.iloczyn(
        "dodatkowe_zwykle_cbr",
        "Dodatkowe odliczenie od kosztów zwykłych centrum",
        grupa_zwykla_cbr,
        doplata_zwykle,
        przepisy=(PIT_26E_3D,),
    )
    dodatkowe_patent = r.iloczyn(
        "dodatkowe_patent_cbr",
        "Dodatkowe odliczenie od patentu centrum",
        grupa_patent_cbr,
        doplata_patent,
        przepisy=(PIT_26E_3D,),
    )
    surowe = r.suma(
        "dodatkowe_surowe",
        "Odliczenie dodatkowe przed zaokrągleniem",
        przyslugujace_cbr,
        dodatkowe_zwykle,
        dodatkowe_patent,
        przepisy=(PIT_26E_3D,),
    )
    return r.zaokraglij("dodatkowe", "Odliczenie dodatkowe centrum", surowe, Zaokraglenie.GROSZ_OD_POLOWY, ())


def odlicz_br(r: Rachunek, d: UlgaBr) -> Obliczenie:
    dochod = r.dana("dochod_dzialalnosci", "Dochód ze źródła", d.dochod_dzialalnosci, Jednostka.ZL)
    dostepny = r.dana("dochod_dostepny", "Dochód dostępny po stratach i składkach", d.dochod_dostepny, Jednostka.ZL)
    przyslugujace = r.dana("przyslugujace", "Ulga przysługująca za ten rok", d.przyslugujace, Jednostka.ZL)
    # Odliczenie nie przekracza dochodu ze źródła, więc limit to mniejszy z dwóch dochodów.
    mniejszy = r.mniejsza("dochod_mniejszy", "Mniejszy z dochodów", dochod, dostepny, przepisy=(PIT_26E_1,))
    zero = r.zero("zero_limitu", "Zero", "Limit nie może być ujemny.", (PIT_26E_1,))
    limit_surowy = r.wieksza("limit_surowy", "Limit przed zaokrągleniem", mniejszy, zero, przepisy=(PIT_26E_1,))
    # Limit w dół do grosza: odliczenie nie może przekroczyć dochodu (art. 26e ust. 1),
    # a zaokrąglenie w górę by go przekroczyło.
    limit = r.zaokraglij("limit", "Dochód do odliczenia", limit_surowy, Zaokraglenie.GROSZ_W_DOL, (PIT_26E_1,))
    wolny = limit
    uzyte: list[Kwota] = []
    for reszta in d.reszty:
        lata = r.przepis("pit.br_lata_odliczenia", jako=f"lata.{reszta.id}")
        koniec = r.przesun(
            f"koniec.{reszta.id}", "Koniec ważności reszty", date(reszta.rok, 12, 31), lata, (PIT_26E_8,)
        )
        wazna = r.porownaj_dni(
            f"wazna.{reszta.id}", "Reszta jeszcze ważna", r.dzien, Relacja.NIE_WIEKSZE, koniec, (PIT_26E_8,)
        )
        if not wazna:
            uzyte.append(r.zero(f"uzyto.{reszta.id}", "Użyto z reszty", "minęło sześć lat", (PIT_26E_8,)))
            continue
        kwota = r.dana(f"reszta.{reszta.id}", "Reszta ulgi", reszta.kwota, Jednostka.ZL)
        uzyto = r.mniejsza(f"uzyto.{reszta.id}", "Użyto z reszty", kwota, wolny, przepisy=(PIT_26E_8,))
        uzyte.append(uzyto)
        wolny = r.roznica(f"wolne.{reszta.id}", "Wolny limit po resztach", wolny, uzyto, przepisy=(PIT_26E_8,))
    uzyto_biezace = r.mniejsza(
        "uzyto_biezace", "Odliczenie z roku bieżącego", przyslugujace, wolny, przepisy=(PIT_26E_1,)
    )
    nieodliczone = r.roznica("nieodliczone", "Ulga nieodliczona", przyslugujace, uzyto_biezace, przepisy=(PIT_26E_8,))
    odliczenie = r.suma("odliczenie", "Odliczenie w roku", *uzyte, uzyto_biezace, przepisy=(PIT_26E_8,))
    return r.wynik(odliczenie, uzyto_biezace, nieodliczone)


def zwrot_br(r: Rachunek, d: ZwrotBr) -> Obliczenie:
    nieodliczone = r.dana("nieodliczone", "Nieodliczona część ulgi", d.nieodliczone, Jednostka.ZL)
    if not _przysluguje_zwrot(r, d):
        return r.wynik(r.zero("zwrot", "Zwrot ulgi", "Zwrot nie przysługuje za ten rok.", (PIT_26EA_1,)))
    stawka, przepisy = _stawka_zwrotu(r)
    # Ani art. 26ea ust. 1 pkt 1, ani pkt 2 nie każe zaokrąglać zwrotu, więc kwota zostaje bez zaokrąglenia.
    zwrot = r.iloczyn("zwrot", "Zwrot ulgi", nieodliczone, stawka, przepisy=przepisy)
    return r.wynik(zwrot)


def _przysluguje_zwrot(r: Rachunek, d: ZwrotBr) -> bool:
    # Zwrot przysługuje w roku rozpoczęcia, w następnym tylko małej albo średniej firmie, a później wcale.
    roznica = r.dzien.year - d.rok_rozpoczecia
    if d.wczesniejsza_dzialalnosc:
        przysluguje = False
        opis = "Przy wcześniejszej działalności zwrotu nie ma."
        podstawa = PIT_26EA_4
    elif roznica == 0:
        przysluguje = True
        opis = "W roku rozpoczęcia działalności zwrot przysługuje."
        podstawa = PIT_26EA_1
    elif roznica == 1:
        if d.msp is None:
            raise Odmowa(
                "pit.br_brak_msp",
                "Nie wiadomo, czy firma jest mała lub średnia.",
                "Uzupełnij odpowiedzi do ulgi B+R za ten rok.",
                pole="msp",
                przepisy=(PIT_26EA_2,),
            )
        przysluguje = d.msp
        opis = "W roku następnym zwrot przysługuje tylko małej albo średniej firmie."
        podstawa = PIT_26EA_2
    else:
        przysluguje = False
        opis = "Zwrot przysługuje tylko w roku rozpoczęcia i w roku następnym."
        podstawa = PIT_26EA_1
    r.ustal("przysluguje", "Zwrot przysługuje", przysluguje, opis, (podstawa,))
    return przysluguje


def _stawka_zwrotu(r: Rachunek) -> tuple[Kwota, tuple[Podstawa, ...]]:
    match r.cechy.opodatkowanie:
        case Opodatkowanie.SKALA:
            # Zwrot liczy się od najniższej stawki skali, art. 26ea ust. 1 pkt 1.
            najnizsza = r.wiersz_tabeli("pit.skala", kod="1")
            return najnizsza.kwota("stawka"), (PIT_26EA_1_1,)
        case Opodatkowanie.LINIOWY:
            return r.przepis("pit.br_zwrot_stawka_liniowy"), (PIT_26EA_1_2,)
        case _:
            raise ValueError("Zwrot ulgi B+R liczy się na skali albo na podatku liniowym.")


def oddaj_zwrot(r: Rachunek, d: OddanieZwrotu) -> Obliczenie:
    koniec_zeznania = r.koniec_roku(
        "koniec_roku_zeznania", "Ostatni dzień roku zeznania", date(d.rok_zeznania, 1, 1), (PIT_26EA_5,)
    )
    lata = r.przepis("pit.br_zwrot_lata")
    granica = r.przesun("granica", "Koniec okresu na oddanie zwrotu", koniec_zeznania, lata, (PIT_26EA_5,))
    w_okresie = r.porownaj_dni(
        "w_okresie", "Zdarzenie przed upływem okresu", d.dzien_zdarzenia, Relacja.NIE_WIEKSZE, granica, (PIT_26EA_5,)
    )
    if w_okresie:
        do_oddania = r.dana("do_oddania", "Zwrot ulgi do oddania", d.kwota, Jednostka.ZL)
    else:
        do_oddania = r.zero("do_oddania", "Zwrot ulgi do oddania", "Okres na oddanie zwrotu upłynął.", (PIT_26EA_5A,))
    return r.wynik(do_oddania)


def br_wybor[D](
    klucz: str,
    regula: Callable[[Rachunek, D], Obliczenie],
    *,
    od: date = OD,
    podstawa_ryczaltu: tuple[Podstawa, ...] = (PIT_26E_1,),
) -> Wybor[D]:
    # Ten sam układ dla każdej reguły B+R: liczy się na skali i liniowym, a inne formy dostają odmowę z powodem.
    return Wybor(
        klucz=klucz,
        od=od,
        wiersze=(
            Wiersz(
                gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
                regula=regula,
                okno=Okno(od, None),
            ),
            Brak(
                gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
                stan=Stan.NIE_DOTYCZY,
                kod=f"{klucz}_ryczalt",
                komunikat="Ta ulga nie działa przy ryczałcie.",
                co_dalej="Ulgę odlicza podatnik na skali albo na podatku liniowym.",
                okno=Okno(od, None),
                przepisy=podstawa_ryczaltu,
            ),
            Brak(
                gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
                stan=Stan.NIE_DOTYCZY,
                kod=f"{klucz}_u_wspolnika",
                komunikat="Spółka cywilna nie rozlicza tej ulgi sama.",
                co_dalej="Wybierz wspólnika. Ulga liczy się u niego według udziału.",
                okno=Okno(od, None),
                przepisy=(PIT_8_2_2,),
            ),
            Brak(
                gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
                stan=Stan.NIE_DOTYCZY,
                kod=f"{klucz}_spolka",
                komunikat="Ta ulga jest dla osób fizycznych.",
                co_dalej="Spółka z o.o. korzysta z przepisów ustawy o CIT.",
                okno=Okno(od, None),
            ),
        ),
        dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    )


KOSZTY_BR: Wybor[KosztyBr] = br_wybor("pit.br_koszty", koszty_kwalifikowane)
ULGA_BR: Wybor[UlgaBr] = br_wybor("pit.ulga_br", odlicz_br)
ZWROT_BR: Wybor[ZwrotBr] = br_wybor("pit.br_zwrot", zwrot_br)
# Zwrot do oddania liczy się też na ryczałcie: obowiązek wynika z wcześniejszego zeznania, a nie z formy teraz.
ZWROT_ODDANIE: Wybor[OddanieZwrotu] = Wybor(
    klucz="pit.br_zwrot_oddanie",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY, Opodatkowanie.RYCZALT)),
            regula=oddaj_zwrot,
            okno=Okno(OD, None),
        ),
        # Spółka cywilna i spółka z o.o. dostają te same odmowy co pozostałe ulgi B+R.
        *br_wybor("pit.br_zwrot_oddanie", oddaj_zwrot).wiersze[-2:],
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[KosztyBr] | Wybor[UlgaBr] | Wybor[ZwrotBr] | Wybor[OddanieZwrotu], ...] = (
    KOSZTY_BR,
    ULGA_BR,
    ZWROT_BR,
    ZWROT_ODDANIE,
)
