"""Reguła stanu raty: zapłacona i została należność, stan ZAPLACONA, CZEKA albo PO_TERMINIE, termin i wymagalność po zerwaniu układu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_decyzja import DanePodzialuRaty
from eliczydlo.moduly.ordynacja.dane_raty import DaneRaty, StanRaty
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.ordynacja.podstawy import OP_49_2, SUS_29_3
from eliczydlo.moduly.ordynacja.reguly_decyzja import PODZIAL_RATY
from eliczydlo.moduly.ordynacja.reguly_odsetki import OD
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_po
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor


def termin_po_zerwaniu(termin: date, zerwano: date | None) -> date:
    # Rata z terminem po zerwaniu układu jest wymagalna dzień po zerwaniu, a rata zerwana zostaje przy swoim terminie.
    if zerwano is not None and zerwano < termin:
        return dzien_po(zerwano)
    return termin


def stan_raty(r: Rachunek, d: DaneRaty) -> Obliczenie:
    # Zapłacono do dnia stanu i do terminu: od tego zależy, czy rata była zapłacona w terminie.
    do_dnia = sum((wplata.kwota for wplata in d.wplaty if wplata.dzien <= d.na), Decimal(0))
    do_terminu = sum((wplata.kwota for wplata in d.wplaty if wplata.dzien <= d.termin), Decimal(0))
    # Należność i jej część zapłaconą liczy reguła podziału, tak jak dla wpłat w rejestrze zobowiązań.
    podzial = r.policz(
        PODZIAL_RATY, DanePodzialuRaty(kwota=d.kwota, w_tym_odsetki=d.w_tym_odsetki, zaplacono=do_dnia)
    )
    naleznosc_raty = r.z_obliczenia("naleznosc_raty", "Należność raty bez odsetek", podzial, "naleznosc_raty")
    naleznosc_zaplacona = r.z_obliczenia(
        "naleznosc_zaplacona", "Należność zapłacona do dnia stanu", podzial, "naleznosc_zaplacona"
    )
    zaplacono = r.dana("wplacono_do_stanu", "Wpłaty do dnia stanu", do_dnia, Jednostka.ZL)

    zerwana = d.zerwano is not None and d.na > d.zerwano
    if d.kwoty is not None:
        # Składkę zna tylko `zus`, więc jej kwoty idą z odczytu zamiast z wpłat.
        pozostalo = r.dana("pozostalo", "Pozostało do zapłaty", d.kwoty.pozostalo, Jednostka.ZL)
        naleznosc_pozostala = r.dana(
            "naleznosc_pozostala", "Należność pozostała do zapłaty", d.kwoty.naleznosc_pozostala, Jednostka.ZL
        )
    else:
        kwota = r.dana("kwota", "Kwota raty", d.kwota, Jednostka.ZL)
        zero = r.dana("zero", "Zero", Decimal(0), Jednostka.ZL)
        surowe = r.roznica("pozostalo_surowe", "Kwota raty minus wpłaty", kwota, zaplacono)
        pozostalo = r.wieksza("pozostalo", "Pozostało do zapłaty, nie mniej niż zero", surowe, zero)
        naleznosc_pozostala = r.roznica(
            "naleznosc_pozostala", "Należność pozostała do zapłaty", naleznosc_raty, naleznosc_zaplacona
        )

    zaplacona = pozostalo.wartosc == 0
    spozniona = d.na > d.termin and do_terminu < d.kwota
    termin_platnosci = d.termin
    if zerwana:
        termin_platnosci = termin_po_zerwaniu(d.termin, d.zerwano)
    if spozniona and d.rodzaj is not RodzajUlgi.SKLADKA:
        # Po uchybieniu terminem raty liczy się od pierwotnego terminu płatności (art. 49 § 2).
        if d.termin_pierwotny is None:
            raise Odmowa(
                "ordynacja.brak_terminu_pierwotnego",
                "Program nie zna pierwotnego terminu płatności.",
                "Uzupełnij go na liście decyzji.",
                pole="termin_pierwotny",
            )
        termin_platnosci = d.termin_pierwotny
        r.ustal(
            "odsetki_od",
            "Odsetki od dnia po pierwotnym terminie",
            dzien_po(d.termin_pierwotny),
            "Odsetki liczą się od dnia po pierwotnym terminie płatności.",
            (OP_49_2,),
        )

    if zaplacona:
        stan = StanRaty.ZAPLACONA
    elif zerwana or d.na > d.termin:
        stan = StanRaty.PO_TERMINIE
    else:
        stan = StanRaty.CZEKA
    r.ustal("stan", "Stan raty", stan.value, "Stan raty na dzień stanu.", ())
    r.ustal(
        "termin_platnosci",
        "Termin płatności raty",
        termin_platnosci,
        "Termin płatności po uchybieniu albo zerwaniu układu.",
        (OP_49_2,) if spozniona or zerwana else (),
    )
    r.ustal(
        "umowa_zerwana",
        "Układ ratalny zerwany",
        zerwana,
        "Niezapłacona reszta układu jest natychmiast wymagalna.",
        (SUS_29_3,),
    )
    return r.wynik(pozostalo, naleznosc_pozostala)


# Wybór dotyczy każdego podmiotu, a dzień liczenia nie jest wcześniejszy niż `OD`, więc wołający go ogranicza.
STAN_RATY = Wybor(
    klucz="ordynacja.stan_raty",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=stan_raty, okno=Okno(OD, None)),),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY = (STAN_RATY,)
