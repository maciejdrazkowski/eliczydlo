"""Reguły ulg na majątek podatnika: termomodernizacja i zabytki (art. 26h, 26hb ustawy o PIT) oraz ich doliczenia."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    DaneDoliczeniaTermo,
    DaneDoliczeniaZabytki,
    DaneTermo,
    DaneZabytki,
    RodzajZabytku,
    WydatekZabytek,
)
from eliczydlo.moduly.pit.podstawy import (
    PIT_26H_1,
    PIT_26H_2,
    PIT_26H_4,
    PIT_26H_5,
    PIT_26H_7,
    PIT_26H_8,
    PIT_26H_9,
    PIT_26HB_2,
    PIT_26HB_4,
    PIT_26HB_7,
    PIT_26HB_8,
    PIT_26HB_9,
    PIT_26HB_10,
)
from eliczydlo.moduly.pit.reguly_ulgi_wspolne import rozlicz, zestaw_b
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

# Stan prawny z tekstu DU/2026/592 działa od 1.04.2026, tak jak pozostałe ulgi firmy.
OD = date(2026, 4, 1)

# Kod u wspólnika jest już w reguly_ulgi_firmy, więc tu zostaje tylko odmowa dla spółek kapitałowych.
KODY_ODMOW: tuple[str, ...] = ("pit.ulga_nie_dla_spolki",)

_PO_ZASWIADCZENIU = "Odliczysz w zeznaniu składanym po otrzymaniu zaświadczenia."


def ulga_termomodernizacja(r: Rachunek, d: DaneTermo) -> Obliczenie:
    limit = r.przepis("pit.termo_limit")
    zgloszono = r.dana("zgloszono_wczesniej", "Kwota ulgi zgłoszona wcześniej", d.zgloszono_wczesniej, Jednostka.ZL)
    pozostaly = r.roznica("limit_bez_zgloszonych", "Limit bez kwot zgłoszonych wcześniej", limit, zgloszono,
                          przepisy=(PIT_26H_2,))
    zero = r.zero("zero_limitu", "Limit wyczerpany", "Limit na termomodernizację jest już wykorzystany.",
                  (PIT_26H_2,))
    limit_pozostaly = r.wieksza("limit_pozostaly", "Limit pozostały do odliczenia", pozostaly, zero,
                                przepisy=(PIT_26H_2,))
    biezace: list[Kwota] = []
    # Pozycje idą od najstarszej, bo przy wyczerpanym limicie starsze przedsięwzięcie wygrywa z młodszym.
    for j, pozycja in enumerate(sorted(d.pozycje, key=lambda p: p.koniec_roku_pierwszego_wydatku)):
        wydatki = r.dana(f"wydatki.{j}", "Wydatki z faktur", pozycja.wydatki, Jednostka.ZL)
        vat = r.dana(f"vat_odliczony.{j}", "VAT odliczony", pozycja.vat_odliczony, Jednostka.ZL)
        dofinansowanie = r.dana(f"dofinansowanie.{j}", "Dofinansowanie i zwroty", pozycja.dofinansowanie_i_zwroty,
                                Jednostka.ZL)
        ujete = r.dana(f"ujete.{j}", "Ujęte gdzie indziej", pozycja.ujete_gdzie_indziej, Jednostka.ZL)
        do_ulgi = r.roznica(f"wydatki_do_ulgi.{j}", "Wydatki po trzech wyłączeniach", wydatki, vat, dofinansowanie,
                            ujete, przepisy=(PIT_26H_4, PIT_26H_5))
        kwota = r.mniejsza(f"kwota_roku.{j}", "Wydatki roku w granicach limitu", do_ulgi, limit_pozostaly,
                           przepisy=(PIT_26H_2,))
        limit_pozostaly = r.roznica(f"limit_po_pozycji.{j}", "Limit po przedsięwzięciu", limit_pozostaly, kwota,
                                    przepisy=(PIT_26H_2,))
        biezace.append(kwota)
    dochod = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    lata = r.przepis("pit.termo_lata_odliczania")
    odliczenie = rozlicz(r, d.reszty, tuple(biezace), dochod, lata, (PIT_26H_7,))
    zapis = tuple(
        r.suma(f"do_zapisu.{j}", "Kwota ulgi powstała w roku pierwszego wydatku", kwota, przepisy=(PIT_26H_7,))
        for j, kwota in enumerate(biezace)
    )
    return r.wynik(odliczenie, *zapis)


def doliczenie_termomodernizacja(r: Rachunek, d: DaneDoliczeniaTermo) -> Obliczenie:
    lata = r.przepis("pit.termo_lata_zakonczenia")
    termin_pozycje: list[Kwota] = []
    zwrot_pozycje: list[Kwota] = []
    termin_roku: dict[int, list[Kwota]] = {}
    zwrot_roku: dict[int, list[Kwota]] = {}
    for i, pozycja in enumerate(d.pozycje):
        termin = r.przesun(f"termin_zakonczenia.{i}", "Termin zakończenia przedsięwzięcia",
                           pozycja.koniec_roku_pierwszego_wydatku, lata, (PIT_26H_1,))
        odliczono = r.dana(f"odliczono.{i}", "Odliczone od pierwszego wydatku", pozycja.odliczono, Jednostka.ZL)
        doliczono = r.dana(f"doliczono_wczesniej.{i}", "Doliczone wcześniej", pozycja.doliczono_wczesniej,
                           Jednostka.ZL)
        zero = r.zero(f"zero_pozostalo.{i}", "Nic nie zostało do doliczenia",
                      "Wcześniej doliczono całą odliczoną kwotę.", (PIT_26H_8,))
        roznica = r.roznica(f"roznica_pozostalo.{i}", "Odliczone minus doliczone wcześniej", odliczono, doliczono,
                            przepisy=(PIT_26H_8,))
        pozostalo = r.wieksza(f"pozostalo.{i}", "Pozostało do doliczenia", roznica, zero, przepisy=(PIT_26H_8,))
        zwrot = r.dana(f"zwrot.{i}", "Zwrot wydatków w roku", pozycja.zwrot_w_roku, Jednostka.ZL)
        # Podział na lata: doliczono wcześniej zużywa najstarszy rok pierwszy, a zwrot też bierze od najstarszego.
        zostalo_roku: list[tuple[int, Kwota]] = []
        do_zuzycia = doliczono
        for j, odliczenie in enumerate(sorted(pozycja.odliczenia, key=lambda o: o.rok)):
            kwota = r.dana(f"odliczenie_roku.{i}.{j}", "Odliczone w roku", odliczenie.kwota, Jednostka.ZL)
            zuzyte = r.mniejsza(f"zuzyte.{i}.{j}", "Doliczone wcześniej z tego roku", kwota, do_zuzycia,
                                przepisy=(PIT_26H_8,))
            do_zuzycia = r.roznica(f"doliczono_dalej.{i}.{j}", "Doliczone wcześniej z kolejnych lat", do_zuzycia,
                                   zuzyte, przepisy=(PIT_26H_8,))
            zostalo = r.roznica(f"zostalo_roku.{i}.{j}", "Odliczone i jeszcze nie doliczone", kwota, zuzyte,
                                przepisy=(PIT_26H_8,))
            zostalo_roku.append((odliczenie.rok, zostalo))
        po_terminie_dniu = r.porownaj_dni(f"po_terminie.{i}", "Rok rozliczenia nie wcześniej niż termin",
                                          r.dzien, Relacja.NIE_MNIEJSZE, termin, (PIT_26H_9,))
        if pozycja.dzien_zakonczenia is None:
            # Bez dnia zakończenia prace trwają, więc przedsięwzięcie nie zdążyło w terminie.
            r.ustal(f"zakonczenie_po.{i}", "Prace jeszcze trwają", True,
                    "Bez dnia zakończenia przedsięwzięcie nie skończyło się w terminie.", (PIT_26H_9,))
            po_terminie = po_terminie_dniu
        else:
            zakonczono_po = r.porownaj_dni(f"zakonczenie_po.{i}", "Zakończenie po terminie",
                                           pozycja.dzien_zakonczenia, Relacja.WIEKSZE, termin, (PIT_26H_9,))
            po_terminie = po_terminie_dniu and zakonczono_po
        if po_terminie:
            termin_pozycje.append(pozostalo)
            for rok, kwota in zostalo_roku:
                termin_roku.setdefault(rok, []).append(kwota)
        else:
            zwrot_pozycje.append(
                r.mniejsza(f"doliczenie.{i}", "Zwrot, nie więcej niż pozostało", zwrot, pozostalo,
                           przepisy=(PIT_26H_8,))
            )
            do_przydzielenia = zwrot
            for j, (rok, kwota) in enumerate(zostalo_roku):
                czesc = r.mniejsza(f"zwrot_roku.{i}.{j}", "Zwrot z roku odliczenia", kwota, do_przydzielenia,
                                   przepisy=(PIT_26H_8,))
                do_przydzielenia = r.roznica(f"zwrot_dalej.{i}.{j}", "Zwrot do przydzielenia dalej",
                                             do_przydzielenia, czesc, przepisy=(PIT_26H_8,))
                zwrot_roku.setdefault(rok, []).append(czesc)
    suma_terminu = r.suma("doliczenie_termin", "Doliczenie z powodu przedsięwzięcia po terminie", *termin_pozycje,
                          przepisy=(PIT_26H_9,))
    suma_zwrotu = r.suma("doliczenie_zwrot", "Doliczenie z powodu zwrotu wydatków", *zwrot_pozycje,
                         przepisy=(PIT_26H_8,))
    razem = r.suma("doliczenie", "Doliczenie razem", suma_terminu, suma_zwrotu, przepisy=(PIT_26H_8,))
    roczne: list[Kwota] = [
        r.suma(f"doliczenie_rok.{rok}.termin", "Doliczenie po terminie z roku odliczenia", *kwoty,
               przepisy=(PIT_26H_9,))
        for rok, kwoty in sorted(termin_roku.items())
    ]
    roczne.extend(
        r.suma(f"doliczenie_rok.{rok}.zwrot", "Zwrot z roku odliczenia", *kwoty, przepisy=(PIT_26H_8,))
        for rok, kwoty in sorted(zwrot_roku.items())
    )
    return r.wynik(razem, suma_terminu, suma_zwrotu, *roczne)


def _powod_pominiecia(r: Rachunek, i: int, pozycja: WydatekZabytek, dzien_zeznania: date) -> str | None:
    # Zwraca powód, gdy wydatek nie wchodzi do ulgi, a None, gdy wchodzi.
    r.ustal(f"wlasciciel.{i}", "Właściciel zabytku w dniu wydatku", pozycja.wlasciciel_w_dniu_wydatku,
            "Odliczenie przysługuje właścicielowi albo współwłaścicielowi.", (PIT_26HB_2,))
    if not pozycja.wlasciciel_w_dniu_wydatku:
        return "Nie był właścicielem zabytku w dniu wydatku."
    if pozycja.rodzaj is not RodzajZabytku.PRACE:
        return None
    if pozycja.pozwolenie is not True:
        return "Prace wymagają pozwolenia konserwatora zabytków."
    if pozycja.dzien_zaswiadczenia is None:
        return _PO_ZASWIADCZENIU
    zaswiadczenie_przed = r.porownaj_dni(f"zaswiadczenie.{i}", "Zaświadczenie nie później niż zeznanie",
                                         pozycja.dzien_zaswiadczenia, Relacja.NIE_WIEKSZE, dzien_zeznania,
                                         (PIT_26HB_2, PIT_26HB_7))
    return None if zaswiadczenie_przed else _PO_ZASWIADCZENIU


def ulga_zabytki(r: Rachunek, d: DaneZabytki) -> Obliczenie:
    podstawy: list[Kwota] = []
    for i, pozycja in enumerate(d.pozycje):
        powod = _powod_pominiecia(r, i, pozycja, d.dzien_zlozenia_zeznania)
        if powod is not None:
            podstawy.append(r.zero(f"podstawa.{i}", "Wydatek poza ulgą", powod, (PIT_26HB_2,)))
            continue
        wydatki = r.dana(f"wydatki.{i}", "Wydatki z faktur", pozycja.wydatki, Jednostka.ZL)
        vat = r.dana(f"vat_odliczony.{i}", "VAT odliczony", pozycja.vat_odliczony, Jednostka.ZL)
        wylaczone = r.dana(f"wylaczone.{i}", "Wydatki wyłączone z ulgi", pozycja.wylaczone, Jednostka.ZL)
        podstawy.append(r.roznica(f"podstawa.{i}", "Wydatki bez VAT i wyłączeń", wydatki, vat, wylaczone,
                                  przepisy=(PIT_26HB_4, PIT_26HB_9)))
    suma = r.suma("podstawa_razem", "Wydatki na zabytki bez VAT i wyłączeń", *podstawy, przepisy=(PIT_26HB_4,))
    stawka = r.przepis("pit.zabytki_stawka")
    kwota_surowa = r.iloczyn("kwota_surowa", "Połowa wydatków przed zaokrągleniem", suma, stawka,
                             przepisy=(PIT_26HB_4,))
    kwota = r.zaokraglij("kwota_roku.0", "Kwota ulgi z roku", kwota_surowa, Zaokraglenie.GROSZ_OD_POLOWY,
                         (PIT_26HB_4,))
    dochod = r.dana("dochod_dostepny", "Dochód dostępny do odliczenia", d.dochod_dostepny, Jednostka.ZL)
    lata = r.przepis("pit.zabytki_lata")
    odliczenie = rozlicz(r, d.reszty, (kwota,), dochod, lata, (PIT_26HB_8,))
    zapis = r.suma("do_zapisu.0", "Kwota ulgi powstała w roku zeznania", kwota, przepisy=(PIT_26HB_8,))
    return r.wynik(odliczenie, zapis)


def doliczenie_zabytki(r: Rachunek, d: DaneDoliczeniaZabytki) -> Obliczenie:
    stawka = r.przepis("pit.zabytki_stawka")
    doliczenia: list[Kwota] = []
    roku: dict[int, list[Kwota]] = {}
    for i, pozycja in enumerate(d.pozycje):
        zwrot = r.dana(f"zwrot_wydatkow.{i}", "Zwrot wydatków", pozycja.zwrot_wydatkow, Jednostka.ZL)
        polowa = r.iloczyn(f"polowa.{i}", "Połowa zwrotu przed zaokrągleniem", zwrot, stawka,
                           przepisy=(PIT_26HB_10,))
        zwrot_ulgi = r.zaokraglij(f"zwrot_ulgi.{i}", "Część ulgi do zwrotu", polowa, Zaokraglenie.GROSZ_OD_POLOWY,
                                  (PIT_26HB_10,))
        odliczono = r.dana(f"odliczono.{i}", "Odliczone od kwoty z roku odliczenia", pozycja.odliczono, Jednostka.ZL)
        doliczono = r.dana(f"doliczono_wczesniej.{i}", "Doliczone wcześniej", pozycja.doliczono_wczesniej,
                           Jednostka.ZL)
        zero = r.zero(f"zero_pozostalo.{i}", "Nic nie zostało do doliczenia",
                      "Wcześniej doliczono całą odliczoną kwotę.", (PIT_26HB_10,))
        roznica = r.roznica(f"roznica_pozostalo.{i}", "Odliczone minus doliczone wcześniej", odliczono, doliczono,
                            przepisy=(PIT_26HB_10,))
        pozostalo = r.wieksza(f"pozostalo.{i}", "Pozostało do doliczenia", roznica, zero, przepisy=(PIT_26HB_10,))
        doliczenie = r.mniejsza(f"doliczenie.{i}", "Doliczenie z roku odliczenia", zwrot_ulgi, pozostalo,
                                przepisy=(PIT_26HB_10,))
        doliczenia.append(doliczenie)
        roku.setdefault(pozycja.rok_odliczenia, []).append(doliczenie)
    razem = r.suma("doliczenie", "Doliczenie razem", *doliczenia, przepisy=(PIT_26HB_10,))
    roczne = [
        r.suma(f"doliczenie_rok.{rok}.zwrot", "Doliczenie z roku odliczenia", *kwoty, przepisy=(PIT_26HB_10,))
        for rok, kwoty in sorted(roku.items())
    ]
    return r.wynik(razem, *roczne)


ULGA_TERMOMODERNIZACJA = Wybor[DaneTermo](
    klucz="pit.ulga_termomodernizacja",
    od=OD,
    wiersze=zestaw_b(OD, ulga_termomodernizacja),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

DOLICZENIE_TERMOMODERNIZACJA = Wybor[DaneDoliczeniaTermo](
    klucz="pit.doliczenie_termomodernizacja",
    od=OD,
    wiersze=zestaw_b(OD, doliczenie_termomodernizacja),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

ULGA_ZABYTKI = Wybor[DaneZabytki](
    klucz="pit.ulga_zabytki",
    od=OD,
    wiersze=zestaw_b(OD, ulga_zabytki),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

DOLICZENIE_ZABYTKI = Wybor[DaneDoliczeniaZabytki](
    klucz="pit.doliczenie_zabytki",
    od=OD,
    wiersze=zestaw_b(OD, doliczenie_zabytki),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[
    Wybor[DaneTermo] | Wybor[DaneDoliczeniaTermo] | Wybor[DaneZabytki] | Wybor[DaneDoliczeniaZabytki], ...
] = (
    ULGA_TERMOMODERNIZACJA,
    DOLICZENIE_TERMOMODERNIZACJA,
    ULGA_ZABYTKI,
    DOLICZENIE_ZABYTKI,
)
