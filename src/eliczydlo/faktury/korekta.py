"""Treść faktury korygującej sprzedaży FA(3) (`RodzajFaktury=KOR`).

Budowa `DaneFaktury` korekty z faktury korygowanej należy do `faktury/**`
(reguła 19 testu architektury: dane faktury konstruuje wyłącznie
`faktury/**` i `klienci/formularze_faktury.py`). Warstwa usług
(`uslugi.faktury.koryguj_i_zaksieguj`) dokłada sprawdzenia, które
wymagają bazy — status w KSeF, wcześniejsze korekty, zamknięty miesiąc,
wysłany JPK — i woła tę funkcję przed rezerwacją numeru (reguła 8).

Zakres: korekta WARTOŚCI pozycji (nowa wartość netto przy tej samej
ilości, jednostce, nazwie i stawce) — przypadek błędnej ceny. Wiersze
metodą „przed i po" (`faktury.fa3._korekta`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable

from eliczydlo.bledy import FakturyError
from eliczydlo.core.kwoty import formatuj_kwote

from eliczydlo.faktury.model import (
    DaneFaktury,
    DaneKorekty,
    DaneZaliczki,
    PozycjaFaktury,
    RodzajKorygowanej,
    TypKorekty,
    dodaj_roznice_sum,
    podsumuj_pozycje,
    podsumuj_rozliczenie,
)

_GROSZ = Decimal("0.01")
#: `P_9A` (cena jednostkowa netto) to `TKwotowy2` — 8 miejsc po przecinku.
_DOKLADNOSC_CENY = Decimal("0.00000001")


def _cena_zwykla(cena: Decimal) -> Decimal:
    """Najkrótszy zapis ceny z co najmniej dwoma miejscami po przecinku: `900.00000000` staje się `900.00`,
    a `33.33333333` zostaje. Zero na końcu nie jest informacją, a KSeF czyta ceny jako zwykłe liczby."""
    for miejsca in range(2, 9):
        zwykla = cena.quantize(Decimal(1).scaleb(-miejsca))
        if zwykla == cena:
            return zwykla
    return cena


def _pozycje(korygowana: DaneFaktury, nowe_netto: Mapping[int, Decimal]) -> tuple[PozycjaFaktury, ...]:
    if not nowe_netto:
        raise FakturyError("Podaj co najmniej jedną pozycję do korekty (LP:NETTO).", kod="faktury.korekta_niedozwolona")
    pozycje: list[PozycjaFaktury] = []
    for lp in sorted(nowe_netto):
        if not 1 <= lp <= len(korygowana.pozycje):
            raise FakturyError(
                f"Faktura {korygowana.numer} nie ma pozycji {lp} "
                f"(ma {len(korygowana.pozycje)}).", kod="faktury.korekta_niedozwolona")
        przed = korygowana.pozycje[lp - 1]
        netto = nowe_netto[lp]
        if netto < 0 or netto != netto.quantize(_GROSZ):
            raise FakturyError(
                f"Nowa wartość netto pozycji {lp} ({netto}) musi być nieujemną kwotą "
                "z co najwyżej dwoma miejscami po przecinku.", kod="faktury.korekta_niedozwolona")
        if netto == przed.wartosc_netto:
            raise FakturyError(
                f"Pozycja {lp} ma już wartość netto {netto} — nie ma czego korygować.", kod="faktury.korekta_niedozwolona")
        # Cena to iloraz zaokrąglony do 8 miejsc (jak P_9A). Zgodność netto sprawdza wartość pozycji po
        # zaokrągleniu do grosza, tak jak w FA(3); iloraz bez zaokrąglenia nie jest ceną.
        cena = _cena_zwykla((netto / przed.ilosc).quantize(_DOKLADNOSC_CENY, rounding=ROUND_HALF_UP))
        if "E" in str(cena):
            raise FakturyError(
                f"Cena pozycji {lp} ({cena}) wypada poza zapis zwykły w FA(3). Podaj inną wartość netto.",
                kod="faktury.korekta_niedozwolona")
        po = replace(przed, cena_netto=cena)
        if po.wartosc_netto != netto:
            raise FakturyError(
                f"Wartości netto {netto} pozycji {lp} nie da się zapisać ceną jednostkową "
                f"przy ilości {przed.ilosc} (cena musi mieć najwyżej 8 miejsc po "
                "przecinku i dać dokładnie tę wartość). Podaj inną wartość.", kod="faktury.korekta_niedozwolona")
        pozycje.extend((replace(przed, stan_przed=True), po))
    return tuple(pozycje)


def _sprawdz_naglowek(
    korygowana: DaneFaktury,
    *,
    przyczyna: str,
    typ_korekty: int,
    data_wystawienia: date,
    termin_platnosci: date | None,
) -> TypKorekty:
    """Odmowy wspólne dla każdej korekty (FV, ROZ, ZAL): korekta korekty, przyczyna, typ
    i daty. Zwraca typ korekty."""
    if korygowana.korekta is not None:
        raise FakturyError(
            f"{korygowana.numer} jest fakturą korygującą. Korekty korekty program nie "
            "wystawia — koryguje się fakturę podstawową.", kod="faktury.korekta_niedozwolona")
    if korygowana.vat_ue_posrednik:
        raise FakturyError(
            f"{korygowana.numer} jest fakturą pośrednika w procedurze trójstronnej. Program nie wystawia "
            "jej korekty, bo art. 136 wymaga danych, których korekta nie niesie.",
            kod="faktury.korekta_niedozwolona")
    if not przyczyna.strip():
        raise FakturyError("Podaj przyczynę korekty (PrzyczynaKorekty w FA(3)).", kod="faktury.korekta_niedozwolona")
    if typ_korekty not in (1, 2):
        raise FakturyError(
            f"TypKorekty={typ_korekty} nie jest obsługiwany — dopuszczone: 1 (w dacie "
            "ujęcia faktury pierwotnej) i 2 (w dacie wystawienia korekty).", kod="faktury.korekta_niedozwolona")
    if data_wystawienia < korygowana.data_wystawienia:
        raise FakturyError(
            f"Data wystawienia korekty {data_wystawienia.isoformat()} jest wcześniejsza "
            f"niż data wystawienia faktury korygowanej "
            f"{korygowana.data_wystawienia.isoformat()}.", kod="faktury.korekta_niedozwolona")
    if termin_platnosci is not None and termin_platnosci < data_wystawienia:
        raise FakturyError(
            f"Termin płatności {termin_platnosci.isoformat()} jest wcześniejszy niż data "
            f"wystawienia korekty {data_wystawienia.isoformat()}.", kod="faktury.korekta_niedozwolona")
    return 1 if typ_korekty == 1 else 2


def _sprawdz_rozliczenie_po_korekcie(korygowana: DaneFaktury, nowe_netto: Mapping[int, Decimal]) -> Decimal:
    """Odmowa, gdy zaliczki przekraczają CAŁE zamówienie po korekcie. KOR_ROZ niesie same zmienione wiersze, więc
    na nich zaliczek nie wolno sprawdzać: stawka bez zmienionego wiersza wyglądałaby na przekroczoną. Zwraca kwotę
    pozostałą do zapłaty przed korektą (`P_15ZK`), czyli brutto całej faktury rozliczeniowej."""
    po_pelne = tuple(
        replace(pozycja, cena_netto=nowe_netto[lp] / pozycja.ilosc) if lp in nowe_netto else pozycja
        for lp, pozycja in enumerate(korygowana.pozycje, start=1)
    )
    try:
        podsumuj_rozliczenie(
            po_pelne,
            korygowana.rozliczone_zaliczki,
            korygowana.data_sprzedazy,
            nabywca_podatnik=korygowana.nabywca.czy_podatnik,
        )
    except ValueError as blad:
        komunikat = (
            f"{blad} CO ZROBIĆ: korektę wystaw w KSeF poza programem, z numerem spoza serii FK programu, i ujmij ją ręcznie."
        )
        # Zaliczki większe niż zamówienie po korekcie oznaczają nadpłatę do zwrotu, o której program musi powiedzieć.
        zaliczki = sum((z.zaliczka.kwota_zaplaty for z in korygowana.rozliczone_zaliczki), Decimal("0.00"))
        brutto_po_korekcie = podsumuj_pozycje(po_pelne, korygowana.data_sprzedazy, nabywca_podatnik=True).brutto
        if zaliczki > brutto_po_korekcie:
            jednostka = "zł" if korygowana.waluta == "PLN" else korygowana.waluta
            komunikat += (
                f" Zaliczki są większe niż zamówienie po korekcie o {formatuj_kwote(zaliczki - brutto_po_korekcie)} "
                f"{jednostka} brutto, więc tę część zaliczki zwróć nabywcy."
            )
        raise FakturyError(komunikat, kod="faktury.korekta_niedozwolona") from blad
    return korygowana.brutto


def _dane_korekty(
    korygowana: DaneFaktury,
    *,
    nr_ksef_korygowanej: str,
    przyczyna: str,
    typ: TypKorekty,
    rodzaj: RodzajKorygowanej,
    zaliczka_przed: DaneZaliczki | None,
    kwota_przed: Decimal | None = None,
    zalacznik_15_zamowienia: bool = False,
) -> DaneKorekty:
    try:
        return DaneKorekty(
            przyczyna=przyczyna.strip(),
            typ=typ,
            data_wystawienia_korygowanej=korygowana.data_wystawienia,
            numer_korygowanej=korygowana.numer,
            nr_ksef_korygowanej=nr_ksef_korygowanej,
            rodzaj_korygowanej=rodzaj,
            zaliczka_przed=zaliczka_przed,
            kwota_przed=kwota_przed,
            zalacznik_15_zamowienia=zalacznik_15_zamowienia,
        )
    except ValueError as blad:
        raise FakturyError(str(blad), kod="faktury.korekta_niedozwolona") from blad


def _sprawdz_podwyzke_z_innego_miesiaca(
    korygowana: DaneFaktury,
    data_korekty: date,
    *,
    typ: int,
    podwyzka: bool,
    przyczyna_od_wystawienia: bool | None,
    data_przyczyny: date | None,
    okres_obowiazku: str | None,
    typ_1_mozliwy: bool,
) -> None:
    """Podwyższenie wartości w miesiącu innym niż obowiązek podatkowy faktury (TypKorekty=2) wymaga wskazania,
    kiedy powstała przyczyna. Obowiązek to okres, który rejestr VAT ujął dla korygowanej (`rejestr_vat_sprzedaz.okres`,
    `None`, gdy wiersza nie ma). Nie jest to sam P_6: faktura wystawiona przed dostawą ma obowiązek z wystawienia.
    Przyczyna istniejąca od wystawienia należy do okresu obowiązku faktury pierwotnej (art. 29a ust. 17 ustawy
    o VAT), więc odmowa wskazuje TypKorekty=1. Przyczyna powstała później należy do okresu, w którym powstała:
    program nie zgaduje tego okresu, pyta o datę i odmawia, gdy to miesiąc inny niż korekty (reguła 5). Dotyczy to
    TypKorekty=1 i 2. Przy TypKorekty=1 podwyżka zawsze ujmuje się w okresie obowiązku, więc przyczyna od wystawienia
    albo powstała w tym miesiącu przechodzi, a późniejsza przyczyna wymaga TypKorekty=2."""
    if not podwyzka:
        return
    if okres_obowiazku is None:
        if typ != 2:
            return
        raise FakturyError(
            "Faktura korygowana nie ma wiersza rejestru VAT, więc program nie zna okresu obowiązku podatkowego, "
            "a podwyższenie TypKorekty=2 od niego zależy. Zasil rejestr VAT faktury korygowanej i powtórz korektę. "
            "Nic nie zostało wysłane.",
            kod="faktury.korekta_niedozwolona")
    if f"{data_korekty:%Y-%m}" == okres_obowiazku:
        return
    if przyczyna_od_wystawienia is None:
        raise FakturyError(
            f"Korekta podwyższa wartość w innym miesiącu niż obowiązek podatkowy faktury ({okres_obowiazku}). "
            "Program nie zgaduje, kiedy powstała przyczyna: podaj, czy istniała już przy wystawieniu faktury, a jeśli "
            "nie, datę, w której powstała.",
            kod="faktury.korekta_niedozwolona")
    if przyczyna_od_wystawienia:
        if typ == 1:
            return
        if typ_1_mozliwy:
            raise FakturyError(
                "Przyczyna podwyższenia istniała od wystawienia faktury, więc zwiększenie podstawy należy do okresu "
                "obowiązku faktury pierwotnej (art. 29a ust. 17 ustawy o VAT). Użyj TypKorekty=1 (w dacie ujęcia "
                "faktury pierwotnej), a nie TypKorekty=2.",
                kod="faktury.korekta_niedozwolona")
        raise FakturyError(
            "Przyczyna podwyższenia istniała od wystawienia faktury, więc zwiększenie podstawy należy do okresu "
            f"obowiązku faktury pierwotnej ({okres_obowiazku}, art. 29a ust. 17 ustawy o VAT). Tej korekty program nie "
            "ujmie, bo okres obowiązku jest zamknięty w księgach albo złożony w JPK. "
            f"CO ZROBIĆ: rozlicz podwyżkę w deklaracji za {okres_obowiazku} poza programem "
            f"(korekta JPK_V7 za {okres_obowiazku}). Fakturę korygującą z TypKorekty=1 wystaw w KSeF poza programem "
            "(np. w aplikacji KSeF) i nadaj jej numer spoza serii FK programu, potem skoryguj JPK_V7 za "
            f"{okres_obowiazku} i ujęcie w księgach z biurem. Nic nie zostało wysłane.",
            kod="faktury.korekta_niedozwolona")
    if data_przyczyny is None:
        raise FakturyError(
            "Podaj datę, w której przyczyna podwyższenia powstała (RRRR-MM-DD). Program nie zgaduje okresu.",
            kod="faktury.korekta_niedozwolona")
    if not korygowana.data_wystawienia <= data_przyczyny <= data_korekty:
        raise FakturyError(
            f"Data przyczyny {data_przyczyny.isoformat()} musi mieścić się między wystawieniem faktury "
            f"({korygowana.data_wystawienia.isoformat()}) a wystawieniem korekty ({data_korekty.isoformat()}).",
            kod="faktury.korekta_niedozwolona")
    if typ == 1:
        if f"{data_przyczyny:%Y-%m}" == okres_obowiazku:
            return
        raise FakturyError(
            f"Przyczyna podwyższenia powstała {data_przyczyny.isoformat()}, a faktura korygowana ma obowiązek w okresie "
            f"{okres_obowiazku}. TypKorekty=1 ujmuje podwyższenie tylko w okresie obowiązku, a ta przyczyna powstała "
            "później. Użyj TypKorekty=2 (podwyższenie w miesiącu korekty). Nic nie zostało wysłane.",
            kod="faktury.korekta_niedozwolona")
    if (data_przyczyny.year, data_przyczyny.month) != (data_korekty.year, data_korekty.month):
        if f"{data_przyczyny:%Y-%m}" == okres_obowiazku:
            co = ("przyczyna powstała w miesiącu obowiązku faktury, więc wystaw korektę z TypKorekty=1."
                  if typ_1_mozliwy else
                  f"tej korekty program nie ujmie, bo okres {okres_obowiazku} jest zamknięty albo złożony w JPK. "
                  f"Rozlicz podwyżkę w deklaracji za {okres_obowiazku} poza programem "
                  f"(korekta JPK_V7 za {okres_obowiazku}). Fakturę korygującą z TypKorekty=1 wystaw w KSeF poza "
                  "programem (np. w aplikacji KSeF) i nadaj jej numer spoza serii FK programu, potem skoryguj JPK_V7 za "
                  f"{okres_obowiazku} i ujęcie w księgach z biurem.")
        else:
            co = (f"rozlicz podwyżkę w deklaracji za {data_przyczyny:%Y-%m} poza programem "
                  f"(korekta JPK_V7 za {data_przyczyny:%Y-%m}).")
        raise FakturyError(
            f"Przyczyna powstała {data_przyczyny.isoformat()}, a ta korekta ujmuje podwyżkę w miesiącu "
            f"{data_korekty:%Y-%m}. Podwyżka należy do okresu, w którym przyczyna powstała (art. 29a ust. 17 ustawy "
            f"o VAT), a program nie wybiera okresu za ciebie. CO ZROBIĆ: {co} Nic nie zostało wysłane.",
            kod="faktury.korekta_niedozwolona")


def _sprawdz_zbuduj(zbuduj_dane: Callable[[str], DaneFaktury]) -> Callable[[str], DaneFaktury]:
    """Próbna budowa treści PRZED rezerwacją numeru: odmowa `DaneFaktury`
    wraca jako `FakturyError`, a nie jako wyjątek z wnętrza `wystaw`. Korekta dziedziczy flagę FP z
    korygowanej, więc reguły stawek FP (`sprawdz_fakture_do_paragonu`) tu nie ma."""
    try:
        zbuduj_dane("PROBA")
    except ValueError as blad:
        raise FakturyError(str(blad), kod="faktury.korekta_niedozwolona") from blad
    return zbuduj_dane


def przygotuj_korekte_zaliczki(
    korygowana: DaneFaktury,
    *,
    nr_ksef_korygowanej: str,
    nowa_kwota_zaplaty: Decimal,
    przyczyna: str,
    typ_korekty: int,
    data_wystawienia: date,
    termin_platnosci: date | None,
    okres_obowiazku: str | None,
    przyczyna_od_wystawienia: bool | None = None,
    data_przyczyny: date | None = None,
    typ_1_mozliwy: bool = True,
) -> Callable[[str], DaneFaktury]:
    """Sprawdza korektę faktury zaliczkowej (KOR_ZAL) i zwraca `zbuduj_dane(numer)`.

    Zmienia kwotę zapłaty (Z_B) zaliczki. Stawka i data otrzymania zostają jak w
    korygowanej (to ta sama wpłata). Zamówienie idzie bez zmian, jako wiersze przed i
    po korekcie (`faktury.fa3`). Typ 1 odpada przy obniżeniu, jak dla pozycji."""
    typ = _sprawdz_naglowek(
        korygowana,
        przyczyna=przyczyna,
        typ_korekty=typ_korekty,
        data_wystawienia=data_wystawienia,
        termin_platnosci=termin_platnosci,
    )
    przed = korygowana.zaliczka
    if przed is None:
        raise FakturyError(
            f"{korygowana.numer} nie jest fakturą zaliczkową.", kod="faktury.korekta_niedozwolona")
    if nowa_kwota_zaplaty < 0 or nowa_kwota_zaplaty != nowa_kwota_zaplaty.quantize(_GROSZ):
        raise FakturyError(
            f"Nowa kwota zapłaty ({nowa_kwota_zaplaty}) nie może być ujemna i ma mieć co najwyżej "
            "dwa miejsca po przecinku (0,00 zwraca całą zaliczkę).", kod="faktury.korekta_niedozwolona")
    if nowa_kwota_zaplaty == przed.kwota_zaplaty:
        raise FakturyError(
            f"Zaliczka {korygowana.numer} ma już kwotę {nowa_kwota_zaplaty} — nie ma czego "
            "korygować.", kod="faktury.korekta_niedozwolona")
    if typ == 1 and nowa_kwota_zaplaty < przed.kwota_zaplaty:
        raise FakturyError(
            "Korekta obniżająca zaliczkę nie może mieć TypKorekty=1 (skutek w dacie faktury "
            "pierwotnej): obniżenie podstawy rozlicza się za okres przesłania korekty do KSeF "
            "(art. 29a ust. 13 ustawy o VAT). Użyj TypKorekty=2.", kod="faktury.korekta_niedozwolona")
    _sprawdz_podwyzke_z_innego_miesiaca(
        korygowana,
        data_wystawienia,
        typ=typ,
        podwyzka=nowa_kwota_zaplaty > przed.kwota_zaplaty,
        przyczyna_od_wystawienia=przyczyna_od_wystawienia,
        data_przyczyny=data_przyczyny,
        okres_obowiazku=okres_obowiazku,
        typ_1_mozliwy=typ_1_mozliwy,
    )
    zaliczka_po = replace(przed, kwota_zaplaty=nowa_kwota_zaplaty)
    korekta = _dane_korekty(
        korygowana,
        nr_ksef_korygowanej=nr_ksef_korygowanej,
        przyczyna=przyczyna,
        typ=typ,
        rodzaj="ZAL",
        zaliczka_przed=przed,
    )
    pozycje = tuple(
        wiersz for p in korygowana.pozycje for wiersz in (replace(p, stan_przed=True), p)
    )

    def zbuduj_dane(numer: str) -> DaneFaktury:
        return DaneFaktury(
            numer=numer,
            data_wystawienia=data_wystawienia,
            data_sprzedazy=korygowana.data_sprzedazy,
            miejsce_wystawienia=korygowana.miejsce_wystawienia,
            sprzedawca=korygowana.sprzedawca,
            nabywca=korygowana.nabywca,
            tryb_vat=korygowana.tryb_vat,
            pozycje=pozycje,
            termin_platnosci=termin_platnosci,
            usluga_budowlana=korygowana.usluga_budowlana,
            usluga_art19a_5pkt4=korygowana.usluga_art19a_5pkt4,
            usluga_art19a_ust3_4=korygowana.usluga_art19a_ust3_4,
            usluga_okresowa=korygowana.usluga_okresowa,
            # Dostawa własnego środka to cecha sprzedaży, którą korekta koryguje: flaga idzie z korygowanej, a brak
            # odpowiedzi (`None`) zostaje brakiem.
            dostawa_srodka_trwalego=korygowana.dostawa_srodka_trwalego,
            # Okres z art. 19a ust. 5 pkt 4 idzie z korygowanej: korekta dotyczy tej samej usługi i tego samego okresu.
            okres_od=korygowana.okres_od,
            okres_do=korygowana.okres_do,
            # Eksport 0 EX do nabywcy z UE wymaga potwierdzenia wywozu (art. 2 pkt 8 lit. a ustawy o VAT); bez
            # przeniesienia korekta tej samej sprzedaży pada na odmowie, choć pierwotna została wystawiona.
            potwierdzenie_wywozu=korygowana.potwierdzenie_wywozu,
            # Korekta faktury do paragonu też jest FP: pierwotna nie zwiększyła sprzedaży ani podatku
            # należnego (art. 109 ust. 3d ustawy o VAT), więc różnica w dół też nie może ich zmniejszać.
            faktura_do_paragonu=korygowana.faktura_do_paragonu,
            nabywca_rozlicza_podatek=korygowana.nabywca_rozlicza_podatek,
            # Znaczniki JST/GV i Podmiot3 dziedziczy korekta: dotyczy tej samej sprzedaży i tego samego odbiorcy.
            jst=korygowana.jst,
            gv=korygowana.gv,
            podmiot3=korygowana.podmiot3,
            zwolnienie_ust_9=korygowana.zwolnienie_ust_9,
            # Zwolnienie SME idzie z korygowanej: korekta dotyczy tej samej sprzedaży, więc P_19C
            # ma ten sam kraj i numer EX. Bez tego korekta dostaje podstawę krajową z art. 113.
            zwolnienie_sme_kraj=korygowana.zwolnienie_sme_kraj,
            zwolnienie_sme_ex=korygowana.zwolnienie_sme_ex,
            zaliczka=zaliczka_po,
            korekta=korekta,
        )

    return _sprawdz_zbuduj(zbuduj_dane)


def przygotuj_korekte(
    korygowana: DaneFaktury,
    *,
    nr_ksef_korygowanej: str,
    nowe_netto: Mapping[int, Decimal],
    przyczyna: str,
    typ_korekty: int,
    data_wystawienia: date,
    termin_platnosci: date | None,
    okres_obowiazku: str | None,
    przyczyna_od_wystawienia: bool | None = None,
    data_przyczyny: date | None = None,
    typ_1_mozliwy: bool = True,
) -> Callable[[str], DaneFaktury]:
    """Sprawdza treść korekty i zwraca `zbuduj_dane(numer)` dla
    `faktury.wystaw.wystaw(..., seria="FK")`.

    `korygowana` — treść faktury korygowanej odtworzona z jej XML i
    potwierdzona bajt w bajt (`faktury.odtworz`). Strony, miejsce
    wystawienia, data sprzedaży, tryb VAT i znacznik usługi budowlanej
    przechodzą z niej bez zmian: korekta dotyczy tej samej transakcji.
    `nowe_netto` — nowa wartość netto pozycji po numerze `NrWierszaFa`.

    Typ korekty: 1 albo 2. Dla 3 („data inna") FA(3) nie niesie daty, a
    program nie zgaduje (reguła 5)."""
    typ = _sprawdz_naglowek(
        korygowana,
        przyczyna=przyczyna,
        typ_korekty=typ_korekty,
        data_wystawienia=data_wystawienia,
        termin_platnosci=termin_platnosci,
    )
    rodzaj: RodzajKorygowanej = "ROZ" if korygowana.rozliczone_zaliczki else "VAT"
    pozycje = _pozycje(korygowana, nowe_netto)
    if typ == 1 and any(
        nowe_netto[lp] < korygowana.pozycje[lp - 1].wartosc_netto for lp in nowe_netto
    ):
        raise FakturyError(
            "Korekta obniżająca wartość pozycji nie może mieć TypKorekty=1 (skutek w "
            "dacie faktury pierwotnej): obniżenie podstawy rozlicza się za okres "
            "przesłania korekty do KSeF (art. 29a ust. 13 ustawy o VAT). Użyj "
            "TypKorekty=2.", kod="faktury.korekta_niedozwolona")
    _sprawdz_podwyzke_z_innego_miesiaca(
        korygowana,
        data_wystawienia,
        typ=typ,
        podwyzka=any(nowe_netto[lp] > korygowana.pozycje[lp - 1].wartosc_netto for lp in nowe_netto),
        przyczyna_od_wystawienia=przyczyna_od_wystawienia,
        data_przyczyny=data_przyczyny,
        okres_obowiazku=okres_obowiazku,
        typ_1_mozliwy=typ_1_mozliwy,
    )
    # Należność faktury korygowanej przed korektą: brutto całej faktury (dla KOR_ROZ to kwota pozostała do zapłaty).
    kwota_przed = _sprawdz_rozliczenie_po_korekcie(korygowana, nowe_netto) if rodzaj == "ROZ" else korygowana.brutto
    korekta = _dane_korekty(
        korygowana,
        nr_ksef_korygowanej=nr_ksef_korygowanej,
        przyczyna=przyczyna,
        typ=typ,
        rodzaj=rodzaj,
        zaliczka_przed=None,
        kwota_przed=kwota_przed,
        # KOR i KOR_ROZ niosą tylko zmienione wiersze, a o MPP decyduje cała faktura korygowana.
        zalacznik_15_zamowienia=any(p.zalacznik_15 for p in korygowana.pozycje),
    )

    def zbuduj_dane(numer: str) -> DaneFaktury:
        return DaneFaktury(
            numer=numer,
            data_wystawienia=data_wystawienia,
            data_sprzedazy=korygowana.data_sprzedazy,
            miejsce_wystawienia=korygowana.miejsce_wystawienia,
            sprzedawca=korygowana.sprzedawca,
            nabywca=korygowana.nabywca,
            tryb_vat=korygowana.tryb_vat,
            pozycje=pozycje,
            termin_platnosci=termin_platnosci,
            usluga_budowlana=korygowana.usluga_budowlana,
            usluga_art19a_5pkt4=korygowana.usluga_art19a_5pkt4,
            usluga_art19a_ust3_4=korygowana.usluga_art19a_ust3_4,
            usluga_okresowa=korygowana.usluga_okresowa,
            # Dostawa własnego środka to cecha sprzedaży, którą korekta koryguje: flaga idzie z korygowanej, a brak
            # odpowiedzi (`None`) zostaje brakiem.
            dostawa_srodka_trwalego=korygowana.dostawa_srodka_trwalego,
            # Okres z art. 19a ust. 5 pkt 4 idzie z korygowanej: korekta dotyczy tej samej usługi i tego samego okresu.
            okres_od=korygowana.okres_od,
            okres_do=korygowana.okres_do,
            # Eksport 0 EX do nabywcy z UE wymaga potwierdzenia wywozu (art. 2 pkt 8 lit. a ustawy o VAT); bez
            # przeniesienia korekta tej samej sprzedaży pada na odmowie, choć pierwotna została wystawiona.
            potwierdzenie_wywozu=korygowana.potwierdzenie_wywozu,
            # Korekta faktury do paragonu też jest FP: pierwotna nie zwiększyła sprzedaży ani podatku
            # należnego (art. 109 ust. 3d ustawy o VAT), więc różnica w dół też nie może ich zmniejszać.
            faktura_do_paragonu=korygowana.faktura_do_paragonu,
            nabywca_rozlicza_podatek=korygowana.nabywca_rozlicza_podatek,
            # Znaczniki JST/GV i Podmiot3 dziedziczy korekta: dotyczy tej samej sprzedaży i tego samego odbiorcy.
            jst=korygowana.jst,
            gv=korygowana.gv,
            podmiot3=korygowana.podmiot3,
            zwolnienie_ust_9=korygowana.zwolnienie_ust_9,
            # Zwolnienie SME idzie z korygowanej: korekta dotyczy tej samej sprzedaży, więc P_19C
            # ma ten sam kraj i numer EX. Bez tego korekta dostaje podstawę krajową z art. 113.
            zwolnienie_sme_kraj=korygowana.zwolnienie_sme_kraj,
            zwolnienie_sme_ex=korygowana.zwolnienie_sme_ex,
            rozliczone_zaliczki=korygowana.rozliczone_zaliczki,
            korekta=korekta,
        )

    return _sprawdz_zbuduj(zbuduj_dane)


def stan_po_korekcie(
    korygowana: DaneFaktury, korekta: DaneFaktury, lp_zmienione: tuple[int, ...]
) -> DaneFaktury:
    """Faktura w stanie PO korekcie, w postaci faktury podstawowej (bez `korekta`).

    Księgi spółki nie księgują różnicy: storno zdejmuje dekret pierwotny w całości, a nowy
    dekret niesie stan po korekcie, tak jakby faktura została wystawiona z tą treścią. Sumy
    `korekta` są różnicą „po minus przed”, więc stan po buduje się z `korygowana`, a nie z sum
    korekty.

    ZAL: nowa zaliczka (`korekta.zaliczka`); sumy liczą się z niej, pozycje zamówienia bez zmian.
    FV i ROZ: `lp_zmienione` to numery pozycji (rosnąco), w tej samej kolejności co pary wierszy
    „przed/po” w `korekta.pozycje` (tak zbudował je `przygotuj_korekte`). Pozycja o numerze lp
    zastępuje się wierszem „po”; pozostałe zostają. Dopasowanie po numerze, a nie po równości
    wartości, bo dwie identyczne pozycje dałybyś błędne dopasowanie.
    """
    if korekta.korekta is None:
        raise ValueError("stan_po_korekcie: treść nie jest korektą")
    if korekta.zaliczka is not None:
        return replace(
            korygowana,
            numer=korekta.numer,
            data_wystawienia=korekta.data_wystawienia,
            zaliczka=korekta.zaliczka,
            korekta=None,
            sumy_zapisane=None,
        )
    if len(korekta.pozycje) != 2 * len(lp_zmienione):
        raise ValueError("stan_po_korekcie: liczba wierszy korekty nie zgadza się z lp")
    pozycje = list(korygowana.pozycje)
    for j, lp in enumerate(lp_zmienione):
        przed, po = korekta.pozycje[2 * j], korekta.pozycje[2 * j + 1]
        if not przed.stan_przed or po.stan_przed:
            raise ValueError("stan_po_korekcie: kolejność wierszy korekty nie jest para przed/po")
        pozycje[lp - 1] = po
    stan = replace(
        korygowana,
        numer=korekta.numer,
        data_wystawienia=korekta.data_wystawienia,
        pozycje=tuple(pozycje),
        korekta=None,
        # Sumy sprzed korekty nie idą dalej: stan po korekcie liczy dekret z pozycji, a nie z kwot faktury przed korektą.
        sumy_zapisane=None,
    )
    if korygowana.sumy_zapisane is None:
        return stan
    # Sumy zapisane w XML (`regula_sum = 1`) to kwoty, które poszły do KSeF. Stan po korekcie to one plus różnica
    # korekty: przeliczenie bieżącą regułą dałoby inne kwoty (ROZ proporcją brutto zamówienia, OSS bez podatku państwa).
    return replace(stan, sumy_zapisane=dodaj_roznice_sum(korygowana.sumy_zapisane, korekta.sumy))
