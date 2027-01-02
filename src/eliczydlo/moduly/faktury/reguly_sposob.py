"""Reguła sposobu wystawienia faktury: czy faktura musi iść do KSeF i czy wolno ją wystawić offline albo poza KSeF."""

from __future__ import annotations

from typing import assert_never

from eliczydlo.moduly.faktury.dane import DaneSposobuWystawienia, DokumentKasowy, StanKsef, Wylaczenie
from eliczydlo.moduly.faktury.podstawy import (
    VAT_106GA_1,
    VAT_106GA_2_1,
    VAT_106GA_2_2,
    VAT_106GA_2_3,
    VAT_106GA_2_4,
    VAT_106GA_2_6,
    VAT_106GA_4,
    VAT_106NDA_1,
    VAT_106NF_1,
    VAT_106NG,
    VAT_106NH_1,
    VAT_145L,
    VAT_145M_1,
    VAT_145N_1,
    VAT_145N_1_1,
    VAT_145N_1_2,
    WYL_2,
    WYL_2_1,
    WYL_2_2,
    WYL_2_3,
    WYL_2_4,
    WYL_2_5,
    WYL_2_6,
    WYL_3,
)
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie

OBOWIAZEK_NAZWA = "Faktura musi trafić do KSeF"
MOZNA_W_KSEF_NAZWA = "Można wystawić w KSeF"
MOZNA_OFFLINE_NAZWA = "Można wystawić offline i dosłać"
MOZNA_POZA_KSEF_NAZWA = "Można wystawić poza KSeF"

# Tryb offline ma trzy przepisy, bo każdy dotyczy innego stanu systemu: działania, niedostępności i awarii.
PODSTAWY_OFFLINE = (VAT_106NDA_1, VAT_106NF_1, VAT_106NH_1)


def sposob_wystawienia(r: Rachunek, d: DaneSposobuWystawienia) -> Obliczenie:
    ksef_dostepny = d.stan_ksef is StanKsef.DZIALA or d.ostatni_dzien
    # Obowiązek czyta się pierwszy, także gdy wyłączenie go zdejmuje, żeby ślad zawsze pokazywał ten przepis.
    r.obowiazuje("faktury.obowiazek_ksef")
    if d.wylaczenie is not Wylaczenie.BRAK:
        return _wylaczenie(r, d, ksef_dostepny)
    # Dzień zakończenia zapisuje się po komunikacie ministerstwa, więc w ostatnim dniu awaria już nie trwa i obowiązek
    # wraca. Przepis nie podaje godziny, a ten odczyt chroni przed karą za fakturę poza KSeF.
    if d.stan_ksef is StanKsef.AWARIA_CALKOWITA and not d.ostatni_dzien:
        return _awaria_calkowita(r)

    wyjatek = _wyjatek_przejsciowy(r, d)
    if wyjatek is None:
        # Dokument kasowy po końcu 2026 r. nie ma wyjątku z art. 145n, a ten koniec ustala sam przepis, więc go cytujemy.
        podstawy_braku = (VAT_106GA_1,) if d.dokument_kasowy is DokumentKasowy.NIE else (VAT_106GA_1, VAT_145N_1)
        r.ustal(
            "obowiazek", OBOWIAZEK_NAZWA, True, "Żaden wyjątek przejściowy nie zdejmuje obowiązku.", podstawy_braku
        )
        r.ustal("mozna_poza_ksef", MOZNA_POZA_KSEF_NAZWA, False, "Wyjątek przejściowy nie zachodzi.", (VAT_106GA_1,))
    else:
        r.ustal("obowiazek", OBOWIAZEK_NAZWA, False, "Wyjątek przejściowy zdejmuje obowiązek.", wyjatek)
        r.ustal("mozna_poza_ksef", MOZNA_POZA_KSEF_NAZWA, True, "Wyjątek przejściowy pozwala wystawić poza KSeF.", wyjatek)
    # Wystawienie w KSeF wymaga działającego systemu albo dnia, w którym komunikat się kończy.
    r.ustal("mozna_w_ksef", MOZNA_W_KSEF_NAZWA, ksef_dostepny, "Stan KSeF dopuszcza wystawienie w systemie.", (VAT_106GA_1,))
    # Tryb offline dotyczy podatnika obowiązanego, niezależnie od tego, który wyjątek zadziałał.
    r.ustal("mozna_offline", MOZNA_OFFLINE_NAZWA, True, "Podatnik obowiązany może wystawić offline.", PODSTAWY_OFFLINE)
    return r.wynik()


def _wylaczenie(r: Rachunek, d: DaneSposobuWystawienia, ksef_dostepny: bool) -> Obliczenie:
    podstawy = _podstawy_wylaczenia(d)
    w_ksef = ksef_dostepny and _wylaczenie_w_ksef(d)
    r.ustal("obowiazek", OBOWIAZEK_NAZWA, False, "Wyłączenie zdejmuje obowiązek.", podstawy)
    r.ustal("mozna_poza_ksef", MOZNA_POZA_KSEF_NAZWA, True, "Wyłączenie pozwala wystawić poza KSeF.", podstawy)
    r.ustal("mozna_offline", MOZNA_OFFLINE_NAZWA, False, "Wyłączenie nie daje trybu offline.", podstawy)
    r.ustal(
        "mozna_w_ksef", MOZNA_W_KSEF_NAZWA, w_ksef, "Wyłączenie dopuszcza KSeF tylko przy działającym systemie.",
        _podstawy_w_ksef(d),
    )
    return r.wynik()


def _podstawy_w_ksef(d: DaneSposobuWystawienia) -> tuple[Podstawa, ...]:
    # Przy wyłączeniu o KSeF decyduje przepis, który ogranicza wystawienie w KSeF, i stan systemu, który go dotyczy.
    podstawy = list(_podstawy_wylaczenia(d))
    if d.wylaczenie in (Wylaczenie.SAMOFAKTUROWANIE_NABYWCA_BEZ_NIP, Wylaczenie.SAMOFAKTUROWANIE_SPRZEDAWCA_BEZ_NIP):
        # Paragraf 3 ogranicza samofakturowanie bez NIP, więc jego brak dotyczy też przypadku bez WDT albo bez nabywcy.
        if WYL_3 not in podstawy:
            podstawy.append(WYL_3)
    elif VAT_106GA_4 not in podstawy:
        # Artykuł 106ga ust. 4 wymienia tylko pkt 1, 2 i 4 ust. 2, więc dla pozostałych wyłączeń KSeF nie jest dopuszczony.
        podstawy.append(VAT_106GA_4)
    if d.stan_ksef is StanKsef.AWARIA:
        podstawy.append(VAT_106NF_1)
    elif d.stan_ksef is StanKsef.NIEDOSTEPNOSC:
        podstawy.append(VAT_106NH_1)
    return tuple(podstawy)


def _awaria_calkowita(r: Rachunek) -> Obliczenie:
    # W czasie awarii całkowitej faktury wystawia się poza KSeF i nie dosyła się ich.
    r.ustal("obowiazek", OBOWIAZEK_NAZWA, False, "Przy awarii całkowitej obowiązku nie ma.", (VAT_106NG,))
    r.ustal("mozna_poza_ksef", MOZNA_POZA_KSEF_NAZWA, True, "Przy awarii całkowitej wolno wystawić poza KSeF.", (VAT_106NG,))
    r.ustal("mozna_offline", MOZNA_OFFLINE_NAZWA, False, "Przy awarii całkowitej nie ma trybu offline.", (VAT_106NG,))
    r.ustal("mozna_w_ksef", MOZNA_W_KSEF_NAZWA, False, "W czasie awarii całkowitej KSeF nie działa.", (VAT_106NG,))
    return r.wynik()


def _wyjatek_przejsciowy(r: Rachunek, d: DaneSposobuWystawienia) -> tuple[Podstawa, ...] | None:
    # Kolejność ma znaczenie: pierwszy spełniony wyjątek kończy szukanie.
    if d.dokument_kasowy is not DokumentKasowy.NIE and r.obowiazuje("faktury.poza_ksef_145n"):
        return (VAT_145N_1, _podstawa_kasowa(d.dokument_kasowy))
    if r.obowiazuje("faktury.poza_ksef_145l"):
        if d.sprzedaz_2024 is None:
            raise Odmowa(
                "faktury.brak_sprzedazy_2024",
                "Nie wiadomo, jaka była sprzedaż z podatkiem w 2024 r.",
                "Wpisz sprzedaż brutto za 2024 r. Firma założona później wpisuje 0.",
                pole="sprzedaz_2024",
                przepisy=(VAT_145L,),
            )
        sprzedaz = r.dana("sprzedaz_2024", "Sprzedaż z podatkiem w 2024 r.", d.sprzedaz_2024, Jednostka.ZL)
        limit = r.przepis("faktury.limit_sprzedazy_2024")
        if r.porownaj(
            "limit_2024", "Sprzedaż w 2024 r. mieści się w limicie", sprzedaz, Relacja.NIE_WIEKSZE, limit, (VAT_145L,)
        ):
            return (VAT_145L,)
    # Przy utraconym prawie limit miesięczny już nie obowiązuje, więc wyjątek tu nie zachodzi.
    if r.obowiazuje("faktury.poza_ksef_145m") and not d.utracone_prawo:
        wczesniej = r.dana(
            "wczesniej_poza_ksef", "Wcześniejsze faktury poza KSeF w miesiącu", d.wczesniej_poza_ksef, Jednostka.ZL
        )
        brutto = r.dana("brutto", "Brutto tej faktury", d.brutto, Jednostka.ZL)
        razem = r.suma("poza_ksef_razem", "Faktury poza KSeF razem z tą", wczesniej, brutto, przepisy=(VAT_145M_1,))
        limit_miesiaca = r.przepis("faktury.limit_poza_ksef")
        if r.porownaj(
            "limit_miesiaca",
            "Faktury poza KSeF mieszczą się w limicie miesiąca",
            razem,
            Relacja.NIE_WIEKSZE,
            limit_miesiaca,
            (VAT_145M_1,),
        ):
            return (VAT_145M_1,)
    return None


def _podstawa_kasowa(dokument: DokumentKasowy) -> Podstawa:
    match dokument:
        case DokumentKasowy.FAKTURA_Z_KASY:
            return VAT_145N_1_1
        case DokumentKasowy.PARAGON_JAKO_FAKTURA:
            return VAT_145N_1_2
        case DokumentKasowy.NIE:
            raise ValueError("Dokument kasowy NIE nie daje wyjątku z art. 145n.")
        case _:
            assert_never(dokument)


def _podstawy_wylaczenia(d: DaneSposobuWystawienia) -> tuple[Podstawa, ...]:
    wylaczenie = d.wylaczenie
    match wylaczenie:
        case Wylaczenie.BEZ_SIEDZIBY_I_STALEGO_MIEJSCA:
            return (VAT_106GA_2_1, VAT_106GA_4)
        case Wylaczenie.STALE_MIEJSCE_NIE_UCZESTNICZY:
            return (VAT_106GA_2_2, VAT_106GA_4)
        case Wylaczenie.PROCEDURA_SZCZEGOLNA:
            return (VAT_106GA_2_3,)
        case Wylaczenie.NABYWCA_OSOBA_PRYWATNA:
            return (VAT_106GA_2_4, VAT_106GA_4)
        case Wylaczenie.ZWOLNIENIE_113A:
            return (VAT_106GA_2_6,)
        case Wylaczenie.AUTOSTRADA:
            return (WYL_2, WYL_2_1)
        case Wylaczenie.BILET:
            return (WYL_2, WYL_2_2)
        case Wylaczenie.OPLATY_TRASOWE:
            return (WYL_2, WYL_2_3)
        case Wylaczenie.USLUGI_ZWOLNIONE_WEZSZY_ZAKRES:
            return (WYL_2, WYL_2_4)
        case Wylaczenie.SAMOFAKTUROWANIE_NABYWCA_BEZ_NIP:
            # Paragraf 3 dopuszcza dobrowolną fakturę tylko przy WDT z numerem VAT UE nabywcy.
            return (WYL_2, WYL_2_5, WYL_3) if d.wdt_nabywca_z_vat_ue else (WYL_2, WYL_2_5)
        case Wylaczenie.SAMOFAKTUROWANIE_SPRZEDAWCA_BEZ_NIP:
            return (WYL_2, WYL_2_6)
        case Wylaczenie.BRAK:
            raise ValueError("Brak wyłączenia nie ma podstaw wyłączenia.")
        case _:
            assert_never(wylaczenie)


def _wylaczenie_w_ksef(d: DaneSposobuWystawienia) -> bool:
    match d.wylaczenie:
        case (
            Wylaczenie.BEZ_SIEDZIBY_I_STALEGO_MIEJSCA
            | Wylaczenie.STALE_MIEJSCE_NIE_UCZESTNICZY
            | Wylaczenie.NABYWCA_OSOBA_PRYWATNA
        ):
            # Artykuł 106ga ust. 4 dopuszcza fakturę ustrukturyzowaną tylko dla tych wyłączeń.
            return True
        case Wylaczenie.SAMOFAKTUROWANIE_NABYWCA_BEZ_NIP:
            return d.wdt_nabywca_z_vat_ue
        case _:
            return False
